"""Read-only customer record sections shared by customers and staff."""
import streamlit as st

import api
import ui


def customer_record(customer_id, key):
    record = api.customer(customer_id)
    st.markdown(f"**{ui.pick(record, 'name', default=customer_id)}** · {customer_id} · "
                f"{ui.fmt(record.get('city'))} · {ui.fmt(record.get('employment'))}")
    loans = record.get("loans") or []
    st.subheader("Loans")
    if not loans:
        st.info("**No active loans on file yet.**  \nYou can still ask about policies, for example "
                "“What documents are required for a new loan?”. New loan applications are handled at a branch.",
                icon=":material/account_balance:")
    else:
        ui.table(loans, columns=["loan_id", "product", "outstanding", "emi", "interest_rate", "rate_type",
                                 "maturity_date", "status", "principal", "tenure_months"],
                 hide=["customer_id", "previous_rate", "rate_changed_on"])
        st.subheader("Payment schedule")
        loan_id = st.selectbox("Loan", [x["loan_id"] for x in loans], key=f"{key}_loan_{customer_id}")
        with ui.guard():
            ui.table(api.payments(loan_id), "No payments scheduled.",
                     ["due_date", "amount_due", "status", "amount_paid", "paid_date", "note"],
                     hide=["payment_id", "loan_id"])

    st.subheader("Arrangements")
    ui.table(record.get("arrangements"), "No arrangements yet. Approved deferrals and date changes appear here.",
             hide=["customer_id"])
    st.subheader("Documents")
    ui.table(record.get("documents"), "No documents on file yet.", hide=["customer_id"])
