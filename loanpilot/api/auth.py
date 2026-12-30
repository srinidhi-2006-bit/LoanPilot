import hashlib
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, insert, or_, select, update

from .. import db, mailer, security
from ..config import settings

router = APIRouter(prefix="/auth", tags=["auth"])
MAX_BYTES = 5 * 1024 * 1024
MAGIC = {b"%PDF-": ("application/pdf", ".pdf"), b"\x89PNG\r\n\x1a\n": ("image/png", ".png"),
         b"\xff\xd8\xff": ("image/jpeg", ".jpg")}
EMAIL = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")
_failures = {}


def mobile_digits(value):
    """Return the 10 digit Indian mobile number, or None."""
    digits = re.sub(r"[\s\-()]", "", value or "")
    match = re.fullmatch(r"(?:\+?91|0)?(\d{10})", digits)
    return match.group(1) if match else None


def issue_link(conn, user_id, purpose):
    """Single-use link; only its hash is stored. Older unused links are revoked."""
    token = secrets.token_urlsafe(32)
    hours = 24 if purpose == "invite" else 1
    conn.execute(update(db.password_tokens).where(db.password_tokens.c.user_id == user_id,
                                                  db.password_tokens.c.used_at.is_(None)).values(used_at=db.now()))
    conn.execute(insert(db.password_tokens).values(
        token_hash=hashlib.sha256(token.encode()).hexdigest(), user_id=user_id, purpose=purpose,
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat(timespec="seconds")))
    return f"{settings.app_base_url}/?token={token}"


def deliver(message, template, customer_id=None):
    result = mailer.send(message)
    address = message["To"]
    masked = address[:2] + "***@" + address.split("@")[-1]
    with db.engine.begin() as conn:
        db.audit(conn, "mailer", f"email_{result['status']}", f"'{template}' e-mail to {masked}", customer_id=customer_id)
    return result


class LoginIn(BaseModel):
    identifier: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=128)


@router.post("/login")
def login(body: LoginIn):
    identifier = body.identifier.strip().lower()
    recent = [t for t in _failures.get(identifier, []) if time.monotonic() - t < 900]
    if len(recent) >= 5:
        raise HTTPException(429, "Too many failed attempts. Try again in 15 minutes.")
    with db.engine.begin() as conn:
        user = db.one(conn, select(db.users).where(or_(func.lower(db.users.c.email) == identifier,
                                                       func.lower(db.users.c.user_id) == identifier)))
        ok = user and user["status"] == "active" and security.verify_password(body.password, user["password_hash"])
        if ok:
            _failures.pop(identifier, None)
            db.audit(conn, user["user_id"], "login_success", "Logged in")
        else:
            _failures[identifier] = recent + [time.monotonic()]
            db.audit(conn, "anonymous", "login_failed", "Failed login attempt")
    if not ok:
        raise HTTPException(401, "Invalid e-mail/user ID or password.")
    return {"access_token": security.make_token(user), "token_type": "bearer", "user": security.public_user(user)}


def read_upload(upload, label):
    content = upload.file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise HTTPException(422, f"{label}: the file is larger than 5 MB.")
    for magic, (mime, ext) in MAGIC.items():
        if content.startswith(magic):
            return content, mime, ext
    raise HTTPException(422, f"{label}: only real PDF, JPG or PNG files are accepted.")


@router.post("/register", status_code=201)
def register(role: str = Form(), full_name: str = Form(), email: str = Form(), mobile: str = Form(),
             id_proof_type: str = Form(), id_proof: UploadFile = File(), employee_id: str = Form(""),
             branch: str = Form(""), supporting_doc_type: str = Form(""),
             supporting_document: UploadFile | None = File(None)):
    name, email = " ".join(full_name.split()), email.strip().lower()
    role = "servicing_agent" if role in ("agent", "servicing_agent") else role
    number = mobile_digits(mobile)
    problems = []
    if role not in ("customer", "servicing_agent"):
        problems.append("Choose Customer or Loan servicing agent.")
    if not 2 <= len(name) <= 120:
        problems.append("Enter your full name.")
    if not EMAIL.match(email) or len(email) > 200:
        problems.append("Enter a valid e-mail address.")
    if not number:
        problems.append("Enter a 10 digit mobile number (+91 is optional).")
    if role == "servicing_agent" and not (employee_id.strip() and branch.strip()):
        problems.append("Employee ID and branch are required for staff.")
    if problems:
        raise HTTPException(422, " ".join(problems))
    files = [(id_proof_type[:60], id_proof, read_upload(id_proof, "Identity document"))]
    if supporting_document and supporting_document.filename:
        files.append((supporting_doc_type[:60] or "supporting", supporting_document,
                      read_upload(supporting_document, "Supporting document")))

    reg_id = "REG-" + secrets.token_hex(5).upper()
    folder = settings.data_dir / "uploads"
    folder.mkdir(exist_ok=True)
    with db.engine.begin() as conn:
        if db.one(conn, select(db.users).where(db.users.c.email == email)):
            raise HTTPException(409, "An account already uses this e-mail. Use Forgot password instead.")
        if db.one(conn, select(db.registrations).where(db.registrations.c.email == email,
                                                       db.registrations.c.status == "pending")):
            raise HTTPException(409, "A registration for this e-mail is already waiting for review.")
        conn.execute(insert(db.registrations).values(
            registration_id=reg_id, requested_role=role, name=name, email=email, mobile=number,
            employee_id=employee_id.strip()[:60] or None, branch=branch.strip()[:80] or None,
            status="pending", submitted_at=db.now()))
        for doc_type, upload, (content, mime, ext) in files:
            stored = uuid.uuid4().hex + ext
            (folder / stored).write_bytes(content)
            conn.execute(insert(db.reg_documents).values(
                doc_id="DOC" + uuid.uuid4().hex[:10], registration_id=reg_id, doc_type=doc_type,
                filename=re.sub(r"[^\w .\-]", "_", upload.filename or "document")[-150:], stored_as=stored,
                size=len(content), mime=mime, sha256=hashlib.sha256(content).hexdigest()))
        db.audit(conn, "anonymous", "registration_submitted", f"{reg_id} as {role}")
    mail = deliver(mailer.build(email, name, "Your LoanPilot registration was received", [
        f"We received your registration (reference {reg_id}). An administrator will review it and you will get "
        "another e-mail with the decision. You cannot log in until then."]), "registration_received")
    return {"registration_id": reg_id, "mail": mail,
            "message": f"Registration submitted. Reference: {reg_id}. An administrator will review it."}


class ForgotIn(BaseModel):
    identifier: str = Field(min_length=1, max_length=200)


@router.post("/forgot-password")
def forgot(body: ForgotIn, tasks: BackgroundTasks):
    identifier = body.identifier.strip().lower()
    with db.engine.begin() as conn:
        user = db.one(conn, select(db.users).where(or_(func.lower(db.users.c.email) == identifier,
                                                       func.lower(db.users.c.user_id) == identifier)))
        if user and user["status"] in ("active", "invited"):
            recent = (datetime.now(timezone.utc) - timedelta(minutes=2) + timedelta(hours=1)).isoformat(timespec="seconds")
            throttled = db.one(conn, select(db.password_tokens).where(
                db.password_tokens.c.user_id == user["user_id"], db.password_tokens.c.purpose == "reset",
                db.password_tokens.c.used_at.is_(None), db.password_tokens.c.expires_at > recent))
            if not throttled:
                url = issue_link(conn, user["user_id"], "reset")
                message = mailer.build(user["email"], user["name"], "Reset your LoanPilot password", [
                    "A password reset was requested for your account. The link works once and expires in 1 hour. "
                    "If you did not ask for this, ignore this e-mail."], ("Reset password", url))
                tasks.add_task(deliver, message, "password_reset")
    # Same answer whether or not the account exists.
    console = not (settings.mail_mode == "smtp" and settings.smtp_host)
    return {"message": "If an account matches, a reset link has been sent.", "console_mode": console}


class SetPasswordIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(max_length=128)


@router.post("/set-password")
def set_password(body: SetPasswordIn):
    digest = hashlib.sha256(body.token.encode()).hexdigest()
    with db.engine.begin() as conn:
        record = db.one(conn, select(db.password_tokens).where(db.password_tokens.c.token_hash == digest))
        if not record or record["used_at"] or record["expires_at"] < db.now():
            raise HTTPException(400, "This link is invalid, already used or expired. Use Forgot password.")
        user = db.one(conn, select(db.users).where(db.users.c.user_id == record["user_id"]))
        if not user or user["status"] == "disabled":
            raise HTTPException(403, "This account is disabled.")
        problem = security.password_problem(body.password, user["name"], user["email"])
        if problem:
            raise HTTPException(422, problem)
        claimed = conn.execute(update(db.password_tokens).where(
            db.password_tokens.c.token_hash == digest, db.password_tokens.c.used_at.is_(None)).values(used_at=db.now()))
        if not claimed.rowcount:
            raise HTTPException(400, "This link was already used.")
        conn.execute(update(db.users).where(db.users.c.user_id == user["user_id"]).values(
            password_hash=security.hash_password(body.password), status="active",
            token_version=user["token_version"] + 1))
        db.audit(conn, user["user_id"], "password_set", f"Password set via {record['purpose']} link")
    return {"message": "Password saved. You can now log in.", "login_id": user["email"]}


class ChangeIn(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(max_length=128)


@router.post("/change-password")
def change_password(body: ChangeIn, user=Depends(security.current_user)):
    if not security.verify_password(body.current_password, user["password_hash"]):
        raise HTTPException(400, "Current password is incorrect.")
    problem = security.password_problem(body.new_password, user["name"], user["email"])
    if problem:
        raise HTTPException(422, problem)
    user["token_version"] += 1  # signs out other sessions
    with db.engine.begin() as conn:
        conn.execute(update(db.users).where(db.users.c.user_id == user["user_id"]).values(
            password_hash=security.hash_password(body.new_password), token_version=user["token_version"]))
        db.audit(conn, user["user_id"], "password_changed", "Password changed")
    return {"message": "Password updated.", "access_token": security.make_token(user)}
