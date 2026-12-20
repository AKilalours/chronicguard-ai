"""Set the row volume limits from days before the first delivery: the rule of docs/decisions.md, entry 12.

    python -m src.warehouse.volume_limits          # reads the full landing files, writes volume_limits.json
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import date, timedelta
from statistics import median

from .arrivals import Arrivals
from .monitor import LIMITS, VOLUME, WINDOW

START, END = date(2025, 9, 1), date(2026, 8, 31)


def ratios(days: list[str], start: date = START, end: date = END) -> list[float]:
    """Each day's rows divided by the median of the 28 days before it."""
    n, out = Counter(days), []
    for i in range((end - start).days + 1):
        day = start + timedelta(days=i)
        usual = median(n[(day - timedelta(days=k)).isoformat()] for k in range(1, WINDOW + 1))
        if usual:
            out.append(n[day.isoformat()] / usual)
    return out


def learn(arrivals: Arrivals) -> dict:
    out = {"learned_from": [str(START), str(END)], "limits": {}}
    for table in VOLUME:
        r = ratios(arrivals.day[table])
        # a feed without a full year of earlier days gets no learned limit: it only alarms when empty
        out["limits"][table] = {"low": round(min(r), 4), "high": round(max(r), 4), "days": len(r)} \
            if len(r) == (END - START).days + 1 else None
    return out


if __name__ == "__main__":
    found = learn(Arrivals())
    LIMITS.write_text(json.dumps(found, indent=1) + "\n")
    print(json.dumps(found, indent=1))
