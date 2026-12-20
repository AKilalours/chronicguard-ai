# Three ways to get data out of an EHR

**Example.** A clinic wants to know each morning which referrals are stuck. A file every night is enough. If it wants to react when a patient
is admitted, it needs a message at that moment.

This project has tried all three on test data: a file drop and HL7 v2 sample messages, and a FHIR API on two public test servers. **None was
tried with a real clinic's EHR**, so where the answer depends on the vendor, it says so.

| | FHIR API | HL7 v2 feed | File drop |
|---|---|---|---|
| **How it works** | We ask, the EHR answers, page by page | The EHR sends a message when something happens | The EHR exports files on a schedule |
| **Who starts it** | us | the EHR | the EHR |
| **How fresh** | as fresh as our last question | soon after the event, if the sender sends at once | as old as the last export, often a day |
| **Cost** | Vendor may charge, within limits [1]. Ask for the price list. | Depends on the vendor and on the interface engine. Newer versions of one widely known engine, Mirth Connect, now need a paid licence [2]. | Depends on the vendor. The transfer itself needs little. |
| **Effort here** | medium: sign-in, paging, limits, retries | high: every site fills the fields in its own way, and a listener must always run | low: read, check, load |
| **Good for** | a few patients now, or looking something up | admissions, discharges, changes of details | whole days of visits and claims |
| **Main risk** | a missing page that nobody notices | a lost or doubled message, or one in the wrong order | a late, cut-off or changed file |
| **What this project does about it** | compares with the stated total, otherwise "could not fetch" | reads and checks sample messages; **there is no live listener** | checks the columns, dates, the sender's counts and volume before loading |

## Things worth knowing

- **US certified EHRs must offer a FHIR API** for one patient and for groups of patients [3]. That does not mean it is switched on for you, free,
  or holds every field. Claims and referrals may not be in it.
- **For many patients, ask for bulk export** instead of thousands of small questions. The server prepares files, and `_since` asks only for
  what changed [4]. This project has not tried it.
- **HL7 v2 also has a batch form** [5], so "v2" does not always mean "at once".
- **FHIR R4 can push too**, with Subscriptions [6]. Ask the vendor whether it is supported.
- **All three need** an agreement about patient data, a security review and a named contact at the sender.

## Suggestion for a first project

**Start with a nightly file drop that states its own record counts.** It is the least work, it fits a morning list, and the counts catch lost
records. Add the FHIR API to look up single patients. Choose an HL7 v2 feed only when somebody will act within minutes.

This is a judgement from building it on test data, not a measured comparison.

## What happened on the two public test servers

Pulled once on 2026-12-20: at most 200 patients each, one request at a time ([report](../results/fhir_live_pull.json)).

| | SMART Health IT | HAPI FHIR |
|---|---|---|
| Ended as | complete | complete |
| Patients | 200 of 1,007 | 200 of 43,200 |
| Visits of those patients | 6,386 | 90 |
| Patients without a birth year | 0 | 120 |
| Requests, of these repeated | 138, 2 | 15, 0 |
| Time | 541 seconds | 23 seconds |

- My own network dropped during the SMART pull. The client waited, asked again and ended complete.
- On HAPI, 120 of 200 patients have no birth date. Records can be valid FHIR and still be of little use.
- Both servers are open for tests and need no sign-in. A real EHR needs one, and that part is **not built**.

## Sources

Read on 2026-12-20. Rules change: both federal sections carry notes of amendments published in October 2026.

1. [45 CFR 170.404](https://www.ecfr.gov/current/title-45/section-170.404) and [171.302](https://www.ecfr.gov/current/title-45/section-171.302): fees that certified API developers may charge
2. [NextGen on Mirth Connect 4.6](https://www.nextgen.com/blog/industry-news/a-new-era-for-mirth-connect-by-nextgen-healthcare)
3. [45 CFR 170.315(g)(10)](https://www.ecfr.gov/current/title-45/section-170.315)
4. [FHIR Bulk Data Access](https://hl7.org/fhir/uv/bulkdata/en/export.html)
5. [HL7 v2.5.1, chapter 2](https://www.hl7.eu/HL7v2x/v251/std251/ch02.html)
6. [FHIR R4 Subscription](https://hl7.org/fhir/R4/subscription.html)
