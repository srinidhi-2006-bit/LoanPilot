"""Transactional e-mail: multipart plain text + HTML, one recipient, no tracking or marketing content."""
import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from html import escape

from .config import settings

log = logging.getLogger("loanpilot.mail")
FREE_DOMAINS = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "live.com"}
last_delivery = {"state": "none", "detail": "No message sent since the API started."}


def build(to, name, subject, paragraphs, action=None):
    """action = (label, url). A button is used only for a public URL."""
    greeting = f"Hello {name.split()[0] if name.strip() else 'there'},"
    footer = ("You are receiving this because this address was used with LoanPilot. "
              "We never e-mail passwords and will never ask you for yours.")
    text = [greeting, ""]
    html = [f"<p>{escape(greeting)}</p>"]
    for paragraph in paragraphs:
        text += [paragraph, ""]
        html.append(f"<p>{escape(paragraph)}</p>")
    if action:
        label, url = action
        text += [f"{label}:", url, ""]
        link = f'<a href="{escape(url)}">{escape(url)}</a>'
        if settings.base_url_is_local:
            html.append(f"<p>{escape(label)} (this address works only on the computer running LoanPilot):<br>{link}</p>")
        else:
            html.append(f'<p><a href="{escape(url)}" style="background:#0f766e;color:#ffffff;padding:10px 18px;'
                        f'border-radius:6px;text-decoration:none;display:inline-block">{escape(label)}</a></p>'
                        f"<p>If the button does not work, copy this address:<br>{link}</p>")
    text += ["Regards,", settings.mail_from_name, "", footer]
    html.append(f"<p>Regards,<br>{escape(settings.mail_from_name)}</p>"
                f'<p style="color:#64748b;font-size:12px">{escape(footer)}</p>')

    message = EmailMessage()
    message["From"] = formataddr((settings.mail_from_name, settings.mail_from))
    message["To"] = to
    message["Reply-To"] = settings.mail_reply_to
    message["Subject"] = subject
    message["Date"] = formatdate(localtime=False)
    message["Message-ID"] = make_msgid(domain=settings.mail_from.split("@")[-1])
    message["Auto-Submitted"] = "auto-generated"
    message.set_content("\n".join(text))
    message.add_alternative('<!doctype html><html><body style="font-family:Arial,sans-serif;line-height:1.5">'
                            + "".join(html) + "</body></html>", subtype="html")
    return message


def _outbox(message):
    folder = settings.data_dir / "outbox"
    folder.mkdir(exist_ok=True)
    name = message["Message-ID"].strip("<>").split("@")[0]
    (folder / f"{name}.eml").write_bytes(bytes(message))


def _smtp_send(message):
    context = ssl.create_default_context()
    if settings.smtp_security == "ssl":
        server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=20, context=context)
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
    with server:
        if settings.smtp_security == "starttls":
            server.starttls(context=context)
        if settings.smtp_user:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(message)


def send(message):
    """Returns {"status": sent|outbox|failed, "detail": ...}. Never raises."""
    if settings.mail_mode == "smtp" and settings.smtp_host:
        try:
            _smtp_send(message)
            result = {"status": "sent", "detail": "Accepted by the SMTP server."}
        except (smtplib.SMTPException, OSError) as error:
            log.warning("SMTP send failed: %s", type(error).__name__)
            _outbox(message)
            result = {"status": "failed",
                      "detail": f"SMTP failed ({type(error).__name__}). The message was saved to data/outbox."}
    else:
        _outbox(message)
        result = {"status": "outbox", "detail": "Mail is in console mode: saved to data/outbox, not e-mailed."}
    last_delivery.update(state=result["status"], detail=result["detail"])
    return result


def _txt(name):
    try:
        import dns.resolver
        answers = dns.resolver.resolve(name, "TXT", lifetime=3)
        return [b"".join(a.strings).decode() for a in answers]
    except Exception:  # no record, no network, or dnspython missing
        return None


def diagnostics():
    """What the app can tell about deliverability. It cannot see the recipient's spam decision."""
    domain = settings.mail_from.split("@")[-1].lower()
    checks = []

    def add(name, ok, detail):
        checks.append({"check": name, "ok": ok, "detail": detail})

    smtp = settings.mail_mode == "smtp" and bool(settings.smtp_host)
    add("Real delivery", smtp, "SMTP is configured." if smtp else "Console mode: nothing is e-mailed.")
    if smtp:
        aligned = settings.smtp_user.lower().split("@")[-1] == domain
        add("From matches SMTP login", settings.smtp_user.lower() == settings.mail_from.lower() or aligned,
            f"From {settings.mail_from}, login {settings.smtp_user or 'none'}")
        add("Encrypted connection", settings.smtp_security in ("ssl", "starttls"), settings.smtp_security)
    add("Public link address", not settings.base_url_is_local and settings.app_base_url.startswith("https://"),
        f"APP_BASE_URL is {settings.app_base_url}")
    if domain in FREE_DOMAINS:
        add("Own sending domain", False,
            f"{domain} signs mail itself; you cannot add SPF/DKIM/DMARC. A new free mailbox sending "
            "automated links is often filtered. Use a domain you own for reliable delivery.")
    elif not domain.endswith(".invalid"):
        for label, host, marker in (("SPF", domain, "v=spf1"), ("DMARC", f"_dmarc.{domain}", "v=DMARC1"),
                                    ("DKIM", f"{settings.dkim_selector}._domainkey.{domain}", "p=")):
            if label == "DKIM" and not settings.dkim_selector:
                add("DKIM record", None, "Set DKIM_SELECTOR to check it.")
                continue
            records = _txt(host)
            found = None if records is None else any(marker in r for r in records)
            add(f"{label} record", found, host if found else f"Not found or could not be checked: {host}")
    return {"mode": "smtp" if smtp else "console", "from": settings.mail_from, "from_name": settings.mail_from_name,
            "reply_to": settings.mail_reply_to, "last_delivery": last_delivery, "checks": checks}
