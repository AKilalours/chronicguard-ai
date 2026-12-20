# Pipeline stopped for 2026-10-20: freshness (fhir_claim)

**Draft. Not posted anywhere.** Data is Synthea-generated; this text holds no values from it.

The run stopped at **check delivery**. Nothing from this day was loaded.
Analysts and ops still see the last good day.

| Check | Where | What |
|---|---|---|
| freshness | fhir_claim | no dated record, expected 2026-10-20 |
| sender's counts | fhir_claim | 0 records arrived, the sender counted 18 |
| row volume | fhir_claim | 0 rows, usually about 26.5 |

**Next step:** look at the delivery in `delivery/`, ask the sender for a corrected file, and run the day again.
If only the row volume was unusual and the sender confirms it, run it with `--release "your name"`.
