# Summary for a clinic

**In one sentence:** this software reads incoming referrals, checks them, shows why each one is stuck, and keeps clinic data in one
protected place. A person makes every decision.

> This is a demonstration. All patients are invented or made by a generator (Synthea). It has never been used in a real clinic.

## The problem

A fax arrives asking for a heart specialist. The signature is missing. Nobody notices for a week. Then the office finds out that the
patient's insurance has ended. The patient is still waiting.

## What it does

- **Reads the referral** and lists what is missing, such as a signature or a member ID.
- **Says why a referral is stuck:** something is missing, coverage has ended, coverage could not be checked, or the insurer will likely
  want to approve it first.
- **Keeps records together:** visits, claims and referrals in one place, checked every morning.
- **Hides personal details:** staff who only need reports do not see names, addresses or insurance IDs.
- **Raises a flag** when the day's data looks wrong, and keeps yesterday's reports until it is fixed.

## What it never does

It does not send anything to an insurer or another clinic. It does not decide anything about a patient. If an insurer's answer is unclear,
it says "could not check", not "no coverage".

## How well it works, in tests on invented data

| Question | Result |
|---|---|
| Does it find missing items on a fax? | 80 of 83 found. But it also raises many false alarms: of 436 items it reported missing, 356 were there. |
| Does it read the form right? | About half of the fields (50.6%). On form types it has never seen, 13.3%. |
| Can a report user see a hidden name or ID? | 0 times in 252 tries |
| Can a report user see another clinic's patients? | 0 times in 39 tries |
| Does it notice broken data? | 143 of 144 planted faults, with 1 false alarm in 91 days. It missed one case of wrong visit times. |
| Does it notice one lost referral? | Yes, 6 of 6, **if** the sender states how many it sent. If it was lost before the sender counted: **no**, 0 of 6. |

## What to know before using it

- **Reading faxes is the weak part.** On unfamiliar forms a person types most fields in. Everything after that step still helps.
- **The tests are friendlier than real life,** because the same author made the test data and the software.
- **A real clinic would need more:** a security review, agreements about patient data, its own staff logins, and a connection to its
  insurers. No claim of HIPAA compliance is made.
