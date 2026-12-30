import json
from datetime import datetime, timezone

import streamlit as st

import api
import ui
from views.common import customer_record

SCENARIOS = {
    "Job loss deferral": "Customer lost job and wants to defer next EMI",
    "Change due date": "Can I change my payment date to the 10th?",
    "Payment went up": "Why did my payment go up?",
    "Restructuring": "I need loan restructuring due to hardship",
    "Deferral limit": "How many deferrals are allowed?",
    "Off topic": "What is the weather today?",
}


def workspace(user):
    names = ["Servicing Desk", "Approvals", "Customer 360", "What-If Sandbox", "Audit", "System"]
    desk, queue, c360, sandbox, audit, system = ui.tabs(names, "staff_tabs")
    for tab, render in ((desk, _desk), (queue, _approvals), (c360, _customer_360),
                        (sandbox, _sandbox), (audit, audit_log), (system, _system)):
        if tab.open:
            with tab, ui.guard():
                render()


def _customer_picker(key):
    people = ui.rows(api.customers(), "customers")
    if not people:
        st.info("No customers are available to you.")
        return None
    names = {ui.pick(p, "customer_id", "id"): ui.pick(p, "name", "full_name", default="") for p in people}
    return st.selectbox("Customer", list(names), format_func=lambda i: f"{names[i]} ({i})", key=key)


def _desk():
    ui.show_flash()
    left, right = st.columns(2)
    with left:
        customer_id = _customer_picker("desk_customer")
    if customer_id is None:
        return
    loans = ui.rows(ui.pick(api.customer(customer_id), "loans", default=[]))
    loan_id = right.selectbox("Loan (optional)", [None] + [ui.pick(x, "loan_id", "id") for x in loans],
                              format_func=lambda i: "Any loan" if i is None else str(i),
                              key=f"desk_loan_{customer_id}")

    st.caption("Quick scenarios")
    with st.container(horizontal=True):
        for name, text in SCENARIOS.items():
            st.button(name, key=f"scn_{name}", on_click=st.session_state.__setitem__, args=("desk_request", text))
    request = st.text_area("Request", key="desk_request", max_chars=4000,
                           placeholder="Describe the servicing request…")
    if st.button("Run request", type="primary"):
        st.session_state.pop("desk_result", None)
        if not request.strip():
            st.error("Enter a request first.")
        else:
            with st.spinner("Running agent workflow…"):
                response = api.ask(request.strip(), customer_id, loan_id)
            st.session_state["desk_result"] = {
                "request": request.strip(), "customer_id": customer_id, "loan_id": loan_id,
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "generated_by": ui.pick(st.session_state["user"], "user_id", "id", "email"),
                "response": response,
            }

    packet = st.session_state.get("desk_result")
    # never show one customer's result under another selection
    if not packet or (packet["customer_id"], packet["loan_id"]) != (customer_id, loan_id):
        return
    result = packet["response"]
    cites = ui.pick(result, "citations", default=[])
    st.divider()
    ui.show_status(ui.pick(result, "status", default="answered"))
    cols = [*st.columns(2), *st.columns(2)]
    cols[0].metric("Intent", ui.label(ui.pick(result, "intent", default="—")), border=True)
    cols[1].metric("Tier", f"T{result.get('tier', 1)}", border=True)
    cols[2].metric("Citations", len(cites), border=True)
    cols[3].metric("Wording source", str(ui.pick(result, "wording_source", default="—")), border=True)

    if result.get("proposed_action"):
        st.warning(f"**Proposed action, waiting in Approvals ({result['approval_id']}).** {result['proposed_action']}",
                   icon=":material/gavel:")
    ui.card("Answer", ui.pick(result, "answer", "message", default="No answer text returned."))
    st.download_button("Export compliance packet (JSON)", json.dumps(packet, indent=2, default=str),
                       file_name=f"compliance_{ui.pick(result, 'run_id', default='packet')}.json",
                       mime="application/json", on_click="ignore", icon=":material/download:")
    draft = ui.pick(result, "draft_reply", "customer_reply")
    if draft:
        st.subheader("Draft customer reply")
        st.caption("Review before sending. Use the copy icon to copy it.")
        st.code(draft, language=None, wrap_lines=True)
    st.subheader("Deterministic policy checks")
    ui.checks(ui.pick(result, "policy_checks", "checks", default=[]))
    st.subheader("Documents")
    ui.table(result.get("documents"), "No documents needed for this request.")
    ui.citations(cites)
    with st.expander("Agent trace"):
        ui.table(ui.pick(result, "trace", "agent_trace", default=[]), "No trace returned.")


def _approvals():
    ui.show_flash()
    items = ui.rows(api.approvals(), "approvals")
    state = lambda a: str(ui.pick(a, "status", default="pending")).lower()
    pending_states = ("pending", "awaiting_approval")
    cols = st.columns(3)
    cols[0].metric("Pending", sum(state(a) in pending_states for a in items), border=True)
    cols[1].metric("Approved", sum(state(a) == "approved" for a in items), border=True)
    cols[2].metric("Rejected", sum(state(a) == "rejected" for a in items), border=True)
    choice = st.segmented_control("Status", ["Pending", "Approved", "Rejected", "Failed", "All"],
                                  default="Pending", required=True, key="appr_filter")
    wanted = {"Pending": pending_states, "Approved": ("approved",), "Rejected": ("rejected",),
              "Failed": ("failed",)}.get(choice)
    shown = [a for a in items if not wanted or state(a) in wanted]
    if not shown:
        st.info("Nothing in this queue.", icon=":material/inbox:")
    for item in shown:
        approval_id = ui.pick(item, "approval_id", "id")
        with st.container(border=True):
            st.html(ui.status_badge(state(item)))
            st.markdown(f"**Approval {approval_id}**")
            ui.card(ui.label(ui.pick(item, "action", "action_type", "intent", default="Proposed action")),
                    ui.pick(item, "summary", "description", default="No summary provided."))
            meta = [f"{ui.label(k)}: {ui.fmt(item[k])}" for k in
                    ("customer_id", "loan_id", "tier", "requested_by", "created_at", "decided_by", "decided_at",
                     "note", "result") if item.get(k) not in (None, "")]
            st.caption("  ·  ".join(meta).replace("_", "\\_"))
            if state(item) not in pending_states:
                continue
            if not item.get("can_decide"):
                st.info("Tier 3: only a supervisor can decide this.", icon=":material/lock:")
                continue
            note = st.text_input("Decision note (optional)", key=f"note_{approval_id}", max_chars=500)
            with st.container(horizontal=True):
                approve = st.button("Approve", key=f"ok_{approval_id}", type="primary")
                reject = st.button("Reject", key=f"no_{approval_id}")
            if approve or reject:
                with ui.guard():
                    done = api.decide(approval_id, "approve" if approve else "reject", note.strip())
                    st.session_state.pop("desk_result", None)
                    ui.flash(f"{approval_id} {done['status']}. {done['result']}")
                    st.rerun()


def _customer_360():
    customer_id = _customer_picker("c360_customer")
    if customer_id is not None:
        customer_record(customer_id, "c360")


def _sandbox():
    st.info("Read-only simulation. Nothing is changed on any account.", icon=":material/science:")
    with st.form("sandbox"):
        left, right = st.columns(2)
        body = {
            "paid_instalments": left.number_input("Paid instalments", 0, 600, 6),
            "deferrals_last_12m": right.number_input("Deferrals in last 12 months", 0, 12, 0),
            "days_to_due": left.number_input("Days to due date", -90, 90, 10),
            "overdue": right.toggle("Account is overdue"),
        }
        submitted = st.form_submit_button("Run simulation", type="primary")
    if submitted:
        st.session_state.pop("sim", None)
        st.session_state["sim"] = api.simulate_deferral(body)
    result = st.session_state.get("sim")
    if result:
        eligible = ui.pick(result, "eligible", default=False) is True
        st.html(ui.badge("Eligible" if eligible else "Not eligible", "good" if eligible else "muted",
                         "✓" if eligible else "⊘"))
        ui.checks(ui.pick(result, "checks", "policy_checks", default=[]))
        with st.expander("Computed JSON"):
            st.json(result)


def audit_log():
    st.caption("Append-only log, newest first. Read only.")
    ui.table(ui.rows(api.audit(), "events", "audit"), "No audit events yet.",
             ["ts", "actor", "event_type", "summary", "run_id", "customer_id"], hide=["id"])


def _system():
    st.subheader("Health")
    if st.button("Refresh health", icon=":material/refresh:"):
        api.health.clear()
        st.rerun()
    st.json(api.health() or {"status": "unreachable"})
    st.subheader("Policy search (RAG)")
    with st.form("policy_search"):
        query = st.text_input("Search policies", placeholder="e.g. deferral eligibility")
        submitted = st.form_submit_button("Search", type="primary")
    if submitted:
        st.session_state.pop("policy_hits", None)
        if query.strip():
            st.session_state["policy_hits"] = ui.rows(api.search_policies(query.strip()), "citations")
        else:
            st.error("Enter a search term.")
    if "policy_hits" in st.session_state:
        ui.citations(st.session_state["policy_hits"])
