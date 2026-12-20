"""The daily pipeline: every planted fault stops it, alerts hold no data values, and analysts keep the last good day.

The 25 committed patients are too few for a daily volume check, so deliveries here are made bigger first.
"""

import csv
import json
from datetime import date

import pytest
import yaml

from src.warehouse import arrivals, faults, monitor
from src.warehouse.arrivals import DAYS, Arrivals
from src.warehouse.landing import TABLES
from src.warehouse.load import DuckWarehouse
from src.warehouse.pipeline import Pipeline, alert

DAY = date(2026, 10, 20)


@pytest.fixture(scope="module")
def busy(landed, tmp_path_factory):
    """Ten visits a day with a claim and two lines each, for Sept and Oct 2026, copied from real sample rows."""
    out = tmp_path_factory.mktemp("busy")
    rows = {t: list(csv.DictReader(open(landed / f"{t}.csv", newline=""))) for t in TABLES}
    visits = {r["encounter_id"]: r for r in rows["fhir_encounter"]}
    claim = next(r for r in rows["fhir_claim"] if r["claim_type"] == "professional" and r["payer"] != "NO_INSURANCE")
    other = next(r for r in rows["csv_claim"] if r["claim_id"] == claim["claim_id"])
    lines = [r for r in rows["csv_claim_line"] if r["claim_id"] == claim["claim_id"]]
    assert any(r["method"] == "ECHECK" for r in lines)
    for d in DAYS[:60]:
        for i in range(10):
            at, new = f"{d} 15:{i:02d}:00", f"{d}-{i}"
            rows["fhir_encounter"].append(visits[claim["encounter_id"]] | {"encounter_id": f"e{new}", "started_at": at, "ended_at": at})
            rows["fhir_claim"].append(claim | {"claim_id": f"c{new}", "encounter_id": f"e{new}", "billed_from": at})
            rows["csv_claim"].append(other | {"claim_id": f"c{new}", "encounter_id": f"e{new}", "service_at": at})
            rows["csv_claim_line"] += [r | {"line_id": f"l{new}-{n}", "claim_id": f"c{new}", "line_at": at} for n, r in enumerate(lines)]
    for t, (columns, _) in TABLES.items():
        with open(out / f"{t}.csv", "w", newline="") as f:
            w = csv.DictWriter(f, columns)
            w.writeheader()
            w.writerows(rows[t])
    (out / "READY").write_text("complete\n")
    return Arrivals(out)


@pytest.fixture(scope="module")
def healthy(busy, tmp_path_factory):
    p = Pipeline(tmp_path_factory.mktemp("healthy"), busy)
    p.start(DAY)
    return p


def findings(p, name, folder):
    p.arrivals.delivery(DAY, folder)
    faults.ALL[name](folder, DAY, p.arrivals)
    p.inspect(folder, DAY)


BEFORE_LOADING = {"1 ": "freshness", "2 ": "freshness", "3 ": "row volume", "4 ": "row volume", "5 ": "row volume", "6 ": "row volume",
                  "7 ": "schema drift", "8 ": "schema drift", "9 ": "schema drift", "10 ": "schema drift", "11 ": "schema drift",
                  "12 ": "schema drift", "19 ": "sender's counts", "20 ": "sender's counts", "22 ": "sender's counts", "23 ": "sender's counts"}


@pytest.mark.parametrize("number,check", BEFORE_LOADING.items())
def test_fault_is_stopped_before_loading(healthy, tmp_path, number, check):
    name = next(n for n in faults.ALL if n.startswith(number))
    with pytest.raises(monitor.CheckFailed) as e:
        findings(healthy, name, tmp_path)
    assert check in {f["check"] for f in e.value.findings}


def test_a_clean_day_passes_the_checks(healthy, tmp_path):
    healthy.inspect(healthy.arrivals.delivery(DAY, tmp_path), DAY)


def test_a_whole_run_then_a_bad_day(busy, tmp_path):
    p = Pipeline(tmp_path, busy)
    p.start(DAYS[0])
    assert p.next_day() == DAYS[0] and p.run(DAYS[0]) is None and p.next_day() == DAYS[1]
    good = (tmp_path / "roles" / "analyst.duckdb").read_bytes()
    a = p.run(DAYS[1], faults.ALL["17 insurer payments zero"])
    assert a["step"] == "dbt models and tests" and "claim_money_adds_up" in {f["table"] for f in a["findings"]}
    assert (tmp_path / "roles" / "analyst.duckdb").read_bytes() == good
    log = [json.loads(x) for x in (tmp_path / "alerts.log").read_text().splitlines()]
    assert log == [a] and "its tests failed" in (tmp_path / "issue_drafts" / f"{DAYS[1]}.md").read_text()


def test_alerts_never_repeat_data(tmp_path):
    """An unexpected error can quote a value, for example a name that is not a number."""
    a = alert(tmp_path, "load", DAY, RuntimeError("Could not convert string 'Ambrose Gerhold' to INT32"))
    text = (tmp_path / "alerts.log").read_text() + (tmp_path / "issue_drafts" / f"{DAY}.md").read_text()
    assert "Gerhold" not in text and a["findings"][0]["what"] == "RuntimeError"


def test_a_lost_feed_is_seen_even_when_the_others_are_fine(healthy, tmp_path):
    folder = healthy.arrivals.delivery(DAY, tmp_path)
    faults.write(folder, "csv_claim_line", [])
    with pytest.raises(monitor.CheckFailed, match="csv_claim_line: 0 rows"):
        healthy.inspect(folder, DAY)


def test_a_person_can_release_an_unusual_volume_and_nothing_else(healthy, tmp_path):
    folder = healthy.arrivals.delivery(DAY, tmp_path)
    faults.before_counting(faults.ALL["5 claim lines cut to 10%"])(folder, DAY, healthy.arrivals)     # the sender really sent few
    with pytest.raises(monitor.CheckFailed):
        healthy.inspect(folder, DAY)
    healthy.inspect(folder, DAY, "A. Lee")
    assert json.loads((healthy.home / "alerts.log").read_text().splitlines()[-1])["by"] == "A. Lee"
    with pytest.raises(ValueError, match="name"):
        healthy.inspect(folder, DAY, " ")
    faults.ALL["7 column renamed"](folder, DAY, healthy.arrivals)
    with pytest.raises(monitor.CheckFailed, match="schema drift"):
        healthy.inspect(folder, DAY, "A. Lee")


def test_volume_limits_come_only_from_days_before_the_first_delivery():
    from src.warehouse import volume_limits
    saved = json.loads(monitor.LIMITS.read_text())
    assert saved["learned_from"] == [str(volume_limits.START), str(volume_limits.END)] and volume_limits.END < DAYS[0]
    assert saved["limits"]["referral"] is None and set(saved["limits"]) == set(monitor.VOLUME)


def test_ratios_look_only_at_the_28_days_before():
    from src.warehouse.volume_limits import ratios
    days = [f"2026-01-{d:02d}" for d in range(1, 29) for _ in range(10)] + ["2026-01-29"] * 5 + ["2026-01-30"] * 30
    assert ratios(days, date(2026, 1, 29), date(2026, 1, 30)) == [0.5, 3.0]


def test_an_empty_referral_day_alarms_and_a_small_one_does_not(healthy, tmp_path, monkeypatch):
    monkeypatch.setattr(monitor, "past_volumes", lambda wh, t, day: [20] * 28)
    monkeypatch.setattr(monitor, "VOLUME", {"referral": "received_on"})
    folder = healthy.arrivals.delivery(DAY, tmp_path)
    rows = faults.read(folder, "referral")
    faults.write(folder, "referral", rows[:1])
    assert rows and not monitor.volume(folder, DAY, None)
    faults.write(folder, "referral", [])
    assert [f["table"] for f in monitor.volume(folder, DAY, None)] == ["referral"]


@pytest.mark.parametrize("text", [None, "{}", "not json", '{"day": "2026-10-20", "time_zone": "UTC", "tables": {}}'])
def test_no_manifest_no_load(healthy, tmp_path, text):
    folder = healthy.arrivals.delivery(DAY, tmp_path)
    (folder / "MANIFEST.json").unlink()
    if text:
        (folder / "MANIFEST.json").write_text(text)
    with pytest.raises(monitor.CheckFailed, match="missing or cannot be read"):
        healthy.inspect(folder, DAY)


def test_one_record_swapped_for_another_is_seen(healthy, tmp_path):
    folder = healthy.arrivals.delivery(DAY, tmp_path)
    rows = faults.read(folder, "referral")
    faults.write(folder, "referral", [rows[0] | {"referral_id": "other"}, *rows[1:]])
    with pytest.raises(monitor.CheckFailed, match="not the ones sent"):
        healthy.inspect(folder, DAY)


def test_manifest_must_be_for_this_day_and_in_utc(healthy, tmp_path):
    folder = healthy.arrivals.delivery(DAY, tmp_path)
    m = json.loads((folder / "MANIFEST.json").read_text())
    (folder / "MANIFEST.json").write_text(json.dumps(m | {"day": "2026-10-19", "time_zone": "EST"}))
    what = " ".join(f["what"] for f in monitor.sender_counts(folder, DAY))
    assert "another day" in what and "UTC" in what


def test_records_from_another_day_must_be_stated(healthy, tmp_path):
    folder = healthy.arrivals.delivery(DAY, tmp_path)
    rows = faults.read(folder, "fhir_encounter")
    rows[0]["started_at"] = "2026-10-18 10:00:00"
    faults.write(folder, "fhir_encounter", rows)
    assert [f["check"] for f in monitor.sender_counts(folder, DAY)] == ["dates"]
    arrivals.manifest(folder, DAY)                          # now the sender says so: a late record
    assert not monitor.sender_counts(folder, DAY)


def test_the_manifest_holds_no_patient_values(healthy, tmp_path):
    folder = healthy.arrivals.delivery(DAY, tmp_path)
    text = (folder / "MANIFEST.json").read_text()
    assert not any(r[c] in text for r in faults.read(folder, "fhir_patient") for c in ("patient_id", "last_name", "birth_date"))


def test_visit_hours_can_be_noticed_when_a_clinic_has_opening_hours():
    from collections import Counter
    past = Counter({h: 40 for h in range(13, 21)})
    assert monitor.hour_fit([13, 14, 18, 19], past) > -2.5 > monitor.hour_fit([8, 9, 13, 14], past)


def test_slices_cover_everything_once(busy, tmp_path):
    """History plus the 91 deliveries is the full data, sent once, except 63 fax packets dated after the EHR data ends."""
    wh = DuckWarehouse(":memory:")
    from src.warehouse.load import load
    load(wh, busy.history(DAYS[0], tmp_path))
    sizes = dict.fromkeys(TABLES, 0)
    for d in DAYS:
        for t, days in busy.day.items():
            sizes[t] += days.count(d.isoformat())
    for t in busy.day:
        assert wh.run(f"SELECT count(*) FROM raw.{t}")[0][0] + sizes[t] == len(busy.rows[t]) - (63 if t == "referral" else 0), t
    wh.close()


def test_calendar_days_go_round():
    assert arrivals.slice_for(date(2026, 12, 20)) == DAYS[0]
    assert arrivals.slice_for(date(2027, 3, 21)) == DAYS[0] and arrivals.slice_for(date(2027, 3, 20)) == DAYS[-1]


def test_the_daily_action_can_only_read():
    text = (arrivals.LANDING.parents[2] / ".github" / "workflows" / "daily.yml").read_text()
    flow = yaml.safe_load(text)
    assert flow["permissions"] == {"contents": "read"}
    assert not any(w in text for w in ("git push", "git commit", "gh issue", "gh pr", "secrets.", "SNOWFLAKE"))


# ---- Dagster
def test_the_dagster_job_alerts_when_a_step_fails(busy, tmp_path, monkeypatch):
    dagster = pytest.importorskip("dagster")
    from src.warehouse import pipeline, schedule
    monkeypatch.setenv("CHRONICGUARD_PIPELINE", str(tmp_path))
    monkeypatch.setattr(pipeline, "Arrivals", lambda: busy)
    with dagster.DagsterInstance.ephemeral() as instance:
        go = lambda fault: schedule.daily.execute_in_process(                                        # noqa: E731
            {"ops": {"receive": {"config": {"day": "2026-10-20", "fault": fault}}}}, instance=instance, raise_on_error=False)
        assert go(0).success and not (tmp_path / "alerts.log").exists()
        assert not go(3).success
    a = json.loads((tmp_path / "alerts.log").read_text())
    assert a["step"] == "check delivery" and a["day"] == "2026-10-20"
    assert schedule.every_morning.cron_schedule == "0 6 * * *"
