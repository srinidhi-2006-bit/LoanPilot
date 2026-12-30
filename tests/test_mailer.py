import smtplib

from loanpilot import mailer
from loanpilot.config import settings


def message():
    return mailer.build("to@example.com", "Kiran Rao", "Set your LoanPilot password", ["Approved <b>."],
                        ("Set password", "https://bank.example/?token=abc"))


def test_headers_and_parts():
    m = message()
    assert m["From"] == f"{settings.mail_from_name} <sender@example.com>"
    assert m["Reply-To"] == "sender@example.com" and m["Auto-Submitted"] == "auto-generated"
    assert m["Date"] and m["Message-ID"].endswith("@example.com>")
    assert m.get_content_type() == "multipart/alternative"
    assert "token=abc" in m.get_body(("plain",)).get_content()
    assert "&lt;b&gt;" in m.get_body(("html",)).get_content()


def test_button_only_for_public_address(monkeypatch):
    assert "background:#0f766e" not in message().get_body(("html",)).get_content()
    monkeypatch.setattr(settings, "app_base_url", "https://bank.example")
    assert "background:#0f766e" in message().get_body(("html",)).get_content()


def test_smtp_success_and_fallback(monkeypatch):
    calls = []

    class Fake:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self, **k): calls.append("tls")
        def login(self, *a): calls.append("login")
        def send_message(self, m): calls.append("send")

    for key, value in {"mail_mode": "smtp", "smtp_host": "smtp.test", "smtp_user": "sender@example.com",
                       "smtp_security": "starttls"}.items():
        monkeypatch.setattr(settings, key, value)
    monkeypatch.setattr(smtplib, "SMTP", Fake)
    assert mailer.send(message())["status"] == "sent" and calls == ["tls", "login", "send"]

    def refuse(*a, **k):
        raise OSError("refused")
    monkeypatch.setattr(smtplib, "SMTP", refuse)
    assert mailer.send(message())["status"] == "failed"
