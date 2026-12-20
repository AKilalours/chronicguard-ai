"""One spelling per value, used by the readers and by the scorer."""

from __future__ import annotations

import re
from datetime import date
from difflib import SequenceMatcher

from . import icd10
from .invent import PAYERS

FILLER = re.compile(r"^\W*(pending|n\s*/?\s*a|will\s*send|unknown|none|null|tbd|signature on file)\W*$", re.I)
_MONTH = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}


def is_blank(s) -> bool:
    return s is None or not re.search(r"[0-9A-Za-z]{2}", str(s)) or bool(FILLER.match(str(s)))


def a_date(s: str) -> str | None:
    """A printed date as YYYY-MM-DD. US order for numbers: month first."""
    s = str(s).strip()
    if m := re.search(r"\b(\d{4})\s*[-./]\s*(\d{1,2})\s*[-./]\s*(\d{1,2})\b", s):
        y, mo, d = map(int, m.groups())
    elif m := re.search(r"\b(\d{1,2})\s*[-./]\s*(\d{1,2})\s*[-./]\s*(\d{4})\b", s):
        mo, d, y = map(int, m.groups())
    elif (m := re.search(r"\b([A-Za-z]{3})[a-z]*\.?\s*(\d{1,2})\s*[,.]?\s*(\d{4})\b", s)) and m[1].lower() in _MONTH:
        mo, d, y = _MONTH[m[1].lower()], int(m[2]), int(m[3])
    elif (m := re.search(r"\b(\d{1,2})\s*([A-Za-z]{3})[a-z]*\.?\s*,?\s*(\d{4})\b", s)) and m[2].lower() in _MONTH:
        d, mo, y = int(m[1]), _MONTH[m[2].lower()], int(m[3])
    else:
        return None
    try:
        return date(y, mo, d).isoformat() if 1900 <= y <= 2100 else None
    except ValueError:
        return None


def name(s: str) -> str | None:
    """First Last. "Last, First" is turned round."""
    s = re.sub(r"[^A-Za-z,' -]", " ", str(s))
    if "," in s:
        last, first = s.split(",", 1)
        s = f"{first} {last}"
    s = " ".join(w for w in s.split() if len(w) > 1 or w.isupper())
    s = re.sub(r"\bl(?=[a-z])", "I", s)                # a name cannot start with a small l: OCR misread a capital I
    if re.search(r"\b(of|the|our|your|date|name)\b", s, re.I):      # a label or a sentence, not a name
        return None
    return s.title() if 2 <= len(s.split()) <= 4 else None


def npi(s: str) -> str | None:
    s = re.sub(r"[\s.|_-]", "", str(s)).translate(str.maketrans("OoQDlIiSsBZz", "000011155822"))
    m = re.search(r"\d{10}", s)
    return m[0] if m and len(re.sub(r"\D", "", s)) == 10 else None


def member_id(s: str) -> str | None:
    s = re.sub(r"[^0-9A-Z-]", "", str(s).upper()).strip("-")
    return s if len(s) >= 7 and sum(c.isdigit() for c in s) >= 5 else None


def diagnosis(s) -> list[str] | None:
    """Codes as printed. A code is never repaired into a different one just because the list does not have it."""
    out = []
    for t in re.split(r"[,;/&]|\band\b|\s", s if isinstance(s, str) else " ".join(map(str, s or []))):
        t = re.sub(r"[^0-9A-Z.]", "", t.upper()).strip(".")
        if len(t) >= 3 and t[0] in "0O1I5S8B2Z" and not t[0].isalpha():
            t = {"0": "O", "1": "I", "5": "S", "8": "B", "2": "Z"}[t[0]] + t[1:]
        if len(t) >= 3:
            t = t[0] + t[1:3].replace("O", "0").replace("I", "1").replace("L", "1").replace("S", "5") + t[3:]
            t = t[:3] + t[3:].replace("O", "0").replace("I", "1").replace("L", "1")
        if icd10.SHAPE.match(t):
            out.append(icd10.dotted(t))
    return sorted(set(out)) or None


def payer(s: str) -> str | None:
    """The payer on our list that the text names, or the text itself when it names none."""
    s = " ".join(re.sub(r"[^A-Za-z ]", " ", str(s)).split())
    best = max((p[0] for p in PAYERS), key=lambda p: close(p, s))
    return best if close(best, s) >= 0.8 else (s or None)


def close(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def service(s: str) -> str | None:
    s = " ".join(re.sub(r"[^A-Za-z0-9 -]", " ", str(s)).split())
    s = re.sub(r"^\S | \S$", "", s)                      # a stray mark at either end
    return s[:1].upper() + s[1:] if len(s) >= 5 else None


CLEAN = {"patient_name": name, "patient_dob": a_date, "referring_npi": npi, "diagnosis_codes": diagnosis,
         "requested_service": service, "insurance_id": member_id, "payer": payer}


def key(field: str, v):
    """What two values are compared on. Blank is None (False for the signature)."""
    if field == "signature_present":
        return bool(v)
    if v is None:
        return None
    if field == "diagnosis_codes":
        return tuple(sorted(icd10.dotted(c) for c in v)) or None
    return re.sub(r"[^0-9a-z]", "", str(v).lower()) or None
