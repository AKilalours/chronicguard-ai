"""Score the stuck reasons on one half of the simulated referrals, and count reasons over all of them.

    python -m src.referrals.score_stall --half dev
    python -m src.referrals.score_stall --half heldout --report results/stall_reasons.json      # once: docs/decisions.md, entry 10
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

from . import prior_auth, simulate_271, stall, x12_271


def landed(folder: Path, table: str) -> list[dict]:
    with open(folder / f"{table}.csv", newline="") as f:
        return [{k: v or None for k, v in r.items()} for r in csv.DictReader(f)]


def cases(folder: Path) -> list[dict]:
    """Every simulated referral with the payer's answer, what the classifier says and the truth."""
    from src.warehouse import referral_feed                 # the only use of the warehouse code here
    payers = {r["payer_id"]: r["payer_name"] for r in landed(folder, "csv_payer")}
    coverage = [r | {"payer_name": payers.get(r["payer_id"])} for r in landed(folder, "csv_coverage")]
    planted: dict = {}
    rows = referral_feed.simulated({r["patient_id"]: r for r in landed(folder, "fhir_patient")}, coverage, planted=planted)
    out = []
    for r in rows:
        number, true = int(r["referral_id"].split("-")[1]), planted[r["referral_id"]]
        half = "heldout" if number % 2 == 0 else "dev"
        s = simulate_271.scenario(r, true["cover"], half == "heldout")
        said = why = None
        if s:
            said, why = x12_271.check(s["text"], date.fromisoformat(r["received_on"]), f"{number:09d}", r["insurance_id"])
        reasons = [stall.MISSING] * bool(true["missing"] or true["wrong_code"])
        reasons += [stall.ENDED] * bool(s and s["truth"] == x12_271.INACTIVE) + [stall.NO_ANSWER] * bool(s and s["truth"] == x12_271.UNKNOWN)
        reasons += [stall.AUTH] * (prior_auth.check(r["requested_service"])["result"] == "likely")
        out.append({"id": r["referral_id"], "half": half, "style": s and s["style"], "coverage_truth": s and s["truth"],
                    "coverage_said": said, "coverage_why": why, "truth": reasons, "said": stall.classify(r, said)})
    return out


def score(rows: list[dict]) -> dict:
    asked = [r for r in rows if r["coverage_truth"]]
    right = lambda r: r["said"]["main"] == (r["truth"] + [stall.READY])[0]                                # noqa: E731
    styles = {s: f"{sum(r['coverage_said'] == r['coverage_truth'] for r in asked if r['style'] == s)} of "
                 f"{sum(r['style'] == s for r in asked)}" for s in sorted({r["style"] for r in asked})}
    return {"referrals": len(rows), "main_reason_right": sum(map(right, rows)),
            "all_reasons_right": sum(r["said"]["reasons"] == r["truth"] for r in rows),
            "payer_answers": len(asked), "coverage_right": sum(r["coverage_said"] == r["coverage_truth"] for r in asked),
            "coverage_table": {f"{t}, read as {s}": n for (t, s), n in sorted(Counter(
                (r["coverage_truth"], r["coverage_said"]) for r in asked).items())},
            "unusable_answers_called_inactive": sum(r["coverage_truth"] == x12_271.UNKNOWN and r["coverage_said"] == x12_271.INACTIVE
                                                    for r in asked),
            "right_by_answer_style": styles,
            "wrong": [{k: r[k] for k in ("id", "style", "coverage_truth", "coverage_said", "coverage_why", "truth")} |
                      {"said": r["said"]["reasons"]} for r in rows if r["said"]["reasons"] != r["truth"]]}


def counts(said: list[dict]) -> dict:
    return {"referrals": len(said), "main_reason": dict(Counter(s["main"] for s in said).most_common()),
            "any_reason": dict(Counter(x for s in said for x in s["reasons"]).most_common())}


if __name__ == "__main__":
    from src.warehouse.landing import LANDING
    ap = argparse.ArgumentParser()
    ap.add_argument("--half", choices=["dev", "heldout"], default="dev")
    ap.add_argument("--report", type=Path)
    a = ap.parse_args()
    rows = cases(LANDING)
    result = {"measured": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "half": a.half,
              "score": score([r for r in rows if r["half"] == a.half])}
    if a.half == "heldout":
        packets = [stall.classify(r, None) for r in landed(LANDING, "referral") if r["source"] == "fax_packet"]
        result["counts"] = {"simulated (all 600)": counts([r["said"] for r in rows]), "fax packets (300, coverage not asked)": counts(packets)}
        s = result["score"]
        result["passed"] = {"main reason right for 95%": s["main_reason_right"] >= 0.95 * s["referrals"],
                            "no unusable answer called inactive": s["unusable_answers_called_inactive"] == 0}
    print(json.dumps(result, indent=1))
    if a.report:
        a.report.write_text(json.dumps(result, indent=1) + "\n")
