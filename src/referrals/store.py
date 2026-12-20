"""Where referrals live: one SQLite file, patient content encrypted, every action logged.

Rules the database itself enforces (triggers below), so a bug in the app cannot skip them:
- an output file exists only for a proposal that a named person approved;
- a proposal becomes approved or rejected only when a decision by a person is on record;
- decisions and audit lines cannot be changed or deleted.

Patient content (the packet, the fields, the checks, notes, output files) is encrypted with AES-256-GCM. The key comes
from REFERRALS_KEY and is never written next to the data. Audit lines hold record IDs and field names, never values:
the audit log outlives the patient content, so nothing in it may need deleting.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .invent import DATA

FILE = DATA / "store" / "referrals.db"
SCHEMA = """
CREATE TABLE IF NOT EXISTS referral (
    referral_id TEXT PRIMARY KEY, received_at TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
    packet BLOB, content BLOB, purged_at TEXT);
CREATE TABLE IF NOT EXISTS proposal (
    proposal_id INTEGER PRIMARY KEY AUTOINCREMENT, referral_id TEXT NOT NULL REFERENCES referral,
    version INTEGER NOT NULL, action TEXT NOT NULL, detail BLOB,
    state TEXT NOT NULL DEFAULT 'proposed' CHECK (state IN ('proposed', 'approved', 'rejected', 'replaced')),
    created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decision (
    proposal_id INTEGER PRIMARY KEY REFERENCES proposal, verdict TEXT NOT NULL CHECK (verdict IN ('approved', 'rejected')),
    person TEXT NOT NULL CHECK (length(trim(person)) >= 2 AND lower(trim(person)) <> 'system'), decided_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS output_file (
    output_id INTEGER PRIMARY KEY AUTOINCREMENT, proposal_id INTEGER NOT NULL UNIQUE REFERENCES proposal,
    name TEXT NOT NULL, content BLOB, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit (
    audit_id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
    referral_id TEXT, detail TEXT NOT NULL, before TEXT NOT NULL, hash TEXT NOT NULL);

CREATE TRIGGER IF NOT EXISTS proposal_starts_open BEFORE INSERT ON proposal WHEN NEW.state <> 'proposed'
BEGIN SELECT RAISE(ABORT, 'a proposal starts as proposed'); END;
CREATE TRIGGER IF NOT EXISTS decide_only_open BEFORE INSERT ON decision
WHEN (SELECT state FROM proposal WHERE proposal_id = NEW.proposal_id) IS NOT 'proposed'
BEGIN SELECT RAISE(ABORT, 'this proposal is not open'); END;
CREATE TRIGGER IF NOT EXISTS state_needs_person BEFORE UPDATE OF state ON proposal
WHEN NEW.state IN ('approved', 'rejected')
 AND NOT EXISTS (SELECT 1 FROM decision d WHERE d.proposal_id = NEW.proposal_id AND d.verdict = NEW.state)
BEGIN SELECT RAISE(ABORT, 'no person has decided this'); END;
CREATE TRIGGER IF NOT EXISTS state_is_final BEFORE UPDATE OF state ON proposal WHEN OLD.state <> 'proposed'
BEGIN SELECT RAISE(ABORT, 'already decided'); END;
CREATE TRIGGER IF NOT EXISTS output_needs_approval BEFORE INSERT ON output_file
WHEN (SELECT state FROM proposal WHERE proposal_id = NEW.proposal_id) IS NOT 'approved'
BEGIN SELECT RAISE(ABORT, 'not approved by a person'); END;
CREATE TRIGGER IF NOT EXISTS decision_fixed BEFORE UPDATE ON decision BEGIN SELECT RAISE(ABORT, 'decisions are final'); END;
CREATE TRIGGER IF NOT EXISTS decision_kept BEFORE DELETE ON decision BEGIN SELECT RAISE(ABORT, 'decisions are kept'); END;
CREATE TRIGGER IF NOT EXISTS audit_fixed BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_kept BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
"""


class KeyMissing(RuntimeError):
    pass


def new_key() -> str:
    return base64.b64encode(AESGCM.generate_key(256)).decode()


def _key() -> bytes:
    raw = os.environ.get("REFERRALS_KEY", "")
    try:
        key = base64.b64decode(raw, validate=True)
    except ValueError:
        key = b""
    if len(key) != 32:
        raise KeyMissing("Set REFERRALS_KEY first: export REFERRALS_KEY=$(python -m src.referrals.store newkey)")
    return key


class Store:
    def __init__(self, path: Path = FILE, now=lambda: datetime.now(timezone.utc)):
        self.box, self.now = AESGCM(_key()), now
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o600)
        self.db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA secure_delete = ON")        # freed space is overwritten, so purged content is gone
        self.db.executescript(SCHEMA)

    def __enter__(self):
        """One change, all or nothing: the action and its audit line are saved together or not at all."""
        self.db.execute("BEGIN IMMEDIATE")
        return self

    def __exit__(self, kind, *_):
        self.db.execute("ROLLBACK" if kind else "COMMIT")

    def stamp(self) -> str:
        return self.now().isoformat(timespec="seconds")

    # ---- encryption: the place a value belongs to is bound in, so ciphertexts cannot be swapped between records
    def lock(self, data: bytes, place: str) -> bytes:
        nonce = os.urandom(12)
        return nonce + self.box.encrypt(nonce, data, place.encode())

    def unlock(self, blob: bytes, place: str) -> bytes:
        try:
            return self.box.decrypt(blob[:12], blob[12:], place.encode())
        except InvalidTag as e:
            raise ValueError("cannot decrypt: wrong key or changed data") from e

    # ---- audit log: each line carries the hash of the one before, so a removed or edited line shows
    def log(self, actor: str, action: str, referral_id: str | None, **detail) -> None:
        last = self.db.execute("SELECT hash FROM audit ORDER BY audit_id DESC LIMIT 1").fetchone()
        line = [self.stamp(), actor, action, referral_id, json.dumps(detail, sort_keys=True),
                last["hash"] if last else ""]
        self.db.execute("INSERT INTO audit (at, actor, action, referral_id, detail, before, hash) VALUES (?,?,?,?,?,?,?)",
                        (*line, _hash(line)))

    def audit_lines(self, referral_id: str | None = None) -> list[dict]:
        q = "SELECT * FROM audit" + (" WHERE referral_id = ?" if referral_id else "") + " ORDER BY audit_id"
        return [dict(r) for r in self.db.execute(q, (referral_id,) if referral_id else ())]

    def audit_intact(self) -> bool:
        before = ""
        for r in self.audit_lines():
            if r["before"] != before or r["hash"] != _hash([r[k] for k in ("at", "actor", "action", "referral_id",
                                                                           "detail", "before")]):
                return False
            before = r["hash"]
        return True

    # ---- retention
    def purge(self, days: int = 30, actor: str = "system") -> list[str]:
        """Delete the patient content of referrals whose last decision is older than this and that have nothing open.

        What stays: the referral ID, what was proposed, who decided, and the audit log. None of it names a patient.
        """
        limit = (self.now() - timedelta(days=days)).isoformat(timespec="seconds")
        rows = self.db.execute("""
            SELECT r.referral_id FROM referral r JOIN proposal p USING (referral_id) LEFT JOIN decision d USING (proposal_id)
            WHERE r.purged_at IS NULL GROUP BY r.referral_id
            HAVING sum(p.state = 'proposed') = 0 AND max(d.decided_at) < ?""", (limit,)).fetchall()
        ids = [r["referral_id"] for r in rows]
        for i in ids:
            with self:
                self.db.execute("UPDATE referral SET packet = NULL, content = NULL, purged_at = ? WHERE referral_id = ?",
                                (self.stamp(), i))
                self.db.execute("UPDATE proposal SET detail = NULL WHERE referral_id = ?", (i,))
                self.db.execute("UPDATE output_file SET content = NULL WHERE proposal_id IN "
                                "(SELECT proposal_id FROM proposal WHERE referral_id = ?)", (i,))
                self.log(actor, "purge", i, after_days=days)
        return ids


def _hash(line: list) -> str:
    return hashlib.sha256(json.dumps(line).encode()).hexdigest()


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["newkey"]:
        print(new_key())
    elif sys.argv[1:2] == ["purge"]:
        print(len(Store().purge(int(sys.argv[2]) if len(sys.argv) > 2 else 30)), "referrals purged")
    else:
        raise SystemExit("usage: python -m src.referrals.store newkey | purge [days]")
