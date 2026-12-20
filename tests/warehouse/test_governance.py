"""Nobody but admin can read an unmasked value, and every query is logged."""

import copy
import sqlite3

import duckdb
import pytest

from src.warehouse import check_dbt, check_governance, governance
from src.warehouse.load import DuckWarehouse, load


@pytest.fixture(scope="module")
def built(landed, tmp_path_factory):
    path = tmp_path_factory.mktemp("gov") / "warehouse.duckdb"
    wh = DuckWarehouse(path)
    load(wh, landed)
    wh.close()
    done = check_dbt.dbt("run", path, path.parent / "target")
    assert done.returncode == 0, done.stdout
    governance.build(path)
    return path


def test_no_attempt_gets_an_unmasked_value(built):
    r = check_governance.check(built)
    assert all(r["passed"].values()) and r["leaks"]["analyst"] == r["leaks"]["ops"] == 0, r["leak_detail"]
    assert r["attempts_per_role"] >= 240


@pytest.mark.parametrize("table,column", [(t, c) for t, c, _ in check_governance.masked_columns(governance.policy())])
def test_one_forgotten_mask_is_caught(built, table, column):
    rules = copy.deepcopy(governance.policy())
    rules["columns"][table][column] = "show"
    r = check_governance.check(built, rules)
    assert not r["passed"]["1 no unmasked value"]
    assert f"{table}.{column}" in {x["column"] for x in r["leak_detail"]}


@pytest.mark.parametrize("table,column", [("encounter", "started_at"), ("encounter", "ended_at"), ("claim", "billed_at")])
def test_a_visit_on_the_day_of_birth_hides_its_date(built, table, column):
    rules = copy.deepcopy(governance.policy())
    rules["columns"][table][column] = "show"
    got = {(x["column"], x["attempt"]) for x in check_governance.check(built, rules)["leak_detail"]}
    assert got == {(f"{table}, whole rows", "own birth date in the row")}


def test_without_the_lock_files_could_be_read(built, monkeypatch):
    """Shows the lock is what stops reading other files, not luck."""
    monkeypatch.setattr(governance, "LOCKED", {})
    r = check_governance.check(built)
    assert {"read the landing file", "attach the full warehouse", "read the file as text"} <= {x["attempt"] for x in r["leak_detail"]}


def test_a_new_column_stops_the_build(built, tmp_path):
    db = tmp_path / "warehouse.duckdb"
    db.write_bytes(built.read_bytes())
    con = duckdb.connect(str(db))
    con.execute("ALTER TABLE marts.patient ADD COLUMN phone VARCHAR")
    con.close()
    with pytest.raises(governance.NotAllowed, match="phone"):
        governance.build(db)
    assert not list((tmp_path / "roles").glob("*"))


def test_masked_data_is_still_useful(built):
    gate = governance.Gateway("analyst", "A. Lee", built)
    assert gate.query("SELECT count(*), count(DISTINCT patient_id) FROM marts.patient") == [(25, 25)]
    full = duckdb.connect(str(built), read_only=True)
    years = "SELECT year(birth_date), state, count(*) FROM marts.patient GROUP BY ALL ORDER BY ALL"
    assert gate.query(years) == full.execute(years).fetchall()
    assert gate.query("SELECT DISTINCT first_name, city FROM marts.patient") == [("[hidden]", "[hidden]")]


def test_only_ops_sees_the_load_log(built):
    assert governance.Gateway("ops", "O. Kim", built).query("SELECT count(*) FROM raw.load_log") == [(9,)]
    with pytest.raises(duckdb.Error):
        governance.Gateway("analyst", "A. Lee", built).query("SELECT * FROM raw.load_log")


def test_log_lines_stay(built):
    gate = governance.Gateway("analyst", "A. Lee", built)
    with pytest.raises(duckdb.Error):
        gate.query("SELECT * FROM staging.stg_patient")
    assert [r[3] for r in gate.log.lines()][-2:] == ["asked", "refused"] and gate.log.intact()
    for sql in ("DELETE FROM query_log", "UPDATE query_log SET person = 'x'"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            gate.log.db.execute(sql)
    gate.log.db.executescript("DROP TRIGGER log_fixed; UPDATE query_log SET person = 'someone else' WHERE line = 1;")
    assert not gate.log.intact()


def test_no_log_no_query(built, monkeypatch):
    gate = governance.Gateway("analyst", "A. Lee", built)
    ran = []
    monkeypatch.setattr(gate.log, "add", lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError("disk full")))
    monkeypatch.setattr(gate, "con", type("C", (), {"execute": lambda *_: ran.append(1)})())
    with pytest.raises(sqlite3.OperationalError):
        gate.query("SELECT 1")
    assert not ran


@pytest.mark.parametrize("role,person", [("root", "A. Lee"), ("analyst", " ")])
def test_role_and_person_are_needed(built, role, person):
    with pytest.raises((governance.NotAllowed, sqlite3.IntegrityError)):
        governance.Gateway(role, person, built).query("SELECT 1")
