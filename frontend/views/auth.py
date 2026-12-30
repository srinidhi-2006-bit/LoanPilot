import re

import streamlit as st

import api
import ui

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ID_PROOFS = {"pan_card": "PAN card", "aadhaar_masked": "Aadhaar (masked copy)", "passport": "Passport",
             "voter_id": "Voter ID", "driving_licence": "Driving licence", "employee_id_card": "Employee ID card"}
SUPPORTING = {"": "None", "address_proof": "Address proof", "income_proof": "Income proof",
              "bank_statement": "Bank statement"}
PASSWORD_RULE = ("At least 10 characters, with 3 of: lowercase, uppercase, digit, symbol. "
                 "Do not include your name or e-mail.")


def password_problem(password, confirm):
    if len(password) < 10:
        return "Password must be at least 10 characters."
    if password != confirm:
        return "Passwords do not match."
    return None


def set_password_view(token):
    _, middle, _ = st.columns([1, 2, 1])
    with middle:
        st.subheader("Set your password")
        st.caption(PASSWORD_RULE)
        with st.form("set_password"):
            password = st.text_input("New password", type="password")
            confirm = st.text_input("Repeat password", type="password")
            submitted = st.form_submit_button("Save password", type="primary", width="stretch")
        if submitted:
            problem = password_problem(password, confirm)
            if problem:
                st.error(problem)
            else:
                with ui.guard():
                    result = api.set_password(token, password)
                    st.query_params.clear()
                    st.session_state.clear()
                    st.session_state["login_identifier"] = result.get("login_id", "")
                    ui.flash("Password saved. Log in with your new password.")
                    st.rerun()
        if st.button("Go to login", type="tertiary", icon=":material/arrow_back:"):
            st.query_params.clear()
            st.rerun()


def public_view():
    _, middle, _ = st.columns([1, 2.6, 1])
    with middle:
        ui.show_flash()
        sign_in, register, forgot = ui.tabs(["Log in", "Register", "Forgot password"], "auth_tabs")
        if sign_in.open:
            with sign_in:
                _login()
        if register.open:
            with register:
                _register()
        if forgot.open:
            with forgot:
                _forgot()


def _login():
    with st.form("login"):
        identifier = st.text_input("E-mail or user ID", key="login_identifier")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Log in", type="primary", width="stretch")
    if not submitted:
        return
    if not identifier.strip() or not password:
        st.error("Enter your e-mail or user ID, and your password.")
        return
    with ui.guard():
        data = api.login(identifier.strip(), password)
        st.session_state.clear()
        st.session_state["token"] = data["access_token"]
        st.session_state["user"] = data["user"]
        st.rerun()


def _register():
    st.caption("An administrator checks your details and documents. If approved, you receive a link to set your "
               "password.")
    st.warning("Demo system: upload only synthetic or sample documents. Never upload real ID images.",
               icon=":material/science:")
    role = st.radio("I am a", ["Customer", "Loan servicing agent"], horizontal=True, key="reg_role")
    staff = role != "Customer"
    with st.form("register"):
        left, right = st.columns(2)
        name = left.text_input("Full name (as on your ID)")
        email = right.text_input("E-mail (your approval link is sent here)")
        mobile = left.text_input("Mobile number", placeholder="+91 98765 43210")
        employee_id = right.text_input("Employee ID") if staff else ""
        branch = left.text_input("Branch / team") if staff else ""
        proofs = list(ID_PROOFS)[::-1] if staff else list(ID_PROOFS)[:-1]
        proof_type = right.selectbox("Identity document", proofs, format_func=ID_PROOFS.get)
        proof = st.file_uploader("Identity document file (PDF, JPG or PNG, max 5 MB)",
                                 type=["pdf", "jpg", "jpeg", "png"])
        support_type = st.selectbox("Supporting document (optional)", list(SUPPORTING), format_func=SUPPORTING.get)
        support = st.file_uploader("Supporting file (optional)", type=["pdf", "jpg", "jpeg", "png"])
        agreed = st.checkbox("I confirm that all details and files are synthetic.")
        submitted = st.form_submit_button("Submit registration", type="primary")
    if not submitted:
        return

    problems = []
    if len(name.strip()) < 2:
        problems.append("Full name is required.")
    if not EMAIL.match(email.strip()):
        problems.append("Enter a valid e-mail address.")
    if not re.fullmatch(r"(\+?91|0)?\d{10}", re.sub(r"[\s\-()]", "", mobile)):
        problems.append("Enter a 10 digit mobile number (+91 is optional).")
    if staff and not (employee_id.strip() and branch.strip()):
        problems.append("Employee ID and branch are required for staff.")
    if not proof:
        problems.append("Upload your identity document.")
    if bool(support) != bool(support_type):
        problems.append("For a supporting document, choose its type and upload the file (or leave both empty).")
    if not agreed:
        problems.append("Confirm that the data is synthetic.")
    if problems:
        st.error("  \n".join(problems))
        return

    fields = {"role": "servicing_agent" if staff else "customer", "full_name": name, "email": email,
              "mobile": mobile, "id_proof_type": proof_type}
    if staff:
        fields.update(employee_id=employee_id, branch=branch)
    files = {"id_proof": (proof.name, proof.getvalue(), proof.type)}
    if support:
        fields["supporting_doc_type"] = support_type
        files["supporting_document"] = (support.name, support.getvalue(), support.type)
    with ui.guard():
        result = api.register(fields, files)
        st.success(result["message"], icon=":material/check_circle:")
        ui.show_mail(result.get("mail"))


def _forgot():
    with st.form("forgot"):
        identifier = st.text_input("E-mail or user ID")
        submitted = st.form_submit_button("Send reset link", type="primary", width="stretch")
    if submitted:
        if not identifier.strip():
            st.error("Enter your e-mail or user ID.")
            return
        with ui.guard():
            result = api.forgot_password(identifier.strip())
            st.success(result["message"])
            if result.get("console_mode"):
                st.warning("Mail is in console mode, so nothing is e-mailed. The administrator can find the message "
                           "in data/outbox.", icon=":material/mail:")
