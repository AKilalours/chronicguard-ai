"""Simulated payer answers and stuck reasons for the 25 committed patients."""

from src.referrals import score_stall, x12_271


def test_stuck_reasons_on_the_sample(landed):
    rows = score_stall.cases(landed)
    s = score_stall.score(rows)
    assert s["referrals"] == 600 and s["main_reason_right"] >= 570 and s["unusable_answers_called_inactive"] == 0, s["wrong"]
    assert {r["coverage_truth"] for r in rows} == {None, x12_271.ACTIVE, x12_271.INACTIVE, x12_271.UNKNOWN}


def test_answers_name_no_real_insurer_and_are_marked_as_tests(landed):
    from src.referrals import simulate_271
    from src.warehouse import referral_feed
    payers = {r["payer_id"]: r["payer_name"] for r in score_stall.landed(landed, "csv_payer")}
    cover = [r | {"payer_name": payers[r["payer_id"]]} for r in score_stall.landed(landed, "csv_coverage")]
    planted = {}
    rows = referral_feed.simulated({r["patient_id"]: r for r in score_stall.landed(landed, "fhir_patient")}, cover, planted=planted)
    texts = [s["text"] for r in rows for s in [simulate_271.scenario(r, planted[r["referral_id"]]["cover"], True)] if s]
    assert len(texts) > 400
    for t in texts:
        assert "SIMULATED PAYER" in t and t.split(t[3])[15] == "T"
        assert not any(p.upper() in t.upper() for p in payers.values() if p != "NO_INSURANCE")
