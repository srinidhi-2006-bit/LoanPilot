"""Schema and seed data (SQLAlchemy Core: SQLite by default, Postgres through DATABASE_URL)."""
from calendar import monthrange
from datetime import date, datetime, timezone

from sqlalchemy import (JSON, Column, Float, Integer, MetaData, String, Table, Text, create_engine, event,
                        func, insert, select, text)

from .config import settings

metadata = MetaData()
S = String

users = Table("users", metadata,
    Column("user_id", S(64), primary_key=True), Column("name", S(120)), Column("email", S(200), unique=True),
    Column("mobile", S(20)), Column("role", S(30)), Column("status", S(20)), Column("password_hash", S(300)),
    Column("customer_id", S(20), unique=True, nullable=True), Column("token_version", Integer, default=0),
    Column("created_at", S(40)))
password_tokens = Table("password_tokens", metadata,
    Column("token_hash", S(64), primary_key=True), Column("user_id", S(64)), Column("purpose", S(20)),
    Column("expires_at", S(40)), Column("used_at", S(40), nullable=True))
customers = Table("customers", metadata,
    Column("customer_id", S(20), primary_key=True), Column("name", S(120)), Column("email", S(200)),
    Column("mobile", S(20)), Column("city", S(80)), Column("employment", S(60)), Column("created_at", S(40)))
loans = Table("loans", metadata,
    Column("loan_id", S(20), primary_key=True), Column("customer_id", S(20), index=True), Column("product", S(60)),
    Column("rate_type", S(20)), Column("interest_rate", Float), Column("previous_rate", Float, nullable=True),
    Column("rate_changed_on", S(12), nullable=True), Column("principal", Float), Column("outstanding", Float),
    Column("tenure_months", Integer), Column("emi", Float), Column("maturity_date", S(12)), Column("status", S(20)))
payments = Table("payments", metadata,
    Column("payment_id", S(40), primary_key=True), Column("loan_id", S(20), index=True), Column("due_date", S(12)),
    Column("amount_due", Float), Column("amount_paid", Float, nullable=True), Column("paid_date", S(12), nullable=True),
    Column("status", S(20)), Column("note", S(200), nullable=True))
arrangements = Table("arrangements", metadata,
    Column("arrangement_id", S(40), primary_key=True), Column("customer_id", S(20), index=True),
    Column("loan_id", S(20)), Column("type", S(40)), Column("effective_date", S(12)), Column("status", S(30)),
    Column("detail", S(400)))
documents = Table("documents", metadata,
    Column("document_id", S(40), primary_key=True), Column("customer_id", S(20), index=True),
    Column("doc_type", S(60)), Column("status", S(30)), Column("uploaded_at", S(40)))
registrations = Table("registrations", metadata,
    Column("registration_id", S(30), primary_key=True), Column("requested_role", S(30)), Column("name", S(120)),
    Column("email", S(200)), Column("mobile", S(20)), Column("employee_id", S(60), nullable=True),
    Column("branch", S(80), nullable=True), Column("status", S(20)), Column("submitted_at", S(40)),
    Column("decided_at", S(40), nullable=True), Column("decided_by", S(64), nullable=True),
    Column("reason", S(500), nullable=True), Column("user_id", S(64), nullable=True))
reg_documents = Table("registration_documents", metadata,
    Column("doc_id", S(40), primary_key=True), Column("registration_id", S(30), index=True),
    Column("doc_type", S(60)), Column("filename", S(200)), Column("stored_as", S(80)), Column("size", Integer),
    Column("mime", S(60)), Column("sha256", S(64)))
approvals = Table("approvals", metadata,
    Column("approval_id", S(40), primary_key=True), Column("run_id", S(40)), Column("customer_id", S(20), index=True),
    Column("loan_id", S(20)), Column("action", S(40)), Column("tier", Integer), Column("summary", Text),
    Column("params", JSON), Column("status", S(20)), Column("requested_by", S(64)), Column("created_at", S(40)),
    Column("decided_by", S(64), nullable=True), Column("decided_at", S(40), nullable=True),
    Column("note", S(500), nullable=True), Column("result", S(400), nullable=True))
audit_log = Table("audit_log", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True), Column("ts", S(40)), Column("actor", S(80)),
    Column("event_type", S(60)), Column("summary", S(500)), Column("run_id", S(40), nullable=True),
    Column("customer_id", S(20), nullable=True))

kwargs = {"connect_args": {"check_same_thread": False, "timeout": 30}} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, pool_pre_ping=True, **kwargs)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def one(conn, query):
    row = conn.execute(query).mappings().first()
    return dict(row) if row else None


def many(conn, query):
    return [dict(row) for row in conn.execute(query).mappings()]


def audit(conn, actor, event_type, summary, run_id=None, customer_id=None):
    conn.execute(insert(audit_log).values(ts=now(), actor=actor, event_type=event_type, summary=summary[:500],
                                          run_id=run_id, customer_id=customer_id))


def add_months(day, months, dom=None):
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(dom or day.day, monthrange(year, month)[1]))


def emi(principal, rate, months):
    r = rate / 1200
    return round(principal * r / (1 - (1 + r) ** -months), 2)


def init_db():
    from .security import hash_password
    metadata.create_all(engine)
    with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            # Supabase exposes public tables through its REST API. Row level security with no policies
            # blocks the anon and authenticated keys; this app connects as the table owner.
            for table in metadata.sorted_tables:
                conn.execute(text(f'ALTER TABLE "{table.name}" ENABLE ROW LEVEL SECURITY'))
            conn.execute(text("CREATE OR REPLACE FUNCTION audit_append_only() RETURNS trigger LANGUAGE plpgsql AS "
                              "$$ BEGIN RAISE EXCEPTION 'audit log is append-only'; END $$"))
            conn.execute(text("CREATE OR REPLACE TRIGGER audit_no_change BEFORE UPDATE OR DELETE ON audit_log "
                              "FOR EACH ROW EXECUTE FUNCTION audit_append_only()"))
        if engine.dialect.name == "sqlite":  # audit log is append-only
            for verb in ("UPDATE", "DELETE"):
                conn.execute(text(f"CREATE TRIGGER IF NOT EXISTS audit_no_{verb.lower()} BEFORE {verb} ON audit_log "
                                  "BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END"))
        if not one(conn, select(users).where(users.c.role == "admin")):
            if not settings.admin_password:
                raise RuntimeError("Set ADMIN_PASSWORD (or SEED_DEMO=true) before first start.")
            conn.execute(insert(users).values(user_id="admin.admin", name="Admin User", email=settings.admin_email,
                                              role="admin", status="active", token_version=0, created_at=now(),
                                              password_hash=hash_password(settings.admin_password)))
        if settings.seed_demo and not conn.execute(select(func.count()).select_from(customers)).scalar():
            _seed(conn, hash_password(settings.demo_password))


def _seed(conn, password_hash):
    """Entirely synthetic customers chosen to exercise each policy outcome."""
    today = settings.demo_date
    #     id, name, city, employment, loan, product, rate type, rate, prev, principal, tenure, paid, overdue, past deferral
    rows = [
        ("C001", "Aarav Sharma", "Hyderabad", "salaried", "L001", "Home Loan", "fixed", 8.5, None, 4200000, 240, 30, 0, False),
        ("C002", "Priya Nair", "Kochi", "salaried", "L002", "Personal Loan", "fixed", 13.0, None, 500000, 48, 14, 1, False),
        ("C003", "Rahul Verma", "Pune", "self-employed", "L003", "Home Loan", "floating", 9.1, 8.4, 3000000, 180, 4, 0, False),
        ("C004", "Meera Iyer", "Chennai", "salaried", "L004", "Vehicle Loan", "fixed", 9.75, None, 800000, 60, 22, 0, True),
    ]
    for i, (cid, name, city, job, lid, product, rtype, rate, prev, principal, tenure, paid, overdue, deferred) in enumerate(rows, 1):
        email = f"{name.lower().replace(' ', '.')}@example.com"
        conn.execute(insert(customers).values(customer_id=cid, name=name, email=email, mobile=f"900001000{i}",
                                              city=city, employment=job, created_at=now()))
        amount = emi(principal, rate, tenure)
        first = add_months(date(today.year, today.month, 5), -(paid + overdue - (1 if today.day >= 5 else 0)))
        outstanding = principal
        for n in range(paid):
            outstanding -= amount - outstanding * rate / 1200
        if cid == "C001":
            outstanding = 3976970.0
        conn.execute(insert(loans).values(
            loan_id=lid, customer_id=cid, product=product, rate_type=rtype, interest_rate=rate, previous_rate=prev,
            rate_changed_on=str(add_months(today, -2)) if prev else None, principal=principal,
            outstanding=round(outstanding, 2), tenure_months=tenure, emi=amount,
            maturity_date=str(add_months(first, tenure - 1)), status="active"))
        for n in range(paid + overdue + 12):
            due = add_months(first, n)
            status = "paid" if n < paid else "overdue" if n < paid + overdue else "due"
            conn.execute(insert(payments).values(
                payment_id=f"P-{lid}-{n:03d}", loan_id=lid, due_date=str(due), amount_due=amount,
                amount_paid=amount if status == "paid" else None,
                paid_date=str(due) if status == "paid" else None, status=status, note=None))
        if deferred:
            conn.execute(insert(arrangements).values(
                arrangement_id=f"ARR-{lid}-1", customer_id=cid, loan_id=lid, type="payment_deferral",
                effective_date=str(add_months(today, -4)), status="completed", detail="One instalment deferred."))
        for n, (kind, status) in enumerate((("kyc_photo_id", "on_file"), ("income_proof", "on_file")), 1):
            conn.execute(insert(documents).values(document_id=f"D-{cid}-{n}", customer_id=cid, doc_type=kind,
                                                  status=status, uploaded_at=now()))
    for user_id, name, role, cid in (("staff.agent", "Demo Agent", "agent", None),
                                     ("staff.supervisor", "Demo Supervisor", "supervisor", None),
                                     ("cust.C001", "Aarav Sharma", "customer", "C001")):
        email = "aarav.sharma@example.com" if cid else f"{role}@example.com"
        conn.execute(insert(users).values(user_id=user_id, name=name, email=email, role=role, status="active",
                                          customer_id=cid, token_version=0, created_at=now(),
                                          password_hash=password_hash))
