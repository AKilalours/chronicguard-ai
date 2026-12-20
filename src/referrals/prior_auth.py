"""Flag referrals that likely need prior authorization, from a small table (data/referrals/prior_auth_rules.csv).

Eight rules are the service categories CMS lists for hospital outpatient departments in Original Medicare:
https://www.cms.gov/data-research/monitoring-programs/medicare-fee-service-compliance-programs/prior-authorization-and-pre-claim-review-initiatives/prior-authorization-certain-hospital-outpatient-department-opd-services
(read 2026-12-19). Two are illustrative and say so. Payers set their own rules, so the answer is only ever "likely"
or "no rule matched". It never says that authorization is required, or that it is not.
"""

from __future__ import annotations

import csv
import re
from functools import lru_cache

from .invent import DATA

TABLE = DATA / "prior_auth_rules.csv"


@lru_cache(maxsize=1)
def rules() -> list[dict]:
    with open(TABLE, newline="") as f:
        return list(csv.DictReader(f))


def check(service: str | None) -> dict:
    for r in rules():
        if service and re.search(rf"\b(?:{r['words']})", service, re.I):
            if re.search(r"consult|evaluation", service, re.I):     # the visit before a procedure is not the procedure
                return {"result": "no rule matched", "rule": None, "basis": None, "source": None,
                        "say": f"This is a visit. If {r['rule'].lower()} follows, prior authorization is likely then. "
                               "Confirm with the payer."}
            return {"result": "likely", "rule": r["rule"], "basis": r["basis"], "source": r["source"],
                    "say": f"Prior authorization is likely ({r['rule'].lower()}). Confirm with the payer."}
    return {"result": "no rule matched", "rule": None, "basis": None, "source": None,
            "say": "No rule in the table matched. Confirm with the payer."}
