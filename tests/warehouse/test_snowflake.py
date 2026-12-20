"""What can be checked about the Snowflake half without an account: the generated SQL. CI has no keys and never connects."""

import copy
import re

import pytest

from src.warehouse import governance, snowflake_wh


def views(rules=None):
    return {s.split()[3]: s for s in snowflake_wh.governance_sql(rules) if s.startswith("CREATE SECURE VIEW")}


def test_every_sensitive_column_has_its_mask_and_tag():
    rules, made = governance.policy(), views()
    assert len(made) == 9
    for team, tables in rules["roles"].items():
        for t in tables:
            name = t.split(".")[1]
            sql = made[f"marts.{team}_{name}"]
            for c, rule in rules["columns"][name].items():
                assert (f"{c} WITH MASKING POLICY core.{rule}" in sql and f"core.sensitivity = '{rule}'" in sql) == (rule != "show"), c
            assert f"WITH ROW ACCESS POLICY core.{team}_{'rows' if t.startswith('marts') else 'only'}" in sql


def test_each_team_is_tied_to_its_clinic():
    sql = " ".join(snowflake_wh.governance_sql())
    assert "current_role() = 'CHRONICGUARD_ANALYST' AND clinic = 'Maple Clinic'" in sql
    assert "current_role() = 'CHRONICGUARD_OPS' AND clinic = 'River Clinic'" in sql


def test_no_view_is_ever_without_its_policies():
    kinds = [s.split()[0] for s in snowflake_wh.governance_sql()]
    assert kinds[:9] == ["DROP"] * 9 and all(s.startswith("CREATE SECURE VIEW") for s in snowflake_wh.governance_sql()[-9:])
    assert not any("ALTER" in s or "GRANT" in s for s in snowflake_wh.governance_sql())


def test_a_table_without_a_clinic_is_refused():
    rules = copy.deepcopy(governance.policy())
    rules["shared"] = []
    with pytest.raises(ValueError, match="load_log"):
        snowflake_wh.governance_sql(rules)


def test_only_this_projects_schemas_are_named():
    made = r"(?:VIEW(?: IF EXISTS)?|TAG IF NOT EXISTS|POLICY) (\w+)\."
    for s in snowflake_wh.governance_sql():
        names = re.findall(made, s)
        assert names and set(names) <= {"marts", "core"}, s


def test_the_connector_is_not_needed_here():
    import sys
    assert "snowflake.connector" not in sys.modules


def test_only_snowflakes_own_numbers_are_cut_from_an_error():
    from src.warehouse.check_snowflake import message
    assert message("100038 (22018): Numeric value '[hidden]' is not recognized (request_id=ab10003, sfqid=01-10003)").strip() \
        == "Numeric value '[hidden]' is not recognized"
    assert "10003" in message("100038 (22018): Numeric value '10003' is not recognized (request_id=a, sfqid=b)")


# ---- Streams and the Task: the generated SQL only
MARTS = {m: f"select {k}\nfrom x\nwhere not exists (select 1 from DB.raw.change_position where reader = '{m}')" if m in ("claim", "encounter")
         else f"select {k} from x" for m, k in (("claim", "claim_id"), ("encounter", "encounter_id"), ("patient", "patient_id"), ("referral", "referral_id"))}


def test_the_task_is_one_transaction_and_undoes_everything_on_a_failure():
    from src.warehouse import snowflake_stream as stream
    sql = stream.task(MARTS)
    body = sql.split(" AS\nBEGIN\n", 1)[1]
    assert body.startswith("BEGIN TRANSACTION;") and body.count("BEGIN TRANSACTION") == body.count("COMMIT") == 1
    assert body.rstrip().endswith("EXCEPTION WHEN OTHER THEN\nROLLBACK;\nRAISE;\nEND")
    assert not re.search(r"\b(CREATE|ALTER|DROP|TRUNCATE)\b", body)         # any of these would end the transaction halfway
    assert "WAREHOUSE = CHRONICGUARD_WH" in sql                              # never serverless


def test_every_raw_table_has_a_stream_and_the_task_reads_it():
    from src.warehouse import snowflake_stream as stream
    from src.warehouse.landing import TABLES
    made, sql = stream.streams(), stream.task(MARTS)
    assert len(made) == len(TABLES)
    for t in TABLES:
        assert f"CREATE OR REPLACE STREAM raw.{t}_changes ON TABLE raw.{t}" in made
        assert f"SYSTEM$STREAM_HAS_DATA('raw.{t}_changes')" in sql and f"FROM raw.{t}_changes WHERE NOT METADATA$ISUPDATE" in sql


def test_a_full_rebuild_is_the_same_sql_without_the_filter():
    from src.warehouse import snowflake_stream as stream
    assert stream.in_full(MARTS["claim"]) == "select claim_id\nfrom x" and stream.in_full(MARTS["patient"]) == MARTS["patient"]


def test_trial_schemas_never_touch_the_real_ones():
    wh = object.__new__(snowflake_wh.SnowWarehouse)
    wh.prefix, seen = "trial1_", []

    class Cursor:
        description = None
        execute = staticmethod(lambda sql, params: seen.append(sql))
        close = staticmethod(lambda: None)
    wh.con = type("Con", (), {"cursor": lambda self: Cursor()})()
    from src.warehouse import load, snowflake_stream as stream
    from src.warehouse.landing import TABLES
    for sql in [*load.ddl(), *stream.streams(), stream.task(MARTS), *stream.today("2026-12-01"), "USE SCHEMA core",
                *(q for t in TABLES for q in (load.changes(t), load.confirm(t), *load.write(t)))]:
        wh.run(sql)
    assert not [s for s in seen if re.search(r"(?<![\w])(raw|core|staging)(\.|\b(?= *$))", s)]
