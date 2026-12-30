"""Theme and small presentation helpers. All server text is HTML-escaped."""
import os
from contextlib import contextmanager
from datetime import date, datetime
from html import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd
import streamlit as st

from api import ApiError

# tone -> (text, background, border)
TONES = {
    "good": ("#065F46", "#D1FAE5", "#6EE7B7"),
    "warn": ("#92400E", "#FEF3C7", "#FCD34D"),
    "bad": ("#991B1B", "#FEE2E2", "#FCA5A5"),
    "info": ("#1E40AF", "#DBEAFE", "#93C5FD"),
    "violet": ("#5B21B6", "#EDE9FE", "#C4B5FD"),
    "muted": ("#334155", "#E2E8F0", "#CBD5E1"),
}
STATUS = {
    "awaiting_approval": ("warn", "◔", "Awaiting approval"),
    "not_eligible": ("muted", "⊘", "Not eligible"),
    "answered": ("good", "✓", "Answered"),
    "needs_info": ("info", "?", "Needs info"),
    "refused": ("violet", "✕", "Refused"),
    "error": ("bad", "!", "Error"),
    "pending": ("warn", "◔", "Pending"),
    "approved": ("good", "✓", "Approved"),
    "rejected": ("bad", "✕", "Rejected"),
    "active": ("good", "●", "Active"),
    "disabled": ("muted", "○", "Disabled"),
    "invited": ("info", "✉", "Invited"),
    "failed": ("bad", "!", "Failed"),
}

CSS = """
<style>
.block-container {padding: 3.2rem 2rem 3rem; max-width: 1400px;}
.lp-header {display:flex; flex-wrap:wrap; gap:14px; justify-content:space-between; align-items:center;
  background:linear-gradient(115deg,#0B1F3A,#123A5E 60%,#0F766E); color:#fff; border-radius:14px;
  padding:18px 24px; margin-bottom:8px; box-shadow:0 6px 20px rgba(11,31,58,.18);}
.lp-title {font-size:1.6rem; font-weight:750; letter-spacing:-.02em; line-height:1.2;}
.lp-sub {color:#C7D6EA; font-size:.9rem;}
.lp-badges {display:flex; flex-wrap:wrap; gap:8px;}
.lp-badge {display:inline-flex; align-items:center; gap:6px; padding:3px 11px; border-radius:999px;
  font-size:.77rem; font-weight:650; border:1px solid; white-space:nowrap;}
.lp-card {background:rgba(127,137,160,.09); border:1px solid rgba(127,137,160,.35); border-left:4px solid #14B8A6;
  border-radius:10px; padding:14px 18px; margin-bottom:10px; overflow-wrap:anywhere; white-space:pre-wrap; color:inherit;}
.lp-label {font-size:.72rem; font-weight:700; text-transform:uppercase; letter-spacing:.07em; opacity:.72;
  margin-bottom:4px; white-space:normal;}
[data-testid="stMetricValue"] {font-size:1.35rem; white-space:normal; overflow-wrap:anywhere;}
[data-testid="stMetricValue"] * {white-space:normal; overflow:visible; text-overflow:clip;}
[data-testid="stTabs"] button[role="tab"] p {white-space:nowrap;}
@media (max-width: 640px) {.block-container {padding:3.2rem .8rem 2rem;}}
</style>
"""


def pick(data, *keys, default=None):
    """First present, non-empty value among aliases."""
    if isinstance(data, dict):
        for key in keys:
            if data.get(key) not in (None, ""):
                return data[key]
    return default


def rows(data, *keys):
    """Accept either a bare list or a wrapper such as {"items": [...]}."""
    if isinstance(data, list):
        return data
    return pick(data, *keys, "items", "results", default=[])


def label(text):
    return str(text).replace("_", " ").strip().capitalize()


def badge(text, tone="muted", icon=""):
    fg, bg, border = TONES[tone]
    return (f'<span class="lp-badge" style="color:{fg};background:{bg};border-color:{border}">'
            f"{icon} {escape(str(text))}</span>")


def status_badge(status):
    key = str(status or "unknown").lower()
    tone, icon, text = STATUS.get(key, ("muted", "•", label(key)))
    return badge(text, tone, icon)


def show_status(status):
    st.html(status_badge(status))


def card(title, body):
    st.html(f'<div class="lp-card"><div class="lp-label">{escape(title)}</div>{escape(str(body))}</div>')


def health_badges(health):
    badges = []
    for key, name in (("db", "DB"), ("llm", "LLM"), ("mail", "Mail")):
        value = pick(health, key, {"db": "database", "llm": "model", "mail": "smtp"}[key])
        if isinstance(value, dict):
            value = pick(value, "status", "ok", "mode", default=None)
        text = "offline" if not health else str("unknown" if value is None else value)
        low = text.lower()
        if low in ("true", "ok", "up", "healthy", "connected", "ready", "sqlite", "postgresql", "smtp", "groq"):
            tone, text = "good", "OK"
        elif low in ("false", "down", "error", "offline", "unhealthy", "failing"):
            tone = "bad"
        else:
            tone = "warn"  # e.g. mock, fallback, disabled, unknown
        badges.append(badge(f"{name} · {text}", tone, "●"))
    return "".join(badges)


def header(health):
    st.html('<div class="lp-header"><div><div class="lp-title">LoanPilot</div>'
            '<div class="lp-sub">Human-governed autonomous loan servicing</div></div>'
            f'<div class="lp-badges">{health_badges(health)}</div></div>')


try:
    ZONE = ZoneInfo(os.getenv("DISPLAY_TZ", "Asia/Kolkata"))
except ZoneInfoNotFoundError:
    ZONE = None
MONEY = {"principal", "outstanding", "emi", "amount_due", "amount_paid"}
BLANK = "—"


def money(value):
    whole, paise = f"{abs(float(value)):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    while len(head) > 2:
        head, tail = head[:-2], f"{head[-2:]},{tail}"
    text = f"{head},{tail}" if head else tail
    return f"{'-' if float(value) < 0 else ''}₹{text}" + ("" if paise == "00" else f".{paise}")


def fmt(value, column=""):
    """One readable string for any cell or field."""
    if value is None or value == "" or value != value:
        return BLANK
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if column in MONEY and isinstance(value, (int, float)):
        return money(value)
    if column in ("interest_rate", "previous_rate"):
        return f"{value:g}%"
    if isinstance(value, str) and len(value) >= 10 and value[4:5] == "-" and value[7:8] == "-":
        try:
            if len(value) == 10:
                return date.fromisoformat(value).strftime("%d %b %Y")
            moment = datetime.fromisoformat(value)
            if moment.tzinfo and ZONE:
                moment = moment.astimezone(ZONE)
            return moment.strftime("%d %b %Y, %H:%M")
        except ValueError:
            return value
    return str(value)


def table(data, empty="No records to show.", columns=None, hide=()):
    if not data:
        st.info(empty, icon=":material/inbox:")
        return
    frame = pd.DataFrame(data, dtype=object).drop(columns=list(hide), errors="ignore")
    if columns:
        ordered = [c for c in columns if c in frame.columns]
        frame = frame[ordered + [c for c in frame.columns if c not in ordered]]
    frame = pd.DataFrame({label(c): [fmt(v, c) for v in frame[c]] for c in frame.columns})
    st.dataframe(frame, hide_index=True, width="stretch")


def citations(items):
    st.subheader("Policy citations")
    if not items:
        st.caption("No policy citations returned.")
        return
    for item in items:
        if not isinstance(item, dict):
            card("Policy", item)
            continue
        title = " · ".join(str(x) for x in (pick(item, "policy_id", "id", "code"),
                                              pick(item, "title", "section")) if x)
        card(title or "Policy", pick(item, "text", "snippet", "excerpt", "content", default=""))


def checks(items):
    out = []
    for item in items or []:
        passed = pick(item, "passed", "pass", "ok", default=False)
        out.append({"result": "✅ Pass" if passed is True else "❌ Fail",
                    "clause": pick(item, "clause", default=""),
                    "check": pick(item, "check", "name", "rule", default=""),
                    "detail": pick(item, "detail", "reason", "message", default="")})
    table(out, "No policy checks were run.")


@contextmanager
def guard():
    """Show API errors in place. SessionExpired is left for app.py to handle."""
    try:
        yield
    except ApiError as error:
        st.error(str(error).replace("\n", "  \n"), icon=":material/error:")


def mail_notice(mail):
    """(kind, text) describing what actually happened to an e-mail."""
    status = pick(mail, "status", default="")
    if status == "sent":
        return "success", "E-mail accepted by the mail server. If it does not arrive, check Spam."
    if status == "outbox":
        return "warning", "No e-mail was sent: mail is in console mode. The message is in data/outbox on the server."
    if status == "failed":
        return "error", pick(mail, "detail", default="The e-mail could not be sent.")
    return None


def flash(message, mail=None):
    st.session_state["_flash"] = (message, mail_notice(mail))


def show_flash():
    message, note = st.session_state.pop("_flash", (None, None))
    if message:
        st.success(message, icon=":material/check_circle:")
    if note:
        getattr(st, note[0])(note[1], icon=":material/mail:")


def show_mail(mail):
    note = mail_notice(mail)
    if note:
        getattr(st, note[0])(note[1], icon=":material/mail:")


def tabs(names, key):
    """Lazy tabs: only the open tab calls the API."""
    return st.tabs(names, key=key, on_change="rerun")
