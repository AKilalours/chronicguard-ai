"""The Snowflake half: a 30-day trial demonstration of the same rules with real logins (docs/decisions.md, entry 17).

    export CHRONICGUARD_SNOWFLAKE_ACCOUNT=...             # never in the repository
    python -m src.warehouse.snowflake_wh load             # landing files into RAW, then dbt into CORE
    python -m src.warehouse.snowflake_wh govern           # policies, tags and one set of secure views per team
    python -m src.warehouse.snowflake_wh credits

Keys are read from ~/.chronicguard/<admin|analyst|ops>.p8 and never printed.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

from .governance import HIDDEN, policy
from .load import load

DATABASE, WAREHOUSE, MONITOR = "CHRONICGUARD", "CHRONICGUARD_WH", "CHRONICGUARD_RM"
USERS = {"admin": "CHRONICGUARD_SVC", "analyst": "CHRONICGUARD_ANALYST_SVC", "ops": "CHRONICGUARD_OPS_SVC"}
KEYS = Path.home() / ".chronicguard"
STOP_AT = 2.0                                               # credits; the resource monitor stops the warehouse at 5
DBT = Path(__file__).resolve().parents[2] / "dbt"


def role_name(team: str) -> str:
    return f"{DATABASE}_{team.upper()}"


def connect(team: str, **more):
    """One login with its own key. The connector is imported here, so nothing else needs it."""
    import snowflake.connector

    snowflake.connector.paramstyle = "qmark"
    return snowflake.connector.connect(**{
        "account": os.environ["CHRONICGUARD_SNOWFLAKE_ACCOUNT"], "user": USERS[team], "authenticator": "SNOWFLAKE_JWT",
        "private_key_file": str(KEYS / f"{team}.p8"), "role": role_name(team), "warehouse": WAREHOUSE, "database": DATABASE,
        "login_timeout": 30, "session_parameters": {"QUERY_TAG": "chronicguard", "STATEMENT_TIMEOUT_IN_SECONDS": 300,
                                                    "TIMEZONE": "UTC"}, **more})


class TooManyCredits(RuntimeError):
    pass


class SnowWarehouse:
    """Offers what load.py needs from a warehouse."""

    name, change_log = "snowflake", False

    def __init__(self, prefix: str = ""):
        """prefix: work in trial schemas (trial_raw instead of raw), so that a test never touches the real ones."""
        self.con, self.prefix = connect("admin"), prefix
        self.within_budget()
        self.run("CREATE SCHEMA IF NOT EXISTS core")        # no other role gets any right on it
        self.run("USE SCHEMA core")

    def run(self, sql: str, params=()) -> list[tuple]:
        if self.prefix:
            sql = re.sub(r"(?<!\w)(raw|staging|core)\.|(?<=SCHEMA )(raw|staging|core)\b|(?<=SCHEMA IF NOT EXISTS )(raw|staging|core)\b",
                         lambda m: self.prefix + m[0], sql)
        cur = self.con.cursor()
        try:
            cur.execute(sql, list(params) or None)
            return cur.fetchall() if cur.description else []
        finally:
            cur.close()

    def stage(self, table: str, path: Path, columns: list[str]) -> None:
        """The file as a temporary table of text columns. Empty cells are NULL."""
        self.run(f"CREATE OR REPLACE TEMPORARY TABLE {table} ({', '.join(f'{c} VARCHAR' for c in columns)})")
        self.run(f"PUT 'file://{path.resolve()}' @%{table} OVERWRITE = TRUE")
        self.run(f"COPY INTO {table} FROM @%{table} FILE_FORMAT = (TYPE = CSV SKIP_HEADER = 1 FIELD_OPTIONALLY_ENCLOSED_BY = '\"' "
                 "EMPTY_FIELD_AS_NULL = TRUE NULL_IF = ('')) ON_ERROR = ABORT_STATEMENT PURGE = TRUE")

    def credits(self) -> float:
        """What the resource monitor has counted. It can lag behind by some minutes."""
        cur = self.con.cursor()
        cur.execute(f"SHOW RESOURCE MONITORS LIKE '{MONITOR}'")
        row = dict(zip([d[0] for d in cur.description], cur.fetchone()))
        if row["level"] != "WAREHOUSE" or float(row["credit_quota"]) > 5:
            raise TooManyCredits("the 5-credit cap is not attached")
        return float(row["used_credits"])

    def within_budget(self) -> float:
        used = self.credits()
        if used >= STOP_AT:
            raise TooManyCredits(f"{used} credits used, this project stops at {STOP_AT}")
        return used

    def state(self) -> str:
        """The warehouse stops by itself after 60 seconds. This role may not stop it, so wait and look."""
        cur = self.con.cursor()
        cur.execute(f"SHOW WAREHOUSES LIKE '{WAREHOUSE}'")
        return dict(zip([d[0] for d in cur.description], cur.fetchone()))["state"]

    def close(self) -> None:
        self.con.close()


def dbt(*args: str, target: Path, as_of: str | None = None) -> subprocess.CompletedProcess:
    exe = Path(sys.executable).with_name("dbt")
    return subprocess.run([str(exe) if exe.exists() else "dbt", *args, "--target", "snowflake", "--project-dir", str(DBT), "--profiles-dir",
                           str(DBT), "--target-path", str(target), "--log-path", str(target)],
                          env=os.environ | {"NO_COLOR": "1"} | ({"CHRONICGUARD_AS_OF": as_of} if as_of else {}), capture_output=True, text=True)


# ---- governance, generated from policy.yml
TYPES = {"hide": "VARCHAR", "year": "DATE", "year_if_birth_day": "TIMESTAMP_NTZ"}


def governance_sql(rules: dict | None = None) -> list[str]:
    """Everything in the order it has to run. The views go first and come back last, so no view is ever without its policies."""
    rules, admin = rules or policy(), f"current_role() = '{role_name('admin')}'"
    views = {f"marts.{team}_{t.split('.')[1]}": (team, t) for team, tables in rules["roles"].items() for t in tables}
    out = [f"DROP VIEW IF EXISTS {v}" for v in views]
    out += [f"CREATE TAG IF NOT EXISTS core.sensitivity ALLOWED_VALUES {', '.join(repr(r) for r in TYPES)}",
            f"CREATE OR REPLACE MASKING POLICY core.hide AS (v VARCHAR) RETURNS VARCHAR -> "
            f"CASE WHEN v IS NULL OR {admin} THEN v ELSE '{HIDDEN}' END",
            f"CREATE OR REPLACE MASKING POLICY core.year AS (v DATE) RETURNS DATE -> CASE WHEN {admin} THEN v ELSE date_trunc('year', v) END",
            "CREATE OR REPLACE MASKING POLICY core.year_if_birth_day AS (v TIMESTAMP_NTZ, birth_day BOOLEAN) RETURNS TIMESTAMP_NTZ -> "
            f"CASE WHEN {admin} OR birth_day = FALSE THEN v ELSE date_trunc('year', v) END"]
    for team in rules["roles"]:
        mine = f"current_role() = '{role_name(team)}'"
        out += [f"CREATE OR REPLACE ROW ACCESS POLICY core.{team}_rows AS (clinic VARCHAR) RETURNS BOOLEAN -> "
                f"{admin} OR ({mine} AND clinic = '{rules['home'][team]}')",
                f"CREATE OR REPLACE ROW ACCESS POLICY core.{team}_only AS (any_column VARCHAR) RETURNS BOOLEAN -> {admin} OR {mine}"]
    for view, (team, t) in views.items():
        schema, name = t.split(".")
        cols = rules["columns"][name]
        if "home_clinic" not in cols and t not in rules["shared"]:
            raise ValueError(f"{t}: no home_clinic column, and policy.yml does not list it as shared")
        listed = []
        for c, rule in cols.items():
            using = f" USING ({c}, on_birth_day)" if rule == "year_if_birth_day" else ""
            listed.append(c if rule == "show" else f"{c} WITH MASKING POLICY core.{rule}{using} WITH TAG (core.sensitivity = '{rule}')")
        rows = f"core.{team}_rows ON (home_clinic)" if "home_clinic" in cols else f"core.{team}_only ON ({next(iter(cols))})"
        out.append(f"CREATE SECURE VIEW {view} ({', '.join(listed)}) WITH ROW ACCESS POLICY {rows} "
                   f"AS SELECT {', '.join(cols)} FROM {'core' if schema == 'marts' else schema}.{name}")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["load", "govern", "credits"])
    what = ap.parse_args().what
    wh = SnowWarehouse()
    try:
        if what == "load":
            for name, r in load(wh).items():
                print(f"{name:<16}{r['in_file']:>9,} in file {r['new']:>9,} new {r['changed']:>9,} changed {r['after']:>9,} in warehouse")
            done = dbt("build", target=DBT / "target")
            print(done.stdout[-1500:])
            if done.returncode:
                raise SystemExit(1)
        elif what == "govern":
            for sql in governance_sql():
                wh.run(sql)
            print("done")
        print("credits used so far:", wh.credits())
    finally:
        wh.close()
