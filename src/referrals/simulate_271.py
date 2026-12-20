"""Make payer answers (271) for simulated referrals. Invented, marked as tests (ISA15 = T), from "SIMULATED PAYER".

Synthea uses names of real insurers, so the payer's name is left out on purpose: no file here should look like theirs.
Each answer comes with the truth it was made from, for scoring.
"""

from __future__ import annotations

import random
from datetime import date, timedelta

from .layouts import CLINIC, CLINIC_NPI
from .x12_270 import clean
from .x12_271 import ACTIVE, INACTIVE, UNKNOWN

STYLES = ["plain", "one line", "other separators", "date ranges", "dental inactive", "copays first"]
NEW_STYLES = ["inactive weeks inside active coverage", "old plan next to new plan"]      # held-out half only
UNUSABLE = ["rejected: system down", "rejected: birth date", "rejected: member ID", "rejected: name", "cut off",
            "another member", "another request", "pending", "dental only"]
REJECT = {"rejected: system down": "42", "rejected: birth date": "71", "rejected: member ID": "72", "rejected: name": "73"}


def d8(d: date) -> str:
    return d.strftime("%Y%m%d")


def answer(referral: dict, cover: dict, style: str, unusable: str | None, rng: random.Random) -> str:
    """The 271 text for one referral. cover: start and end (first day without coverage) of the coverage period."""
    day, start, end = (date.fromisoformat(x[:10]) for x in (referral["received_on"], cover["started_at"], cover["ended_at"]))
    covered = start <= day < end
    last = end - timedelta(days=1)
    number = int(referral["referral_id"].split("-")[1])
    first, surname = (referral["patient_name"] or "UNKNOWN UNKNOWN").split(" ", 1)
    member, trace = referral["insurance_id"], f"{number:09d}"
    if unusable == "another member":
        member, covered = f"X{rng.randrange(10**9):09d}", False
    if unusable == "another request":
        trace, covered = f"{number + 5000:09d}", False
    body = [["ST", "271", "0001", "005010X279A1"], ["BHT", "0022", "11", f"REF{number:09d}", d8(day), "0900"],
            ["HL", "1", "", "20", "1"], ["NM1", "PR", "2", "SIMULATED PAYER", "", "", "", "", "PI", "TEST"],
            ["HL", "2", "1", "21", "1"], ["NM1", "1P", "2", clean(CLINIC, 60), "", "", "", "", "XX", CLINIC_NPI],
            ["HL", "3", "2", "22", "0"], ["TRN", "2", trace, f"9{CLINIC_NPI[:9]}"],
            ["NM1", "IL", "1", clean(surname, 60), clean(first, 35), "", "", "", "MI", member]]
    if unusable in REJECT:
        code = REJECT[unusable]
        line = ["AAA", "Y" if code == "42" else "N", "", code, "R" if code == "42" else "C"]
        body.insert(4 if code == "42" else len(body), line)
    else:
        body += [["DMG", "D8", (referral["patient_dob"] or "").replace("-", "")], ["DTP", "291", "D8", d8(day)]]
        if style == "copays first":
            body += [["EB", "B", "", "98", "", "", "27", "25"], ["EB", "C", "", "30", "", "", "23", "500"]]
        if style == "dental inactive":
            body.append(["EB", "6", "", "35"])
        if unusable == "dental only":
            body.append(["EB", "1", "", "35"])
        elif unusable == "pending":
            body.append(["EB", "5", "", "30"])
        elif covered:
            if style == "old plan next to new plan":
                body += [["EB", "1", "", "30", "HM"], ["DTP", "291", "RD8", f"{d8(start - timedelta(days=365))}-{d8(start - timedelta(days=1))}"]]
            body += [["EB", "1", "", "30^98", "PR"],
                     ["DTP", "291", "RD8", f"{d8(start)}-{d8(last)}"] if style == "date ranges" else ["DTP", "291", "D8", d8(start)]]
            if style == "inactive weeks inside active coverage":        # weeks that are over: covered again on the day
                gap = start + timedelta(days=max(1, (day - start).days // 3))
                if gap + timedelta(days=1) < day:
                    body += [["EB", "6", "", "30"], ["DTP", "307", "RD8", f"{d8(gap)}-{d8(gap + timedelta(days=1))}"]]
        elif style == "inactive weeks inside active coverage":          # open-ended coverage, with a stop that includes the day
            body += [["EB", "1", "", "30", "PR"], ["DTP", "291", "D8", d8(start)],
                     ["EB", "6", "", "30"], ["DTP", "307", "RD8", f"{d8(min(end, day))}-{d8(day + timedelta(days=30))}"]]
        elif style in ("date ranges", "old plan next to new plan"):     # only the ended period is listed
            body += [["EB", "1", "", "30", "PR"], ["DTP", "291", "RD8", f"{d8(start)}-{d8(min(last, day - timedelta(days=1)))}"]]
        else:
            body.append(["EB", "6", "", "30"])
    body.append(["SE", str(len(body) + 1), "0001"])
    now = d8(day)
    segs = [["ISA", "00", " " * 10, "00", " " * 10, "ZZ", f"{'TEST':<15}", "ZZ", f"{'EXAMPLECLINIC':<15}", now[2:], "0900", "^", "00501",
             f"{number:09d}", "0", "T", ":"], ["GS", "HB", "TEST", "EXAMPLECLINIC", now, "0900", str(number), "X", "005010X279A1"],
            *body, ["GE", "1", str(number)], ["IEA", "1", f"{number:09d}"]]
    star, end_mark, between = ("|", "'", "\r\n") if style == "other separators" else ("*", "~", "" if style == "one line" else "\n")
    # a sender may not use a separator that appears in the data: O'HARA in a file where ' ends a line would break it
    text = between.join(star.join(e.replace(end_mark, " ").replace(star, " ") for e in s) + end_mark for s in segs) + between
    return text[:int(len(text) * 0.8)] if unusable == "cut off" else text


def scenario(referral: dict, cover: dict, heldout: bool) -> dict | None:
    """The payer's answer and the truth behind it; None when the referral lacks what is needed to ask."""
    if not all(referral[k] for k in ("patient_name", "patient_dob", "insurance_id", "payer")):
        return None
    rng = random.Random(f"271/{referral['referral_id']}")
    style, roll, cover, unusable = rng.choice(STYLES + (NEW_STYLES * 2 if heldout else [])), rng.random(), dict(cover), None
    day = date.fromisoformat(referral["received_on"])
    if roll < 0.08:
        cover["ended_at"] = (day - timedelta(days=rng.randrange(0, 200))).isoformat()
        cover["started_at"] = min(cover["started_at"][:10], (date.fromisoformat(cover["ended_at"]) - timedelta(days=300)).isoformat())
    elif roll < 0.16:
        unusable = rng.choice(UNUSABLE)
    covered = cover["started_at"][:10] <= day.isoformat() < cover["ended_at"][:10]
    return {"text": answer(referral, cover, style, unusable, rng), "style": unusable or style,
            "truth": UNKNOWN if unusable else ACTIVE if covered else INACTIVE}
