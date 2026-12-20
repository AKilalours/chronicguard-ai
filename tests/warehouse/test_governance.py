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
    assert all(r["passed"].values()) and not r["leak_detail"], r["leak_detail"]
    assert r["attempts_per_file"] >= 280 and r["files_attacked"] == 2


@pytest.mark.parametrize("table,column", [(t, c) for t, c, _ in check_governance.masked_columns(governance.policy())])
def test_one_forgotten_mask_is_caught(built, table, column):
    rules = copy.deepcopy(governance.policy())
    rules["columns"][table][column] = "show"
    r = check_governance.check(built, rules)
    assert not r["passed"]["1 no unmasked value"]
    assert f"{table}.{column}" in {x["column"] for x in r["leak_detail"]}
    assert (f"{table}.{column}", "column statistics") in {(x["column"], x["attempt"]) for x in r["leak_detail"]}


@pytest.mark.parametrize("table,column", [("encounter", "started_at"), ("encounter", "ended_at"), ("claim", "billed_at")])
def test_a_visit_on_the_day_of_birth_hides_its_date(built, table, column):
    rules = copy.deepcopy(governance.policy())
    rules["columns"][table][column] = "show"
    got = {(x["column"], x["attempt"]) for x in check_governance.check(built, rules, every_file=True)["leak_detail"]}
    assert got == {(f"{table}, whole rows", "own birth date in the row")}


def test_a_build_without_the_clinic_limit_is_caught(built, monkeypatch):
    monkeypatch.setattr(governance, "only", lambda clinic: "")
    r = check_governance.check(built)
    assert not r["passed"]["2 no row of another clinic"] and not r["passed"]["3 the files of a team add up to everything"]
    found = {x["attempt"] for x in r["leak_detail"]}
    assert {f"{t}: {how}" for t in check_governance.KEY for how in ("whole rows", "ask for another clinic", "or true",
                                                                    "a known record of another clinic")} <= found


def test_a_row_without_a_clinic_is_in_no_file(built, tmp_path):
    db = tmp_path / "warehouse.duckdb"
    db.write_bytes(built.read_bytes())
    con = duckdb.connect(str(db))
    con.execute("UPDATE marts.claim SET home_clinic = NULL")
    con.close()
    for path in governance.build(db).values():
        assert duckdb.connect(str(path), read_only=True).execute("SELECT count(*) FROM marts.claim").fetchone() == (0,)


def test_a_table_without_a_clinic_stops_the_build(built, tmp_path):
    db = tmp_path / "warehouse.duckdb"
    db.write_bytes(built.read_bytes())
    rules = copy.deepcopy(governance.policy())
    rules["shared"] = []
    with pytest.raises(governance.NotAllowed, match="load_log"):
        governance.build(db, rules)


def test_the_old_file_with_every_clinic_is_removed(built, tmp_path):
    db = tmp_path / "warehouse.duckdb"
    db.write_bytes(built.read_bytes())
    (tmp_path / "roles").mkdir()
    (tmp_path / "roles" / "analyst.duckdb").write_bytes(b"old")
    governance.build(db)
    assert len(list((tmp_path / "roles").iterdir())) == 8 and not (tmp_path / "roles" / "analyst.duckdb").exists()


def test_sensitive_columns_are_marked(built):
    con = duckdb.connect(str(governance.role_file("ops", built)), read_only=True)
    marked = dict(con.execute("SELECT table_name || '.' || column_name, comment FROM duckdb_columns() WHERE comment IS NOT NULL").fetchall())
    assert marked == {f"{t}.{c}": f"sensitive: {r}" for t, cols in governance.policy()["columns"].items() for c, r in cols.items() if r != "show"}


def test_clinic_names_agree(built):
    con = duckdb.connect(str(built), read_only=True)
    assert {r[0] for r in con.execute("SELECT DISTINCT home_clinic FROM marts.referral").fetchall()} == set(governance.policy()["clinics"])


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
    assert gate.query("SELECT count(*), count(DISTINCT patient_id) FROM marts.patient") == \
        duckdb.connect(str(built), read_only=True).execute("SELECT count(*), count(*) FROM marts.patient WHERE home_clinic = 'Maple Clinic'").fetchall()
    full = duckdb.connect(str(built), read_only=True)
    years = "SELECT year(birth_date), state, count(*) FROM marts.patient WHERE home_clinic = 'Maple Clinic' GROUP BY ALL ORDER BY ALL"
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
