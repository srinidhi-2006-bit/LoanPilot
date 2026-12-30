import hashlib
import mimetypes

import streamlit as st

import api
import ui
from views.auth import EMAIL
from views.staff import audit_log

ROLES = {"agent": "Loan servicing agent", "supervisor": "Supervisor", "relationship_manager": "Relationship manager"}


def workspace(user):
    regs, people, audit = ui.tabs(["Registrations", "Users & SMTP", "Audit"], "admin_tabs")
    if regs.open:
        with regs, ui.guard():
            _registrations()
    if people.open:
        with people, ui.guard():
            _users(user)
    if audit.open:
        with audit, ui.guard():
            audit_log()


def _reg_id(reg):
    return ui.pick(reg, "registration_id", "id")


def _registrations():
    ui.show_flash()
    everything = ui.rows(api.registrations(), "registrations")
    state = lambda r: str(ui.pick(r, "status", default="pending")).lower()
    for column, name in zip(st.columns(3), ("pending", "approved", "rejected")):
        column.metric(name.capitalize(), sum(state(r) == name for r in everything), border=True)
    choice = st.segmented_control("Status", ["Pending", "Approved", "Rejected", "All"],
                                  default="Pending", required=True, key="reg_filter")
    shown = everything if choice == "All" else [r for r in everything if state(r) == choice.lower()]
    ui.table(shown, "No registrations with this status.",
             ["registration_id", "name", "requested_role", "email", "mobile", "status", "submitted_at"],
             hide=["user_id", "decided_by", "decided_at", "reason", "employee_id", "branch"])
    if not shown:
        return
    names = {_reg_id(r): ui.pick(r, "name", default="") for r in shown}
    reg_id = st.selectbox("Inspect registration", list(names), format_func=lambda i: f"{i} · {names[i]}")
    with st.container(border=True):
        _inspector(reg_id)


def _inspector(reg_id):
    detail = api.registration(reg_id)
    reg = detail["registration"]
    status, requested = reg["status"], reg["requested_role"]
    ui.show_status(status)
    st.subheader(reg["name"])
    fields = ("requested_role", "email", "mobile", "employee_id", "branch", "submitted_at", "decided_at", "reason")
    ui.table([{"field": ui.label(k), "value": ui.fmt(reg[k])} for k in fields if reg.get(k)])
    for warning in detail.get("warnings", []) if status == "pending" else []:
        st.warning(warning, icon=":material/warning:")
    _documents(reg_id, detail.get("documents", []))

    match = detail.get("match")
    if requested == "customer" and status == "pending":
        st.markdown("**Match to a customer record (by mobile number)**")
        if match:
            ui.table([match])
    if status != "pending":
        st.caption("This registration has already been decided.")
        return

    st.markdown("**Decision**")
    body = {}
    if requested == "customer":
        options = []
        if match and not match["already_linked"]:
            options = [f"Link to {match['customer_id']} · {match['name']}", "Link a different customer ID"]
        else:
            options = ([] if match else ["Create a new customer record"]) + ["Link a different customer ID"]
        choice = st.radio("Customer record", options, key=f"link_{reg_id}")
        if choice.startswith("Create"):
            body = {"create_new_customer": True}
        elif choice == "Link a different customer ID":
            body = {"customer_id": st.text_input("Customer ID", key=f"manual_{reg_id}", placeholder="C001").strip()}
        else:
            body = {"customer_id": match["customer_id"]}
    else:
        body["role"] = st.selectbox("Access level to grant", list(ROLES), format_func=ROLES.get, key=f"role_{reg_id}")

    if st.button("Approve and e-mail a set-password link", type="primary", key=f"approve_{reg_id}",
                 icon=":material/check:"):
        if requested == "customer" and not body.get("customer_id") and not body.get("create_new_customer"):
            st.error("Enter the customer ID to link.")
        else:
            with ui.guard():
                result = api.approve_registration(reg_id, body)
                ui.flash(f"Approved. User {result['user_id']} created.", result.get("mail"))
                st.rerun()
    with st.form(f"reject_{reg_id}"):
        reason = st.text_area("Reason for rejection (sent to the applicant)", max_chars=500)
        rejected = st.form_submit_button("Reject registration", icon=":material/block:")
    if rejected:
        if len(reason.strip()) < 5:
            st.error("Give a rejection reason of at least 5 characters.")
        else:
            with ui.guard():
                result = api.reject_registration(reg_id, reason.strip())
                ui.flash(f"Registration {reg_id} rejected.", result.get("mail"))
                st.rerun()


def _documents(reg_id, documents):
    st.markdown("**Documents**")
    if not documents:
        st.caption("No documents uploaded.")
    for doc in documents:
        doc_id = ui.pick(doc, "doc_id", "id")
        filename = ui.pick(doc, "filename", "name", default=f"document-{doc_id}")
        key = f"doc_{reg_id}_{doc_id}"
        with st.container(horizontal=True, vertical_alignment="center"):
            st.text(f"{ui.label(ui.pick(doc, 'doc_type', 'kind', default='Document'))}: {filename}")
            if st.button("Preview", key=f"load_{key}"):
                with ui.guard():
                    st.session_state[key] = api.registration_document(reg_id, doc_id)
        content = st.session_state.get(key)
        if content is None:
            continue
        digest = hashlib.sha256(content).hexdigest()
        expected = ui.pick(doc, "sha256")
        st.code(f"SHA-256  {digest}", language=None, wrap_lines=True)
        if expected and expected.lower() != digest:
            st.error("Integrity check failed: the hash differs from the one recorded at upload.")
        elif expected:
            st.success("Hash matches the one recorded at upload.")
        if content[:4] == b"\x89PNG" or content[:3] == b"\xff\xd8\xff":
            st.image(content, width=360)
        st.download_button("Download", content, file_name=filename, key=f"dl_{key}", on_click="ignore",
                           mime=mimetypes.guess_type(filename)[0] or "application/octet-stream")


def _mail_panel(me):
    with st.container(border=True):
        st.subheader("E-mail delivery")
        info = api.mail_status()
        st.markdown(f"**Mode:** {info['mode']}  ·  **From:** {info['from_name']} <{info['from']}>  ·  "
                    f"**Reply-To:** {info['reply_to']}")
        icons = {True: "✅ OK", False: "⚠️ Attention", None: "• Unknown"}
        ui.table([{"status": icons[c["ok"]], "check": c["check"], "detail": c["detail"]} for c in info["checks"]])
        st.caption(f"Last delivery: {info['last_delivery']['detail']} These checks cannot tell whether a recipient's "
                   "provider filed a message as spam. See docs/EMAIL_DELIVERABILITY.md.")
        with st.form("smtp", border=False):
            to = st.text_input("Send a test message to", value=me.get("email", ""))
            sent = st.form_submit_button("Send test e-mail", icon=":material/send:")
        if sent:
            if not EMAIL.match(to.strip()):
                st.error("Enter a valid e-mail address.")
            else:
                with ui.guard():
                    ui.show_mail(api.test_email(to.strip())["mail"])


def _users(me):
    ui.show_flash()
    _mail_panel(me)
    st.subheader("Users")
    people = api.users()
    ui.table(people, "No users yet.")
    by_id = {u["user_id"]: u for u in people}
    user_id = st.selectbox("Manage user", list(by_id), format_func=lambda i: f"{by_id[i]['name']} ({i})")
    status = by_id[user_id]["status"]
    ui.show_status(status)
    own = user_id == me["user_id"]
    target = "active" if status == "disabled" else "disabled"
    with st.container(horizontal=True):
        toggle = st.button("Enable user" if target == "active" else "Disable user",
                           disabled=own, key=f"toggle_{user_id}")
        resend = st.button("Resend invite", key=f"resend_{user_id}", icon=":material/mail:",
                           disabled=status != "invited")
    if own:
        st.caption("You cannot disable your own account.")
    if toggle:
        api.set_user_status(user_id, target)
        ui.flash(f"User {user_id} updated.")
        st.rerun()
    if resend:
        result = api.resend_invite(user_id)
        ui.flash(f"New invite issued for {user_id}.", result.get("mail"))
        st.rerun()
