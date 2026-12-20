"""ICD-10-CM codes from the CMS list for fiscal year 2027 (services from 2026-10-01 to 2027-03-31).

    python -m src.referrals.icd10 path/to/icd10cm_order_2027.txt     # rebuild the packed list

The order file is inside the zip "2027 Code Descriptions in Tabular Order" at
https://www.cms.gov/medicare/coding-billing/icd-10-codes
"""

from __future__ import annotations

import gzip
import re
import sys
from functools import lru_cache
from pathlib import Path

from .invent import DATA

LIST = DATA / "icd10cm_fy2027.tsv.gz"
EDITION = "CMS ICD-10-CM FY2027, in force 2026-10-01 to 2027-03-31"
SHAPE = re.compile(r"^[A-Z]\d[0-9A-Z](\.?[0-9A-Z]{1,4})?$")


@lru_cache(maxsize=1)
def codes() -> dict[str, tuple[bool, str]]:
    """code without the dot -> (can be billed, short description)"""
    out = {}
    for line in gzip.decompress(LIST.read_bytes()).decode().splitlines():
        code, ok, text = line.split("\t")
        out[code] = (ok == "1", text)
    return out


def dotted(code: str) -> str:
    c = re.sub(r"[^0-9A-Z]", "", code.upper())
    return c if len(c) <= 3 else f"{c[:3]}.{c[3:]}"


def check(code: str) -> dict:
    c = dotted(code)
    hit = codes().get(c.replace(".", ""))
    if hit is None:
        return {"code": c, "status": "invalid", "why": "not in the FY2027 list", "text": ""}
    if not hit[0]:
        return {"code": c, "status": "invalid", "why": "too general: a longer code is required", "text": hit[1]}
    return {"code": c, "status": "valid", "why": "", "text": hit[1]}


def pack(order_file: Path) -> int:
    rows = [f"{ln[6:13].strip()}\t{ln[14]}\t{ln[16:76].strip()}" for ln in order_file.read_text().splitlines()]
    LIST.write_bytes(gzip.compress("\n".join(rows).encode(), 9, mtime=0))
    return len(rows)


if __name__ == "__main__":
    print(pack(Path(sys.argv[1])), "codes")
