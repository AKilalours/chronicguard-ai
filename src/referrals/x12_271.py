"""Read an X12 271 eligibility answer: was this patient covered on this day?

Structure from the public CMS HETS 270/271 companion guide (data/eligibility/SOURCE.md). The official X12 guide was not used, so
full conformance is not claimed. Anything that does not clearly say active or inactive is "could not check": a rejected
request says nothing about the patient's coverage.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

ACTIVE, INACTIVE, UNKNOWN = "active", "inactive", "could not check"
HEALTH_PLAN = "30"
# Reject codes as the CMS guide describes them, in plain words
REJECTS = {"04": "too many patients in one request", "41": "the clinic is not authorized to ask", "42": "the payer's system could not answer",
           "43": "the clinic's NPI was not accepted", "50": "the clinic may not check eligibility", "51": "the clinic is not on file",
           "58": "the birth date is missing", "62": "the date asked about is out of range", "71": "the birth date does not match",
           "72": "the member ID is missing or not valid", "73": "the name is missing or does not match",
           "79": "the payer ID was not accepted", "T4": "the payer name or ID is missing"}


class Unreadable(ValueError):
    pass


@dataclass
class Benefit:
    code: str                                               # EB01: 1 active, 6 inactive, others are limits and amounts
    services: list[str]
    plan: str
    needs_authorization: bool
    procedure: str
    periods: list[tuple[date, date | None]] = field(default_factory=list)

    def on(self, day: date) -> bool:
        return any(a <= day and (b is None or day <= b) for a, b in self.periods)


@dataclass
class Answer:
    payer: str = ""
    member_id: str = ""
    name: str = ""
    birth_date: str = ""
    traces: list[str] = field(default_factory=list)
    period: tuple[date, date] | None = None                 # the dates the whole answer is about
    rejects: list[str] = field(default_factory=list)
    benefits: list[Benefit] = field(default_factory=list)

    def authorization_items(self) -> list[str]:
        return [b.procedure or "^".join(b.services) for b in self.benefits if b.needs_authorization]


def a_day(s: str) -> date:
    if not re.fullmatch(r"\d{8}", s):
        raise Unreadable("a date is not YYYYMMDD")
    try:
        return date(int(s[:4]), int(s[4:6]), int(s[6:]))
    except ValueError as e:
        raise Unreadable("a date does not exist") from e


def period(kind: str, value: str) -> tuple[date, date | None]:
    """D8 is a start date with no end; RD8 is a range. CMS's own sample labels two ranges D8, so the value decides."""
    if kind in ("D8", "RD8") and value.count("-") == 1:
        a, b = map(a_day, value.split("-"))
        return a, b
    if kind == "D8":
        return a_day(value), None
    raise Unreadable("unknown date form")


def segments(text: str, counts: bool = True) -> tuple[list[list[str]], str, str]:
    """Segments, the repetition separator and the component separator. The file itself says which characters it uses."""
    text = text.strip("\ufeff \r\n")
    if not text.startswith("ISA") or len(text) < 60:
        raise Unreadable("no ISA line")
    parts = text.split(text[3], 16)
    if len(parts) < 17 or len(parts[16]) < 2:
        raise Unreadable("the ISA line is incomplete")
    comp, end, rep = parts[16][0], parts[16][1], parts[11]
    segs = [s.strip("\r\n ").split(text[3]) for s in text.split(end)]
    if segs[-1] != [""]:
        raise Unreadable("the file is cut off")
    segs = [s for s in segs if s != [""]]
    names = [s[0] for s in segs]
    if names[:3] != ["ISA", "GS", "ST"] or names[-3:] != ["SE", "GE", "IEA"]:
        raise Unreadable("the file is cut off" if names[0] == "ISA" and "IEA" not in names else "envelope lines are missing")
    if names.count("ST") != 1 or segs[2][1] != "271":
        raise Unreadable("not one single 271 answer")
    if segs[0][13] != segs[-1][2] or segs[2][2] != segs[-3][2]:
        raise Unreadable("control numbers differ")
    if counts and segs[-3][1] != str(len(segs) - 4):
        raise Unreadable("the segment count is wrong")
    return segs, rep, comp


def parse(text: str, counts: bool = True) -> Answer:
    segs, rep, comp = segments(text, counts)
    a, current = Answer(), None
    get = lambda s, i: s[i] if len(s) > i else ""                                                        # noqa: E731
    for s in segs:
        name = s[0]
        if name == "NM1" and s[1] == "PR" and current is None and not a.payer:
            a.payer = get(s, 3)
        elif name == "NM1" and s[1] == "IL":
            a.name, a.member_id = f"{get(s, 4)} {get(s, 3)}".strip(), get(s, 9)
        elif name == "TRN" and get(s, 1) == "2":
            a.traces.append(get(s, 2))
        elif name == "DMG" and get(s, 1) == "D8":
            a.birth_date = a_day(get(s, 2)).isoformat()
        elif name == "AAA":
            a.rejects.append(get(s, 3) or "?")
        elif name == "EB":
            current = Benefit(get(s, 1), [x for x in get(s, 3).split(rep) if x], get(s, 4), get(s, 11) == "Y",
                              " ".join(x for x in get(s, 13).split(comp) if x))
            a.benefits.append(current)
        elif name == "DTP":
            if current is None:
                if s[1] in ("307", "291", "472"):
                    start, end = period(get(s, 2), get(s, 3))
                    a.period = (start, end or start)        # one date here is the day asked about, not a beginning
            elif s[1] in ("291", "292", "307", "346", "348"):
                current.periods.append(period(get(s, 2), get(s, 3)))
    return a


def coverage(a: Answer, day: date, trace: str | None = None, member_id: str | None = None) -> tuple[str, str]:
    """(active | inactive | could not check, the reason in plain words)"""
    if a.rejects:
        return UNKNOWN, "the payer rejected the request: " + "; ".join(REJECTS.get(r, f"code {r}") for r in dict.fromkeys(a.rejects))
    if trace is not None and trace not in a.traces:
        return UNKNOWN, "the answer belongs to another request"
    if member_id is not None and a.member_id != member_id:
        return UNKNOWN, "the answer is about another member ID"
    if a.period and not a.period[0] <= day <= a.period[1]:
        return UNKNOWN, "the answer is about other dates"
    plan = [b for b in a.benefits if HEALTH_PLAN in b.services]
    if any(b.code == "6" and b.on(day) for b in plan):
        return INACTIVE, "the payer lists the coverage as inactive on this day"
    active = [b for b in plan if b.code == "1" and (b.on(day) or not b.periods)]
    if active:
        names = [b.plan for b in active if b.plan]
        return ACTIVE, "covered" + (f" under {', '.join(names)}" if names else "")
    if any(b.code == "6" and not b.periods for b in plan):
        return INACTIVE, "the payer lists the coverage as inactive"
    if any(b.code in "5789" and b.code for b in plan):
        return UNKNOWN, "the coverage is pending"
    if any(b.code == "1" and b.periods for b in plan):
        ended = all(end is not None and end < day for b in plan if b.code == "1" for _, end in b.periods)
        return (INACTIVE, "the coverage ended before this day") if ended else (UNKNOWN, "the dates given do not include this day")
    return UNKNOWN, "the answer does not say whether the health plan is active"


def check(text: str | None, day: date, trace: str | None = None, member_id: str | None = None) -> tuple[str, str]:
    """Read a file and answer the question; a file that cannot be read is "could not check"."""
    if not text:
        return UNKNOWN, "no answer from the payer"
    try:
        return coverage(parse(text), day, trace, member_id)
    except Unreadable as e:
        return UNKNOWN, f"the answer cannot be read: {e}"
    except IndexError:
        return UNKNOWN, "the answer cannot be read: a line is too short"
