"""Deterministic eligibility rules. No LLM is involved in any decision."""
from datetime import date

from sqlalchemy import select

from . import db
from .config import settings


def check(clause_id, name, passed, detail):
    return {"clause": clause_id, "check": name, "passed": bool(passed), "detail": detail}


def deferral_checks(paid, deferrals, days_to_due, overdue):
    return [
        check("DEF-1.1", "At least 6 instalments paid", paid >= 6, f"{paid} paid (minimum 6)"),
        check("DEF-1.2", "No overdue instalment", not overdue, "Overdue instalment found" if overdue else "Nothing overdue"),
        check("DEF-1.3", "Fewer than 1 deferral in 12 months", deferrals < 1, f"{deferrals} in the last 12 months"),
        check("DEF-1.4", "At least 5 days before the due date", days_to_due >= 5, f"{days_to_due} days to due date"),
    ]


def loan_context(conn, loan):
    rows = db.many(conn, select(db.payments).where(db.payments.c.loan_id == loan["loan_id"]).order_by(db.payments.c.due_date))
    today = settings.demo_date
    upcoming = next((p for p in rows if p["status"] == "due" and p["due_date"] >= str(today)), None)
    past = db.many(conn, select(db.arrangements).where(db.arrangements.c.loan_id == loan["loan_id"]))
    return {
        "paid": sum(p["status"] == "paid" for p in rows),
        "overdue": any(p["status"] == "overdue" or (p["status"] == "due" and p["due_date"] < str(today)) for p in rows),
        "next": upcoming,
        "days_to_due": (date.fromisoformat(upcoming["due_date"]) - today).days if upcoming else -1,
        "deferrals": sum(a["type"] == "payment_deferral" and 0 <= (today - date.fromisoformat(a["effective_date"])).days < 365
                         for a in past),
        "arrangements": len(past),
    }


def evaluate(conn, loan, action, params=None):
    ctx = loan_context(conn, loan)
    active = check("LOAN", "Loan is active with an upcoming instalment", loan["status"] == "active" and ctx["next"],
                   f"Status {loan['status']}")
    if action == "defer_payment":
        items = [active, *deferral_checks(ctx["paid"], ctx["deferrals"], ctx["days_to_due"], ctx["overdue"])]
        items.append(check("DEF-1.5", "Term can be extended by one month", loan["maturity_date"], "Maturity date on record"))
    elif action == "change_due_date":
        day = (params or {}).get("day", 0)
        items = [active,
                 check("DUE-1.1", "At least 3 instalments paid", ctx["paid"] >= 3, f"{ctx['paid']} paid"),
                 check("DUE-1.2", "No overdue instalment", not ctx["overdue"], "Overdue found" if ctx["overdue"] else "Nothing overdue"),
                 check("DUE-1.3", "Day is between 1 and 28", 1 <= day <= 28, f"Requested day {day}")]
    else:
        items = [active]
    return items, ctx
