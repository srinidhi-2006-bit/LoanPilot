import streamlit as st

import api
import ui
from views.common import customer_record

EXAMPLES = ["Can I defer my next payment?", "What is my outstanding balance?",
            "What documents are required for a new loan?"]


def workspace(user):
    customer_id = user.get("customer_id")
    ask_tab, loans_tab = ui.tabs(["Ask", "My loans"], "customer_tabs")
    if not customer_id:
        st.warning("Your login is not linked to a customer record yet. Contact your branch.")
        return
    if ask_tab.open:
        with ask_tab, ui.guard():
            _ask(customer_id)
    if loans_tab.open:
        with loans_tab, ui.guard():
            customer_record(customer_id, "mine")


def _ask(customer_id):
    loans = api.customer(customer_id).get("loans") or []
    with st.container(horizontal=True):
        for text in EXAMPLES:
            st.button(text, on_click=st.session_state.__setitem__, args=("cust_question", text))
    with st.form("customer_ask"):
        loan_id = None
        if len(loans) > 1:
            loan_id = st.selectbox("Loan", [x["loan_id"] for x in loans])
        question = st.text_area("Your question", key="cust_question", max_chars=2000)
        submitted = st.form_submit_button("Ask LoanPilot", type="primary")
    if submitted:
        st.session_state.pop("cust_answer", None)
        if len(question.strip()) < 2:
            st.error("Type a question first.")
        else:
            with st.spinner("Checking your account and policies…"):
                st.session_state["cust_answer"] = api.ask(question.strip(), customer_id, loan_id)
    result = st.session_state.get("cust_answer")
    if result:
        ui.show_status(result["status"])
        ui.card("Answer", result["answer"])
        if result.get("documents"):
            st.subheader("Documents")
            ui.table(result["documents"], hide=["clause_id"])
        if result.get("citations"):
            ui.citations(result["citations"])
