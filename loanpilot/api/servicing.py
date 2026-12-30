import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import insert, select, update

from .. import agents, db, policies, rules
from ..config import settings
from ..security import STAFF, current_user, require, staff_only

router = APIRouter(tags=["servicing"])
member = require("customer", *STAFF)  # administrators have no access to loan data
ADMIN_EVENTS = ("login_", "registration_", "password_", "email_", "user_", "invite_")


def _own(user, customer_id):
    if user["role"] == "customer" and user["customer_id"] != customer_id:
        raise HTTPException(403, "You can only see your own records.")


def _customer(conn, customer_id):
    record = db.one(conn, select(db.customers).where(db.customers.c.customer_id == customer_id))
    if not record:
        raise HTTPException(404, "Customer not found.")
    return record


@router.get("/customers")
def customers(user=Depends(staff_only)):
    with db.engine.connect() as conn:
        return db.many(conn, select(db.customers.c.customer_id, db.customers.c.name).order_by(db.customers.c.customer_id))


@router.get("/customers/{customer_id}")
def customer(customer_id: str, user=Depends(member)):
    _own(user, customer_id)
    with db.engine.connect() as conn:
        record = _customer(conn, customer_id)
        for key, table in (("loans", db.loans), ("arrangements", db.arrangements), ("documents", db.documents)):
            record[key] = db.many(conn, select(table).where(table.c.customer_id == customer_id))
    return record


@router.get("/loans/{loan_id}/payments")
def payments(loan_id: str, user=Depends(member)):
    with db.engine.connect() as conn:
        loan = db.one(conn, select(db.loans).where(db.loans.c.loan_id == loan_id))
        if not loan:
            raise HTTPException(404, "Loan not found.")
        _own(user, loan["customer_id"])
        return db.many(conn, select(db.payments).where(db.payments.c.loan_id == loan_id).order_by(db.payments.c.due_date))


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=4000)
    customer_id: str | None = None
    loan_id: str | None = None


@router.post("/ask")
def ask(body: AskIn, user=Depends(member)):
    customer_id = user["customer_id"] if user["role"] == "customer" else body.customer_id
    if body.customer_id and user["role"] == "customer":
        _own(user, body.customer_id)
    if not customer_id:
        raise HTTPException(422, "Choose a customer.")
    with db.engine.begin() as conn:
        result = agents.run(conn, user, _customer(conn, customer_id), body.question.strip(), body.loan_id)
    if user["role"] == "customer":  # internal working stays with staff
        for key in ("trace", "draft_reply", "policy_checks"):
            result.pop(key, None)
    return result


@router.get("/approvals")
def approvals(status: str | None = None, user=Depends(staff_only)):
    query = select(db.approvals).order_by(db.approvals.c.created_at.desc())
    if status:
        query = query.where(db.approvals.c.status == status)
    with db.engine.connect() as conn:
        items = db.many(conn, query)
    for item in items:
        item["can_decide"] = item["tier"] < 3 or user["role"] == "supervisor"
    return items


class DecisionIn(BaseModel):
    decision: str
    note: str = Field("", max_length=500)


def execute(conn, approval):
    """Apply an approved action. Eligibility is re-checked against current data."""
    loan = db.one(conn, select(db.loans).where(db.loans.c.loan_id == approval["loan_id"]))
    params = approval["params"] or {}
    checks, ctx = rules.evaluate(conn, loan, approval["action"], params)
    failed = [c["check"] for c in checks if not c["passed"]]
    if failed:
        return False, "No longer eligible: " + "; ".join(failed)
    today = str(settings.demo_date)
    loan_q = update(db.loans).where(db.loans.c.loan_id == loan["loan_id"])
    status = "active"
    if approval["action"] == "defer_payment":
        if ctx["next"]["payment_id"] != params.get("payment_id"):
            return False, "The instalment has changed since this was proposed."
        interest = round(loan["outstanding"] * loan["interest_rate"] / 1200, 2)
        maturity = db.add_months(date.fromisoformat(loan["maturity_date"]), 1)
        conn.execute(update(db.payments).where(db.payments.c.payment_id == params["payment_id"]).values(
            status="deferred", note="Moved to end of term"))
        conn.execute(insert(db.payments).values(
            payment_id=f"P-{loan['loan_id']}-D{uuid.uuid4().hex[:6]}", loan_id=loan["loan_id"],
            due_date=str(maturity), amount_due=ctx["next"]["amount_due"], status="due",
            note=f"Deferred from {ctx['next']['due_date']}"))
        conn.execute(loan_q.values(outstanding=round(loan["outstanding"] + interest, 2),
                                   maturity_date=str(maturity), tenure_months=loan["tenure_months"] + 1))
        kind, result = "payment_deferral", f"The {ctx['next']['due_date']} instalment moved to {maturity}; maturity extended by one month."
    elif approval["action"] == "change_due_date":
        rows = db.many(conn, select(db.payments).where(db.payments.c.loan_id == loan["loan_id"],
                                                       db.payments.c.status == "due", db.payments.c.due_date >= today))
        for row in rows:
            old = date.fromisoformat(row["due_date"])
            new = db.add_months(old, 0, params["day"])
            if str(new) < today:
                new = db.add_months(old, 1, params["day"])
            conn.execute(update(db.payments).where(db.payments.c.payment_id == row["payment_id"]).values(due_date=str(new)))
        kind, result = "due_date_change", f"Due day changed to {params['day']}."
    else:
        kind, result, status = "restructuring_review", "Restructuring review opened. Loan terms unchanged.", "under_review"
    conn.execute(insert(db.arrangements).values(
        arrangement_id="ARR-" + uuid.uuid4().hex[:8].upper(), customer_id=loan["customer_id"],
        loan_id=loan["loan_id"], type=kind, effective_date=today, status=status, detail=result))
    return True, result


@router.post("/approvals/{approval_id}/decision")
def decide(approval_id: str, body: DecisionIn, user=Depends(staff_only)):
    if body.decision not in ("approve", "reject"):
        raise HTTPException(422, "Decision must be approve or reject.")
    a = db.approvals.c
    with db.engine.begin() as conn:
        approval = db.one(conn, select(db.approvals).where(a.approval_id == approval_id))
        if not approval:
            raise HTTPException(404, "Approval not found.")
        if approval["tier"] >= 3 and user["role"] != "supervisor":
            raise HTTPException(403, "Tier 3 decisions need a supervisor.")
        # claim first so two people cannot execute the same action
        claimed = conn.execute(update(db.approvals).where(a.approval_id == approval_id, a.status == "pending").values(
            status="rejected" if body.decision == "reject" else "approved", decided_by=user["user_id"],
            decided_at=db.now(), note=body.note.strip() or None))
        if not claimed.rowcount:
            raise HTTPException(409, "This approval has already been decided.")
        status, result = "rejected", "Rejected. Nothing was changed."
        if body.decision == "approve":
            ok, result = execute(conn, approval)
            status = "approved" if ok else "failed"
        conn.execute(update(db.approvals).where(a.approval_id == approval_id).values(status=status, result=result))
        db.audit(conn, user["user_id"], f"approval_{status}", f"{approval_id}: {result}",
                 approval["run_id"], approval["customer_id"])
    return {"approval_id": approval_id, "status": status, "result": result}


class SimIn(BaseModel):
    paid_instalments: int = Field(ge=0, le=600)
    deferrals_last_12m: int = Field(ge=0, le=12)
    days_to_due: int = Field(ge=-365, le=365)
    overdue: bool


@router.post("/simulate/deferral")
def simulate(body: SimIn, user=Depends(staff_only)):
    checks = rules.deferral_checks(body.paid_instalments, body.deferrals_last_12m, body.days_to_due, body.overdue)
    return {"eligible": all(c["passed"] for c in checks), "checks": checks, "input": body.model_dump()}


@router.get("/policies/search")
def search(q: str, user=Depends(staff_only)):
    return policies.search(q[:200], 6)


@router.get("/audit")
def audit(user=Depends(current_user)):
    if user["role"] == "customer":
        raise HTTPException(403, "Your role does not allow this.")
    with db.engine.connect() as conn:
        rows = db.many(conn, select(db.audit_log).order_by(db.audit_log.c.id.desc()).limit(500))
    if user["role"] == "admin":  # separation of duties: no servicing data
        rows = [r for r in rows if r["event_type"].startswith(ADMIN_EVENTS)]
    return rows
