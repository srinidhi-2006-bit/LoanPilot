from difflib import SequenceMatcher

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, insert, select, update

from .. import db, mailer
from ..config import settings
from ..security import STAFF, admin_only
from .auth import EMAIL, deliver, issue_link

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(admin_only)])


def _registration(conn, reg_id):
    reg = db.one(conn, select(db.registrations).where(db.registrations.c.registration_id == reg_id))
    if not reg:
        raise HTTPException(404, "Registration not found.")
    return reg


def _mask(email):
    return email[:2] + "***@" + email.split("@")[-1] if email else None


@router.get("/registrations")
def registrations(status: str | None = None):
    query = select(db.registrations).order_by(db.registrations.c.submitted_at.desc())
    if status:
        query = query.where(db.registrations.c.status == status)
    with db.engine.connect() as conn:
        return db.many(conn, query)


@router.get("/registrations/{reg_id}")
def registration(reg_id: str):
    with db.engine.connect() as conn:
        reg = _registration(conn, reg_id)
        docs = db.many(conn, select(db.reg_documents).where(db.reg_documents.c.registration_id == reg_id))
        match, warnings = None, []
        if reg["requested_role"] == "customer":
            record = db.one(conn, select(db.customers).where(db.customers.c.mobile == reg["mobile"]))
            if record:
                similar = round(SequenceMatcher(None, reg["name"].lower(), record["name"].lower()).ratio() * 100)
                linked = db.one(conn, select(db.users).where(db.users.c.customer_id == record["customer_id"]))
                match = {"customer_id": record["customer_id"], "name": record["name"], "city": record["city"],
                         "email_on_record": _mask(record["email"]), "name_similarity": similar,
                         "email_matches": (record["email"] or "").lower() == reg["email"],
                         "already_linked": bool(linked),
                         "active_loans": len(db.many(conn, select(db.loans.c.loan_id).where(
                             db.loans.c.customer_id == record["customer_id"], db.loans.c.status == "active")))}
                if similar < 80:
                    warnings.append(f"Name on record is only {similar}% similar. Check the identity document.")
                if linked:
                    warnings.append("This customer record already has a portal login.")
            else:
                warnings.append("No customer record has this mobile number. Create a new record or link by ID.")
        else:
            warnings.append("Check the employee ID against HR records before approving.")
    for doc in docs:
        doc.pop("stored_as")
    return {"registration": reg, "documents": docs, "match": match, "warnings": warnings}


@router.get("/registrations/{reg_id}/documents/{doc_id}")
def document(reg_id: str, doc_id: str, admin=Depends(admin_only)):
    with db.engine.begin() as conn:
        doc = db.one(conn, select(db.reg_documents).where(db.reg_documents.c.registration_id == reg_id,
                                                          db.reg_documents.c.doc_id == doc_id))
        if not doc:
            raise HTTPException(404, "Document not found.")
        db.audit(conn, admin["user_id"], "registration_doc_viewed", f"Viewed {doc['doc_type']} of {reg_id}")
    path = settings.data_dir / "uploads" / doc["stored_as"]
    if not path.is_file():
        raise HTTPException(404, "The stored file is missing.")
    return FileResponse(path, media_type=doc["mime"], filename=doc["filename"])


class ApproveIn(BaseModel):
    role: str | None = None
    customer_id: str | None = None
    create_new_customer: bool = False


@router.post("/registrations/{reg_id}/approve")
def approve(reg_id: str, body: ApproveIn, admin=Depends(admin_only)):
    with db.engine.begin() as conn:
        reg = _registration(conn, reg_id)
        claimed = conn.execute(update(db.registrations).where(
            db.registrations.c.registration_id == reg_id, db.registrations.c.status == "pending").values(
            status="approved", decided_at=db.now(), decided_by=admin["user_id"]))
        if not claimed.rowcount:
            raise HTTPException(409, "This registration has already been decided.")
        if db.one(conn, select(db.users).where(db.users.c.email == reg["email"])):
            raise HTTPException(409, "An account already uses this e-mail.")
        customer_id = None
        if reg["requested_role"] == "customer":
            if body.create_new_customer == bool(body.customer_id):
                raise HTTPException(422, "Choose exactly one: link an existing customer ID, or create a new record.")
            if body.create_new_customer:
                if db.one(conn, select(db.customers).where(db.customers.c.mobile == reg["mobile"])):
                    raise HTTPException(409, "A customer record already has this mobile number. Link it instead.")
                ids = conn.execute(select(db.customers.c.customer_id)).scalars()
                number = max([int(i[1:]) for i in ids if i[1:].isdigit()], default=0) + 1
                customer_id = f"C{number:03d}"
                conn.execute(insert(db.customers).values(customer_id=customer_id, name=reg["name"], email=reg["email"],
                                                         mobile=reg["mobile"], city=None, employment=None,
                                                         created_at=db.now()))
            else:
                customer_id = body.customer_id.strip().upper()
                if not db.one(conn, select(db.customers).where(db.customers.c.customer_id == customer_id)):
                    raise HTTPException(404, f"Customer {customer_id} does not exist.")
                if db.one(conn, select(db.users).where(db.users.c.customer_id == customer_id)):
                    raise HTTPException(409, f"Customer {customer_id} already has a portal login.")
            role, user_id = "customer", f"cust.{customer_id}"
        else:
            role = body.role or "agent"
            if role not in STAFF:
                raise HTTPException(422, "Staff role must be agent, supervisor or relationship_manager.")
            user_id = "staff." + "".join(c for c in (reg["employee_id"] or reg_id).lower() if c.isalnum())
            if db.one(conn, select(db.users).where(db.users.c.user_id == user_id)):
                raise HTTPException(409, "A user already exists for this employee ID.")
        conn.execute(insert(db.users).values(
            user_id=user_id, name=reg["name"], email=reg["email"], mobile=reg["mobile"], role=role, status="invited",
            customer_id=customer_id, token_version=0, created_at=db.now(), password_hash=""))
        conn.execute(update(db.registrations).where(db.registrations.c.registration_id == reg_id).values(user_id=user_id))
        url = issue_link(conn, user_id, "invite")
        db.audit(conn, admin["user_id"], "registration_approved", f"Approved {reg_id} as {role} ({user_id})",
                 customer_id=customer_id)
    mail = deliver(_invite(reg["email"], reg["name"], url), "account_approved", customer_id)
    return {"user_id": user_id, "customer_id": customer_id, "mail": mail}


def _invite(email, name, url):
    return mailer.build(email, name, "Set your LoanPilot password", [
        f"Your LoanPilot registration was approved. Your login ID is {email}. "
        "Use this one-time link within 24 hours to set your password."], ("Set password", url))


class RejectIn(BaseModel):
    reason: str = Field(max_length=500)


@router.post("/registrations/{reg_id}/reject")
def reject(reg_id: str, body: RejectIn, admin=Depends(admin_only)):
    reason = body.reason.strip()
    if len(reason) < 5:
        raise HTTPException(422, "Give a rejection reason of at least 5 characters.")
    with db.engine.begin() as conn:
        reg = _registration(conn, reg_id)
        claimed = conn.execute(update(db.registrations).where(
            db.registrations.c.registration_id == reg_id, db.registrations.c.status == "pending").values(
            status="rejected", reason=reason, decided_at=db.now(), decided_by=admin["user_id"]))
        if not claimed.rowcount:
            raise HTTPException(409, "This registration has already been decided.")
        db.audit(conn, admin["user_id"], "registration_rejected", f"Rejected {reg_id}")
    mail = deliver(mailer.build(reg["email"], reg["name"], "Update on your LoanPilot registration", [
        f"We could not approve your registration (reference {reg_id}).", f"Reason: {reason}",
        "You can correct the details and register again."]), "registration_rejected")
    return {"status": "rejected", "mail": mail}


@router.get("/users")
def users():
    c = db.users.c
    with db.engine.connect() as conn:
        return db.many(conn, select(c.user_id, c.name, c.email, c.role, c.status, c.customer_id).order_by(c.user_id))


def _user(conn, user_id):
    user = db.one(conn, select(db.users).where(db.users.c.user_id == user_id))
    if not user:
        raise HTTPException(404, "User not found.")
    return user


class StatusIn(BaseModel):
    status: str


@router.post("/users/{user_id}/status")
def set_status(user_id: str, body: StatusIn, admin=Depends(admin_only)):
    if body.status not in ("active", "disabled"):
        raise HTTPException(422, "Status must be active or disabled.")
    if user_id == admin["user_id"] and body.status == "disabled":
        raise HTTPException(400, "You cannot disable your own account.")
    with db.engine.begin() as conn:
        user = _user(conn, user_id)
        status = "invited" if body.status == "active" and not user["password_hash"] else body.status
        conn.execute(update(db.users).where(db.users.c.user_id == user_id).values(
            status=status, token_version=user["token_version"] + 1))
        db.audit(conn, admin["user_id"], "user_status", f"{user_id} set to {status}")
    return {"user_id": user_id, "status": status}


@router.post("/users/{user_id}/resend-invite")
def resend(user_id: str, admin=Depends(admin_only)):
    with db.engine.begin() as conn:
        user = _user(conn, user_id)
        if user["status"] != "invited":
            raise HTTPException(409, "Only users who have not set a password can be re-invited.")
        url = issue_link(conn, user_id, "invite")
        db.audit(conn, admin["user_id"], "invite_resent", f"Invite resent to {user_id}")
    return {"mail": deliver(_invite(user["email"], user["name"], url), "account_approved")}


class TestMailIn(BaseModel):
    to: str = Field(max_length=200)


@router.post("/test-email")
def test_email(body: TestMailIn):
    if not EMAIL.match(body.to.strip()):
        raise HTTPException(422, "Enter a valid e-mail address.")
    return {"mail": deliver(mailer.build(body.to.strip(), "there", "LoanPilot mail configuration check", [
        "This message confirms that LoanPilot can send e-mail with your current settings."]), "test")}


@router.get("/mail-status")
def mail_status():
    return mailer.diagnostics()
