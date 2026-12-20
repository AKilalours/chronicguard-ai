"""Referral intake: the page where a person checks what was read and decides each step.

    export REFERRALS_KEY=$(python -m src.referrals.store newkey)      # keep it: without it the records stay locked
    streamlit run dashboard/referrals.py

There is no upload. The page works only on the invented packets in this repository, so a real patient's document
cannot be put into it.
"""

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.referrals import pages  # noqa: E402
from src.referrals.checks import NAMES  # noqa: E402
from src.referrals.generate import PACKETS  # noqa: E402
from src.referrals.invent import FIELDS  # noqa: E402
from src.referrals.store import KeyMissing, Store  # noqa: E402
from src.referrals.workflow import ACTIONS, Desk  # noqa: E402

st.set_page_config(page_title="Referral intake", layout="wide")
st.title("Referral intake")
st.info("Every patient here is invented. The system proposes, a person decides, and nothing is ever sent.")

try:
    desk = Desk(Store())
except KeyMissing as e:
    st.error(str(e))
    st.stop()

person = st.sidebar.text_input("Your name", help="Written to the audit log with everything you open or decide.").strip()
if len(person) < 2 or person.lower() == "system":
    st.write("Type your name on the left to start. It goes into the audit log.")
    st.stop()

work = desk.waiting()
have = {w["referral_id"] for w in work}
fresh = [p.name for p in sorted((PACKETS / "dev").iterdir()) if p.stem not in have]
with st.sidebar.form("take"):
    name = st.selectbox("Take in an invented packet", fresh)
    if st.form_submit_button("Read it") and name:
        with st.spinner("Reading the page"):
            desk.receive(Path(name).stem, (PACKETS / "dev" / name).read_bytes())
        st.session_state["open"] = Path(name).stem
        st.rerun()

queue, log = st.tabs(["Work list", "Audit log"])

with log:
    st.write("The log is unbroken." if desk.s.audit_intact() else "**The log has been changed outside the app.**")
    st.dataframe([{k: x[k] for k in ("at", "actor", "action", "referral_id", "detail")}
                  for x in reversed(desk.s.audit_lines())], width="stretch", hide_index=True)

with queue:
    if not work:
        st.write("Nothing here yet. Take in a packet on the left.")
        st.stop()
    live = [w["referral_id"] for w in work if not w["purged_at"]]
    if not live:
        st.write("All referrals are past their retention time and their content was deleted.")
        st.stop()
    left = {w["referral_id"]: w["open"] or 0 for w in work}
    want = st.session_state.get("open")
    rid = st.selectbox("Referral", live, index=live.index(want) if want in live else 0,
                       format_func=lambda r: f"{r}   ({left[r]} to decide)" if left[r] else f"{r}   (done)")
    # One access line per opening, not one per redraw of the page.
    if st.session_state.get("seen") != (rid, person):
        st.session_state["page"] = pages.open_pages(desk.packet(rid, person))
        st.session_state["seen"] = (rid, person)
        st.session_state.pop("view", None)
    if "view" not in st.session_state:
        st.session_state["view"] = desk.view(rid, person)
    v = st.session_state["view"]

    def done(message: str) -> None:
        st.session_state.pop("view", None)
        st.session_state["open"] = rid
        st.session_state["said"] = message
        st.rerun()

    if said := st.session_state.pop("said", None):
        st.success(said)
    paper, form = st.columns([1, 1])
    paper.image(st.session_state["page"][v["page"] - 1], width="stretch")
    with form:
        if v["note"]:
            st.warning(v["note"])
        with st.form(f"fields-{rid}"):
            st.subheader("What was read")
            typed, sides = {}, st.columns(2)
            for n, f in enumerate(FIELDS):
                box = sides[n % 2]
                mark = "  **check this**" if f in v["unsure"] else ""
                val = v["values"][f]
                if f == "signature_present":
                    typed[f] = box.checkbox(f"Signed by hand{mark}", value=bool(val), key=f"{rid}-{f}")
                else:
                    text = ", ".join(val) if isinstance(val, list) else (val or "")
                    typed[f] = box.text_input(NAMES[f][0].upper() + NAMES[f][1:] + mark, value=text, key=f"{rid}-{f}")
            if st.form_submit_button("I compared this with the page. Save and check again"):
                try:
                    desk.correct(rid, person, typed)
                except ValueError as e:
                    st.error(str(e).capitalize())
                else:
                    done("Saved and checked again.")

        st.subheader("Checks")
        c = v["checks"]
        npi = {"registered": f"NPI registered: {c['npi'].get('name', '')}", "missing": "No NPI",
               "invalid": "NPI is wrong: " + c["npi"]["why"], "not_found": "NPI not in the registry",
               "could_not_check": "NPI: could not check, the registry did not answer"}[c["npi"]["status"]]
        st.write("- " + npi)
        for x in c["codes"]:
            st.write(f"- {x['code']}: {x['text'] or x['why']}" + ("" if x["status"] == "valid" else f" ({x['why']})"))
        st.write("- Not found: " + (", ".join(NAMES[f] for f in c["missing"]) or "nothing missing"))
        st.write("- " + v["prior_auth"]["say"])

        st.subheader("Next steps")
        for s in [s for s in v["steps"] if s["state"] == "proposed"]:
            with st.container(border=True):
                st.write(f"**{ACTIONS[s['action']]}**")
                if s["action"] in ("check_reading", "check_npi_again"):
                    st.caption("Done with the save button above.")
                    continue
                for line in s["detail"].get("problems", []) + [NAMES[f] for f in s["detail"].get("missing", [])]:
                    st.write(f"- {line}")
                yes, no = st.columns(2)
                for col, label, ok in ((yes, "Approve", True), (no, "Reject", False)):
                    if col.button(label, key=f"{label}-{s['proposal_id']}", width="stretch"):
                        desk.decide(s["proposal_id"], person, ok)
                        done("Approved. The file is below; nothing was sent." if ok else "Rejected.")
        for o in desk.outputs(rid):
            if st.button(f"Open {o['name']}", key=f"open-{o['output_id']}"):
                st.code(desk.output(o["output_id"], person)[1], language=None)
