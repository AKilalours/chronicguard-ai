"""The 300 invented packets: fixed by hash, marked as invented, and split the way docs/decisions.md says."""

import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

import pytest

from src.referrals import generate
from src.referrals.invent import DATA, FIELDS, LAST, luhn_ok
from src.referrals.layouts import SEEN, UNSEEN
from src.referrals.pages import open_pages

# The strips cropped below hold only the banner. A fax streak can spoil one word of it for OCR, so any part counts.
BANNER_PART = re.compile(r"INVENTED|TEST DOC|DOCUMENT|NOT A REAL|REAL PATIENT")
MANIFEST = json.loads(generate.MANIFEST.read_text())


def answers(split):
    return json.loads((generate.PACKETS / f"{split}.answers.json").read_text())


def test_files_match_committed_hashes():
    assert len(MANIFEST) == 302                         # 300 packets and 2 answer files
    for name, h in MANIFEST.items():
        assert generate.sha((generate.PACKETS / name).read_bytes()) == h, name


@pytest.mark.parametrize("split", ["dev", "heldout"])
def test_answers_come_from_the_seed(split):
    assert generate.sha(generate.answers_bytes(split)) == MANIFEST[f"{split}.answers.json"]


def test_split_is_as_decided():
    dev, held = answers("dev"), answers("heldout")
    assert (len(dev), len(held)) == (200, 100)
    assert {r["layout"] for r in dev} == set(SEEN)
    assert sum(r["layout"] in UNSEEN for r in held) == 50
    assert not {r["practice"]["npi"] for r in dev} & {r["practice"]["npi"] for r in held}


@pytest.mark.parametrize("split", ["dev", "heldout"])
def test_answers_are_consistent(split):
    for r in answers(split):
        v = r["values"]
        assert list(sorted(v)) == sorted(FIELDS)
        assert r["missing"] == sorted(f for f in FIELDS if not v[f])
        assert v["patient_name"] is None or v["patient_name"].split()[1] in LAST       # invented surnames only
        if v["referring_npi"]:
            assert luhn_ok(v["referring_npi"]) != ("npi_check_digit" in r["planted"])


def test_practices_are_organizations_without_people():
    for p in json.loads((DATA / "practices.json").read_text()):
        assert set(p) == {"npi", "name", "city", "state", "specialty"} and luhn_ok(p["npi"])


def test_pdfs_open_from_many_threads():
    """PDFium is not thread safe: without the lock in open_pages this kills the whole process."""
    data = next((generate.PACKETS / "dev").glob("*.pdf")).read_bytes()
    with ThreadPoolExecutor(8) as pool:
        assert all(pages for pages in pool.map(open_pages, [data] * 24))


def banner_count(row_split):
    """How many pages of the packet carry a readable banner, top or bottom, and how many pages there are."""
    row, split = row_split
    pages = open_pages((generate.PACKETS / split / row["file"]).read_bytes())
    good = 0
    for page in pages:
        page = page.rotate(-row["look"]["turn"], expand=True).rotate(-row["look"]["skew"], fillcolor=255)
        w, h = page.size
        for box in ((250, 0, w - 250, 110), (250, h - 110, w - 250, h)):
            buf = BytesIO()
            crop = page.crop(box)
            crop.resize((crop.width * 2, crop.height * 2)).save(buf, "PNG")
            out = subprocess.run(["tesseract", "-", "-", "--psm", "11"], input=buf.getvalue(), capture_output=True,
                                 env={"OMP_THREAD_LIMIT": "1", "PATH": "/usr/bin:/usr/local/bin:/opt/homebrew/bin"})
            if BANNER_PART.search(out.stdout.decode()):
                good += 1
                break
    return row["packet_id"], good, len(pages)


def test_every_page_says_invented():
    jobs = [(r, s) for s in ("dev", "heldout") for r in answers(s)]
    with ThreadPoolExecutor(4) as pool:
        short = [x for x in pool.map(banner_count, jobs) if x[1] != x[2]]
    assert not short
