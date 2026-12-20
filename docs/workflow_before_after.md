# Referral work, before and after

**How to read this.** No real clinic was observed. "Before" is the usual paper process as commonly described, and a real clinic should
correct it first. So there are **no time savings here**: nobody measured any. The test data is invented.

**Example.** A fax asks for a knee MRI. Today someone reads it, types it in, looks up the practice, calls about a missing birth date and
checks insurance. With this system the same person opens a page where most of that is already laid out, and decides.

## Step by step

| Step | Before | After | Who does it now |
|---|---|---|---|
| Read the fax | Read and type every field | Fields are filled in where they could be read; the person compares them with the page | **Person checks** |
| Find what is missing | Read the form line by line | A list of missing items is shown | Automated, person confirms |
| Check the referring NPI | Look it up on a website | Looked up in the public registry | Automated |
| Check diagnosis codes | Look up unfamiliar codes | Compared with the CMS code list | Automated |
| Ask the practice for missing items | Write or call | A note is drafted, not sent | **Person sends it** |
| Prepare an eligibility request | Type into a payer website | A test-format file is prepared, not sent | **Person decides** |
| Read the payer's answer | Read a long answer | Shown as active, inactive or could not check (simulated answers only) | Automated, person acts |
| Think of prior authorization | Remember each payer's rules | Marked "likely" from a small table | **Person confirms with the payer** |
| Find stuck referrals | Go through the pile | Each one has a main reason | Automated |
| Combine reports | Copy from several systems | One set of tables, rebuilt each morning | Automated |
| Notice bad data | Someone spots a strange report | Checks stop the run and write an alert | Automated, person fixes |

## Manual steps removed

- Looking up each NPI and each diagnosis code by hand.
- Copying visits, claims and referrals together for a report.
- Going through the whole pile to see which referrals are stuck, and why.

## Steps kept human, and why

| Step | Why a person |
|---|---|
| Confirming the fields | The default reader gets only 50.6% of fields right. Unchecked errors would reach the payer. |
| Approving every output | A wrong request affects a patient. The database refuses an output that no named person approved. |
| Contacting the practice or the payer | It is a relationship and a disclosure of patient data. |
| Deciding on prior authorization | Rules differ by payer and change. The table only covers a few services. |
| Anything medical | This software gives no medical advice and does not rank patients. |
| Releasing a day with an unusual number of rows | A quiet day and a broken file can look the same. A named person confirms it, and that is logged. |

## What got worse

- **More to check.** Of 436 items the default reader reported as missing, 356 were on the page. Someone has to dismiss them.
- **A new job:** someone must read the pipeline's alerts. Nothing is sent on its own.
