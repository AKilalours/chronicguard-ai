"""Write an X12 270 eligibility request (005010X279A1) for a complete referral. Format only.

There is no code here, or anywhere in this project, that sends one. Every file is marked as a test (ISA15 = T).

The structure follows the sample 270 in the public CMS HETS 270/271 companion guide, appendix A:
https://www.cms.gov/files/document/hets2025-4-hets-270-271-companion-guide-v14-0.pdf
The official X12 guide is a paid document and was not used, so full conformance is not claimed.

The asker is the receiving specialist clinic, not the referring practice: it is the clinic that will treat the patient
and needs to know about coverage. Only what eligibility needs goes in: name, birth date, member ID and payer. The
diagnosis, the requested service and the referring practice stay out.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime

from .invent import PAYERS, luhn_ok
from .layouts import CLINIC, CLINIC_NPI

PAYER_IDS = {name: pid for name, pid, _ in PAYERS}      # invented payers, invented IDs
NEEDED = ["patient_name", "patient_dob", "insurance_id", "payer"]


class NotReady(ValueError):
    pass


def clean(s: str, limit: int) -> str:
    """Upper case, plain letters, and none of the characters X12 uses as separators (* : ^ ~)."""
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().upper()
    return " ".join(re.sub(r"[^A-Z0-9 .'/-]", " ", s).split())[:limit].strip()


def build(values: dict, check: dict, number: int, now: datetime) -> str:
    """The 270 as text. Refuses anything but a complete referral."""
    if not check["complete"]:
        raise NotReady("the referral is not complete")
    if absent := [f for f in NEEDED if not values.get(f)]:
        raise NotReady(f"missing {', '.join(absent)}")
    payer = values["payer"]
    if payer not in PAYER_IDS:
        raise NotReady("the payer is not on the payer list")
    if not 1 <= number <= 999_999_999:
        raise ValueError("control number out of range")
    first, last = values["patient_name"].split(" ", 1)
    pid, day, clock = PAYER_IDS[payer], now.strftime("%Y%m%d"), now.strftime("%H%M")
    body = [
        ["ST", "270", "0001", "005010X279A1"],
        ["BHT", "0022", "13", f"REF{number:09d}", day, clock],
        ["HL", "1", "", "20", "1"],
        ["NM1", "PR", "2", clean(payer, 60), "", "", "", "", "PI", pid],
        ["HL", "2", "1", "21", "1"],
        ["NM1", "1P", "2", clean(CLINIC, 60), "", "", "", "", "XX", CLINIC_NPI],
        ["HL", "3", "2", "22", "0"],
        ["TRN", "1", f"{number:09d}", f"9{CLINIC_NPI[:9]}"],
        ["NM1", "IL", "1", clean(last, 60), clean(first, 35), "", "", "", "MI", clean(values["insurance_id"], 80)],
        ["DMG", "D8", values["patient_dob"].replace("-", "")],
        ["DTP", "291", "D8", day],
        ["EQ", "30"],                                   # 30: health benefit plan coverage, the general question
    ]
    body.append(["SE", str(len(body) + 1), "0001"])
    head = [["ISA", "00", " " * 10, "00", " " * 10, "ZZ", f"{'EXAMPLECLINIC':<15}", "ZZ", f"{pid:<15}", day[2:], clock,
             "^", "00501", f"{number:09d}", "0", "T", ":"],
            ["GS", "HS", "EXAMPLECLINIC", pid, day, clock, str(number), "X", "005010X279A1"]]
    tail = [["GE", "1", str(number)], ["IEA", "1", f"{number:09d}"]]
    text = "\n".join("*".join(s) + "~" for s in head + body + tail) + "\n"
    if wrong := problems(text):
        raise ValueError("; ".join(wrong))
    return text


ORDER = "ISA GS ST BHT HL NM1 HL NM1 HL TRN NM1 DMG DTP EQ SE GE IEA".split()


def problems(text: str) -> list[str]:
    """Structure check written separately from the builder: envelope, counts, control numbers, levels, values."""
    out = []
    raw = text.replace("\n", "")
    if len(raw) < 106 or raw[105] != "~":
        out.append("ISA is not 106 characters")
    segs = [s.split("*") for s in raw.split("~") if s]
    if [s[0] for s in segs] != ORDER:
        return out + ["segments missing or out of order"]
    isa, gs, st, bht, hl1, pr, hl2, p1, hl3, trn, il, dmg, dtp, eq, se, ge, iea = segs
    expect = [(len(isa) == 17, "ISA needs 16 elements"), (isa[15] == "T", "not marked as a test"),
              (isa[13] == iea[2], "ISA and IEA control numbers differ"), (gs[6] == ge[2], "GS and GE numbers differ"),
              (st[2] == se[2], "ST and SE numbers differ"), (se[1] == str(len(segs) - 4), "SE count is wrong"),
              (gs[1] == "HS" and gs[8] == st[3] == "005010X279A1", "wrong transaction version"),
              (bht[1:3] == ["0022", "13"], "BHT is not a request"),
              ([hl1[1:], hl2[1:], hl3[1:]] == [["1", "", "20", "1"], ["2", "1", "21", "1"], ["3", "2", "22", "0"]],
               "levels are wrong"),
              (pr[1:3] == ["PR", "2"] and pr[8] == "PI" and bool(pr[9]), "payer is incomplete"),
              (p1[1:3] == ["1P", "2"] and p1[8] == "XX" and luhn_ok(p1[9]), "clinic NPI is wrong"),
              (il[1:3] == ["IL", "1"] and il[8] == "MI" and bool(il[3] and il[4] and il[9]), "patient is incomplete"),
              (dmg[1] == "D8" and bool(re.fullmatch(r"(19|20)\d{6}", dmg[2])), "birth date is wrong"),
              (dtp[1:3] == ["291", "D8"] and len(dtp[3]) == 8, "service date is wrong"), (eq[1] == "30", "EQ is wrong")]
    out += [why for ok, why in expect if not ok]
    out += [f"{s[0]} ends with an empty element" for s in segs if s[-1] == ""]
    return out
