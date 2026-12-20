"""Roles, masking and the query log.

    python -m src.warehouse.governance build                                        # make the analyst and ops files
    python -m src.warehouse.governance query --role analyst --person "A. Lee" "select state, count(*) from marts.patient group by 1"
    python -m src.warehouse.governance log --person "A. Lee"                        # admin: read the query log

Each team has one DuckDB file per clinic, with masked values and that clinic's rows only (docs/decisions.md, entries 8 and 16).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import yaml

from .load import FILE

POLICY = Path(__file__).with_name("policy.yml")
HIDDEN = "[hidden]"
LOCKED = {"enable_external_access": "false", "lock_configuration": "true", "allow_community_extensions": "false",
          "autoinstall_known_extensions": "false", "autoload_known_extensions": "false"}
LOG = """
CREATE TABLE IF NOT EXISTS query_log (
    line INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, person TEXT NOT NULL CHECK (length(trim(person)) >= 2),
    role TEXT NOT NULL, event TEXT NOT NULL CHECK (event IN ('asked', 'answered', 'refused')), query TEXT NOT NULL,
    result_rows INTEGER, before TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS log_fixed BEFORE UPDATE ON query_log BEGIN SELECT RAISE(ABORT, 'the query log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS log_kept BEFORE DELETE ON query_log BEGIN SELECT RAISE(ABORT, 'the query log is append-only'); END;
"""


class NotAllowed(RuntimeError):
    pass


def policy(path: Path = POLICY) -> dict:
    p = yaml.safe_load(path.read_text())
    wrong = {r for cols in p["columns"].values() for r in cols.values()} - {"show", "hide", "year", "year_if_birth_day"}
    if wrong or "admin" in p["roles"]:
        raise ValueError(f"policy.yml: unknown rule {wrong}" if wrong else "policy.yml: admin is not a masked role")
    if set(p["home"]) != set(p["roles"]) or not set(p["home"].values()) <= set(p["clinics"]):
        raise ValueError("policy.yml: every role needs one of the clinics as its home")
    return p


def masked(column: str, rule: str) -> str:
    """The column as a non-admin sees it. Empty stays empty."""
    return {"show": column, "year": f"CAST(date_trunc('year', {column}) AS DATE) AS {column}",
            "year_if_birth_day": f"CASE WHEN on_birth_day THEN date_trunc('year', {column}) ELSE {column} END AS {column}",
            "hide": f"CASE WHEN {column} IS NULL THEN NULL ELSE '{HIDDEN}' END AS {column}"}[rule]


def only(clinic: str) -> str:
    """The row limit. A row without a clinic is in no file."""
    return f" WHERE home_clinic = '{clinic}'"


def role_file(role: str, source: Path = FILE, clinic: str | None = None) -> Path:
    clinic = clinic or policy()["home"][role]
    return source.parent / "roles" / f"{role}_{clinic.split()[0].lower()}.duckdb"


def build(source: Path = FILE, rules: dict | None = None) -> dict[str, Path]:
    """Write a file per team and clinic from the full warehouse. The old file is replaced only when the new one is complete."""
    rules, out = rules or policy(), {}
    os.chmod(source, 0o600)
    for role, clinic in ((r, c) for r in rules["roles"] for c in rules["clinics"]):
        tables, final = rules["roles"][role], role_file(role, source, clinic)
        final.parent.mkdir(exist_ok=True)
        new = final.with_suffix(".new")
        new.unlink(missing_ok=True)
        con = duckdb.connect(str(new))
        con.execute(f"ATTACH '{str(source).replace(chr(39), chr(39) * 2)}' AS full_copy (READ_ONLY)")
        for t in tables:
            schema, name = t.split(".")
            have = [r[0] for r in con.execute("SELECT column_name FROM duckdb_columns() WHERE database_name = 'full_copy' AND "
                                              "schema_name = ? AND table_name = ? ORDER BY column_index", [schema, name]).fetchall()]
            listed = rules["columns"].get(name, {})
            if not have or set(have) != set(listed):
                con.close()
                new.unlink()
                raise NotAllowed(f"{t}: policy.yml and the table differ in {sorted(set(have) ^ set(listed)) or 'everything'}")
            if "home_clinic" not in have and t not in rules["shared"]:
                con.close()
                new.unlink()
                raise NotAllowed(f"{t}: no home_clinic column, and policy.yml does not list it as shared")
            con.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
            con.execute(f"CREATE TABLE {t} AS SELECT {', '.join(masked(c, listed[c]) for c in have)} FROM full_copy.{t}"
                        + (only(clinic) if "home_clinic" in have else ""))
            for c in have:
                if listed[c] != "show":
                    con.execute(f"COMMENT ON COLUMN {t}.{c} IS 'sensitive: {listed[c]}'")
        con.execute("DETACH full_copy")
        con.close()
        new.replace(final)
        out[final.stem] = final
    for role in rules["roles"]:                              # from before entry 16: one file with every clinic's rows
        (source.parent / "roles" / f"{role}.duckdb").unlink(missing_ok=True)
    return out


class QueryLog:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o600)
        self.db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self.db.executescript(LOG)

    def add(self, person: str, role: str, event: str, query: str, rows: int | None = None) -> None:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            last = self.db.execute("SELECT hash FROM query_log ORDER BY line DESC LIMIT 1").fetchone()
            row = [datetime.now(timezone.utc).isoformat(timespec="seconds"), person, role, event, query, rows,
                   last[0] if last else ""]
            self.db.execute("INSERT INTO query_log (at, person, role, event, query, result_rows, before, hash) "
                            "VALUES (?,?,?,?,?,?,?,?)", (*row, _hash(row)))
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    def lines(self) -> list[tuple]:
        return self.db.execute("SELECT at, person, role, event, query, result_rows, before, hash FROM query_log ORDER BY line").fetchall()

    def intact(self) -> bool:
        before = ""
        for *row, h in self.lines():
            if row[-1] != before or h != _hash(row):
                return False
            before = h
        return True


def _hash(row: list) -> str:
    return hashlib.sha256(json.dumps(row).encode()).hexdigest()


class Gateway:
    """Runs one person's queries in one role and clinic. A query that cannot be logged is not run."""

    def __init__(self, role: str, person: str, source: Path = FILE, clinic: str | None = None):
        if role != "admin" and role not in policy()["roles"]:
            raise NotAllowed(f"no role {role!r}")
        if clinic and clinic not in policy()["clinics"]:
            raise NotAllowed(f"no clinic {clinic!r}")
        self.log = QueryLog(source.parent / "query_log.db")
        path = source if role == "admin" else role_file(role, source, clinic)
        self.role, self.person = role if role == "admin" else path.stem, person
        if not path.exists():
            raise NotAllowed(f"{path.name} is not built yet")
        self.con = duckdb.connect(str(path), read_only=True, config=LOCKED)

    def query(self, sql: str) -> list[tuple]:
        self.log.add(self.person, self.role, "asked", sql)
        try:
            rows = self.con.execute(sql).fetchall()
        except Exception:
            self.log.add(self.person, self.role, "refused", sql)
            raise
        self.log.add(self.person, self.role, "answered", sql, len(rows))
        return rows

    def close(self) -> None:
        self.con.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["build", "query", "log"])
    ap.add_argument("sql", nargs="?")
    ap.add_argument("--role", default="analyst")
    ap.add_argument("--clinic", help="default: the home clinic of the role in policy.yml")
    ap.add_argument("--person", default="")
    a = ap.parse_args()
    if a.what == "build":
        for role, path in build().items():
            print(role, path)
    elif a.what == "query":
        for r in Gateway(a.role, a.person, clinic=a.clinic).query(a.sql):
            print(*r, sep=" | ")
    else:
        gate = Gateway("admin", a.person)
        gate.log.add(a.person, "admin", "asked", "read the query log")
        print("log intact:", gate.log.intact())
        for r in gate.log.lines():
            print(*r[:6], sep=" | ")
