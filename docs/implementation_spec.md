# Implementation specification

For the person who would install this at a clinic. It says what exists, how it was tested, and what is still missing.
**All data here is invented or Synthea-generated.**

## 1. Goal and scope

Bring referrals, EHR data and claims together, protect them, and show why each referral is stuck.

**In scope:** referral reading and checks, data loading, data models, roles and masking, daily pipeline with alerts, reading eligibility
answers. **Out of scope:** sending anything, medical advice, scheduling, billing.

## 2. How the parts fit

```
fax packets ──> read ──> checks ──> a person confirms ──> referral ─┐
FHIR R4 bundles ────────────────────────────────────────────────────┤
claims CSV ─────────────────────────────────────────────────────────┼─> raw ─> staging ─> marts ─> one masked file per team and clinic
HL7 v2 ADT messages ────────────────────────────────────────────────┘    (checked before loading; dbt tests after)
X12 271 answers ──> active / inactive / could not check ──> why a referral is stuck
```

## 3. Inputs

| Input | Format | Loaded here | Source |
|---|---|---|---|
| Patients, visits, claims | FHIR R4 bundle per patient | 1,000 patients, 22,606 visits, 36,367 claims | Synthea 4.0.0 |
| Claim lines, coverage, payers | CSV | 236,624 lines, 36,838 coverage periods, 10 payers | Synthea 4.0.0 |
| Admissions and updates | HL7 v2 ADT | 7 messages | public MIT-licensed samples |
| Referrals | confirmed fields | 300 from fax packets, 600 simulated | made by this project |
| Eligibility answers | X12 271 | simulated, and one CMS sample | this project; CMS guide |

SSN, driver's licence and passport numbers are dropped at loading and never stored.

## 4. Data models

| Mart | One row is | Rows |
|---|---|---|
| `patient` | one EHR patient | 1,000 |
| `encounter` | one visit | 22,606 |
| `claim` | one claim; money from its own lines | 36,367 |
| `referral` | one referral, with or without an EHR patient | 900 |

79 dbt tests. Each was shown to fail on a bad row planted for it.

**Only new and changed rows are loaded.** A file that arrives again writes nothing, and an old file never overwrites a newer row. `claim` and
`encounter` are updated only where something changed. `patient` and `referral` are small and built in full each day.

## 5. Roles

| | analyst | ops | admin |
|---|---|---|---|
| Marts | masked, one clinic | masked, one clinic | full |
| Load log | no | yes | yes |
| Raw data, query log | no | no | yes |

The rules are in `src/warehouse/policy.yml`. A column that is not listed there stops the build. DuckDB has no users, so each team gets a file
per clinic, with only masked values and only that clinic's rows. The four clinics are invented. **At a clinic, the computer's accounts must decide who can open which file.** Every query is logged first, then run.

**Snowflake** ran as a 30-day trial demonstration of the same rules with real logins (see the README, "Data platform"). DuckDB stays the default.

## 6. Daily run

Every day at 06:00: receive, check, load, build and test, rebuild the role files. The first failure stops the run and writes an alert. A
named person can release an unusual row volume; nothing else can be waved through.

| Check | Stops the run when |
|---|---|
| Freshness | the delivery is incomplete or not from the expected day |
| Row volume | outside the range seen in the year before the first delivery; referrals only when empty |
| Sender's counts | a file holds other records than the sender stated in `MANIFEST.json` |
| Dates | records are from another day without the sender saying so, times are not stated as UTC, or visit hours look unusual |
| Schema drift | columns changed, or dates and amounts do not look right |
| Content | any dbt test fails |

## 7. Acceptance tests and results

| Requirement | Target | Result | Report |
|---|---|---|---|
| Nothing lost in loading | all counts equal | equal | `results/ingestion.json` |
| FHIR and claims CSV agree | 0 differences | 0, after one wrong assumption in the check was fixed | `results/ingestion.json` |
| Every dbt test can fail | 79 of 79 | 79 of 79 | `results/dbt_tests.json` |
| Analyst and ops see no real value | 0 in 252 tries on each of 8 files | 0 on the second run; **the first run failed** on a coincidence | `results/governance.json` |
| Analyst and ops see no other clinic | 0 in 39 tries on each of 8 files | 0 | `results/governance.json` |
| Incremental marts equal a full rebuild | 0 differences, and repeats add nothing | 0 in 41 steps; 12 repeats added 0 rows | `results/incremental.json` |
| Listed faults caught | 144 of 144 | **failed**, 143: shifted times were missed on one day | `results/monitoring.json` |
| False alarms | at most 2 in 91 days | 1 | `results/monitoring.json` |
| Main stuck reason right | 95% | 300 of 300, on data this project wrote itself | `results/stall_reasons.json` |
| Fuller fax reader replaces rules | more accurate and misses no more | **failed**, so it is off | `results/referrals_heldout.json` |

## 8. Known gaps

- **Fax reading is weak:** 50.6% of fields right, 13.3% on unseen forms.
- **Quiet data faults get through:** a referral lost before the sender counted was never noticed (0 of 6). Shifted times are noticed only
  if a record lands on another day. The visit-hours check caught nothing on this data.
- **Masking is not de-identification:** visit dates stay, and they hint at the birth date of young children.
- **The tests are friendlier than real life:** one author wrote the data and the software.
- Full X12 conformance is not claimed. The official guide was not used.

## 9. Steps for a real clinic

1. Walk through [the workflow](workflow_before_after.md) with the people who do it, and correct the "before" column.
2. Security and legal review, and agreements about patient data. This project makes no claim of HIPAA compliance ([safeguards](hipaa.md)).
3. Replace simulated arrivals with the clinic's real export. Ask the sender for record counts with each delivery. The lost-record check depends on them.
4. Use the clinic's own logins, and put each role's file where only that role can open it.
5. Run beside the current process with a person checking everything. Measure errors on the clinic's own forms before relying on it.
6. Set the alarm limits from the clinic's own days. Weekends and holidays will need their own.
7. Only then discuss a connection to insurers. There is no code here that sends anything.
