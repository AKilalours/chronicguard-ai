"""Scoring, exactly as docs/decisions.md entry 1 says."""

from __future__ import annotations

from . import normalize
from .invent import FIELDS


def right(field: str, got, want) -> bool:
    return normalize.key(field, got) == normalize.key(field, want)


def missing(field: str, v) -> bool:
    return normalize.key(field, v) in (None, False)


def packet_score(got: dict, row: dict) -> dict:
    want = row["values"]
    return {"packet_id": row["packet_id"], "layout": row["layout"],
            "right": {f: right(f, got[f], want[f]) for f in FIELDS},
            "said_missing": {f: missing(f, got[f]) for f in FIELDS},
            "is_missing": {f: f in row["missing"] for f in FIELDS}}


def totals(scores: list[dict]) -> dict:
    n = len(scores) * len(FIELDS)
    tp = sum(s["said_missing"][f] and s["is_missing"][f] for s in scores for f in FIELDS)
    said = sum(s["said_missing"][f] for s in scores for f in FIELDS)
    true = sum(s["is_missing"][f] for s in scores for f in FIELDS)
    return {"packets": len(scores), "fields": n,
            "field_accuracy": sum(s["right"][f] for s in scores for f in FIELDS) / n if n else None,
            "by_field": {f: sum(s["right"][f] for s in scores) / len(scores) for f in FIELDS} if scores else {},
            "missing_precision": tp / said if said else None, "missing_recall": tp / true if true else None,
            "missing_counts": {"correct": tp, "reported": said, "true": true}}
