"""What the README says about the held-out run must be what the report says, and the app must follow the ship rule."""

import inspect
import json

from src.referrals.invent import DATA
from src.referrals.workflow import Desk

ROOT = DATA.parents[1]
REPORT = json.loads((ROOT / "results" / "referrals_heldout.json").read_text())
README = (ROOT / "README.md").read_text()


def test_readme_matches_the_report():
    for part, key in [("totals", "field_accuracy"), ("seen_layouts", "field_accuracy"),
                      ("unseen_layouts", "field_accuracy"), ("totals", "missing_recall"), ("totals", "missing_precision")]:
        rules, full = (f"{REPORT[part][n][key] * 100 + 1e-9:.1f}%" for n in ("rules", "full"))
        assert any(rules in line and full in line for line in README.splitlines() if line.startswith("|")), (part, key)


def test_the_default_reader_follows_the_ship_rule():
    default = inspect.signature(Desk.receive).parameters["vision"].default
    assert default == REPORT["ship_rule"]["full_system_ships"]


def test_readme_says_what_it_must():
    flat = " ".join(README.replace(">", " ").split())
    assert "All patients are invented" in flat and "the same author writes the test packets and the reader" in flat
