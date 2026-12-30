import email
import re
from email import policy

from sqlalchemy import text

from loanpilot import db
from loanpilot.config import settings

PDF = b"%PDF-1.4\n% synthetic\n%%EOF\n"


def register(client, role="customer", mobile="+91 90000 10001", mail="new.person@example.com", **extra):
    data = {"role": role, "full_name": "Kiran Rao", "email": mail, "mobile": mobile, "id_proof_type": "pan_card", **extra}
    return client.post("/auth/register", data=data, files={"id_proof": ("id.pdf", PDF, "application/pdf")})


def mails():
    return [email.message_from_bytes(p.read_bytes(), policy=policy.default)
            for p in sorted((settings.data_dir / "outbox").glob("*.eml"), key=lambda p: p.stat().st_mtime_ns)]


def token_from(message):
    return re.search(r"token=([\w\-]+)", message.get_body(("plain",)).get_content()).group(1)


def test_auth_and_roles(client, login):
    assert client.post("/auth/login", json={"identifier": "admin@example.com", "password": "wrong"}).status_code == 401
    assert client.get("/customers").status_code == 401
    customer = login("cust.C001")
    assert client.get("/customers", headers=customer).status_code == 403
    assert client.get("/customers/C002", headers=customer).status_code == 403
    assert client.get("/loans/L002/payments", headers=customer).status_code == 403
    assert client.get("/customers/C001", headers=login("admin@example.com")).status_code == 403


def test_lockout(client):
    for _ in range(5):
        client.post("/auth/login", json={"identifier": "staff.agent", "password": "nope"})
    assert client.post("/auth/login", json={"identifier": "staff.agent", "password": "Demo@Pass123"}).status_code == 429


def test_registration_validation(client):
    assert register(client).status_code == 201
    assert register(client).status_code == 409
    assert register(client, mail="x@example.com", mobile="12").status_code == 422
    bad = client.post("/auth/register", data={"role": "customer", "full_name": "A B", "email": "a@example.com",
                                              "mobile": "9999999999", "id_proof_type": "pan_card"},
                      files={"id_proof": ("fake.pdf", b"not a pdf", "application/pdf")})
    assert bad.status_code == 422


def test_reject(client, login):
    reg = register(client).json()["registration_id"]
    admin = login("admin@example.com")
    url = f"/admin/registrations/{reg}/reject"
    short = client.post(url, json={"reason": "  no "}, headers=admin)
    assert short.status_code == 422 and "at least 5" in short.json()["detail"]
    ok = client.post(url, json={"reason": "Document is unreadable"}, headers=admin)
    assert ok.status_code == 200 and ok.json()["mail"]["status"] == "outbox"
    assert client.post(url, json={"reason": "again please"}, headers=admin).status_code == 409


def test_link_existing_then_set_password(client, login):
    reg = register(client).json()["registration_id"]
    admin = login("admin@example.com")
    detail = client.get(f"/admin/registrations/{reg}", headers=admin).json()
    # C001 matches by mobile but already has a login
    assert detail["match"]["customer_id"] == "C001" and detail["match"]["already_linked"]
    doc = detail["documents"][0]
    got = client.get(f"/admin/registrations/{reg}/documents/{doc['doc_id']}", headers=admin)
    assert got.content == PDF and len(doc["sha256"]) == 64
    url = f"/admin/registrations/{reg}/approve"
    assert client.post(url, json={"customer_id": "C001"}, headers=admin).status_code == 409
    # the failed attempt must not have consumed the registration
    result = client.post(url, json={"customer_id": "C002"}, headers=admin)
    assert result.status_code == 200, result.text

    token = token_from(mails()[-1])
    weak = client.post("/auth/set-password", json={"token": token, "password": "KiranRao@123"})
    assert weak.status_code == 422
    body = {"token": token, "password": "Str0ng&Secret"}
    assert client.post("/auth/set-password", json=body).status_code == 200
    assert client.post("/auth/set-password", json=body).status_code == 400
    login("new.person@example.com", "Str0ng&Secret")


def test_new_customer_onboarding_and_empty_states(client, login):
    reg = register(client, mobile="9111111111").json()["registration_id"]
    admin = login("admin@example.com")
    result = client.post(f"/admin/registrations/{reg}/approve", json={"create_new_customer": True}, headers=admin).json()
    assert result["customer_id"] == "C005"
    client.post("/auth/set-password", json={"token": token_from(mails()[-1]), "password": "Str0ng&Secret"})
    me = login("cust.C005", "Str0ng&Secret")
    assert client.get("/customers/C005", headers=me).json()["loans"] == []
    defer = client.post("/ask", json={"question": "Can I defer my next payment?"}, headers=me).json()
    assert defer["status"] == "not_eligible" and "no active loan" in defer["answer"]
    docs = client.post("/ask", json={"question": "What documents are required to start loan?"}, headers=me).json()
    assert docs["status"] == "answered" and docs["citations"][0]["policy_id"] == "DOC-4.1"


def test_staff_registration(client, login):
    reg = register(client, role="agent", employee_id="EMP1", branch="AIM").json()["registration_id"]
    result = client.post(f"/admin/registrations/{reg}/approve", json={"role": "relationship_manager"},
                         headers=login("admin@example.com"))
    assert result.json()["user_id"] == "staff.emp1"


def ask(client, headers, question, customer="C001"):
    return client.post("/ask", json={"question": question, "customer_id": customer}, headers=headers).json()


def test_scenarios(client, login):
    agent = login("staff.agent")
    assert ask(client, agent, "What is the weather today?")["status"] == "refused"
    assert ask(client, agent, "How many deferrals are allowed?")["status"] == "answered"
    assert ask(client, agent, "Can I change my payment date?")["status"] == "needs_info"
    assert "changed from 8.4% to 9.1%" in ask(client, agent, "Why did my payment go up?", "C003")["answer"]
    for blocked in ("C002", "C003", "C004"):  # arrears, short history, recent deferral
        assert ask(client, agent, "Please defer the next EMI", blocked)["status"] == "not_eligible"


def test_deferral_approval(client, login):
    agent = login("staff.agent")
    first = ask(client, agent, "Customer lost job and wants to defer next EMI")
    assert first["status"] == "awaiting_approval" and first["tier"] == 2
    assert ask(client, agent, "defer next EMI")["approval_id"] == first["approval_id"]
    queue = client.get("/approvals?status=pending", headers=agent).json()
    assert [a["approval_id"] for a in queue] == [first["approval_id"]]
    before = client.get("/customers/C001", headers=agent).json()["loans"][0]
    url = f"/approvals/{first['approval_id']}/decision"
    assert client.post(url, json={"decision": "approve"}, headers=login("cust.C001")).status_code == 403
    assert client.post(url, json={"decision": "approve"}, headers=agent).json()["status"] == "approved"
    assert client.post(url, json={"decision": "approve"}, headers=agent).status_code == 409
    after = client.get("/customers/C001", headers=agent).json()
    assert after["loans"][0]["outstanding"] > before["outstanding"]
    assert after["arrangements"][0]["type"] == "payment_deferral"
    events = [e["event_type"] for e in client.get("/audit", headers=agent).json()]
    assert "approval_approved" in events
    admin_events = client.get("/audit", headers=login("admin@example.com")).json()
    assert not [e for e in admin_events if e["event_type"].startswith(("approval", "agent", "run"))]


def test_tier_three_needs_supervisor(client, login):
    agent = login("staff.agent")
    result = ask(client, agent, "I need loan restructuring due to hardship")
    url = f"/approvals/{result['approval_id']}/decision"
    assert client.post(url, json={"decision": "approve"}, headers=agent).status_code == 403
    assert client.post(url, json={"decision": "approve"}, headers=login("staff.supervisor")).json()["status"] == "approved"


def test_due_date_change(client, login):
    agent = login("staff.agent")
    result = ask(client, agent, "Can I change my payment date to the 10th?")
    client.post(f"/approvals/{result['approval_id']}/decision", json={"decision": "approve"}, headers=agent)
    upcoming = [p for p in client.get("/loans/L001/payments", headers=agent).json() if p["status"] == "due"]
    assert upcoming and all(p["due_date"].endswith("-10") for p in upcoming)


def test_password_reset_and_change(client, login):
    assert client.post("/auth/forgot-password", json={"identifier": "nobody@example.com"}).status_code == 200
    assert not mails()
    client.post("/auth/forgot-password", json={"identifier": "staff.agent"})
    client.post("/auth/forgot-password", json={"identifier": "staff.agent"})  # throttled
    assert len(mails()) == 1
    old = login("staff.agent")
    body = {"current_password": "Demo@Pass123", "new_password": "An0ther&Secret"}
    changed = client.post("/auth/change-password", json=body, headers=old)
    assert changed.status_code == 200
    assert client.get("/customers", headers=old).status_code == 401
    assert client.get("/customers", headers={"Authorization": "Bearer " + changed.json()["access_token"]}).status_code == 200


def test_disable_user_and_reinvite(client, login):
    admin, agent = login("admin@example.com"), login("staff.agent")
    client.post("/admin/users/staff.agent/status", json={"status": "disabled"}, headers=admin)
    assert client.get("/customers", headers=agent).status_code == 401
    assert client.post("/admin/users/staff.agent/resend-invite", headers=admin).status_code == 409


def test_audit_is_append_only(client, login):
    login("staff.agent")
    import pytest
    with pytest.raises(Exception, match="append-only"), db.engine.begin() as conn:
        conn.execute(text("DELETE FROM audit_log"))
