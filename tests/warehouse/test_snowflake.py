"""What can be checked about the Snowflake half without an account: the generated SQL. CI has no keys and never connects."""

import copy

import pytest
import sqlglot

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


def test_only_chronicguard_objects_are_named():
    for s in snowflake_wh.governance_sql():
        sqlglot.parse_one(s, read="snowflake")
        assert s.split(" AS ")[0].split("(")[0].replace("IF EXISTS ", "").replace("IF NOT EXISTS ", "").split()[-1].split(".")[0] in ("marts", "core") \
            or "TAG" in s


def test_the_connector_is_not_needed_here():
    import sys
    assert "snowflake.connector" not in sys.modules
