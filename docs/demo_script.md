# Two-minute demo

**Before you start** (once, not part of the two minutes; needs the steps in the README done for all 1,000 patients):

```bash
python -m src.warehouse.governance build
python -m src.warehouse.schedule                       # one good day, so there is something to protect
export REFERRALS_KEY=$(python -m src.referrals.store newkey)
streamlit run dashboard/referrals.py                   # leave open in a browser, with one packet processed
```

## 0:00 The problem (15 seconds)

"A clinic gets a referral by fax. Something is missing, or the insurance has ended, and nobody notices for a week. This shows why a referral
is stuck. Every patient you see is invented."

## 0:15 One referral (30 seconds)

*Show the browser page.*

"Here is the fax, and what the system read. It lists what is missing and drafts a note. Nothing goes out until a named person approves it. The
reading is the weak part: it gets about half of the fields right, 50.6% in the test, so a person confirms every field."

## 0:45 Who sees what (25 seconds)

```bash
python -m src.warehouse.governance query --role admin   --person "Demo" "select first_name, birth_date, state from marts.patient order by patient_id limit 2"
python -m src.warehouse.governance query --role analyst --person "Demo" "select first_name, birth_date, state from marts.patient order by patient_id limit 2"
```

"Same question, two roles. The analyst gets the birth year and the state, not the name. I tried 252 ways to get a real value out as analyst and
got 0. The first time I ran that test it failed: a newborn's first visit gave away the birth date."

## 1:10 Break it (25 seconds)

```bash
python -m src.warehouse.schedule --fault 3 2>/dev/null
cat data/ehr/pipeline/issue_drafts/*.md
```

"I just emptied the claims file. The run stops before loading, yesterday's reports stay, and it writes an alert. It caught 143 of 144
planted faults. It notices one lost referral only if the sender says how many it sent."

## 1:35 Why referrals are stuck (15 seconds)

```bash
grep -A 6 '"main_reason": {' results/stall_reasons.json | head -7
```

"Each referral gets one main reason. If an insurer's answer is unclear it says could not check, never inactive."

## 1:50 The honest end (10 seconds)

"I wrote both the test data and the software, so these numbers are friendlier than real life. The next step is one real clinic, side by side
with how they work today."
