"""The full system: rules first, then a free vision model on this computer for what the rules could not settle.

The model runs through Ollama at 127.0.0.1. Pages never leave the machine and there is no paid call. When Ollama is
not running the rules' answer stands, and the packet says so.

A model asked for a missing field may make one up. So a value is used only if the field's own check accepts it and
the page's OCR text shows something close to it. Otherwise the field stays blank and a person sees it.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import urllib.error
import urllib.request

from PIL import Image

from . import icd10, normalize
from .invent import DATA, PAYERS, caching, luhn_ok
from .layouts import CLINIC, CLINIC_NPI
from .ocr import Word
from .rules_reader import Found

MODEL = "qwen2.5vl:7b"
URL = os.environ.get("REFERRALS_MODEL_URL", "http://127.0.0.1:11434")
PROMPT = "read-1"
WIDTH = 1008                                        # a multiple of 28, the model's patch size
CACHE = DATA / "cache" / "vision"

ASK = {
    "patient_name": "the patient's full name",
    "patient_dob": "the patient's date of birth exactly as written",
    "referring_npi": "the 10-digit NPI of the practice that SENDS the referral, not of the receiving clinic",
    "diagnosis_codes": "every ICD-10 diagnosis code exactly as written, for example M54.16",
    "requested_service": "the service or consultation requested, only its name as written",
    "insurance_id": "the insurance member, policy, card or beneficiary number exactly as written",
    "payer": "the name of the insurance company or health plan",
    "signature_present": "true only if there are handwritten pen strokes as a signature; a typed name or "
                         "'signature on file' is false",
}


class ModelDown(RuntimeError):
    pass


def ask(img: Image.Image, fields: list[str]) -> dict:
    """The model's raw answer for these fields, null where it says the page has none."""
    small = img.resize((WIDTH, round(img.height * WIDTH / img.width)), Image.LANCZOS)
    buf = io.BytesIO()
    small.convert("L").save(buf, "PNG", compress_level=1)
    kinds = {"diagnosis_codes": {"type": "array", "items": {"type": "string"}},
             "signature_present": {"type": "boolean"}}
    schema = {"type": "object", "required": fields,
              "properties": {f: kinds.get(f, {"type": ["string", "null"]}) for f in fields}}
    prompt = ("This is a scanned medical referral. Read these fields from the page:\n"
              + "\n".join(f"- {f}: {ASK[f]}" for f in fields)
              + "\nCopy what is printed. Do not correct it and do not guess. If a field is not on the page, is left "
                "blank, or says something like pending or N/A, answer null (an empty list for codes).")
    body = {"model": MODEL, "stream": False, "format": schema, "keep_alive": "10m",
            "options": {"temperature": 0, "seed": 0, "num_ctx": 6144, "num_predict": 300},
            "messages": [{"role": "user", "content": prompt, "images": [base64.b64encode(buf.getvalue()).decode()]}]}
    key = hashlib.sha256((PROMPT + json.dumps(body, sort_keys=True)).encode()).hexdigest()
    path = CACHE / f"{key}.json"
    if caching() and path.exists():
        return json.loads(path.read_text())
    req = urllib.request.Request(f"{URL}/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            text = json.load(r)["message"]["content"]
    except (urllib.error.URLError, TimeoutError, KeyError) as e:
        raise ModelDown(str(e)) from e
    try:
        out = json.loads(text)
    except json.JSONDecodeError:                        # cut off in the middle: treat as no answer
        out = {}
    if caching():
        CACHE.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out))
    return out


def on_page(value: str, words: list[Word], need: float) -> bool:
    """Whether the OCR text has something close to the value. need: share of the characters that must agree."""
    squash = lambda s: re.sub(r"[^0-9a-z]", "", s.lower())       # noqa: E731
    v = squash(value)
    text = squash(" ".join(w.text for w in words))
    if not v:
        return False
    if v in text:
        return True
    n = len(v)
    return any(normalize.close(v, text[i:i + n]) >= need for i in range(0, max(len(text) - n, 0) + 1))


def accept(field: str, raw, words: list[Word], taken: set[str] = frozenset()):
    """The model's value if it passes its check and the page supports it, else None."""
    if field == "signature_present":
        return bool(raw)
    if raw in (None, "", []) or (isinstance(raw, str) and normalize.is_blank(raw)):
        return None
    v = normalize.CLEAN[field](raw)
    if v is None or _belongs_elsewhere(field, raw, v, taken):
        return None
    if field == "diagnosis_codes":
        return [c for c in v if on_page(c, words, 0.6)] or None
    if field == "patient_dob":                          # printed in many styles: check the raw text, then the year
        return v if on_page(str(raw), words, 0.7) or on_page(v[:4], words, 1.0) else None
    if field == "referring_npi":
        return v if v != CLINIC_NPI and on_page(v, words, 0.6) else None
    return v if on_page(str(v), words, 0.6) else None


def _belongs_elsewhere(field: str, raw, v, taken: set[str]) -> bool:
    """The usual made-up answer is a real value from another place on the page: the clinic's name given as the
    service, an NPI given as the member number, a member number given as the payer."""
    if field in ("requested_service", "payer") and (normalize.close(str(v), CLINIC) > 0.8
                                                    or sum(c.isdigit() for c in str(raw)) > 3):
        return True
    if field == "requested_service" and re.search(r"referral|request|specialist|checklist", str(v), re.I):
        return True                                     # the title of the form
    return normalize.key(field, v) in taken


def finish(img: Image.Image, words: list[Word], found: dict[str, Found]) -> dict[str, Found]:
    """Fill in what the rules left open. Settled fields are not touched."""
    todo = [f for f, x in found.items() if not x.settled]
    if not todo:
        return found
    raw = ask(img, todo)
    out = dict(found)
    for f in todo:
        taken = {normalize.key(g, x.value) for g, x in out.items() if g != f and x.settled} | {CLINIC_NPI}
        v, rule = accept(f, raw.get(f), words, taken), found[f]
        if f == "signature_present":
            out[f] = Found(v, True, "vision")
        elif v is None:
            out[f] = Found(rule.value, False, rule.source, rule.conf)
        elif rule.value is not None and _better(f, rule.value, v):
            out[f] = Found(rule.value, normalize.key(f, rule.value) == normalize.key(f, v), "rules", rule.conf)
        else:
            out[f] = Found(v, _checks(f, v), "vision")
    return out


def _checks(field: str, v) -> bool:
    if field == "referring_npi":
        return luhn_ok(v)
    if field == "diagnosis_codes":
        return all(icd10.check(c)["status"] == "valid" for c in v)
    if field == "payer":
        return v in {p[0] for p in PAYERS}
    return True


def _better(field: str, rule, model) -> bool:
    """Keep the rules' value only when its check passes and the model's does not."""
    return field in ("referring_npi", "diagnosis_codes", "payer") and _checks(field, rule) and not _checks(field, model)
