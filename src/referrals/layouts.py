"""Twelve page layouts. A to H are used in both sets; I to L only in the held-out set.

Each layout has its own labels, order, fonts and date and name styles. Every page carries the banner
INVENTED TEST DOCUMENT, top and bottom.
"""

from __future__ import annotations

import random
from datetime import date
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from .invent import DATA, SERVICES, Packet

W, H = 1700, 2200                                  # letter paper at 200 dpi, a normal fax scan
BANNER = "INVENTED TEST DOCUMENT - NOT A REAL PATIENT"
CLINIC = "Example Specialty Clinic"
CLINIC_NPI = "1234567893"                          # the example number CMS uses in its own documents
FILLERS = ["pending", "N/A", "will send", "unknown"]
MONTHS = "January February March April May June July August September October November December".split()


@lru_cache(maxsize=None)
def font(name: str, size: int):
    return ImageFont.truetype(str(DATA / "fonts" / f"{name}.ttf"), size)


SANS, SERIF, MONO = "Carlito-Regular", "PTSerif-Regular", "CourierPrime-Regular"
HAND, SCRIPT = "PatrickHand-Regular", "Caveat"


def dob(iso: str, style: str) -> str:
    d = date.fromisoformat(iso)
    return {"us": f"{d:%m/%d/%Y}", "dash": f"{d:%m-%d-%Y}", "long": f"{MONTHS[d.month - 1]} {d.day}, {d.year}",
            "iso": iso, "euro": f"{d.day} {MONTHS[d.month - 1][:3]} {d.year}"}[style]


def last_first(name: str) -> str:
    first, last = name.split(" ", 1)
    return f"{last}, {first}"


class Page:
    def __init__(self, p: Packet, rng: random.Random, body: str, ink: str | None = None,
                 size: int = 34, dob_style: str = "us", comma: bool = False, sep: str = ", "):
        self.p, self.rng, self.body, self.ink, self.size = p, rng, body, ink or body, size
        self.img = Image.new("L", (W, H), 255)
        self.d = ImageDraw.Draw(self.img)
        v = dict(p.values)
        if v["patient_dob"]:
            v["patient_dob"] = dob(v["patient_dob"], dob_style)
        if v["patient_name"] and comma:
            v["patient_name"] = last_first(v["patient_name"])
        if v["diagnosis_codes"]:
            v["diagnosis_codes"] = sep.join(v["diagnosis_codes"])
        self.v = v
        for y in (28, H - 76):
            self.text(W // 2, y, BANNER, SANS, 38, anchor="ma")

    def text(self, x, y, s, name=None, size=None, anchor="la"):
        self.d.text((x, y), s, font=font(name or self.body, size or self.size), fill=0, anchor=anchor)
        return self.d.textlength(s, font=font(name or self.body, size or self.size))

    def gone(self, key) -> bool:
        return self.p.missing_how.get(key) == "absent"

    def value(self, key) -> str:
        if self.p.missing_how.get(key) == "filler":
            return self.rng.choice(FILLERS)
        return self.v[key] or ""

    def line(self, label, key, x, y, gap=18, rule=0):
        """Label, then the value to its right."""
        if self.gone(key):
            return
        w = self.text(x, y, label)
        if rule:
            self.d.line((x + w + gap, y + self.size + 6, x + rule, y + self.size + 6), fill=0, width=2)
        lift = 6 if self.ink in (HAND, SCRIPT) else 0
        self.text(x + w + gap, y - lift, self.value(key), self.ink, self.size + (8 if lift else 0))

    def box(self, label, key, x, y, w, h=110):
        """A box with a small label at the top and the value under it."""
        if self.gone(key):
            return
        self.d.rectangle((x, y, x + w, y + h), outline=0, width=2)
        self.text(x + 12, y + 8, label, size=25)
        self.text(x + 14, y + 48, self.value(key), self.ink)

    def under(self, label, key, x, y, w):
        """Value on a line, label printed small beneath it."""
        if self.gone(key):
            return
        self.text(x + 10, y, self.value(key), self.ink)
        self.d.line((x, y + 48, x + w, y + 48), fill=0, width=2)
        self.text(x + 10, y + 54, label, size=25)

    def scribble(self, x, y, w=330, h=70):
        """Pen strokes that spell nothing."""
        r, pts = self.rng, []
        n = r.randint(9, 15)
        for i in range(n):
            pts.append((x + w * i / n + r.uniform(-12, 12), y + r.uniform(0, h) * (1 if i % 2 else 0.4)))
        curve = []
        for i in range(1, len(pts) - 2):                # Catmull-Rom
            p0, p1, p2, p3 = pts[i - 1:i + 3]
            for k in range(14):
                t = k / 14
                curve.append(tuple(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - e) * t * t
                                          + (3 * b - a - 3 * c + e) * t ** 3)
                                   for a, b, c, e in zip(p0, p1, p2, p3)))
        self.d.line(curve, fill=20, width=r.randint(3, 6), joint="curve")

    def sign(self, label, x, y, w=620, under=False):
        how = self.p.missing_how.get("signature_present")
        if how == "absent":
            return
        if under:
            x0 = x
            self.text(x + 10, y + 12, label, size=25)
        else:
            x0 = x + int(self.text(x, y - 34, label)) + 16
        self.d.line((x0, y + 6, x + w, y + 6), fill=0, width=2)
        if self.p.values["signature_present"]:
            self.scribble(x0 + 25, y - 72)
        elif how == "filler":
            self.text(x0 + 20, y - 36, "Signature on file", size=32)

    def head(self, title, size=52, y=110, center=True):
        self.text(W // 2 if center else 120, y, title, size=size, anchor="ma" if center else "la")


def sent(p: Packet) -> str:
    return dob(p.referral_date, "us")


def phone(rng) -> str:
    return f"({rng.randint(201, 989)}) 555-01{rng.randint(0, 99):02d}"     # 555-01xx is reserved for fiction


def a(p, rng):
    g = Page(p, rng, SANS, size=36)
    g.head("REFERRAL REQUEST FORM")
    g.text(120, 220, f"From: {p.practice['name']}, {p.practice['city']} {p.practice['state']}")
    g.text(120, 270, f"To: {CLINIC}      Date: {sent(p)}")
    g.box("Patient Name", "patient_name", 120, 380, 860)
    g.box("Date of Birth", "patient_dob", 1000, 380, 580)
    g.box("Insurance", "payer", 120, 520, 860)
    g.box("Member ID", "insurance_id", 1000, 520, 580)
    g.box("Referring Provider NPI", "referring_npi", 120, 700, 700)
    g.box("Diagnosis (ICD-10)", "diagnosis_codes", 840, 700, 740)
    g.box("Service Requested", "requested_service", 120, 880, 1460, 130)
    g.text(120, 1080, "Please contact our office with any questions. Records follow by mail.")
    g.sign("Provider Signature", 120, 1420, 900)
    g.text(1150, 1386, f"Date {sent(p)}")
    return g


def b(p, rng):
    g = Page(p, rng, SERIF, size=34, dob_style="dash", sep=" ; ")
    g.head(p.practice["name"], 46)
    g.head(f"{p.practice['city']}, {p.practice['state']}   Tel {phone(rng)}", 30, 175)
    g.head("Specialist Referral", 40, 260)
    rows = [("Name of Patient:", "patient_name"), ("DOB:", "patient_dob"), ("Health Plan:", "payer"),
            ("Insurance ID #:", "insurance_id"), ("ICD-10 Codes:", "diagnosis_codes"),
            ("Reason / Service:", "requested_service"), ("NPI:", "referring_npi")]
    for i, (lab, key) in enumerate(rows):
        g.line(lab, key, 160, 420 + i * 115, rule=1300)
    g.sign("Signed:", 160, 1420, 800)
    g.text(1100, 1386, sent(p))
    return g


def _letter(g, x, y, sentences, width=1400, lead=58):
    for s in sentences:
        line = ""
        for word in s.split():
            if g.d.textlength(f"{line} {word}", font=font(g.body, g.size)) > width:
                g.text(x, y, line)
                y, line = y + lead, word
            else:
                line = f"{line} {word}".strip()
        g.text(x, y, line)
        y += lead + 26
    return y


def c(p, rng):
    g = Page(p, rng, SERIF, size=35, dob_style="long", sep=" and ")
    g.head(p.practice["name"], 44, 120, False)
    g.text(120, 200, dob(p.referral_date, "long"))
    g.text(120, 290, f"Dear colleagues at {CLINIC},")
    v, how = g.v, p.missing_how
    s = [f"I am referring {v['patient_name'] or 'this patient'}"
         + (f", born {v['patient_dob']}," if v["patient_dob"] else "")
         + (f" for {v['requested_service']}." if v["requested_service"] else " to your practice.")]
    if v["diagnosis_codes"]:
        s.append(f"The diagnosis is {v['diagnosis_codes']}.")
    if v["payer"]:
        s.append(f"The patient is insured by {v['payer']}" + (f", member number {v['insurance_id']}." if
                                                             v["insurance_id"] else "."))
    elif v["insurance_id"]:
        s.append(f"The insurance member number is {v['insurance_id']}.")
    s.append("Thank you for seeing this patient. Please send your notes to our office when the visit is complete.")
    y = _letter(g, 120, 380, s)
    g.text(120, y + 40, "Sincerely,")
    if how.get("signature_present") != "absent":
        g.sign("", 120, y + 230, 600)
        g.text(120, y + 250, "Referring clinician")
    if not g.gone("referring_npi"):
        g.text(120, y + 310, f"NPI {g.value('referring_npi')}")
    return g


def d(p, rng):
    g = Page(p, rng, SANS, size=34, comma=True)
    g.head("OUTGOING REFERRAL", 48)
    g.text(150, 210, f"{p.practice['name']}   |   {sent(p)}", size=30)
    rows = [("Patient", "patient_name"), ("Birth Date", "patient_dob"), ("Payer", "payer"),
            ("Policy Number", "insurance_id"), ("Dx Code(s)", "diagnosis_codes"),
            ("Procedure / Consult", "requested_service"), ("Referring NPI", "referring_npi")]
    y = 320
    for lab, key in rows:
        if g.gone(key):
            continue
        g.d.rectangle((150, y, 1550, y + 92), outline=0, width=2)
        g.d.line((620, y, 620, y + 92), fill=0, width=2)
        g.text(170, y + 26, lab)
        g.text(645, y + 26, g.value(key))
        y += 92
    g.sign("Authorized Signature", 150, y + 260, 1000)
    return g


def e(p, rng):
    g = Page(p, rng, MONO, size=34)
    g.head("*** FAX REFERRAL ***", 46)
    rows = [("TO:", CLINIC), ("TO NPI:", CLINIC_NPI), ("FROM:", p.practice["name"]), ("FAX:", phone(rng)),
            ("DATE:", sent(p))]
    for i, (lab, val) in enumerate(rows):
        g.text(140, 220 + i * 56, f"{lab:<9}{val}")
    g.text(140, 520, "-" * 62)
    rows = [("PATIENT:", "patient_name"), ("D.O.B.:", "patient_dob"), ("PLAN:", "payer"),
            ("MEMBER NO:", "insurance_id"), ("DX:", "diagnosis_codes"), ("REQUEST:", "requested_service"),
            ("FROM NPI:", "referring_npi")]
    for i, (lab, key) in enumerate(rows):
        g.line(lab, key, 140, 600 + i * 80)
    g.sign("SIGNATURE:", 140, 1380, 900)
    return g


def f(p, rng):
    g = Page(p, rng, SANS, HAND, size=34)
    g.head("Referral", 60)
    g.text(150, 220, f"{p.practice['name']}, {p.practice['city']}", size=30)
    for lab, key, x, y, w in [("Pt Name", "patient_name", 150, 360, 900), ("DOB", "patient_dob", 1080, 360, 470),
                              ("Insurance Co.", "payer", 150, 500, 760), ("Ins. ID", "insurance_id", 940, 500, 610),
                              ("Dx", "diagnosis_codes", 150, 640, 760), ("NPI #", "referring_npi", 940, 640, 610),
                              ("Please see for", "requested_service", 150, 780, 1400)]:
        g.line(lab, key, x, y, rule=w)
    g.text(150, 950, "Urgent  [  ]      Routine  [x]")
    g.sign("MD/NP Signature", 150, 1340, 950)
    return g


def g_(p, rng):
    g = Page(p, rng, SANS, size=34)
    g.head("Referral Checklist", 50)
    g.text(130, 200, f"Practice: {p.practice['name']}     Date: {sent(p)}", size=30)
    for lab, key, y in [("Patient Name:", "patient_name", 300), ("Date of Birth:", "patient_dob", 370),
                        ("Insurance Plan:", "payer", 440), ("Subscriber ID:", "insurance_id", 510),
                        ("Practice NPI:", "referring_npi", 580), ("Diagnosis Codes:", "diagnosis_codes", 650)]:
        g.line(lab, key, 130, y)
    if not g.gone("requested_service"):
        g.text(130, 770, "Services (tick one):")
        real = p.values["requested_service"]
        names = rng.sample([s for s, _ in SERVICES if s != real], 7 if real else 8) + ([real] if real else [])
        rng.shuffle(names)
        for i, s in enumerate(names):
            y = 840 + i * 66
            g.d.rectangle((150, y, 184, y + 34), outline=0, width=3)
            if s == real:
                g.d.line((150, y, 184, y + 34), fill=0, width=5)
                g.d.line((184, y, 150, y + 34), fill=0, width=5)
            g.text(206, y - 4, s)
    g.sign("Signature:", 130, 1640, 800)
    return g


def h(p, rng):
    g = Page(p, rng, MONO, size=27, dob_style="iso", comma=True, sep="; ")
    g.text(110, 110, f"{p.practice['name']}   AMBULATORY REFERRAL ORDER   Printed {sent(p)}")
    g.d.line((110, 150, 1590, 150), fill=0, width=2)
    for lab, key, y in [("Patient Name:", "patient_name", 180), ("Birth Date:", "patient_dob", 222),
                        ("Primary Payer:", "payer", 320), ("Member ID:", "insurance_id", 362),
                        ("Order:", "requested_service", 500), ("Assoc. Dx:", "diagnosis_codes", 542),
                        ("Ordering NPI:", "referring_npi", 584)]:
        g.line(lab, key, 110, y, gap=14)
    g.text(950, 180, f"Chart No: {rng.randint(100000, 999999)}")
    g.text(950, 222, "Language: English")
    g.text(950, 320, f"Group No: {rng.randint(10000, 99999)}")
    g.text(950, 362, "Relationship: Self")
    g.text(110, 404, "Secondary Payer: none")
    g.text(950, 500, "Priority: Routine")
    g.text(950, 584, f"Receiving NPI: {CLINIC_NPI}")
    g.text(110, 680, "Comments: Patient aware of referral. Interpreter not needed.")
    g.sign("Signature:", 110, 930, 760)
    return g


# ---- held-out only -------------------------------------------------------------------------------------------

def i(p, rng):
    g = Page(p, rng, SANS, size=36, dob_style="euro", comma=True, sep=" / ")
    g.text(120, 120, f"{CLINIC}   -   {dob(p.referral_date, 'euro')}")
    v = g.v
    if v["patient_name"] or v["patient_dob"]:
        g.text(120, 230, "Re: " + (v["patient_name"] or "our patient")
               + (f"  (b. {v['patient_dob']})" if v["patient_dob"] else ""))
    s = ["Good morning,"]
    s.append(f"Kindly arrange: {v['requested_service']}." if v["requested_service"] else
             "Kindly see our patient at your earliest opening.")
    if v["diagnosis_codes"]:
        s.append(f"Coded as {v['diagnosis_codes']} on our side.")
    cover = [x for x in (v["payer"], f"card {v['insurance_id']}" if v["insurance_id"] else None) if x]
    if cover:
        s.append("Coverage is through " + ", ".join(cover) + ".")
    if v["referring_npi"]:
        s.append(f"You can find us in the registry under {v['referring_npi']}.")
    y = _letter(g, 120, 340, s)
    g.text(120, y + 30, "With thanks,")
    if not g.gone("signature_present"):
        g.sign("", 120, y + 210, 560)
    g.text(120, y + 240, p.practice["name"])
    return g


def j(p, rng):
    g = Page(p, rng, SERIF, size=34, comma=True)
    g.head("Request for Specialist Care", 46)
    g.text(130, 200, p.practice["name"], size=30)
    for lab, key, x, y, w in [("patient (last, first)", "patient_name", 130, 330, 820),
                              ("born", "patient_dob", 1010, 330, 540), ("carrier", "payer", 130, 500, 820),
                              ("beneficiary number", "insurance_id", 1010, 500, 540),
                              ("condition codes", "diagnosis_codes", 130, 670, 820),
                              ("national provider identifier", "referring_npi", 1010, 670, 540),
                              ("what is needed", "requested_service", 130, 840, 1420)]:
        g.under(lab, key, x, y, w)
    g.text(130, 1010, f"receiving office {CLINIC}, {CLINIC_NPI}", size=28)
    g.sign("clinician's signature", 130, 1330, 700, under=True)
    g.text(1010, 1280, sent(p))
    return g


def k(p, rng):
    g = Page(p, rng, SANS, SCRIPT, size=36, dob_style="dash")
    g.head("Send-a-patient slip", 54)
    g.text(130, 210, p.practice["name"], size=30)
    for lab, key, y in [("Client", "patient_name", 330), ("Birthdate", "patient_dob", 450),
                        ("Coverage with", "payer", 570), ("Card number", "insurance_id", 690),
                        ("Problem codes", "diagnosis_codes", 810), ("Referral for", "requested_service", 930)]:
        g.line(lab, key, 130, y, rule=1200)
    if not g.gone("referring_npi"):
        g.text(130, 1070, "Nat'l Provider ID")
        digits = p.values["referring_npi"] or ""
        for n in range(10):
            x = 470 + n * 76
            g.d.rectangle((x, 1050, x + 66, 1122), outline=0, width=2)
            if n < len(digits):
                g.text(x + 33, 1058, digits[n], SCRIPT, 54, anchor="ma")
    g.sign("Sign here", 130, 1440, 850)
    return g


def l(p, rng):
    g = Page(p, rng, SANS, size=36, dob_style="long", sep="  ")
    g.head(p.practice["name"], 44)
    g.d.line((120, 190, 1580, 190), fill=0, width=4)
    g.line("For", "patient_name", 120, 250)
    g.line("Born on", "patient_dob", 960, 250)
    plan, card = g.gone("payer"), g.gone("insurance_id")
    if not (plan and card):                             # payer and member number share one line
        parts = [x for x in (None if plan else g.value("payer"), None if card else g.value("insurance_id")) if x]
        g.text(120, 340, "Health plan / no.   " + "  /  ".join(parts))
    g.text(120, 480, "Rx", SERIF, 90)
    if not g.gone("requested_service"):
        g.text(290, 515, g.value("requested_service"), size=42)
    g.line("Indication", "diagnosis_codes", 290, 620)
    g.sign("Sign", 120, 1010, 700)
    g.line("Org. NPI", "referring_npi", 960, 976)
    return g


SEEN = {"A": a, "B": b, "C": c, "D": d, "E": e, "F": f, "G": g_, "H": h}
UNSEEN = {"I": i, "J": j, "K": k, "L": l}
LAYOUTS = SEEN | UNSEEN


def cover_page(rng) -> Image.Image:
    """A fax cover sheet: no patient details, as a careful office would send."""
    img = Image.new("L", (W, H), 255)
    dr = ImageDraw.Draw(img)
    for y in (28, H - 76):
        dr.text((W // 2, y), BANNER, font=font(SANS, 38), fill=0, anchor="ma")
    dr.text((W // 2, 300), "FAX", font=font(SANS, 160), fill=0, anchor="ma")
    for n, s in enumerate([f"To: {CLINIC}", f"Fax: {phone(rng)}", "Pages: 2", "Subject: specialist referral"]):
        dr.text((250, 640 + n * 90), s, font=font(SANS, 44), fill=0)
    return img
