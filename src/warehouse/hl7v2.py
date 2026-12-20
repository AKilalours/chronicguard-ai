"""HL7 v2 ADT messages to rows. Reads the separators from the message itself, as the standard asks.

Only what the warehouse keeps is taken. PID-3 can carry a social security number among the patient IDs (one of the
sample messages does), so only an ID typed MR, or one with no type at all, is taken. PID-19 (SSN) is never read.
"""

from __future__ import annotations

import hashlib
import re

COLUMNS = ["event_id", "control_id", "event_type", "hl7_version", "sending_app", "message_at", "mrn", "last_name",
           "first_name", "birth_date", "sex", "patient_class", "visit_number", "admitted_at", "discharged_at",
           "merged_from_mrn"]


class NotAdt(ValueError):
    pass


def a_time(s: str) -> str | None:
    """YYYYMMDD[HHMM[SS]] as written. The zone, when there is one, is often wrong in practice and is not applied."""
    m = re.match(r"(\d{4})(\d\d)(\d\d)(?:(\d\d)(\d\d)(\d\d)?)?", s or "")
    if not m:
        return None
    y, mo, d, h, mi, sec = m.groups()
    return f"{y}-{mo}-{d} {h or '00'}:{mi or '00'}:{sec or '00'}"


class Message:
    def __init__(self, text: str):
        lines = [x for x in re.split(r"[\r\n]+", text.strip("\ufeff\x0b\x1c\r\n ")) if x.strip()]
        if not lines or not lines[0].startswith("MSH") or len(lines[0]) < 8:
            raise NotAdt("no MSH segment at the start")
        self.bar = lines[0][3]
        self.comp, self.rep, self.esc, self.sub = (lines[0][4:].split(self.bar)[0] + "^~\\&")[:4]
        self.segments: dict[str, list[str]] = {}
        for line in lines:
            parts = line.split(self.bar)
            if parts[0] == "MSH":
                parts.insert(1, self.bar)                   # MSH-1 is the separator itself
            self.segments.setdefault(parts[0], parts)       # the first of each kind is the one ADT rows need

    def field(self, seg: str, n: int) -> str:
        parts = self.segments.get(seg, [])
        return parts[n].strip() if len(parts) > n else ""

    def part(self, seg: str, n: int, comp: int = 1) -> str:
        """One component of the first repetition, without its subcomponents, unescaped."""
        comps = self.field(seg, n).split(self.rep)[0].split(self.comp)
        return self.plain(comps[comp - 1].split(self.sub)[0]) if len(comps) >= comp else ""

    def plain(self, s: str) -> str:
        e = re.escape(self.esc)
        for code, char in (("F", self.bar), ("S", self.comp), ("T", self.sub), ("R", self.rep)):
            s = re.sub(f"{e}{code}{e}", lambda _: char, s)
        return re.sub(f"{e}E{e}", lambda _: self.esc, s).strip()

    def medical_record_number(self) -> str:
        ids = [x.split(self.comp) for x in self.field("PID", 3).split(self.rep) if x]
        typed = [i for i in ids if len(i) >= 5 and i[4] == "MR"]
        bare = [i for i in ids if len(i) < 5 or not i[4]]
        return self.plain((typed or bare or [[""]])[0][0])


def row(text: str) -> dict:
    m = Message(text)
    if m.part("MSH", 9, 1) != "ADT":
        raise NotAdt(f"message type is {m.part('MSH', 9, 1) or 'missing'}, not ADT")
    out = {"event_id": hashlib.sha256("\r".join(re.split(r"[\r\n]+", text.strip())).encode()).hexdigest()[:32],
           "control_id": m.field("MSH", 10), "event_type": m.part("MSH", 9, 2), "hl7_version": m.part("MSH", 12),
           "sending_app": m.part("MSH", 3), "message_at": a_time(m.field("MSH", 7)), "mrn": m.medical_record_number(),
           "last_name": m.part("PID", 5, 1), "first_name": m.part("PID", 5, 2),
           "birth_date": (a_time(m.field("PID", 7)) or "")[:10], "sex": m.part("PID", 8),
           "patient_class": m.part("PV1", 2), "visit_number": m.part("PV1", 19),
           "admitted_at": a_time(m.field("PV1", 44)), "discharged_at": a_time(m.field("PV1", 45)),
           "merged_from_mrn": m.part("MRG", 1)}
    return {k: v or None for k, v in out.items()}
