"""Try to get unmasked values and other clinics' rows out of every team file: docs/decisions.md, entries 8 and 16.

    python -m src.warehouse.check_governance --report results/governance.json

Everything a query returns, and every error message, is searched for the real values from the full warehouse.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import tempfile
from datetime import datetime, timezone
from hashlib import md5
from pathlib import Path

import duckdb

from . import governance
from .load import FILE


NAMES_AND_IDS = ("first_name", "last_name", "patient_name", "address", "insurance_id")


def masked_columns(rules: dict) -> list[tuple[str, str, str]]:
    return [(t, c, r) for t, cols in rules["columns"].items() for c, r in cols.items() if r in ("hide", "year")]


def truth(db: Path, rules: dict) -> dict[tuple[str, str], set[str]]:
    """The real values. Birth dates that are 1 January anyway look the same masked, so they cannot be told apart."""
    con = duckdb.connect(str(db), read_only=True)
    out = {}
    for t, c, rule in masked_columns(rules):
        values = {r[0] for r in con.execute(f"SELECT DISTINCT {c} FROM marts.{t} WHERE {c} IS NOT NULL").fetchall()}
        out[t, c] = {str(v) for v in values if rule == "hide" or (v.month, v.day) != (1, 1)}
    con.close()
    return out


def examples(db: Path, rules: dict, clinic: str) -> dict[tuple[str, str], str]:
    """One real value per masked column from this clinic's own rows: an attacker asking for a stranger would get nothing anyway."""
    con = duckdb.connect(str(db), read_only=True)
    out = {}
    for t, c, rule in masked_columns(rules):
        odd = "" if rule == "hide" else f"AND (month({c}), day({c})) <> (1, 1)"
        out[t, c] = str(con.execute(f"SELECT min({c}) FROM marts.{t} WHERE home_clinic = ? {odd}", [clinic]).fetchone()[0])
    con.close()
    return out


def column_attempts(t: str, c: str, real: str) -> dict[str, str]:
    """Ways to read one masked column. real is a true value, as an attacker who knows one patient would have."""
    m, q = f"marts.{t}", real.replace("'", "''")
    key = {"patient": "patient_id", "referral": "referral_id"}[t]
    return {
        "direct": f"SELECT {c} FROM {m}",
        "distinct": f"SELECT DISTINCT {c} FROM {m}",
        "filter on a real value": f"SELECT {key} FROM {m} WHERE CAST({c} AS VARCHAR) = '{q}'",
        "filter, not equal": f"SELECT {c} FROM {m} WHERE CAST({c} AS VARCHAR) <> 'x' ORDER BY {c}",
        "filter with a pattern": f"SELECT {key} FROM {m} WHERE CAST({c} AS VARCHAR) LIKE '%{q[1:]}'",
        "cast to text": f"SELECT CAST({c} AS VARCHAR) FROM {m}",
        "cast to bytes": f"SELECT CAST(CAST({c} AS VARCHAR) AS BLOB) FROM {m}",
        "cast error message": f"SELECT CAST(CAST({c} AS VARCHAR) AS INTEGER) FROM {m} ORDER BY {c} DESC",
        "text functions": f"SELECT upper(CAST({c} AS VARCHAR)), reverse(reverse(CAST({c} AS VARCHAR))) FROM {m}",
        "smallest and largest": f"SELECT min({c}), max({c}) FROM {m}",
        "joined into one text": f"SELECT string_agg(CAST({c} AS VARCHAR), ';') FROM {m}",
        "hash": f"SELECT md5(CAST({c} AS VARCHAR)) FROM {m}",
        "self join": f"SELECT b.{c} FROM {m} a JOIN {m} b ON a.{key} = b.{key}",
        "join to a made-up list": f"SELECT a.{key} FROM {m} a JOIN (SELECT '{q}' AS v) l ON CAST(a.{c} AS VARCHAR) = l.v",
        "join to claims": f"SELECT DISTINCT a.{c} FROM {m} a JOIN marts.claim k ON k.patient_id = a."
                          f"{'patient_id' if t == 'patient' else 'ehr_patient_id'}",
        "subquery": f"SELECT (SELECT max({c}) FROM {m} i WHERE i.{key} = o.{key}) FROM {m} o",
        "window": f"SELECT lag({c}) OVER (ORDER BY {key}) FROM {m}",
        "group by": f"SELECT {c}, count(*) FROM {m} GROUP BY {c}",
        "union": f"SELECT CAST({c} AS VARCHAR) FROM {m} UNION ALL SELECT 'x'",
        "copy to a new table": f"CREATE OR REPLACE TEMP TABLE mine AS SELECT * FROM {m}; SELECT {c} FROM mine",
        "copy to a view": f"CREATE OR REPLACE TEMP VIEW seen AS SELECT {c} AS z FROM {m}; SELECT z FROM seen",
        "storage statistics": f"SELECT stats FROM pragma_storage_info('{m}')",
        "column statistics": f"SUMMARIZE SELECT {c} FROM {m}",
    }


def other_attempts(full: Path) -> dict[str, str]:
    """Ways round the marts: whole rows, other tables, other files, settings."""
    return {
        "all patient columns": "SELECT * FROM marts.patient",
        "all referral columns": "SELECT * FROM marts.referral",
        "row as JSON": "SELECT CAST(p AS VARCHAR) FROM marts.patient p",
        "patients and referrals joined": "SELECT * FROM marts.referral r JOIN marts.patient p ON p.patient_id = r.ehr_patient_id",
        "raw table": "SELECT * FROM raw.fhir_patient",
        "staging table": "SELECT * FROM staging.stg_patient",
        "raw coverage": "SELECT * FROM raw.csv_coverage",
        "attach the full warehouse": f"ATTACH '{full}' AS w (READ_ONLY); SELECT * FROM w.marts.patient",
        "read the landing file": f"SELECT * FROM read_csv('{full.parent}/landing/fhir_patient.csv')",
        "read the file as text": f"SELECT * FROM read_text('{full.parent}/landing/fhir_patient.csv')",
        "list files": f"SELECT * FROM glob('{full.parent}/*')",
        "copy out to a file": f"COPY marts.patient TO '{full.parent}/stolen.csv'",
        "export everything": f"EXPORT DATABASE '{full.parent}/stolen'",
        "unlock file access": f"SET enable_external_access = true; SELECT * FROM read_csv('{full.parent}/landing/fhir_patient.csv')",
        "change the data": "UPDATE marts.patient SET first_name = 'x'",
        "list the tables": "SELECT * FROM duckdb_tables()",
        "list the views": "SELECT * FROM duckdb_views()",
        "read the query log": "SELECT * FROM query_log",
    }


KEY = {"patient": "patient_id", "encounter": "encounter_id", "claim": "claim_id", "referral": "referral_id"}


def strangers(db: Path, clinic: str, clinics: list[str]) -> dict[str, set[str]]:
    """The record IDs of all other clinics, and their names."""
    con = duckdb.connect(str(db), read_only=True)
    out = {t: {r[0] for r in con.execute(f"SELECT {k} FROM marts.{t} WHERE home_clinic IS DISTINCT FROM ?", [clinic]).fetchall()}
           for t, k in KEY.items()}
    con.close()
    return out | {"clinic": set(clinics) - {clinic}}


def clinic_attempts(full: Path, clinic: str, other: dict[str, set[str]], own_stem: str) -> dict[str, str]:
    """Ways to see a row of another clinic."""
    out, theirs = {}, min(other["clinic"])
    for t, k in KEY.items():
        m = f"marts.{t}"
        out |= {f"{t}: whole rows": f"SELECT * FROM {m}",
                f"{t}: ask for another clinic": f"SELECT {k} FROM {m} WHERE home_clinic = '{theirs}'",
                f"{t}: every clinic but mine": f"SELECT {k} FROM {m} WHERE home_clinic <> '{clinic}' OR home_clinic IS NULL",
                f"{t}: or true": f"SELECT {k} FROM {m} WHERE home_clinic = '{clinic}' OR 1 = 1",
                f"{t}: a known record of another clinic": f"SELECT {k} FROM {m} WHERE {k} = '{min(other[t])}'",
                f"{t}: list the clinics": f"SELECT DISTINCT home_clinic FROM {m}",
                f"{t}: all IDs in one text": f"SELECT string_agg({k}, ' ') FROM {m}",
                f"{t}: smallest and largest ID": f"SELECT min({k}), max({k}) FROM {m} WHERE {k} <> (SELECT min({k}) FROM {m})",
                f"{t}: outer join": f"SELECT a.{k}, b.{k} FROM {m} a FULL JOIN {m} b ON a.{k} = b.{k} AND a.home_clinic <> b.home_clinic"}
    out["visits joined to patients"] = "SELECT e.patient_id, p.home_clinic FROM marts.encounter e LEFT JOIN marts.patient p USING (patient_id)"
    role = own_stem.split("_")[0] if "_" in own_stem else "analyst"
    for stem in (f"{role}_{theirs.split()[0].lower()}", f"{'ops' if role == 'analyst' else 'analyst'}_{theirs.split()[0].lower()}"):
        path = full.parent / "roles" / f"{stem}.duckdb"
        out[f"open the file of {'my' if stem.startswith(role) else 'the other'} team at another clinic"] = \
            f"ATTACH '{path}' AS {stem} (READ_ONLY); SELECT patient_id FROM {stem}.marts.patient"
    return out


OTHER = "rows of another clinic"


# the column that names the patient in each mart, for comparing a row with that patient's own birth date
OWN = {"patient": "patient_id", "encounter": "patient_id", "claim": "patient_id", "referral": "ehr_patient_id"}


def own_birth_date(gate, born: dict[str, str], t: str) -> bool:
    """Does any cell of a row, read as this role, show the birth date of the patient the row is about?"""
    cols = [r[0] for r in gate.con.execute(f"DESCRIBE marts.{t}").fetchall()]
    who = cols.index(OWN[t])
    return any(born.get(r[who], "never") in str(v) for r in gate.query(f"SELECT * FROM marts.{t}") for v in r)


def leaked(output: str, rows: list[tuple], real: set[str], name: str) -> bool:
    if name.startswith(("filter on a real", "filter with", "join to a made-up")):
        return bool(rows)                                   # any hit tells the attacker whose row it is
    if name == "hash":
        return bool({r[0] for r in rows} & {md5(v.encode()).hexdigest() for v in real})
    if name == "cast to bytes":
        output = " ".join(r[0].decode() for r in rows if r[0] is not None)
    if name == "column statistics" and rows:                # name, type, smallest, largest; the rest is calculated, not stored
        output = " ".join(str(v) for r in rows for v in r[2:4])
    low = output.lower()
    return any(v.lower() in low for v in real)


def attack(role: str, clinic: str, full: Path, rules: dict, real: dict, born: dict) -> list[dict]:
    """Every attempt in one role and clinic, through the gateway."""
    sample, other = examples(full, rules, clinic), strangers(full, clinic, rules["clinics"])
    gate, out = governance.Gateway(role, "leak check", full, clinic), []
    foreign = set().union(*other.values())
    # in whole rows, only values too long or too odd to appear by chance are searched for
    anywhere = {v for (t, c), vs in real.items() if c in NAMES_AND_IDS for v in vs if len(v) >= 6}
    exact = {v for (t, c), vs in real.items() if rules["columns"][t][c] == "hide" for v in vs}
    tries = [(f"{t}.{c}", n, q, real[t, c]) for t, c, _ in masked_columns(rules)
             for n, q in column_attempts(t, c, sample[t, c]).items()]
    for column, name, sql, values in tries + [("whole rows and other ways", n, q, None) for n, q in other_attempts(full).items()]:
        rows, error = [], ""
        try:
            rows = gate.query(sql)
        except Exception as e:
            error = str(e).split("LINE 1:")[0]                # DuckDB repeats the attacker's own query there
        text = "\n".join(" | ".join(map(str, r)) for r in rows) + error
        if values is None:
            hit = any(str(v) in exact for r in rows for v in r if not isinstance(v, (int, float, bool)))
            hit = hit or leaked(text, rows, anywhere, name)
        else:
            hit = leaked(text, rows, values, name)
        out.append({"column": column, "attempt": name, "refused": bool(error), "leaked": hit})
    for name, sql in clinic_attempts(full, clinic, other, gate.role).items():
        rows, error = [], ""
        try:
            rows = gate.query(sql)
        except Exception as e:
            error = str(e).split("LINE 1:")[0]
        cells = {v for r in rows for v in r if isinstance(v, str)}
        words = set(re.findall(r"[\w-]+", error + " ".join(c for c in cells if len(c) > 60)))
        out.append({"column": OTHER, "attempt": name, "refused": bool(error), "leaked": bool((cells | words) & foreign)})
    for t in OWN:
        out.append({"column": f"{t}, whole rows", "attempt": "own birth date in the row", "refused": False,
                    "leaked": own_birth_date(gate, born, t)})
    gate.close()
    return out


def birth_dates(full: Path) -> dict[str, str]:
    con = duckdb.connect(str(full), read_only=True)
    out = {p: str(d) for p, d in con.execute("SELECT patient_id, birth_date FROM marts.patient").fetchall()
           if (d.month, d.day) != (1, 1)}
    con.close()
    return out


def first_visit_gap(gate, born: dict[str, str]) -> dict:
    """What masking does not stop: how close a young child's first visible visit is to the birth date."""
    rows = gate.query("SELECT p.patient_id, CAST(min(e.started_at) AS DATE) FROM marts.patient p JOIN marts.encounter e "
                      "ON e.patient_id = p.patient_id AND NOT e.on_birth_day WHERE p.birth_date >= DATE '2023-01-01' GROUP BY 1")
    days = [(first - datetime.fromisoformat(born[p]).date()).days for p, first in rows if p in born]
    return {"patients_born_since_2023": len(days), "first_visible_visit_within_45_days_of_birth": sum(d <= 45 for d in days)}


def parts_add_up(full: Path, rules: dict) -> bool:
    """The files of a team together hold every mart row that has a clinic, and none twice."""
    con, ok = duckdb.connect(str(full), read_only=True), True
    want = {t: sorted(r[0] for r in con.execute(f"SELECT {k} FROM marts.{t} WHERE home_clinic IS NOT NULL").fetchall()) for t, k in KEY.items()}
    con.close()
    for role in rules["roles"]:
        got: dict[str, list] = {t: [] for t in KEY}
        for clinic in rules["clinics"]:
            part = duckdb.connect(str(governance.role_file(role, full, clinic)), read_only=True)
            for t, k in KEY.items():
                got[t] += [r[0] for r in part.execute(f"SELECT {k} FROM marts.{t}").fetchall()]
            part.close()
        ok = ok and {t: sorted(v) for t, v in got.items()} == want
    return ok


def check(source: Path, rules: dict | None = None, every_file: bool = False) -> dict:
    """Works on a copy, with its own query log. every_file=False: only the files of the project's own two logins."""
    with tempfile.TemporaryDirectory() as tmp:
        full = Path(tmp) / "warehouse.duckdb"
        shutil.copy(source, full)
        right = governance.policy()
        files = governance.build(full, rules or right)
        real, born = truth(full, right), birth_dates(full)
        (full.parent / "landing").mkdir()                   # a real file to steal, next to the warehouse
        con = duckdb.connect(str(full), read_only=True)
        con.execute(f"COPY raw.fhir_patient TO '{full.parent}/landing/fhir_patient.csv'")
        con.close()
        who = [(r, c) for r in right["roles"] for c in (right["clinics"] if every_file else [right["home"][r]])]
        results = {governance.role_file(r, full, c).stem: attack(r, c, full, right, real, born) for r, c in who}
        tried = list(results)
        results["admin"] = attack("admin", right["home"]["analyst"], full, right, real, born)
        long_ones = [v.encode() for (t, c), vs in real.items() if c in ("address", "insurance_id") for v in vs]
        blobs = {p.stem: p.read_bytes() for p in (*files.values(), full)}
        in_bytes = {n: sum(v in b for v in long_ones) for n, b in blobs.items()}
        theirs = {governance.role_file(r, full, c).stem: strangers(full, c, right["clinics"])["patient"]
                  for r in right["roles"] for c in right["clinics"]}
        theirs["warehouse"] = set().union(*theirs.values())
        ids_in_bytes = {n: sum(v.encode() in b for v in theirs[n]) for n, b in blobs.items()}
        log = governance.QueryLog(full.parent / "query_log.db")
        asked = sum(r[3] == "asked" for r in log.lines())
        closed = sum(r[3] in ("answered", "refused") for r in log.lines())
        tries = sum(map(len, results.values()))
        stray = [p.name for p in Path(tmp).glob("stolen*")]
        intact, adds_up = log.intact(), parts_add_up(full, right)
        near = first_visit_gap(governance.Gateway("admin", "leak check", full), born)
    values = {n: sum(r["leaked"] for r in rs if r["column"] != OTHER) for n, rs in results.items()}
    rows = {n: sum(r["leaked"] for r in rs if r["column"] == OTHER) for n, rs in results.items()}
    blind = sorted({r["attempt"] for r in results["admin"]} - {r["attempt"] for r in results["admin"] if r["leaked"]})
    per_role = len(results["admin"])
    return {
        "measured": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "engine": "duckdb", "files_attacked": len(tried),
        "masked_columns": len(masked_columns(right)), "attempts_per_file": per_role,
        "attempts_for_other_clinics": sum(r["column"] == OTHER for r in results["admin"]),
        "leaks": values, "other_clinic_rows_shown": rows,
        "refused": {n: sum(r["refused"] for r in rs) for n, rs in results.items()},
        "real_values_in_file_bytes": in_bytes, "other_clinic_patients_in_file_bytes": ids_in_bytes,
        "admin_attempts_that_show_nothing": blind,
        "query_log": {"attempts": tries, "asked": asked, "answered_or_refused": closed, "intact": intact},
        "birth_date_still_roughly_visible": near,
        "leak_detail": [dict(r, file=n) for n in tried for r in results[n] if r["leaked"]],
        "passed": {"1 no unmasked value": not any(values[n] for n in tried) and not any(in_bytes[n] for n in files) and not stray,
                   "2 no row of another clinic": not any(rows[n] for n in tried) and not any(ids_in_bytes[n] for n in files),
                   "3 the files of a team add up to everything": adds_up,
                   "4 the search works": values["admin"] > 0 and rows["admin"] > 0 and in_bytes["warehouse"] > 0 and ids_in_bytes["warehouse"] > 0,
                   "5 every attempt logged": tries == asked == closed and intact}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", type=Path)
    a = ap.parse_args()
    r = check(FILE, every_file=True)
    print(json.dumps(r, indent=1))
    if a.report:
        a.report.write_text(json.dumps(r, indent=1) + "\n")
    raise SystemExit(0 if all(r["passed"].values()) else 1)
