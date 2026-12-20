"""The rules-only reader, and the baseline in docs/decisions.md.

It finds known labels and takes the text to their right, or just under them in a boxed form. Labels were taken from
development layouts A to H only. Label wording seen only in layouts I to L must not be added here.

Each field comes back as a Found: the value, and whether the rules consider it settled. Settled means a known label
was found and the value passes its own check (an NPI's check digit, a real date, a listed code, confident OCR), or
the label was found with nothing after it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
from PIL import Image

from . import icd10, normalize
from .invent import FIELDS, PAYERS, luhn_ok
from .ocr import Word

LABELS = {
    "patient_name": r"patient name|name of patient|pt\.? name|patient(?! name| aware| is)",
    "patient_dob": r"date of birth|birth date|d\.?\s?o\.?\s?b\.?",
    "payer": r"primary payer|insurance co\.?|insurance plan|health plan|payer|plan(?=\s*:)|insurance(?! [il1]?d| co| plan)",
    "insurance_id": r"insurance id ?#?|ins\.? ?[il1]?d|member id|member no|subscriber id|policy number",
    "referring_npi": r"referring.provider npi|referring npi|from npi|practice npi|ordering npi|npi ?#?",
    "diagnosis_codes": r"diagnosis \(\S*cd.?10\)?|icd-?10 codes?|diagnosis codes?|dx code\(?s?\)?|assoc\.? dx|dx",
    "requested_service": r"service requested|reason ?/ ?service|procedure ?/ ?consult|please see for|request(?=\s*:)"
                         r"|order(?=\s*:)",
}
OTHER = (r"receiving npi|to npi|chart no|group no|language|relationship|priority|secondary payer|printed|comments"
         r"|signature|signed|services \(tick one\)|date(?! of)|fax|from(?! npi)|to(?=\s*:)|practice(?! npi)|urgent"
         r"|tel\b")
GAP = 34                                            # pixels between a value and the next label on the row
SURE = 80     # lowest word confidence that counts as settled: on development packets 50 of 98 values under 80
              # were wrong, against 7 of 576 at 80 and over


@dataclass
class Found:
    value: object = None
    settled: bool = False
    source: str = "rules"
    conf: float = 0.0


def rows_of(words: list[Word]) -> list[list[Word]]:
    """Words grouped into printed rows, left to right."""
    rows: list[list[Word]] = []
    for w in sorted(words, key=lambda w: w.y + w.h / 2):
        mid = w.y + w.h / 2
        for r in reversed(rows[-4:]):
            ref = sorted(x.y + x.h / 2 for x in r)[len(r) // 2]
            if abs(mid - ref) < 17:
                r.append(w)
                break
        else:
            rows.append([w])
    return [sorted(r, key=lambda w: w.x) for r in rows]


def _find_labels(row: list[Word]) -> list[tuple[str, int, int]]:
    """(field or 'other', first word, word after the last) for every label in the row."""
    text, starts = "", []
    for w in row:
        starts.append(len(text))
        text += w.text + " "
    text = re.sub(r"[|_\[\]{}]", " ", text.lower())
    hits = []
    for field, pattern in [("other", OTHER), *LABELS.items()]:
        for m in re.finditer(rf"(?<![a-z]){'(?:' + pattern + ')'}(?![a-z])", text):
            hits.append((m.start(), m.end(), field))
    hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    out, end = [], -1
    for s, e, field in hits:
        if s < end:
            continue
        first = max(i for i, p in enumerate(starts) if p <= s)
        last = max(i for i, p in enumerate(starts) if p < e)
        before = [w for w in row[:first] if w.conf > 40 and re.search(r"[0-9A-Za-z]{2}", w.text)]
        if before and row[first].x - before[-1].right < GAP:
            continue                                    # inside a value: "Harborline Health Plan", not "Health Plan:"
        out.append((field, first, last + 1))
        end = e
    return out


def _join(words: list[Word]) -> str:
    return " ".join(w.text for w in words).strip(" :|_—-.")


def _judge(field: str, words: list[Word]) -> Found:
    raw = _join([w for w in words if re.search(r"[0-9A-Za-z]", w.text)])
    if normalize.is_blank(raw):
        return Found(None, True)
    real = [w for w in words if re.search(r"[0-9A-Za-z]{2}", w.text)]
    conf = min((w.conf for w in real), default=0)
    v = normalize.CLEAN[field](raw)
    ok = v is not None and conf >= SURE
    if field == "referring_npi":
        ok = v is not None and luhn_ok(v)
    elif field == "diagnosis_codes":
        tokens = [t for t in re.split(r"[\s,;/]+", raw) if len(re.sub(r"\W", "", t)) >= 3 and t.lower() != "and"]
        ok = v is not None and len(v) >= len(tokens) and all(icd10.check(c)["status"] == "valid" for c in v)
    elif field == "payer":
        ok = v in {p[0] for p in PAYERS}
    elif field == "patient_dob":
        ok = ok and v < "2026-12-31"
    elif field == "insurance_id":                       # a letter among the digits is often a misread digit
        ok = ok and not re.search(r"\d[A-Z]|[OISZ]\d", v)
    return Found(v, ok, conf=conf)


def _letter(words: list[Word]) -> dict[str, Found]:
    """The sentences practices use when they write a letter instead of filling in a form."""
    rows = rows_of(words)
    flat = [w for r in rows for w in r]
    text, spans = "", []
    for w in flat:
        spans.append((len(text), w))
        text += w.text + " "
    out = {}
    stop = r"(?=, member|\. |\.$|, born|,? for [A-Z])"
    patterns = {
        "patient_name": rf"\breferring (?!this patient|clinician)(.+?){stop}",
        "patient_dob": r"\bborn ([A-Z][a-z]+ \d{1,2}[,.]? \d{4})",
        "requested_service": r"\breferring .+?,? for ([A-Z].+?)\. ",
        "diagnosis_codes": r"diagnosis is (.+?)\.? (?=The |Thank )",
        "payer": rf"insured by (.+?){stop}",
        "insurance_id": r"member number (?:is )?(\S+)",
    }
    for field, pat in patterns.items():
        if m := re.search(pat, text):
            out[field] = _judge(field, [w for s, w in spans if m.start(1) <= s < m.end(1)])
    return out


def _ticked(img: Image.Image, rows: list[list[Word]]) -> Found | None:
    """In a list of services with boxes, the one whose box is marked."""
    head = next((i for i, r in enumerate(rows) if "tick one" in _join(r).lower()), None)
    if head is None:
        return None
    ink = np.asarray(img) < 128
    listed = []
    for r in rows[head + 1:]:
        if "signature" in _join(r).lower():
            break
        if any(re.search(r"[A-Za-z]{4}", w.text) and w.conf > 50 for w in r):
            listed.append(r)
    firsts = [next(w.x for w in r if re.search(r"[A-Za-z]{2}", w.text) and w.conf > 50) for r in listed]
    left = int(np.median(firsts)) if firsts else 0      # where the service names start; the box is just before it
    options = []
    for r in listed:
        ws = [w for w in r if w.x > left - 10]
        if not ws:
            continue
        mid = int(np.median([w.y + w.h / 2 for w in ws]))
        patch = ink[mid - 9:mid + 9, max(left - 48, 0):max(left - 30, 1)]          # inside of the box
        options.append((float(patch.mean()) if patch.size else 0.0, ws))
    if not options:
        return Found(None, False)
    options.sort(key=lambda o: -o[0])
    if options[0][0] < 0.15:
        return Found(None, True)
    return _judge("requested_service", options[0][1])


def signature(img: Image.Image, rows: list[list[Word]]) -> Found:
    """Pen strokes beside a signature label, or under "Sincerely". Typed words do not count."""
    ink = np.asarray(img) < 128
    for r in rows:
        for i, w in enumerate(r):
            t = w.text.lower()
            if re.search(r"signature|^signed", t) and not (i + 1 < len(r) and r[i + 1].text.lower() == "on"):
                return Found(_strokes(ink, r, w.right + 22, w.y - 62, w.right + 520, w.y + w.h + 4), True)
            if re.match(r"sincerely", t):
                return Found(_strokes(ink, r, w.x, w.y + w.h + 18, w.x + 560, w.y + 185), True)
    return Found(False, False)


def _strokes(ink: np.ndarray, row: list[Word], x0: int, y0: int, x1: int, y1: int) -> bool:
    if any(w.x > x0 - 10 and w.text.lower().strip(".") in {"on", "file"} for w in row):
        return False
    a = ink[max(y0, 0):y1, max(x0, 0):x1].copy()
    a[a.mean(axis=1) > 0.45] = False                    # the signature line
    run = a[:, :-2] & a[:, 1:-1] & a[:, 2:]             # at least 3 pixels wide: drops specks
    run = run[:-2] | run[1:-1] | run[2:]
    cols = run.any(axis=0)
    tall = np.flatnonzero(run.any(axis=1))
    return bool(cols.sum() > 60 and len(tall) and tall[-1] - tall[0] > 18)


def read_rules(img: Image.Image, words: list[Word]) -> dict[str, Found]:
    rows = rows_of(words)
    out: dict[str, Found] = {}
    for n, row in enumerate(rows):
        labels = _find_labels(row)
        for k, (field, first, after) in enumerate(labels):
            if field == "other":
                continue
            stop = labels[k + 1][1] if k + 1 < len(labels) else len(row)
            value = row[after:stop]
            if normalize.is_blank(_join(value)) and not normalize.FILLER.match(_join(value)):
                value = _under(rows, n, row, labels, k) or value
            got = _judge(field, value)
            old = out.get(field)
            if old is None or (got.value is not None and not old.settled) or (old.value is None and got.settled
                                                                              and got.value is not None):
                out[field] = got
    for field, got in _letter(words).items():
        if field not in out or out[field].value is None:
            out[field] = got
    tick = _ticked(img, rows)
    if tick:
        out["requested_service"] = tick
    out["signature_present"] = signature(img, rows)
    return {f: out.get(f, Found(None, False)) for f in FIELDS}


def _under(rows, n, row, labels, k) -> list[Word]:
    """Boxed forms: the value is just under its label, and starts at the same left edge."""
    _, first, after = labels[k]
    left, low = row[first].x, max(w.y + w.h for w in row[first:after])
    right = row[labels[k + 1][1]].x - 15 if k + 1 < len(labels) else 10_000
    for r in rows[n + 1:n + 3]:
        ws = [w for w in r if left - 12 <= w.x < right and w.y - low < 50]
        if ws and ws[0].x - left < 40 and not _find_labels(ws):
            return ws
    return []
