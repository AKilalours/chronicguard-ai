"""From a packet to proposed next steps, and from a person's decision to a file they can use.

The system only ever proposes. Approving writes a file for the person to use (a note to the practice, or a 270 in
test format). Nothing is sent: there is no code that could.
"""

from __future__ import annotations

import json

from . import checks, prior_auth, x12_270
from .checks import NAMES
from .invent import FIELDS
from .normalize import CLEAN
from .npi import Registry
from .reader import read_packet
from .store import Store

ACTIONS = {"check_reading": "Compare the marked fields with the page",
           "ask_practice": "Ask the practice for what is missing or wrong",
           "check_npi_again": "Check the NPI again: the registry did not answer",
           "confirm_prior_auth": "Ask the payer about prior authorization",
           "build_270": "Write the eligibility request (270, test format, not sent)"}


def propose(content: dict) -> list[tuple[str, dict]]:
    """Next steps for a read and checked referral. While any field is unsure, the only step is to look at the page:
    asking a practice for something that is on the page wastes their time, and a misread ID asks about someone else."""
    if content["unsure"]:
        return [("check_reading", {"fields": content["unsure"]})]
    c, out = content["checks"], []
    if c["missing"] or c["problems"]:
        out.append(("ask_practice", {"missing": c["missing"], "problems": [p["problem"] for p in c["problems"]]}))
    if c["npi"]["status"] == "could_not_check":
        out.append(("check_npi_again", {"why": c["npi"]["why"]}))
    if content["prior_auth"]["result"] == "likely":
        out.append(("confirm_prior_auth", content["prior_auth"]))
    if c["complete"]:
        out.append(("build_270", {}))
    return out


class Desk:
    """Every method takes the person (or "system") acting, and every one leaves an audit line."""

    def __init__(self, store: Store, registry: Registry | None = None):
        self.s, self.registry = store, registry or Registry()

    # ---- taking in
    def receive(self, referral_id: str, packet: bytes, vision: bool = False) -> None:
        r = read_packet(packet, vision=vision)
        # What the model read is always shown to a person, even when it passes its check: a misread digit can too.
        unsure = [f for f in FIELDS if not r.fields[f].settled or r.fields[f].source == "vision"]
        content = self._checked(r.values, unsure, r.page, r.note)
        with self.s as s:
            s.db.execute("INSERT INTO referral (referral_id, received_at, packet, content) VALUES (?,?,?,?)",
                         (referral_id, s.stamp(), s.lock(packet, f"packet:{referral_id}"), self._seal(referral_id, content)))
            s.log("system", "receive", referral_id, bytes=len(packet))
            s.log("system", "read", referral_id, unsure=content["unsure"], vision=vision, page=r.page)
            self._log_checks(referral_id, content)
            self._open(referral_id, 1, content)

    def _checked(self, values, unsure, page, note) -> dict:
        return {"values": values, "unsure": unsure, "page": page, "note": note,
                "checks": checks.run(values, self.registry), "prior_auth": prior_auth.check(values["requested_service"])}

    def _log_checks(self, rid, content):
        c = content["checks"]
        self.s.log("system", "check", rid, missing=c["missing"], npi=c["npi"]["status"],
                   codes=[x["status"] for x in c["codes"]], prior_auth=content["prior_auth"]["result"])

    def _open(self, rid, version, content):
        s = self.s
        s.db.execute("UPDATE proposal SET state = 'replaced' WHERE referral_id = ? AND state = 'proposed'", (rid,))
        for action, detail in propose(content):
            s.db.execute("INSERT INTO proposal (referral_id, version, action, detail, created_at) VALUES (?,?,?,?,?)",
                         (rid, version, action, s.lock(json.dumps(detail).encode(), f"proposal:{rid}"), s.stamp()))
            s.log("system", "propose", rid, step=action)

    def _seal(self, rid, content) -> bytes:
        return self.s.lock(json.dumps(content).encode(), f"content:{rid}")

    def _content(self, rid) -> dict:
        row = self.s.db.execute("SELECT content, purged_at FROM referral WHERE referral_id = ?", (rid,)).fetchone()
        if row is None:
            raise KeyError(rid)
        if row["content"] is None:
            raise LookupError(f"patient content was deleted on {row['purged_at'][:10]}")
        return json.loads(self.s.unlock(row["content"], f"content:{rid}"))

    # ---- looking
    def waiting(self) -> list[dict]:
        """The work list. No patient details, so it needs no access line."""
        return [dict(r) for r in self.s.db.execute("""
            SELECT r.referral_id, r.received_at, r.purged_at, sum(p.state = 'proposed') AS open,
                   group_concat(CASE WHEN p.state = 'proposed' THEN p.action END) AS steps
            FROM referral r LEFT JOIN proposal p USING (referral_id) GROUP BY r.referral_id ORDER BY r.referral_id""")]

    def view(self, rid: str, person: str) -> dict:
        """The fields, the checks and the open steps. Logged: who looked at which referral."""
        _named(person)
        with self.s as s:
            content = self._content(rid)
            steps = [{"proposal_id": r["proposal_id"], "action": r["action"], "state": r["state"],
                      "detail": json.loads(s.unlock(r["detail"], f"proposal:{rid}"))}
                     for r in s.db.execute("SELECT * FROM proposal WHERE referral_id = ? ORDER BY proposal_id", (rid,))]
            s.log(person, "view", rid)
        return content | {"steps": steps}

    def packet(self, rid: str, person: str) -> bytes:
        _named(person)
        with self.s as s:
            row = s.db.execute("SELECT packet FROM referral WHERE referral_id = ?", (rid,)).fetchone()
            if row is None or row["packet"] is None:
                raise LookupError("the packet was deleted")
            data = s.unlock(row["packet"], f"packet:{rid}")
            s.log(person, "view_packet", rid)
        return data

    # ---- a person's work
    def correct(self, rid: str, person: str, changes: dict) -> None:
        """A person has compared the fields with the page: apply what they typed and check everything again.

        Raises ValueError, and changes nothing, when a typed value is not usable.
        """
        _named(person)
        new = {}
        for f, v in changes.items():
            if f not in FIELDS:
                raise ValueError(f"unknown field {f}")
            if f == "signature_present":
                new[f] = bool(v)
            elif v in (None, "", []):
                new[f] = None
            else:
                new[f] = CLEAN[f](v)
                if new[f] is None:
                    raise ValueError(f"cannot use this {NAMES[f]}")
        old = self._content(rid)
        content = self._checked(old["values"] | new, [], old["page"], old["note"])
        with self.s as s:
            if self._content(rid) != old:
                raise ValueError("someone else changed this referral: open it again")
            version = s.db.execute("UPDATE referral SET content = ?, version = version + 1 WHERE referral_id = ? "
                                   "RETURNING version", (self._seal(rid, content), rid)).fetchone()[0]
            s.log(person, "correct", rid, fields=sorted(f for f in new if new[f] != old["values"][f]),
                  compared_with_page=True)
            self._log_checks(rid, content)
            self._open(rid, version, content)

    def decide(self, proposal_id: int, person: str, approve: bool) -> int | None:
        """Record a person's decision. Approving writes the output file, if the step has one, and returns its ID."""
        _named(person)
        verdict = "approved" if approve else "rejected"
        with self.s as s:
            p = s.db.execute("SELECT * FROM proposal WHERE proposal_id = ?", (proposal_id,)).fetchone()
            if p is None:
                raise KeyError(proposal_id)
            rid = p["referral_id"]
            if approve and p["action"] in ("check_reading", "check_npi_again"):
                raise ValueError("this step is done by comparing the fields with the page and saving them")
            s.db.execute("INSERT INTO decision VALUES (?,?,?,?)", (proposal_id, verdict, person, s.stamp()))
            s.db.execute("UPDATE proposal SET state = ? WHERE proposal_id = ?", (verdict, proposal_id))
            s.log(person, verdict, rid, step=p["action"], proposal=proposal_id)
            if not approve:
                return None
            name, text = self._output(rid, p, self._content(rid))
            out = s.db.execute("INSERT INTO output_file (proposal_id, name, content, created_at) VALUES (?,?,?,?)",
                               (proposal_id, name, s.lock(text.encode(), f"output:{proposal_id}"), s.stamp())).lastrowid
            s.log("system", "write_file", rid, file=name, sent=False)
            return out

    def _output(self, rid, p, content) -> tuple[str, str]:
        if p["action"] == "build_270":
            return f"{rid}-270-TEST.txt", x12_270.build(content["values"], content["checks"], p["proposal_id"], self.s.now())
        detail = json.loads(self.s.unlock(p["detail"], f"proposal:{rid}"))
        if p["action"] == "ask_practice":               # names no patient: the practice finds it by the reference
            lines = [f"About your referral, our reference {rid}.", ""]
            if detail["missing"]:
                lines += ["We could not find:"] + [f"- {NAMES[f]}" for f in detail["missing"]] + [""]
            if detail["problems"]:
                lines += ["Please check:"] + [f"- {x}" for x in detail["problems"]] + [""]
            return f"{rid}-note-to-practice.txt", "\n".join(lines + ["Please send a corrected referral. Thank you."]) + "\n"
        return f"{rid}-prior-authorization.txt", f"Reference {rid}\n{detail['say']}\nBasis: {detail['source']}\n"

    def output(self, output_id: int, person: str) -> tuple[str, str]:
        _named(person)
        with self.s as s:
            r = s.db.execute("SELECT o.*, p.referral_id FROM output_file o JOIN proposal p USING (proposal_id) "
                             "WHERE output_id = ?", (output_id,)).fetchone()
            if r is None or r["content"] is None:
                raise LookupError("no such file, or it was deleted")
            text = s.unlock(r["content"], f"output:{r['proposal_id']}").decode()
            s.log(person, "open_file", r["referral_id"], file=r["name"])
        return r["name"], text

    def outputs(self, rid: str) -> list[dict]:
        return [dict(r) for r in self.s.db.execute(
            "SELECT output_id, name, o.created_at, o.content IS NULL AS deleted FROM output_file o "
            "JOIN proposal p USING (proposal_id) WHERE p.referral_id = ?", (rid,))]


def _named(person: str) -> None:
    if len(person.strip()) < 2 or person.strip().lower() == "system":
        raise ValueError("a person's name is needed")


def without_identity(content: dict, ref: str) -> dict:
    """A row for counting and reporting: no name, birth date, member ID, NPI or exact codes, and no real reference.

    Follows the idea of de-identification (leave out what points to a person). It has not been assessed against the
    HIPAA Safe Harbor or Expert Determination methods.
    """
    c = content["checks"]
    return {"row": ref, "missing": c["missing"], "npi": c["npi"]["status"],
            "code_groups": sorted({x["code"][0] for x in c["codes"]}), "prior_auth": content["prior_auth"]["result"],
            "complete": c["complete"]}
