"""Read one packet: pages, OCR, rules, and (unless turned off) the vision model for what the rules left open."""

from __future__ import annotations

from dataclasses import dataclass

from . import ocr, pages, rules_reader, vision_reader
from .invent import FIELDS
from .rules_reader import Found


@dataclass
class Reading:
    fields: dict[str, Found]
    page: int                                       # which page the referral was on, from 1
    note: str = ""

    @property
    def values(self) -> dict:
        return {f: self.fields[f].value for f in FIELDS}


def read_packet(data: bytes, vision: bool = False) -> Reading:
    """The page with the most fields is the referral; fax cover sheets have none."""
    best = None
    for n, page in enumerate(pages.open_pages(data), 1):
        img = ocr.prepare(page)
        words = ocr.read(img)
        found = rules_reader.read_rules(img, words)
        rank = (sum(x.settled or x.value not in (None, False) for x in found.values()), len(words))
        if best is None or rank > best[0]:
            best = (rank, n, img, words, found)
    _, n, img, words, found = best
    if vision:
        try:
            return Reading(vision_reader.finish(img, words, found), n)
        except vision_reader.ModelDown:
            return Reading(found, n, "The vision model is not running: read with rules only.")
    return Reading(found, n)
