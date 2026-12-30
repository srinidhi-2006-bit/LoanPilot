"""LoanPilot front end. Run from this folder: streamlit run app.py"""
import streamlit as st

import api
import ui
from views import admin, auth, customer, staff

st.set_page_config(page_title="LoanPilot", page_icon=":material/account_balance:", layout="wide",
                   initial_sidebar_state="auto")

WORKSPACES = {
    "admin": ("Administrator", admin.workspace),
    "administrator": ("Administrator", admin.workspace),
    "customer": ("Customer", customer.workspace),
    "agent": ("Loan servicing agent", staff.workspace),
    "supervisor": ("Supervisor", staff.workspace),
    "relationship_manager": ("Relationship manager", staff.workspace),
}


def sidebar(user, role_label, health):
    with st.sidebar:
        st.caption("SIGNED IN AS")
        st.subheader(ui.pick(user, "name", "full_name", default="User"))
        st.html(ui.badge(role_label, "info", "●"))
        st.text(f"ID: {user['user_id']}\n{user['email']}")
        with st.expander("Change password", icon=":material/key:"):
            with st.form("change_password", clear_on_submit=True, border=False):
                current = st.text_input("Current password", type="password")
                new = st.text_input("New password", type="password")
                confirm = st.text_input("Confirm new password", type="password")
                submitted = st.form_submit_button("Update password", width="stretch")
            if submitted:
                problem = "Enter your current password." if not current else auth.password_problem(new, confirm)
                if problem:
                    st.error(problem)
                else:
                    with ui.guard():
                        st.session_state["token"] = api.change_password(current, new)["access_token"]
                        st.success("Password updated.")
        st.divider()
        st.caption("SYSTEM")
        st.html(f'<div class="lp-badges">{ui.health_badges(health)}</div>')
        st.text(f"Date used for rules: {ui.fmt(ui.pick(health, 'demo_date'))}\n"
                f"Version: {ui.pick(health, 'version', default='not reported')}\n"
                f"API: {api.BASE_URL}")
        if st.button("Log out", width="stretch", icon=":material/logout:"):
            st.session_state.clear()
            st.rerun()


def main():
    st.html(ui.CSS)
    health = api.health()
    ui.header(health)

    token = st.query_params.get("token")
    if token:
        auth.set_password_view(token)
        return
    if not st.session_state.get("token"):
        auth.public_view()
        return

    user = st.session_state.get("user") or {}
    role = str(ui.pick(user, "role", default="")).lower()
    if role not in WORKSPACES:
        st.error("Your account has no recognised role. Contact an administrator.")
        if st.button("Log out"):
            st.session_state.clear()
            st.rerun()
        return
    role_label, workspace = WORKSPACES[role]
    sidebar(user, role_label, health)
    workspace(user)


try:
    main()
except api.SessionExpired:
    st.session_state.clear()
    ui.flash("Your session has expired. Please log in again.")
    st.rerun()
