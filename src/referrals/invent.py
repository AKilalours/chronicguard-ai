"""Invented patients, payers and referral contents. Nothing here describes a real person or a real insurer.

Surnames are made up so that no packet reads like a record about somebody. Payers do not exist. Practices are real
organizations from the public NPI registry (data/referrals/practices.json), used only as names and numbers.
"""

from __future__ import annotations

import json
import os
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "data" / "referrals"



def caching() -> bool:
    """Reading results are kept on disk, unencrypted, only for measurement and tests on the invented packets.
    The review app never turns this on."""
    return os.environ.get("REFERRALS_CACHE") == "1"


FIELDS = ["patient_name", "patient_dob", "referring_npi", "diagnosis_codes",
          "requested_service", "insurance_id", "payer", "signature_present"]

FIRST = ("Ada Bram Cleo Dov Elka Finn Greta Hugo Iris Jonas Kaia Lars Mina Nils Opal Pia Quinn Rafe Saskia Tobin "
         "Una Viggo Wren Xenia Yara Zeke Anouk Basil Coral Dario Edda Felix Gwen Hattie Ivo Juno Kit Leona Magnus "
         "Nell Otto Petra Remy Silas Thea Ursa Vera Willa Yusuf Zora").split()
LAST = ("Fauxley Placeholt Quillmarsh Vexwater Brindlecroft Mockridge Thistlevane Ombershaw Larkspindle Nettlewick "
        "Dunmarrow Feathergale Glimmerton Hollowbeck Inkwhistle Juniperson Kettlemoor Lanternby Mosswhittle "
        "Nightingstow Oakenfable Pebblethorn Quagford Rushmallow Saltwhistle Tumbledown Umberleigh Velvetoak "
        "Wickerstrand Yarrowgate Zephyrdale Applegarthen Bramblewit Cinderhollow Drizzlecombe Eldermoth "
        "Foxgloveson Gossamere Hazelrook Ivorymeade").split()

# name on the form, id used in the 270, member id pattern (# digit, @ letter)
PAYERS = [("Harborline Health Plan", "ZZHARBOR", "HBL#########"),
          ("Northfern Mutual", "ZZNORTHF", "NF@#######"),
          ("Bluequarry Insurance", "ZZBLUEQU", "@@@########"),
          ("Summit Vale Health", "ZZSUMMIT", "#########-##"),
          ("Pinecrest Family Plan", "ZZPINECR", "PC-####-####"),
          ("Tidewell Care", "ZZTIDEWE", "TW##########")]

SERVICES = [("Cardiology consultation", ["I10", "I48.91", "I20.9", "R07.89", "R94.31"]),
            ("Echocardiogram", ["I48.91", "I10", "R07.9"]),
            ("MRI of the lumbar spine", ["M54.16", "M54.50", "G89.29"]),
            ("MRI of the right knee", ["M17.11", "M25.561"]),
            ("CT scan of the abdomen", ["N20.0", "R31.9", "K21.9"]),
            ("Physical therapy evaluation", ["M54.50", "M75.01", "M25.561"]),
            ("Overnight sleep study", ["G47.33", "E66.01", "I10"]),
            ("Botulinum toxin injections", ["G43.709"]),
            ("Upper eyelid blepharoplasty", ["H02.831"]),
            ("Vein ablation of the left leg", ["I83.812", "I87.2"]),
            ("Rhinoplasty evaluation", ["J34.2"]),
            ("Lumbar facet joint injection", ["M47.816", "G89.29", "M54.50"]),
            ("Cervical fusion consultation", ["M50.122", "M48.02", "M47.22"]),
            ("Spinal neurostimulator implant", ["G89.29", "M54.16"]),
            ("Panniculectomy consultation", ["M79.3", "E66.01"]),
            ("Endocrinology consultation", ["E11.65", "E11.9", "E03.9", "E05.00"]),
            ("Nephrology consultation", ["N18.31", "I10", "E11.9"]),
            ("Gastroenterology consultation", ["K21.9", "K75.81", "R13.10"]),
            ("Screening colonoscopy", ["Z12.11"]),
            ("Dermatology consultation", ["L40.9", "L98.9"]),
            ("Neurology consultation", ["G43.709", "R56.9", "R42"]),
            ("Cataract surgery evaluation", ["H25.11"]),
            ("Pulmonary function test", ["J45.20", "J45.909"]),
            ("Hearing evaluation", ["H93.13", "R42"]),
            ("Hematology consultation", ["D64.9"]),
            ("Orthopedic surgery consultation", ["M17.11", "M75.101", "G56.01"])]

# Codes a practice might really write that the FY2027 list does not accept: too short, retired, or not a code.
BAD_CODES = ["E11", "M54.5", "I10.5", "N18.3", "Z99.999", "G43.7", "M17.19"]


@dataclass
class Packet:
    packet_id: str
    layout: str
    values: dict                                   # what the page says; None when missing
    missing_how: dict = field(default_factory=dict)  # field -> absent | blank | filler
    planted: list = field(default_factory=list)      # npi_check_digit | npi_not_registered | bad_code
    practice: dict = field(default_factory=dict)
    referral_date: str = ""
    look: dict = field(default_factory=dict)


def luhn_ok(npi: str) -> bool:
    """NPI check digit: the Luhn sum over the number with the prefix 80840."""
    if len(npi) != 10 or not npi.isdigit():
        return False
    total = 0
    for i, c in enumerate(reversed("80840" + npi)):
        n = int(c) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def _member_id(pattern: str, rng: random.Random) -> str:
    return "".join(rng.choice("0123456789") if c == "#" else rng.choice("ABCDEFGHJKMNPRTUVWXY") if c == "@" else c
                   for c in pattern)


def make(packet_id: str, layout: str, practices: list[dict], rng: random.Random) -> Packet:
    practice = rng.choice(practices)
    service, codes = rng.choice(SERVICES)
    payer, _, pattern = rng.choice(PAYERS)
    born = date(1936, 1, 1) + timedelta(days=rng.randrange(365 * 70))
    sent = date(2026, 10, 5) + timedelta(days=rng.randrange(70))
    values = {"patient_name": f"{rng.choice(FIRST)} {rng.choice(LAST)}", "patient_dob": born.isoformat(),
              "referring_npi": practice["npi"], "requested_service": service,
              "diagnosis_codes": rng.sample(codes, rng.randint(1, min(3, len(codes)))),
              "insurance_id": _member_id(pattern, rng), "payer": payer, "signature_present": True}
    p = Packet(packet_id, layout, values, practice=practice, referral_date=sent.isoformat())

    roll = rng.random()
    if roll < 0.06:                                     # one wrong digit: the check digit no longer fits
        n = list(practice["npi"])
        i = rng.randrange(2, 10)
        n[i] = str((int(n[i]) + rng.randint(1, 9)) % 10)
        values["referring_npi"] = "".join(n)
        p.planted.append("npi_check_digit")
    elif roll < 0.10:                                   # well formed, but nobody has it
        values["referring_npi"] = rng.choice(["1999999984", "1999999976", "1999999968", "1999999950"])
        p.planted.append("npi_not_registered")
    if rng.random() < 0.10:
        values["diagnosis_codes"][0] = rng.choice(BAD_CODES)
        p.planted.append("bad_code")

    if rng.random() < 0.48:
        for f in rng.sample(FIELDS, rng.choices([1, 2, 3], [60, 30, 10])[0]):
            values[f] = False if f == "signature_present" else None
            p.missing_how[f] = rng.choices(["absent", "blank", "filler"], [35, 45, 20])[0]
    if values["referring_npi"] is None:                 # an error that is not on the page is not planted
        p.planted = [x for x in p.planted if not x.startswith("npi")]
    if values["diagnosis_codes"] is None:
        p.planted = [x for x in p.planted if x != "bad_code"]
    return p


def practices(split: str) -> list[dict]:
    """60 practices for development, the other 40 for the held-out set."""
    rows = json.loads((DATA / "practices.json").read_text())
    random.Random(7).shuffle(rows)
    return rows[:60] if split == "dev" else rows[60:]
