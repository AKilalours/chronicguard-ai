"""Score the rules-only baseline and the full system on one split.

    python -m src.referrals.measure dev            # as often as needed
    python -m src.referrals.measure heldout        # once: refuses when the report already exists

Needs Ollama running with the vision model. If the model stops answering the run stops: a held-out report is only
written when every packet was read by both readers.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from . import generate, ocr, pages, rules_reader, score, vision_reader
from .invent import DATA, FIELDS
from .layouts import UNSEEN

RESULTS = DATA.parents[1] / "results"


def _rules(job: tuple[str, str]):
    """Baseline reading of one packet, and the page and words the full system goes on from."""
    split, file = job
    t = time.time()
    best = None
    for page in pages.open_pages((generate.PACKETS / split / file).read_bytes()):
        img = ocr.prepare(page)
        words = ocr.read(img)
        found = rules_reader.read_rules(img, words)
        rank = (sum(x.settled or x.value not in (None, False) for x in found.values()), len(words))
        if best is None or rank > best[0]:
            best = (rank, img, words, found)
    return *best[1:], time.time() - t


def interval(a: np.ndarray) -> list[float]:
    return [round(float(x), 4) for x in np.percentile(a, [2.5, 97.5])]


def resample(scores: dict[str, list[dict]], n: int = 10_000) -> dict:
    """95% intervals by resampling packets; the same draws for both systems, so differences are paired."""
    rng = np.random.default_rng(0)
    size = len(scores["rules"])
    draw = rng.integers(0, size, (n, size))
    out, series = {}, {}
    for name, rows in scores.items():
        right = np.array([sum(r["right"].values()) for r in rows])
        tp = np.array([sum(r["said_missing"][f] and r["is_missing"][f] for f in FIELDS) for r in rows])
        said = np.array([sum(r["said_missing"].values()) for r in rows])
        true = np.array([sum(r["is_missing"].values()) for r in rows])
        with np.errstate(invalid="ignore", divide="ignore"):
            series[name] = {"field_accuracy": right[draw].sum(1) / (size * len(FIELDS)),
                            "missing_precision": tp[draw].sum(1) / said[draw].sum(1),
                            "missing_recall": tp[draw].sum(1) / true[draw].sum(1)}
        out[name] = {k: interval(v) for k, v in series[name].items()}
    out["full minus rules"] = {k: interval(series["full"][k] - series["rules"][k]) for k in series["full"]}
    return out


def run(split: str, first: int | None = None) -> dict:
    rows = json.loads((generate.PACKETS / f"{split}.answers.json").read_text())[:first]
    with ProcessPoolExecutor(4) as pool:
        base = list(pool.map(_rules, [(split, r["file"]) for r in rows]))
    scores, values, secs = {"rules": [], "full": []}, [], []
    for r, (img, words, found, _) in zip(rows, base):
        t = time.time()
        full = vision_reader.finish(img, words, found)
        secs.append(time.time() - t)
        got = {"rules": {f: x.value for f, x in found.items()}, "full": {f: x.value for f, x in full.items()}}
        for name in scores:
            scores[name].append(score.packet_score(got[name], r))
        values.append({"packet_id": r["packet_id"], "layout": r["layout"], "quality": r["look"]["quality"], **got,
                       "from_model": [f for f, x in full.items() if x.source == "vision"], "truth": r["values"]})
        print(f"{r['packet_id']} {secs[-1]:.0f}s", flush=True)
    ci = resample(scores)
    tot = {name: score.totals(s) for name, s in scores.items()}
    gain = ci["full minus rules"]["field_accuracy"]
    ships = gain[0] > 0 and tot["full"]["missing_recall"] >= tot["rules"]["missing_recall"]
    return {"split": split, "measured": time.strftime("%Y-%m-%d"), "packets": len(rows), "totals": tot,
            "intervals_95": ci,
            "seen_layouts": {n: score.totals([x for x in s if x["layout"] not in UNSEEN]) for n, s in scores.items()},
            "unseen_layouts": {n: score.totals([x for x in s if x["layout"] in UNSEEN]) for n, s in scores.items()},
            "by_quality": {q: {n: score.totals([x for x, v in zip(s, values) if v["quality"] == q])["field_accuracy"]
                               for n, s in scores.items()} for q in ("clean", "fax", "bad")},
            "ship_rule": {"accuracy_gain_interval": gain, "full_system_ships": bool(ships)},
            "setup": {"tesseract": ocr.engine()[1], "model": vision_reader.MODEL, "page_width": vision_reader.WIDTH,
                      "machine": platform.machine(),
                      "rules_seconds_median": round(float(np.median([b[3] for b in base])), 1),
                      "model_packets": sum(any(not x.settled for x in b[2].values()) for b in base),
                      "model_seconds_median": round(float(np.median([s for s in secs if s > 0.5] or [0])), 1)},
            "readings": values}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("split", choices=["dev", "heldout"])
    split = ap.parse_args(argv).split
    os.environ["REFERRALS_CACHE"] = "1"                 # invented packets only; workers inherit it
    out = RESULTS / f"referrals_{split}.json"
    if split == "heldout" and out.exists():
        raise SystemExit(f"{out.name} exists: the held-out set is scored once (docs/decisions.md, 1)")
    report = run(split)
    out.write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "readings"}, indent=1))


if __name__ == "__main__":
    main()
