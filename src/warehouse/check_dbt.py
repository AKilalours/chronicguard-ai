"""Build the dbt models, then show that every dbt test can fail: plant one bad row for each and run that test.

    python -m src.warehouse.check_dbt --report results/dbt_tests.json     # the loaded warehouse (a copy is used)

Each bad row is planted inside a transaction and rolled back, so every test faces its own fault and nothing else.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from .load import FILE

PROJECT = Path(__file__).resolve().parents[2] / "dbt"
FIRST = "rowid = (SELECT min(rowid) FROM {t}{where})"

# The bad row for each hand-written test.
PLANTS = {
    "nothing_dropped": "DELETE FROM marts.referral WHERE " + FIRST.format(t="marts.referral", where=""),
    "encounter_ends_after_it_starts": "UPDATE marts.encounter SET ended_at = started_at - INTERVAL 1 HOUR WHERE "
                                      + FIRST.format(t="marts.encounter", where=""),
    "claim_and_visit_have_one_patient": "UPDATE marts.claim SET patient_id = (SELECT max(patient_id) FROM marts.patient) "
        "WHERE " + FIRST.format(t="marts.claim", where=" WHERE patient_id < (SELECT max(patient_id) FROM marts.patient)"),
    "rows_follow_the_patients_clinic": "UPDATE marts.encounter SET home_clinic = CASE home_clinic WHEN 'Lake Clinic' THEN 'Hill Clinic' "
        "ELSE 'Lake Clinic' END WHERE " + FIRST.format(t="marts.encounter", where=""),
    "claim_money_adds_up": "UPDATE marts.claim SET charged_amount = charged_amount + 0.02 WHERE "
                           + FIRST.format(t="marts.claim", where=""),
    "uninsured_claims_have_no_insurer_payment": "UPDATE marts.claim SET insurer_paid_amount = 1, is_insured = false WHERE "
                                                + FIRST.format(t="marts.claim", where=""),
    "coverage_periods_do_not_overlap": "UPDATE staging.stg_coverage SET ended_at = ended_at + INTERVAL 1 DAY WHERE "
        "coverage_id = (SELECT a.coverage_id FROM staging.stg_coverage a JOIN staging.stg_coverage b "
        "ON a.patient_id = b.patient_id AND b.started_at = a.ended_at ORDER BY 1 LIMIT 1)",
    "complete_referrals_have_no_problem": "UPDATE marts.referral SET missing_items = 'payer' WHERE "
                                          + FIRST.format(t="marts.referral", where=" WHERE is_complete"),
    "only_simulated_referrals_match_the_ehr": "UPDATE marts.referral SET ehr_patient_id = NULL WHERE "
        + FIRST.format(t="marts.referral", where=" WHERE source = 'simulated'"),
}


def dbt(command: str, db: Path, target: Path, as_of: str | None = None, fresh: bool = True,
        extra: tuple = ()) -> subprocess.CompletedProcess:
    """fresh=False lets dbt reuse what it parsed in an earlier run with the same target folder. extra: more dbt options."""
    exe = Path(sys.executable).with_name("dbt")
    return subprocess.run([str(exe) if exe.exists() else "dbt", command, "--project-dir", str(PROJECT), "--profiles-dir",
                           str(PROJECT), "--target-path", str(target), "--log-path", str(target),
                           *(["--no-partial-parse"] if fresh else []), *extra],
                          env=os.environ | {"CHRONICGUARD_DB": str(db), "NO_COLOR": "1"}
                          | ({"CHRONICGUARD_AS_OF": as_of} if as_of else {}), capture_output=True, text=True)


def outcomes(target: Path) -> dict[str, str]:
    """Test name -> pass, fail, error or skipped, from dbt's own results file."""
    return {r["unique_id"].split(".")[2]: r["status"] for r in json.loads((target / "run_results.json").read_text())["results"]
            if r["unique_id"].startswith("test.")}


def plant(node: dict, models: dict) -> str:
    """SQL that puts one bad row in front of this test."""
    meta = node.get("test_metadata")
    if not meta:
        return PLANTS[node["name"]]
    table, col = models[node["attached_node"]]["relation_name"], meta["kwargs"]["column_name"]
    one = FIRST.format(t=table, where=f" WHERE {col} IS NOT NULL")
    return {"unique": f"INSERT INTO {table} SELECT * FROM {table} WHERE {one}",
            "not_null": f"UPDATE {table} SET {col} = NULL WHERE {one}",
            "relationships": f"UPDATE {table} SET {col} = 'nobody' WHERE {one}",
            "accepted_values": f"UPDATE {table} SET {col} = 'planted' WHERE {one}"}[meta["name"]]


def every_test_can_fail(db: Path, target: Path) -> list[dict]:
    nodes = json.loads((target / "manifest.json").read_text())["nodes"]
    models = {k: n for k, n in nodes.items() if n["resource_type"] == "model"}
    con, out = duckdb.connect(str(db)), []
    for m in models.values():                   # a view cannot hold a planted row, so make it a table in this copy
        if m["config"]["materialized"] == "view":
            con.execute(f"CREATE TABLE {m['schema']}.hold AS SELECT * FROM {m['relation_name']}")
            con.execute(f"DROP VIEW {m['relation_name']}")
            con.execute(f"ALTER TABLE {m['schema']}.hold RENAME TO {m['name']}")
    for k, n in sorted(nodes.items()):
        if n["resource_type"] != "test":
            continue
        failing = lambda: con.execute(f"SELECT count(*) FROM ({n['compiled_code']}) AS t").fetchone()[0]     # noqa: B023, E731
        clean = failing()
        con.execute("BEGIN")
        con.execute(plant(n, models))
        planted = failing()
        con.execute("ROLLBACK")
        out.append({"test": n["name"], "kind": (n.get("test_metadata") or {}).get("name", "own SQL"),
                    "failing_rows_clean": clean, "failing_rows_planted": planted})
    con.close()
    return out


def check(source: Path) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        db, target = Path(tmp) / source.name, Path(tmp) / "target"
        shutil.copy(source, db)
        built = dbt("build", db, target)
        if built.returncode:
            raise RuntimeError(built.stdout[-3000:])
        status, tests = outcomes(target), every_test_can_fail(db, target)
        con = duckdb.connect(str(db))
        rows = {t: con.execute(f"SELECT count(*) FROM marts.{t}").fetchone()[0]
                for t in ("patient", "encounter", "claim", "referral")}
        con.close()
    return {"measured": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "mart_rows": rows, "tests": len(tests),
            "pass_on_clean_data": sum(s == "pass" for s in status.values()),
            "fail_on_planted_row": sum(t["failing_rows_clean"] == 0 < t["failing_rows_planted"] for t in tests),
            "detail": tests}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", type=Path)
    args = ap.parse_args()
    r = check(FILE)
    if args.report:
        args.report.write_text(json.dumps(r, indent=1) + "\n")
    print({k: v for k, v in r.items() if k != "detail"})
    print(*[t for t in r["detail"] if not t["failing_rows_clean"] == 0 < t["failing_rows_planted"]], sep="\n")
    raise SystemExit(0 if r["pass_on_clean_data"] == r["fail_on_planted_row"] == r["tests"] else 1)
