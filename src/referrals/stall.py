"""Why is a referral stuck? All reasons, and the main one: the first that staff would have to fix."""

from __future__ import annotations

from . import x12_271

MISSING = "missing or wrong information"
ENDED = "coverage inactive"
NO_ANSWER = "could not check coverage"
AUTH = "prior authorization likely"
READY = "ready to schedule"
ORDER = [MISSING, ENDED, NO_ANSWER, AUTH]


def classify(referral: dict, coverage: str | None) -> dict:
    """referral: a row of the referral table. coverage: the answer of x12_271.check, or None when nobody was asked."""
    because = {}
    details = [x.replace("_", " ") for x in (referral["missing_items"] or "").split(",") if x]
    if referral["wrong_codes"]:
        details.append(f"diagnosis code {referral['wrong_codes']} is not valid")
    if referral["npi_status"] in ("invalid", "not_found", "could_not_check"):
        details.append(f"referring NPI: {referral['npi_status'].replace('_', ' ')}")
    if details:
        because[MISSING] = ", ".join(details)
    if coverage == x12_271.INACTIVE:
        because[ENDED] = "the payer says so for the day of the referral"
    elif coverage == x12_271.UNKNOWN:
        because[NO_ANSWER] = "ask again; this says nothing about the patient's coverage"
    if referral["prior_auth"] == "likely":
        because[AUTH] = "confirm with the payer"
    reasons = [r for r in ORDER if r in because]
    return {"main": reasons[0] if reasons else READY, "reasons": reasons, "because": because,
            "coverage": coverage or "coverage not asked"}
