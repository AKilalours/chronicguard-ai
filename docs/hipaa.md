# Referral intake: how the design follows HIPAA principles

**This is not a claim of HIPAA compliance or certification.** Nobody has assessed this project against the rules. It
holds no real patient data, and it must not be given any. This page describes the safeguards that exist in the code, the
test that checks each one, and what is missing.

## Safeguards in the code

| Principle | What the code does | Checked by |
|---|---|---|
| **No real patient data** | All 300 patients are invented and every page is marked INVENTED TEST DOCUMENT. The review page has no upload: it opens only the packets in this repository. | `test_packets.py`: banner on every page, files match their hashes. `test_page.py`: no upload control |
| **Minimum necessary** (45 CFR 164.502(b)) | Eight fields are read, nothing else on the page is kept as data. The 270 carries only name, birth date, member ID and payer: no diagnosis, service or referring practice. The note to the practice names no patient. The work list shows reference numbers only. | `test_270.py`, `test_workflow.py` |
| **De-identification** (45 CFR 164.514) | Rows for counting leave out name, birth date, member ID, NPI, the exact codes and the reference number. This follows the idea; it has not been assessed under Safe Harbor or Expert Determination. | `test_report_row_points_to_nobody` |
| **Access logging** (45 CFR 164.312(b)) | Opening a referral, its packet or an output file writes an audit line with the person's name. So does every correction, decision and deletion. Lines cannot be edited or deleted through the database, and each carries the hash of the one before, so a change made behind the app shows. | `test_every_action_is_logged_and_the_chain_holds`, `test_editing_the_log_behind_the_app_shows` |
| **No patient text in the log** | Audit lines hold reference numbers, field names and results, never values. | `test_no_patient_text_on_disk_or_in_the_log` searches the raw files |
| **Encryption at rest** (45 CFR 164.312(a)(2)(iv)) | The packet, fields, checks, step details and output files are encrypted with AES-256-GCM before they reach the database. The key comes from an environment variable. Without it the store does not open. Each ciphertext is tied to its record, so it cannot be moved to another one. | `test_another_key_opens_nothing`, `test_content_cannot_be_moved_to_another_referral` |
| **Retention** | `python -m src.referrals.store purge 30` deletes patient content 30 days after the last decision, once nothing is open, and overwrites the freed space. Reference numbers, decisions and the audit log stay. | `test_purge_after_30_days_only_when_everything_is_decided` |
| **A person decides** | The database refuses an output file without a recorded decision by a named person. | `test_the_database_refuses_what_the_app_should_never_do` |
| **Nothing leaves the computer** | No code sends a referral, a 270 or a note. The vision model runs on the same computer. The one outside call goes to the public NPI registry and carries only the practice's NPI. | `test_nothing_in_this_feature_can_send` |

## What is missing

These would have to be solved, along with a formal risk analysis, before anyone considered real patients:

- **No login.** The person types their own name. The log records what they typed, not who they were.
- **No roles.** Anyone who can open the page can open every referral in it.
- **One key, no rotation**, held in an environment variable instead of a key service.
- **The log is tamper-evident, not tamper-proof.** Someone with the database file could rebuild the whole chain.
- **The purge has to be run or scheduled by someone**, and it does not reach backups.
- **Referrals that nobody decides are kept** until somebody does.
- **Reading caches are not encrypted.** They exist only for measuring and testing on the invented packets
  (`REFERRALS_CACHE=1`). The review page never turns them on.
- **No agreements, policies, training, incident plan or breach process.** Most of HIPAA is about these, not code.
