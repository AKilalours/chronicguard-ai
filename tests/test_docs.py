"""Every number in the project documents comes from a report file, or is on the short list of numbers that are not results."""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCS = ["customer_summary", "workflow_before_after", "implementation_spec", "demo_script"]
# not results: settings, standards, versions and layout
NOT_RESULTS = {"2": "limit of false alarms; HL7 v2; two roles", "3": "a fault number; days per fault", "4": "section", "6": "section",
               "95%": "target", "30": "days of the Snowflake trial", "271": "X12 form", "06:00": "schedule", "4.0.0": "Synthea version",
               "0:00": "demo", "0:15": "demo", "0:45": "demo", "1:10": "demo", "1:35": "demo", "1:50": "demo", "5": "section",
               "15": "seconds", "25": "seconds", "10": "seconds; payers", "1": "section", "8": "section", "9": "section", "7": "section"}


def report(name):
    return json.loads((ROOT / "results" / f"{name}.json").read_text())


@pytest.fixture(scope="module")
def results():
    fax, load, dbt, gov, mon, stall = (report(n) for n in (
        "referrals_heldout", "ingestion", "dbt_tests", "governance", "monitoring", "stall_reasons"))
    rules, rows = fax["totals"]["rules"], load["rows"]
    missing = rules["missing_counts"]
    caught = sum(int(v["all days"].split(" of ")[0]) for v in mon["caught"].values())
    assert rows == {**rows, **load["source_counts"]} and all(load["passed"].values())
    assert all(not any(p["differences"].values()) for p in load["parity"].values())
    teams = {k: v for k, v in gov["leaks"].items() if k != "admin"}
    assert len(teams) == gov["files_attacked"] == 8 and not any(teams.values()) and all(gov["passed"].values())
    assert not any(v for k, v in gov["other_clinic_rows_shown"].items() if k != "admin")
    values = gov["attempts_per_file"] - gov["attempts_for_other_clinics"]
    hard = {k: v["all days"] for k, v in mon["expected_to_be_missed_caught"].items()}
    assert hard["26 one referral lost before the sender counted"] == hard["27 times five hours early, sender's counts agree"] == "0 of 6"
    planted = 6 * len(mon["caught"])
    assert {k: v["all days"] for k, v in mon["caught"].items() if v["all days"] != "6 of 6"} == {"21 times five hours early": "5 of 6"}
    assert dbt["pass_on_clean_data"] == dbt["fail_on_planted_row"] == dbt["tests"]
    assert caught == planted - 1 and not mon["passed"]["every listed fault caught"] and not fax["ship_rule"]["full_system_ships"]
    assert stall["score"]["main_reason_right"] == stall["score"]["referrals"]
    marts = dbt["mart_rows"]
    assert (marts["patient"], marts["encounter"], marts["claim"]) == (rows["fhir_patient"], rows["fhir_encounter"], rows["fhir_claim"])
    inc = report("incremental")
    assert inc["steps"] == inc["steps_right"] and inc["rows_added_by_repeats"] == 0 and all(inc["passed"].values())
    numbers = {0, inc["steps"], inc["repeats"], rows["fhir_patient"], rows["fhir_encounter"], rows["fhir_claim"], rows["csv_claim_line"], rows["csv_coverage"],
               rows["csv_payer"], rows["adt_event"], rows["referral"], dbt["tests"], values, gov["attempts_for_other_clinics"], len(teams), caught, planted, mon["clean_days"], mon["false_alarms"],
               stall["score"]["referrals"], stall["counts"]["simulated (all 600)"]["referrals"],
               missing["correct"], missing["true"], missing["reported"], missing["reported"] - missing["correct"]}
    return {f"{n:,}" for n in numbers} | {f"{rules['field_accuracy']:.1%}", "13.3%"} | {str(n) for n in numbers}


def test_the_13_percent_is_the_report(results):
    """0.1325 shown with one decimal, rounded half up as in the README and the decision log."""
    assert report("referrals_heldout")["unseen_layouts"]["rules"]["field_accuracy"] == 0.1325


@pytest.mark.parametrize("doc", DOCS)
def test_numbers_come_from_reports(results, doc):
    text = (ROOT / "docs" / f"{doc}.md").read_text()
    text = re.sub(r"```.*?```|`[^`]*`|\]\([^)]*\)", " ", text, flags=re.S)
    found = set(re.findall(r"(?<![\w.])\d+(?:[:,.]\d+)*%?(?!\w)", text))
    assert found and not found - results - set(NOT_RESULTS), sorted(found - results - set(NOT_RESULTS))


def test_false_alarms_are_the_report():
    """"1" is also a section number, so the phrases are checked whole."""
    n = report("monitoring")["false_alarms"]
    for path, phrase in (("README.md", f"| {n} false alarm in 91 |"), ("docs/customer_summary.md", f"with {n} false alarm in 91 days"),
                         ("docs/implementation_spec.md", f"| at most 2 in 91 days | {n} |")):
        assert phrase in (ROOT / path).read_text(), path


@pytest.mark.parametrize("doc", DOCS)
def test_wording(doc):
    text = (ROOT / "docs" / f"{doc}.md").read_text()
    assert "\u2014" not in text and re.search(r"invented", text)
    assert not re.search(r"HIPAA[- ]compliant|hours saved|minutes saved|% faster", text)


def test_the_data_platform_section_is_the_reports():
    text = (ROOT / "README.md").read_text().split("### Data platform", 1)[1].split("\n### ", 1)[0]
    gov, first, inc = report("snowflake_governance"), report("snowflake_governance_first_run"), report("snowflake_incremental")
    for kind, row in (("unmasked value", "Unmasked values"), ("row of another clinic", "Rows of another clinic"), ("other role", "Switches")):
        line = next(x for x in text.splitlines() if x.startswith(f"| {row}"))
        for team in ("analyst", "ops"):
            assert gov["got_through"][team][kind] == 0 and f"**0** of {gov['tries'][team][kind]}" in line
        if kind != "other role":
            assert f"{gov['got_through']['admin'][kind]} of {gov['tries']['admin'][kind]}" in line
    assert all(gov["passed"].values()) and not all(first["passed"].values())
    assert f"on {gov['attached']['sensitive_columns']} view columns" in text and gov["attached"]["complete"]
    assert f"{inc['steps_good']} of {inc['steps']} steps" in text and f"{inc['repeated_deliveries']} repeated deliveries added 0 rows" in text
    assert all(inc["passed"].values()) and f"{report('dbt_tests')['tests']} dbt tests" in text
    assert "30-day" in text and "DuckDB is the default and always works" in text
