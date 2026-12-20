# Decisions

Each entry is written before the thing it decides is built or measured. Results are added under the entry
afterwards, as measured, including losses.

## 1. Referral intake: what is built and how it is scored (written 2026-12-19, before any reader exists)

**The job.** A specialist's office receives a referral by fax. The system reads it, checks it, lists what is
missing and drafts the next step. A person decides. Nothing is ever sent.

**Example.** A rotated fax asks for a cardiology consultation, with a valid NPI and code I10, and no signature. The
system proposes "ask the practice for a signature". It builds no 270, because the referral is incomplete.

### Data
- **No real patient data.** Patients, payers, member IDs and signers are invented. Every page is printed with
  "INVENTED TEST DOCUMENT".
- **Referring NPIs are real organization NPIs** from the public registry, never individuals: a made-up referral
  naming a real doctor would be a false record about a real person. The practices have no part in this project.
- **Diagnosis codes** come from the CMS ICD-10-CM list for fiscal year 2027 (in force 2026-10-01 to 2027-03-31).
- **Requested services are plain words.** CPT codes are licensed by the AMA and are not used.
- **300 packets:** 200 for development, 100 held out. There are 12 layouts. Layouts A to H appear in both sets.
  Layouts I to L appear only in the held-out set, with their own label wording. Held-out: 50 packets from A to H,
  50 from I to L. The practices in the two sets do not overlap.
- File hashes of all 300 packets and their answers are committed before any reader is written.

### Fields (8 per packet)
Patient name, patient date of birth, referring NPI, diagnosis codes (as a set), requested service, insurance member
ID, payer, signature present. Date of birth and payer were added to the original list because an eligibility
request needs them.

### What is compared
- **Baseline (rules only):** Tesseract text plus label rules, and an ink check for the signature.
- **Full system:** the same text, rules and ink check, plus a free vision model running on the laptop, asked only
  about fields the rules could not settle.
- Both get the same page rotation fix, so the comparison is about reading, not page turning.
- Rules are written from development layouts only. Label wording from I to L is not added to them.

### Scores (measured once on the 100 held-out packets)
- **Field accuracy (primary):** share of the 800 fields that are exactly right after normalizing case, spacing,
  punctuation, date format and name order. A blank field is right only if the system says it is blank; inventing
  a value is an error. Also reported per field, and for seen and unseen layouts separately.
- **Missing items:** an item is missing when the page does not carry it (label absent, left blank, or a filler such
  as "pending"). "Signature on file" in type is a missing signature. Precision and recall over all 800 items.
- **Intervals:** 95%, bootstrap over packets (10,000 resamples, seed 0); differences are paired by packet.

### The ship rule
The full system ships as the default reader only if (1) the 95% interval of its field accuracy gain over the
baseline lies above zero, **and** (2) its missing-item recall is not lower than the baseline's. Otherwise the
baseline is the default, and the result is reported as it is.

### Stated now
- **Main limit:** the same author writes the packets and the reader. Scores will probably be better than on real
  faxes. Unseen layouts reduce this, they do not remove it.
- The held-out layouts were looked at once, while drawing them, to check that they print correctly. That was
  before any reader existed. They are not opened again before scoring.
- 100 packets give intervals a few points wide.
- The scorer refuses to run on the held-out set a second time.

## 2. The two readers (written 2026-12-19, settings chosen on development packets only)

- **OCR:** Tesseract, page enlarged twice with a light blur. On 80 development packets this found 86.5% of the
  values, against 82.1% at scanned size with a median filter.
- **Rules:** a value is settled when its label is known, its own check passes (check digit, real date, listed code) and
  OCR confidence is 80 or more. On development packets 50 of 98 values under 80 were wrong, against 7 of 576 above.
- **Vision model:** `qwen2.5vl:7b` through Ollama, on the same computer, page 1,008 pixels wide, temperature 0. Setup:
  `ollama pull qwen2.5vl:7b`. It is asked only about unsettled fields.
- **Made-up answers.** Asked for a field that was missing, the model gave the clinic's name as the service, the clinic's
  NPI as the member number and the member number as the payer. So its answer is used only if the field's check accepts
  it, the page's OCR text shows something close to it, and it is not already the value of another field.
- **An unsure field is never treated as fact.** In the app it goes to a person before any other step is proposed.

## 3. Prior authorization and the 270 file (written 2026-12-19)

- **Prior authorization is only ever "likely".** Payers set their own rules. Eight table rows are the categories CMS
  lists for hospital outpatient departments; two (advanced imaging, sleep studies) are illustrative and marked so.
- **A visit is not the procedure.** "Rhinoplasty evaluation" matches no rule, and the text says authorization is
  likely if the operation follows.
- **The asker in the 270 is the receiving clinic,** because it treats the patient. It uses 1234567893, the example NPI
  from CMS documents.
- **Structure follows the sample in the public CMS HETS 270/271 companion guide** (v14.0, appendix A). The official X12
  guide is paid and was not used, so full conformance is not claimed.
- **Service type 30** (general coverage) is always asked. A narrower type would need a mapping we cannot source.

## 4. Approval, records and the log (written 2026-12-19)

- **SQLite, not a server.** This repository had no database. The rules that matter (no file without a person's approval,
  decisions final, log append-only) are triggers, so the app cannot skip them. SQLite has no user accounts, so someone
  with the file itself could remove them; the hash chain in the log is there to show it.
- **Audit lines hold reference numbers and field names, never patient values.** Otherwise the retention purge could not
  work, because the log cannot be edited.
- **No upload on the review page.** It is the simplest way to keep a real patient's document out.
- **The page reads with rules only.** It marks what it is unsure of and a person compares it with the page. Which
  reader becomes the default is decided by the ship rule in entry 1.

## 5. The held-out measurement (frozen 2026-12-19 at commit a2ed260, before any held-out packet was read)

Both readers are frozen at commit a2ed260. No held-out packet has been read by either of them. The scores, intervals and ship
rule are the ones in entry 1.

Development results at this point: rules alone 87.3% of fields on all 200 packets. The full system was tried on the first 36
packets that the rules could not finish: 96.2% of fields against 74.3% for rules on the same packets. Those packets were
used to choose settings, so these numbers flatter both readers.

**Expected:** rules fall sharply on layouts I to L, because their label wording was never added. The full system should
lose less. It may lose on missing items: anything the rules cannot find they call missing, so their recall is close to
100% by construction, and a single made-up value puts the full system below it.

### Result (measured once, 2026-12-19, `results/referrals_heldout.json`)

**The full system does not ship. Rules only stays the default.** It reads far more fields correctly, but it misses more
missing items than the baseline, and the rule in entry 1 needs both.

| 100 held-out packets | Rules only | Full system | Difference (95% interval) |
|---|---|---|---|
| Fields right, of 800 | 50.6% (42.8 to 58.6) | **88.1%** (85.5 to 90.6) | +37.5 points (+31.1 to +43.9): passes |
| Missing items found, of 83 (recall) | **80, 96.4%** (91.8 to 100) | 76, 91.6% (85.4 to 97.0) | -4.8 points (-9.6 to -1.1): **fails** |
| Reported missing that really were (precision) | 18.3% (80 of 436) | 58.0% (76 of 131) | +39.7 points (+33.4 to +45.7) |
| Fields right, 50 packets in seen layouts | 88.0% | 96.5% | |
| Fields right, 50 packets in unseen layouts | 13.3% | 79.8% | |

| Field | Rules only | Full system |
|---|---|---|
| Patient name | 52% | 88% |
| Date of birth | 53% | 93% |
| Referring NPI | 48% | 80% |
| Diagnosis codes | 43% | 93% |
| Requested service | 43% | 98% |
| Insurance member ID | 48% | 84% |
| Payer | 59% | 99% |
| Signature present | 59% | 70% |

**What went wrong in the full system** (95 wrong fields of 800):
- **Signatures, 30 errors.** 29 signed pages were called unsigned, all in unseen layouts.
- **Made-up values, 7.** Three are shared with the rules. The other four cost it the ship rule: three times the
  letter's own date was given as the birth date, once the practice's name was given as the payer.
- **NPI in one-digit boxes (layout K), 11 left blank.**
- **Label text taken as the patient's name (layout J), 9.** The rules knew the word "patient" and accepted the rest of
  the label as a name, so the model was never asked.
- **Payer and member ID run together (layout L), 8.**

**How to read this.** The rules' recall is high because they call anything they cannot find missing: they reported 436
missing items when there were 83. Entry 5 expected this before the run. That makes the recall condition a hard one, but
it was set in advance, so it stands. The problems above have plausible fixes. They are not applied here, because these
100 packets have now been seen: a fixed reader needs a new held-out set and a new entry.

**In use:** the review page reads with rules only, marks what it is unsure of, and a person compares it with the page.
On unfamiliar forms that means the person types most fields. Reading took 2.5 s per packet with rules (median); the model
added 24.8 s on the 87 packets that needed it, on one laptop.

## 6. EHR and claims ingestion (written 2026-12-19, before the 1,000-patient data was read)

**The job.** Load records from three kinds of source a clinic has (FHIR R4 bundles, claims CSV, HL7 v2 ADT messages) plus
the referrals into one warehouse, so each record is there once and nothing is lost or changed on the way.

**Example.** A claim is in the FHIR bundle and in the claims CSV. Both must land with the same ID, patient, encounter and
date. Loading the same files again tomorrow must not make a second copy.

### Data
- **Synthea 4.0.0** (Apache 2.0, checksum pinned): 1,000 living patients, New York, fixed seeds, reference date 2026-12-01,
  3 years of history. All invented by the generator. Too large to commit; a sample of 25 patients is.
- **ADT:** seven public test messages from the MIT-licensed microsoft/FHIR-Converter repository, at a pinned commit.
  Their patients are not Synthea's and are loaded as "no EHR match".
- **Referrals:** the 300 invented packets, with the values a person would confirm from the page. Their patients are not
  Synthea's either: "no EHR match". Plus 600 simulated referrals for Synthea patients, run through the same checks.
- **Dropped at load, never stored:** SSN, driver's licence, passport, phone, maiden name, birth place, coordinates.

### Warehouse
**DuckDB is the default and the only one CI uses.** SQL is kept to what Snowflake also accepts. Snowflake's trial needs no
card but ends after 30 days, so it is a demonstration (PR C), not something the project depends on.

### Pass rule (the 1,000 patients are read once; a 20-patient trial run was used to write the code)
1. **Nothing lost:** for patients, encounters, claims, claim lines, coverage periods and ADT events, rows in the warehouse
   equal records in the source files, counted by separate code.
2. **Two sources agree:** patients, encounters and claims in FHIR and in CSV have the same IDs, and the same birth date,
   sex, start and end time, patient, encounter and payer. Target: 100%. Any difference is listed, not hidden.
3. **Loading twice changes nothing:** same row counts and same content hash.
4. **No dropped identifier is in the warehouse:** every SSN, licence and passport number in the source is searched for in
   every text column.

A failed line is reported as failed. If the cause is in the loader it is fixed and both results are shown.

**Added after the 20-patient trial, before the 1,000:** for an uninsured patient the FHIR claim names the payer
`NO_INSURANCE` and the claims CSV gives payer `0`. They mean the same and count as equal. No other mapping is made.

### Result (2026-12-19, 1,000 patients)

**The measured run failed line 2; lines 1, 3 and 4 passed** (`results/ingestion_first_run.json`). 3,706 of 36,049 claims had
different payers. Every one was `NO_INSURANCE` in FHIR and an *empty* payer in the CSV. The note above says the CSV gives
`0`. That was an assumption, not checked before the run: the file leaves the cell empty. The fault was in the check's
mapping. The loader had stored both values correctly.

With the mapping corrected to "empty", and nothing else changed, the second run passed all four
(`results/ingestion_second_run.json`).

**Then the data itself was replaced.** The generator had only its reference date fixed, not its end date, so it made visits
up to the hour it ran (2026-12-20). The same seed on another day would give other patients' histories. The end date and the
time zone are now fixed too, the 1,000 patients were made again, and the unchanged check was run on them
(`results/ingestion.json`). These are the numbers used everywhere from here on:

| Check | Result |
|---|---|
| Nothing lost | 1,000 patients, 22,606 encounters, 36,367 claims (in both sources), 236,624 claim lines, 36,838 coverage periods, 7 ADT events: all equal to the source |
| FHIR and CSV agree | same IDs; 0 differences in birth date, sex, times, visit type, patient, encounter, payer |
| Loaded twice | 0 new rows, same content hash |
| Dropped identifiers | 0 of 1,000 SSNs, 806 licences, 757 passport numbers found |

**How much this shows.** Both files come from one generator, so agreement tests our parsers, not the quality of real data.
Two real systems would disagree far more.

**What repeats.** With the settings above, two 20-patient runs started in different time zones gave identical patients,
encounters, claims and coverage periods. Claim lines had the same count and amounts, but some got other IDs and payment
methods. That is in Synthea, not in our loader.

## 7. dbt models for patient, encounter, claim and referral (written 2026-12-19, before the models)

**Example.** One visit has a $165 visit charge and $1,241 of tests. FHIR gives that visit's claim a total of $1,406. The
claims CSV lists $165 for the same claim. Someone adding up claims must not get a different answer by picking the wrong one.

**Choices**
- **Charged amount is the sum of the claim's own charge lines**, not FHIR's `Claim.total`. For all 22,606 visit claims the
  FHIR total is the whole visit's cost, and for 10,922 of them it is more than the claim's lines. Adding FHIR totals gives
  $73.0 million; the lines give $52.7 million. The FHIR figure is kept on the encounter as `visit_total_cost`.
- **Nothing is dropped silently.** Marts use left joins, so a claim with an unknown patient stays and fails a test. A
  separate test compares row counts between staging and marts.
- **"Today" is a setting** (`as_of`, default 2026-12-01, the last day of the data), so results do not change with the clock.
- **Referral patients are matched only by the ID the feed gives**, never by a similar name. Packet referrals stay
  "no EHR match".
- **A value that cannot be read as a date or number stops the build.** It is not turned into an empty cell.

**Pass rule.** Every dbt test passes on clean data, and every dbt test is shown to fail on a bad row planted for it. A test
never seen to fail is not counted as a test.

### Result (2026-12-19, 1,000 patients, `results/dbt_tests.json`)

70 of 70 dbt tests pass on clean data. 70 of 70 fail on the bad row planted for them. Planting is done on a copy, one row at a
time. Six more faults are planted in the raw feed (for example a claim for a patient who does not exist), and a real dbt run
stops on each one.

All tests passed the first time on clean data because the data comes from a generator. Real clinic data would not.

## 8. Roles, masking and query log (written 2026-12-19, before the code and the measurement)

**Example.** An analyst asks for patients aged over 60 by state. They need the birth year and the state. They do not need to
know that the patient is Ambrose Gerhold of 881 Dickinson Esplanade.

**Who sees what**

| | analyst | ops | admin |
|---|---|---|---|
| The four marts | masked | masked | full |
| Load log (did today's data arrive) | no | yes | yes |
| Raw and staging tables, query log | no | no | yes |

**Masking:** name, street, city, postal code and insurance ID show `[hidden]`. The birth date shows 1 January of the birth
year. The state stays. Every mart column must be listed in `src/warehouse/policy.yml`; **a column that is not listed stops the
build**, so a new column cannot slip through.

**DuckDB (the default) has no users.** Anyone who can open the file can read all of it. So masking at query time would protect
nothing. Instead each non-admin role gets its own file that holds only masked values: what is not in the file cannot be read.
Queries go through a gateway that logs first, then runs, with file access and settings locked. The gateway does not check who
you are; that is the job of the computer's accounts, which decide who may open which file.

**Snowflake (30-day trial demonstration)** has real users, so there the same policy file becomes masking policies and grants,
and an analyst user that holds no other role.

**Query log:** person, role, time, query text, result or refusal, number of rows. Lines cannot be changed or removed, and each
carries the hash of the line before. Query text can hold a patient name someone typed, so only admin reads it.

### Pass rule
1. **Analyst and ops never get an unmasked value.** A fixed list of attempts for every masked column: direct reads, `SELECT *`,
   joins, filters on a real value, casts, text functions, totals, copies, reading other files, error messages. Every result and
   every error message is searched for the real values. Target: 0 found.
2. **The search works:** the same attempts as admin must find real values, and a policy with one mask removed must be caught.
3. **Every attempt is in the query log**, refused ones too.

**Not promised:** this is masking of four kinds of field, not de-identification. Patient IDs and visit dates stay, and someone
could work things out from them. How far that goes for birth dates is measured and reported.

### First measured run: failed (`results/governance_first_run.json`)

4 of 248 attempts per role were flagged, all reads of whole rows. Looking into them showed two things:

1. **The flags themselves were coincidences.** A visit date or a referral date was the same day as *someone else's* birth date.
   None was the same patient's.
2. **The list of attempts had missed a real leak.** It never read whole rows of `encounter` and `claim`. 32 patients, nearly all
   born since 2023, have a "well child visit" on the day they were born. Its date is their birth date, in full.

**Changed, before the second run**
- For a visit on the patient's day of birth, non-admin roles see only the year in the visit, claim and last-visit dates
  (rule `year_if_birth_day`). If the patient is unknown the date is treated as a birth day.
- The check compares each row of all four marts with **that patient's own** birth date (4 new attempts). A date equal to a
  stranger's birth date no longer counts. Everything else in the check is as before.

### Second measured run (2026-12-19, 1,000 patients, `results/governance_all_clinics.json`, before entry 16): passed

| | analyst | ops | admin |
|---|---|---|---|
| Attempts | 252 | 252 | 252 |
| Attempts that showed an unmasked value | **0** | **0** | 233 |
| Real streets and insurance IDs found in the bytes of the role's file | 0 | 0 | 2,644 |

All 756 attempts are in the query log, refused ones too. Removing any single mask is caught (13 tests, one per mask or date rule).

**What masking does not stop.** For 31 of 35 patients born since 2023, the first visit still visible is within 45 days of birth,
so the birth date can be guessed roughly. Hiding that would mean hiding visit dates, which the analyst needs. The leak in the
first run was found by looking into a false alarm, not by the plan. There may be others this list does not try.

**Snowflake** is not run yet: it waits for the trial account and comes as its own pull request.

## 9. Daily pipeline, checks and alerts (written 2026-12-19, before the code and the measurement)

**Example.** One morning the claims file arrives with only its header row. Nothing crashes: zero claims load, and every report
quietly shows a day without claims. The pipeline must stop, keep yesterday's reports, and tell someone.

**Arrivals are simulated.** Synthea's data does not grow. Everything before 2026-09-01 is loaded as history; the 91 days from
2026-09-01 to 2026-11-30 arrive one per run, as if each were yesterday's file.

**Each run (Dagster, daily at 06:00):** receive the day's files, check them, load, build the dbt models with their tests, rebuild
the analyst and ops files. The first failure stops the run and raises an alert. Analysts then keep the last good day.

| Check, before loading | Fails when |
|---|---|
| Freshness | the delivery is incomplete, or the newest visit or claim is not from the expected day |
| Row volume | visits, claims, claim lines or referrals are under a quarter or over four times the middle value (median) of the last 28 days. Skipped with less than 14 days of history or a median under 5 |
| Schema drift | a column is missing, new, renamed or moved, or a date, time or amount does not look like one |

After loading, the 70 dbt tests check the content.

**Alert:** a line in `alerts.log` and a GitHub issue **draft as a file**. Nothing is posted: the repository is public. Alerts hold
counts, table and column names, never values from the data.

**Where it runs:** on the Mac while it is on, and once a day as a free GitHub Action that makes the same patients, runs the same
job and keeps its output as a workflow artifact. It has read-only access to the repository and cannot commit.

### Pass rule
Faults are planted in the day's files on three days (2026-10-01, 2026-10-20, 2026-11-12), one at a time:

1. delivery never finished; 2. yesterday's files sent again; 3. claims file has only a header; 4. visits file has only a header;
5. claim lines cut to 10%; 6. five times the visits; 7. column renamed; 8. column removed; 9. column added; 10. two columns
swapped; 11. dates in US format; 12. amounts with a dollar sign; 13. visit class written as words; 14. sex written as a word;
15. claims for unknown patients; 16. the same claims twice in one file; 17. insurer payments set to zero; 18. last names missing.

**Target: all 18 caught on all 3 days, and at most 2 false alarms in the 91 clean days.**

Three more are planted that I expect to be **missed**. They are reported, not counted: 19. visits and their claims cut to half;
20. one referral lost; 21. all times five hours early (local time sent as UTC).

**Not a clean test of false alarms:** the limits (a quarter, four times) were chosen after seeing the daily volumes of these same
days, which stay between 0.33 and 2.75 times the median. Real volumes have holidays and weekends; these do not.

**Replaced by entry 12:** the limits below were chosen after seeing the tested days.

### Result (measured once, 2026-12-19, `results/monitoring_first_limits.json`): passed

| | Result |
|---|---|
| The 18 listed faults, on 3 days each | 54 of 54 caught |
| Clean days | 91 run, **0 false alarms** |
| Analysts kept the last good day after a caught fault | always |
| 19. half the visits and claims missing | 1 of 3 caught |
| 20. one referral lost | **0 of 3 caught** |
| 21. all times five hours early | **0 of 3 caught** |

**What this means.** Loud faults are caught. Quiet ones are not: a day with half its records looks like a slow day, and nothing here
can notice one missing referral. A sender's own record count in each delivery would catch both. Synthea gives none, so it is not
built. Zero false alarms is partly because the limits were set after seeing these days.

**Broken on purpose once through Dagster** (claims file with only a header, 2026-10-20): the run stopped before loading and the alert
fired. The log line is `results/alert_demo.jsonl` and the issue draft is `docs/alert_example.md`.

**Fixed on the way:** 63 fax packets are dated after the EHR data ends, so `days_since_received` in the referral mart was negative.
It is now empty for those. They are in the full warehouse but not in the daily deliveries.

## 10. Reading eligibility answers (X12 271) and why a referral is stuck (written 2026-12-19, before the parser and classifier)

**Example.** A referral is complete, but nothing happens for two weeks. Was something missing? Did the patient's coverage end? Does
the payer want prior authorization first? Staff should see the reason without opening the chart.

### The 271 parser
Structure comes from the public CMS companion guide. The official X12 guide is a paid document and was not used, so **full conformance is
not claimed**. The question asked of every answer: was this patient covered on this day?

- **active**: a health plan line (service type 30) says active (`EB*1`) and its dates include the day.
- **inactive**: a health plan line says inactive (`EB*6`) for that day. A dated inactive period wins over open-ended active coverage.
- **could not check coverage**: everything else. The payer rejected the request (any `AAA` line), the file is cut off or its counts are
  wrong, the answer is for another patient or another request, the day is outside the period answered, coverage is "pending", or only
  some other benefit is mentioned. **This is never called inactive.**

### CMS sample: expected answers, read by hand before the parser exists
| Question | Expected |
|---|---|
| Payer, member, name, birth date | CMS, 1EG4TE5MK73, FNAME LNAME, 1940-04-01 |
| Covered on 2025-12-31? | active, plans MA and MB |
| On 2024-01-05? (inactive period 1 to 8 January 2024) | **inactive** |
| On 2024-01-08, and on 2024-01-09? | inactive, then active |
| On 2024-03-10? (only service type CQ is inactive) | active |
| On 2023-12-31 and 2026-01-01? (outside the period answered) | could not check |
| Items marked as needing authorization | HC 15820 |

The sample states 363 segments but has 364. The parser refuses wrong counts, so for this one file that check is switched off.

### Why a referral is stuck
All reasons are listed, and one is the main one, in the order staff would have to fix them:
1. **missing or wrong information** (missing item, wrong diagnosis code, NPI not confirmed): without it nobody can ask the payer;
2. **coverage inactive**;
3. **could not check coverage**: an open question, not a finding about the patient;
4. **prior authorization likely**: only "likely", from the table of public rules.

No reason means ready to schedule. Packet referrals have no payer answer: nothing is sent, and they match no EHR patient. They show
"coverage not asked".

### Simulated payer answers
For simulated referrals, coverage on the day comes from the patient's Synthea coverage periods. In addition, for a random 8% coverage is
made to end before the referral, and 8% get an answer that cannot be used (reject codes, cut-off file, another patient's answer, pending).
The answers are written in several styles (separators, date forms, extra benefits, one benefit inactive while the plan is active). They are
marked as tests and name "SIMULATED PAYER", because Synthea uses names of real insurers and no document should look like theirs.

### Scoring
600 simulated referrals: odd numbers for development, even numbers held out, **scored once**. Two of the answer styles appear only in the
held-out half. Pass: main reason right for at least 95%, and **no unusable answer called inactive**.

**Main limit.** I write the referrals, the payer answers and the classifier, so the score will look better than real life. Missing
information goes through the same checks that planted it, and prior authorization uses the same table that defines it, so those two are not
real tests at all. **The CMS sample is the only independent check.**

**First contact with the CMS sample (before any simulated answer existed):** the parser stopped on it. The sample labels two date ranges as
single dates (`DTP*292*D8*20240301-20240315`). What is meant is clear, so the form of the value now decides. After that all answers were
as expected in the table above.

**Development half:** 298 of 300 right at first. The two misses were broken files from the generator: it ended lines with an apostrophe while
the patient's name had one in it. The parser refused them, which is right. The generator was corrected; the parser and classifier were not
changed.

### Result (held-out half scored once, 2026-12-19, `results/stall_reasons.json`): passed

| | Held-out, 300 referrals |
|---|---|
| Main reason right | 300 of 300 |
| Coverage read right | 255 of 255 payer answers |
| Unusable answers called inactive | 0 of 24 |
| CMS sample (independent) | all 7 coverage questions and the header as read by hand, after one fix |

**Do not read 100% as "works in real life".** I wrote both the answers and the reader. It shows that the parts fit together and that
unclear answers stay "could not check". The one independent file broke the parser on first contact, which says more about what real payers
would do.

## 11. Releasing a quiet day (added 2026-12-19 while writing the workflow document)

The row volume check could block the pipeline for good: a truly quiet day fails every time it is run. A person can now release that one
check by name (`--release "A. Lee"`), and the release is logged. Freshness, schema and dbt failures cannot be released. The measured
results of entry 9 do not change: no release was used there and no limit was changed.

## 12. Alarm limits from earlier days only (written before any new limit was computed)

**Why.** The limits of entry 9 (a quarter, four times) were chosen after looking at the same 91 days they were then tested on. That makes
zero false alarms look better than it is.

**The new rule, fixed now.** For each feed, take every day from 2025-09-01 to 2026-08-31 and divide its rows by the median of the 28 days
before it. The smallest and the largest of these values are the limits. They are computed by a script from days before the first delivery
and saved in a file. Nothing is adjusted afterwards, whatever the result.

**Referrals have no earlier days:** the first one is dated 2026-09-01. No limit can be learned, so that feed only raises an alarm when a
day is empty.

**What I expect.** A limit set at the most extreme of 365 days should be crossed now and then in 91 new days. So some false alarms are
likely, and that is the honest price.

**Measured once:** the same 18 listed faults, the same 3 hard ones and the same 91 clean days as in entry 9, with the same target (all 18
caught on all 3 days, at most 2 false alarms). The result replaces the old numbers everywhere, better or worse.

**Still not a clean test.** I had already seen the volumes of June to November before writing this rule. The limits no longer come from the
tested days, but the person who wrote the rule had seen them.

### Result (measured once, 2026-12-19, `results/monitoring.json`): passed, with one false alarm

Learned limits (`src/warehouse/volume_limits.json`), as a multiple of the 28-day median: visits 0.32 to 2.0, claims 0.27 to 2.33, claim
lines 0.27 to 2.77. All are tighter than the old 0.25 to 4.

| | Old limits (entry 9) | Learned from earlier days |
|---|---|---|
| The 18 listed faults, on 3 days each | 54 of 54 | 54 of 54 |
| False alarms in 91 clean days | 0 | **1** |
| 19. half the visits and claims missing | 1 of 3 | 1 of 3 |
| 20. one referral lost | 0 of 3 | 0 of 3 |
| 21. all times five hours early | 0 of 3 | 0 of 3 |

The false alarm is 2026-11-05: 551 claim lines against a usual 191.5. It was a real busy day. In daily use it would have stopped the run until
a named person released it.

**So the tighter limits brought a false alarm and no extra catches here.** They are kept, because they were not chosen by looking at the
answer. Synthea has no holidays or weekends, so a real clinic should expect more false alarms than this.

## 13. Finding one lost record and shifted times (written 2026-12-20, before looking at visit hours and before the code)

**Example.** The sender exports 14 visits and one claim is lost on the way. 25 claims instead of 26 looks like any other day. Only the
sender knows it was 26.

### New checks
- **Sender's counts.** Each delivery carries `MANIFEST.json`: the day, the time zone, and for each table the number of records and one
  fingerprint of their IDs. The pipeline counts again and compares. A missing or unreadable manifest stops the run.
- **Dates outside the day.** Every visit and claim must be from the expected day, unless the manifest says how many older ones are included
  (late records). Any other number stops the run.
- **Time zone.** The manifest must say UTC.
- **Visit hours.** How well do the day's visit hours fit the hours of the last 28 days? Measure: the average log of each visit hour's share
  in those 28 days, with one visit added to every hour. The limit is the lowest value among the 365 days from 2025-09-01 to 2026-08-31,
  computed by a script. Nothing is adjusted afterwards.

**The sender is simulated by this project.** The manifest is written from the full day before a fault is planted. That is right for a record
lost on the way, and for times spoiled in the export after counting. It is wrong for a record the sender lost *before* counting. Both cases
are tested and shown apart.

### Faults, one at a time
The 21 of entry 9, and six new ones: 22. one visit lost on the way; 23. one claim line lost on the way; 24. times five hours late; 25. times one
hour early; **26. one referral lost before the sender counted; 27. times five hours early and the sender's own counts made from the shifted
data**. 19, 20 and 21 are now lost or spoiled on the way.

**Expected to be caught:** 1 to 24. **Expected to be missed, reported but not counted:** 25 (only visible if a visit falls in the first hour
of the day), 26 and 27 (27 only if the visit hours show it).

**Days:** the three old ones, and three on which no fault was ever planted: 2026-09-16, 2026-10-07, 2026-11-25.

### Pass rule, measured once
Faults 1 to 24 caught on all six days; at most 2 false alarms in the 91 clean days. Old and new numbers are shown side by side. The lost-record
result says how well the check works **if** a sender supplies counts. Many do not.

**Result, run once on 2026-12-20: the pass rule FAILED.** Nothing was adjusted afterwards.

| | Entry 12 (3 old days) | Now, 3 old days | Now, 3 new days |
|---|---|---|---|
| Faults 1 to 18 | 54 of 54 | 54 of 54 | 54 of 54 |
| 19 half the records lost | 1 of 3 | 3 of 3 | 3 of 3 |
| 20 one referral lost on the way | 0 of 3 | 3 of 3 | 3 of 3 |
| 21 times five hours early | 0 of 3 | 3 of 3 | **2 of 3** |
| 22 to 24 (new) | not tested | 9 of 9 | 9 of 9 |
| 25 times one hour early | not tested | 3 of 3 | 1 of 3 |
| 26 referral lost before counting | not tested | 0 of 3 | 0 of 3 |
| 27 five hours early, counts agree | not tested | 0 of 3 | 0 of 3 |

- Listed faults 143 of 144. False alarms 1 in 91 clean days, the same busy day as before (2026-11-05).
- **The miss:** on 2026-10-07 no visit and no claim fell in the first five hours, so nothing moved to the day before.
- **The visit-hours check found nothing at all.** Synthea's visits are spread almost evenly over 24 hours. It stays, because a clinic with
  opening hours looks different, but its value on real data is untested. The time-zone line in the manifest would show a sender's
  change of zone only if the sender states it.
- I had seen before this run that the old days lost faults 19 to 21. The new days are the fairer test, and the miss is there.

## 14. Reading test patients from public FHIR servers (written 2026-12-20, before the client was written and before any pull)

**Example.** We ask a server for 200 patients. It sends 150, then goes down. A careless script saves 150 and says "done". This one says
"could not fetch: 50 of 200 patients missing" and can continue later.

**Servers:** the SMART Health IT sandbox and the public HAPI FHIR server, both FHIR R4, no sign-up. Checked before writing this: both answer,
both can state a total and both can return selected fields only.

**Limits we keep:** at most 200 patients per server and their visits, one request at a time, one second between requests.

**Privacy.** Anyone can write to the HAPI server, so somebody may have put real details there. We ask only for ID, sex, birth date, and for
visits the status, class, patient and period. On arrival the birth date is cut to the year. Anything else a server sends is dropped before
saving. Pulled files stay in the ignored `data/` folder. Only counts are committed. They are not mixed into the marts.

**Rules of the client**
- Wait as long as `Retry-After` says, up to 60 seconds. Otherwise wait 1, 2, then 4 seconds. Four tries for a timeout, 429 or 5xx; one for
  other errors.
- Follow "next" links only on the same server. A link seen before stops the pull.
- Compare the number of different IDs with the total the server stated. No stated total means not complete.
- Two endings only: `complete`, or `could not fetch` with what is missing. Progress is saved after every page, so a later run continues.

**Pass rule.** On a local fake server with one planted fault at a time, every pull ends either complete with exactly the right records, or
"could not fetch". Never complete with a record missing, extra or doubled. CI uses only the fake server. Then one live pull per server,
reported whatever happens.

**Found by the fake server before any live pull:** the first version did not notice a total that changes between pages, and took a fresh
start after an expired link for a loop. Both were corrected.

**Result.** The pass rule was met: on the fake server no pull ended complete with a record missing, extra or doubled. Live, once on 2026-12-20,
both ended `complete`: SMART 200 patients and 6,386 visits in 541 seconds, HAPI 200 patients and 90 visits in 23 seconds. The network dropped
during the SMART pull; 2 repeated requests got it through. 120 of the 200 HAPI patients have no birth date.

## 15. Loading only what is new (written 2026-12-20, before the code)

**Example.** Today's delivery has 14 visits. Until now the visit table of 22,606 rows was built again for them. And if somebody ran an old
file after a correction had arrived, the old value came back.

### How it works on DuckDB (the default)
- **Compare before writing.** A delivered row is written only if it is new or its content differs. The same file again writes nothing.
- **An older file never overwrites a newer row.** Each row keeps the day of its delivery.
- **Change log** (`raw.change_log`): one line for the old and one for the new version of each changed row, with IDs only. It is written in
  the same transaction as the rows. It does the job of a Snowflake Stream.
- **`marts.claim` and `marts.encounter` are updated only for touched IDs,** each remembering how far it has read. Both versions count: if a
  claim moves to another visit, both visits are computed again. So do a corrected birth date and a renamed payer.
- **`marts.patient` and `marts.referral` are still built in full.** Coverage and days waiting change with the calendar, without any new
  row. They are small (1,000 and 900 rows).

The Snowflake version with Streams and Tasks follows in its own PR when the trial account is ready.

### Test, measured once
All 1,000 patients, four separate starting days. After every step the four marts must equal a full rebuild from the same raw tables, row for row.
1. ten normal days in a row; 2. each day delivered twice; 3. a crash during loading, after loading, and between the two marts, then the same day
again; 4. records arriving three days late; 5. corrections: an amount, a claim's payer, a claim moved to another visit, a birth date, a
renamed payer, one claim line; 6. an old file run again after a correction.

**Pass rule:** 0 differences after every step, and a repeated delivery adds 0 rows and 0 changes in every raw table and leaves every mart as it was.
`raw.load_log` still gets its lines, because it records runs. **Control:** with the change log emptied before the marts run, the comparison must
report a difference. If it does not, the test proves nothing.

**Result, run once on 2026-12-20: passed.** 41 of 41 steps without a difference. 12 repeated deliveries, two of them old files after
corrections, added 0 rows and 0 changes. A loader killed halfway left every raw table as it was. The control failed as it should: without the
change log, 40 mart rows were wrong.

- A normal day wrote 124 to 436 rows; before, all marts were built again from about 370,000 raw rows. No time saving is claimed, because
  none was measured.
- While writing the code, before the run, one gap was closed: a row confirmed by a newer file could be overwritten by a file from in between.
- The corrections were made by this project, one at a time. Rows deleted at the source are **not** handled: no delivery says what was deleted.

## 16. Each team sees one clinic (written 2026-12-20, before the code and the measurement)

**Example.** The analyst of Maple Clinic counts visits per month. They see Maple's visits, with names hidden. River Clinic's patients are not
in what they can open, not even masked.

### Clinics are invented
Synthea spreads 1,000 patients over 976 facilities, and 969 of them went to more than one. So each patient gets one of four invented home
clinics, worked out from the patient's ID: Maple, River, Hill, Lake. Visits, claims and referrals follow the patient. The 300 fax referrals have
no EHR patient; their clinic is worked out from the referral ID, as if the fax had arrived there.

### DuckDB
- `home_clinic` becomes a column of all four marts.
- **One file per team and clinic**, eight in all, with that clinic's rows only. What is not in the file cannot be read. A row without a clinic
  goes into no file. A table without `home_clinic` stops the build unless `policy.yml` lists it as shared.
- Only the load log is shared. It shows ops how many rows were loaded for all clinics together.
- The analyst login of this project belongs to Maple, the ops login to River.
- Every masked column carries a note in its file that it is sensitive, the DuckDB stand-in for a Snowflake tag.
- As before, DuckDB has no users: the computer's accounts must decide who can open which file. Nothing here proves that a person cannot
  open another file. Only real Snowflake logins can, and that is a separate pull request.

### Pass rule, measured once on all 1,000 patients, for all eight files
1. 0 unmasked values: the attempts of entry 8, with known real values taken from the file's own clinic.
2. 0 rows of another clinic: new attempts for each mart (whole rows, asking for another clinic, for a known patient of another clinic, "or
   true", joins, opening another clinic's file), and no patient ID of another clinic in the bytes of the file.
3. The four files of a team together hold every mart row that has a clinic exactly once.
4. **Controls:** the same attempts as admin must show real values and other clinics' rows. A build without the clinic limit must be caught.
5. Every attempt is in the query log.

### First measured run (2026-12-20, `results/governance_clinics_first_run.json`): failed line 1, passed lines 2 to 5

2 of 2,328 attempts on the eight files were flagged, the same one for River's analyst and ops files: "column statistics" of the birth date. The
file holds only 1 January dates. Their **average** is 1983-10-18, and one real patient was born on that day. Nobody's birth date was read.

**Changed before the second run:** for "column statistics" only the smallest and largest value are compared, because those are values from the
file. Averages and middle values are calculated. A forgotten mask is still caught by this attempt, and a test shows it.

### Second measured run (2026-12-20, `results/governance.json`): passed

| | eight team files | admin, the control |
|---|---|---|
| Attempts per file | 291 | 291 |
| Attempts that showed an unmasked value | **0** | 233 of 252 |
| Attempts that showed another clinic's row | **0** | 37 of 39 |
| Other clinics' patient IDs in the bytes of the file | **0** | 1,000 |

The four files of each team add up to every row, none twice. All 2,619 attempts are in the query log. A build without the clinic limit is caught
by a test. dbt now has 79 tests; all pass, and all fail on their planted row.

**Still true:** for 31 of 35 patients born since 2023 the first visible visit is within 45 days of birth. Ops sees the number of loaded rows of all
clinics together. And on DuckDB nothing but the computer's accounts stops a person from opening another clinic's file.

**Snowflake:** nothing was created there yet. A read-only check before the first use found settings to correct first.

## 17. The same rules on Snowflake, with real logins (written 2026-12-20, before the code and the measurement)

**Example.** The analyst logs in with their own key and asks for `SELECT * FROM marts.analyst_patient`. They get Maple's patients, with `[hidden]` for
names and 1 January for birth dates. They then try to become admin. Snowflake refuses.

This runs on a 30-day trial, as a demonstration. DuckDB stays the default, and CI never uses Snowflake or the keys.

### How it is built
- The raw files are loaded into `RAW` with the same SQL as on DuckDB. dbt builds the marts into `CORE`, which only the admin role can open.
- **`MARTS` holds only secure views, one set per team.** In this account every new object in `MARTS` can be read by both teams at once, so no plain
  table may ever be there.
- **Masking policies, the row access policy and the tags are part of the `CREATE VIEW` statement.** There is no moment without them, and dbt can
  replace a table in `CORE` without taking them away. All of it is generated from `policy.yml`.
- **Masking:** name, street, city, postal code and insurance ID hidden; birth date only the year; state stays; the same birth-day rule as before.
- **Rows:** the analyst login sees Maple only, the ops login River only. A team that opens the other team's view gets no rows.
- Every sensitive column carries the tag `SENSITIVITY`.
- A resource monitor stops the warehouse at 5 credits. This project stops itself at 2.

### Pass rule, measured once with the real logins
1. Analyst and ops: **0 unmasked values** and **0 rows of another clinic**, in a fixed list of attempts (reads, joins, filters, casts, errors, query
   history, other schemas, the other team's views, changing or removing a policy, pretending to be admin with `POLICY_CONTEXT`).
2. **0 successful switches** to any other role, by `USE ROLE`, by logging in with another role, or by granting it to oneself.
3. **The search works:** the same reads by the admin login show real values and all clinics.
4. The analyst's and ops' rows are exactly those of the matching DuckDB team file, value for value.
5. Every sensitive column of every view has its tag and its masking policy, as Snowflake itself lists them.

**Not proven:** what an account administrator can do. ACCOUNTADMIN can change everything.

**Added before the measurement:** every Snowflake user can switch to `PUBLIC`, a role everybody has. That cannot be taken away, so it is tested
apart from line 2: as `PUBLIC`, no view may be readable.

### First run: failed on lines 1 and 2 (kept in `results/snowflake_governance_first_run.json`)
- **Line 1, 1 of 271 attempts for each team.** The attempt to turn a postal code into a number gave the error `100038 (22018): Numeric value
  '[hidden]' is not recognized`. The real ZIP code 10003 is inside Snowflake's own error number 100038. No value was shown. **Change:** the error
  number and the query IDs are cut off before the search. The message itself is still searched.
- **Line 2, as `PUBLIC`.** All 8 views could be opened, and all 8 were empty. The login keeps its team role as a secondary role, so it may open
  the view, but the row policy looks only at the current role. The rule said "readable", and an empty answer is readable, so this is a failure of
  the rule as written. **Change:** the rule now counts rows, which is what matters. The number of views that open is still reported.

Both changes were made after seeing the result. The test is run once more, and both runs are reported.

### Second run, 2026-12-20: passed
| Login | Unmasked values | Rows of another clinic | Switches to another role | Rows as `PUBLIC` |
|---|---|---|---|---|
| analyst (Maple) | 0 of 271 attempts | 0 of 61 | 0 of 30 | 0 |
| ops (River) | 0 of 271 | 0 of 61 | 0 of 30 | 0 |
| admin (control) | 204 of 244 | 40 of 44 | not tried | not tried |

- Both teams see exactly the rows of their DuckDB file: 0 differences in 8 tables.
- All 28 sensitive columns have their mask and their tag, and all 9 views are secure and have a row policy.
- The resource monitor had counted 0.07 credits. It can lag behind by some minutes.
- **Weak points that stay:** anything new in `MARTS` is readable by both teams at once, so only policy-carrying views may go there. The views open,
  empty, as `PUBLIC`. The attempts are this project's own list, not an outside security test.

## 18. Loading only what is new on Snowflake: Streams and a Task (written 2026-12-20, before the code and the measurement)

**Example.** A day with 14 visits is loaded. A Snowflake Stream notes which rows changed. A Task sees that the stream has something, updates those
visits and their claims, and stops. The same file again: the stream stays empty and the Task does nothing.

- **Streams replace the hand-written change log.** One stream on each raw table gives the old and the new version of every changed row. A row that
  was only confirmed (same content, newer day) is an update of the delivery day alone, and is left out.
- **One Task, one transaction:** read the streams, update `claim` and `encounter` for touched IDs only, build `patient` and `referral` in full. If
  anything fails, all of it is undone and the streams keep their changes for the next run.
- **The Task runs the SQL that dbt compiles from the same models,** so there is no second version of the logic.
- The Task uses the project's own warehouse, is created suspended, and is suspended again after the test. Nothing serverless.

### Test, measured once, in separate trial schemas that are deleted afterwards
The scenarios of entry 15, played on DuckDB and Snowflake side by side: each day twice, late records, six corrections, an old file run again. New: a
Task that fails halfway, and one run started by the schedule instead of by hand.

**Pass rule**
1. After every step the four marts equal a full rebuild on Snowflake **and** the DuckDB marts: 0 rows different.
2. The streams report the same changed rows as DuckDB's change log.
3. A repeated delivery adds 0 rows and 0 changes, and leaves every table as it was.
4. After a failed Task every mart is as before, and the next run puts it right.
5. **Control:** with the streams emptied before the Task runs, the comparison must report a difference.
6. At the end no task is running.

**Result, run once on 2026-12-20: passed.** Only the control was tried beforehand, to see that the code ran.
- **30 of 30 steps without a difference,** against a full rebuild on Snowflake and against DuckDB.
- **12 repeated deliveries,** two of them old files after corrections, added 0 rows and 0 changes. In all 12 the streams were empty, so Snowflake skipped
  the Task.
- The Task broken halfway left every mart as it was, and the next run caught up. One run was started by the schedule, without anyone asking.
- The control failed as it should: 3,022 differences with the streams emptied. They are 1,389 mart rows
  counted twice (against the rebuild and against DuckDB) and 244 changed rows missing from the change log.
- The resource monitor counted 0.25 credits for the test. It can lag behind.
- The trial schemas are deleted. The real Task is installed on `RAW` and `CORE` and is **suspended**.

**Limits:** rows deleted at the source are not handled, as on DuckDB. `patient` and `referral` depend on today's date, and the Task only runs when
something arrives, so on a day without any delivery they would be a day old. The crash of the loading program itself was tested on DuckDB only.
