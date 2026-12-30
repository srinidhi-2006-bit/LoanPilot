"""Every HTTP call to the FastAPI backend lives here. No database access anywhere.

If your backend uses different paths, verbs or field names, change them in this file
(response field aliases are read with `pick()` in the views).
"""
import os

import requests
import streamlit as st

BASE_URL = os.getenv("LOANPILOT_API_URL", "http://localhost:8000").rstrip("/")
TIMEOUT = float(os.getenv("LOANPILOT_API_TIMEOUT", "60"))


class ApiError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class SessionExpired(Exception):
    pass


def _detail(response):
    """Turn FastAPI error bodies (string or 422 list) into readable text."""
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, list):
        lines = []
        for item in detail:
            if isinstance(item, dict):
                loc = [str(p) for p in item.get("loc", []) if p not in ("body", "query", "path")]
                field = " › ".join(loc).replace("_", " ") or "request"
                lines.append(f"{field.capitalize()}: {item.get('msg', 'invalid value')}")
            else:
                lines.append(str(item))
        return "\n".join(lines)
    if detail:
        return str(detail)
    return f"Request failed (HTTP {response.status_code})."


def _request(method, path, *, auth=True, raw=False, **kwargs):
    headers = {"Accept": "application/json"}
    token = st.session_state.get("token") if auth else None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        response = requests.request(method, BASE_URL + path, headers=headers, timeout=TIMEOUT, **kwargs)
    except requests.Timeout:
        raise ApiError("The server took too long to respond. Please try again.")
    except requests.RequestException:
        raise ApiError(f"Cannot reach the LoanPilot API at {BASE_URL}.")
    if response.status_code == 401 and token:
        raise SessionExpired()
    if not response.ok:
        raise ApiError(_detail(response), response.status_code)
    if raw:
        return response.content
    if not response.content:
        return {}
    try:
        return response.json()
    except ValueError:
        raise ApiError("The server returned a response that is not JSON.", response.status_code)


def _seg(value):
    """Encode an ID so it stays a single path segment."""
    return requests.utils.quote(str(value), safe="")


# ---- system and auth ----
@st.cache_data(ttl=20, show_spinner=False)
def health():
    try:
        response = requests.get(BASE_URL + "/health", timeout=5)
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError):
        return {}


def login(identifier, password):
    return _request("POST", "/auth/login", auth=False, json={"identifier": identifier, "password": password})


def register(fields, files):
    return _request("POST", "/auth/register", auth=False, data=fields, files=files)


def forgot_password(identifier):
    return _request("POST", "/auth/forgot-password", auth=False, json={"identifier": identifier})


def set_password(token, password):
    return _request("POST", "/auth/set-password", auth=False, json={"token": token, "password": password})


def change_password(current, new):
    return _request("POST", "/auth/change-password", json={"current_password": current, "new_password": new})


# ---- servicing ----
def customers():
    return _request("GET", "/customers")


def customer(customer_id):
    return _request("GET", f"/customers/{_seg(customer_id)}")


def payments(loan_id):
    return _request("GET", f"/loans/{_seg(loan_id)}/payments")


def ask(question, customer_id=None, loan_id=None):
    body = {"question": question, "customer_id": customer_id, "loan_id": loan_id}
    return _request("POST", "/ask", json={k: v for k, v in body.items() if v is not None})


def approvals(status=None):
    return _request("GET", "/approvals", params={"status": status} if status else None)


def decide(approval_id, decision, note):
    return _request("POST", f"/approvals/{_seg(approval_id)}/decision", json={"decision": decision, "note": note})


def simulate_deferral(body):
    return _request("POST", "/simulate/deferral", json=body)


def search_policies(query):
    return _request("GET", "/policies/search", params={"q": query})


def audit():
    return _request("GET", "/audit")


# ---- administration ----
def registrations(status=None):
    return _request("GET", "/admin/registrations", params={"status": status} if status else None)


def registration(reg_id):
    return _request("GET", f"/admin/registrations/{_seg(reg_id)}")


def registration_document(reg_id, doc_id):
    return _request("GET", f"/admin/registrations/{_seg(reg_id)}/documents/{_seg(doc_id)}", raw=True)


def approve_registration(reg_id, body):
    return _request("POST", f"/admin/registrations/{_seg(reg_id)}/approve", json=body)


def reject_registration(reg_id, reason):
    return _request("POST", f"/admin/registrations/{_seg(reg_id)}/reject", json={"reason": reason})


def users():
    return _request("GET", "/admin/users")


def set_user_status(user_id, status):
    return _request("POST", f"/admin/users/{_seg(user_id)}/status", json={"status": status})


def resend_invite(user_id):
    return _request("POST", f"/admin/users/{_seg(user_id)}/resend-invite")


def mail_status():
    return _request("GET", "/admin/mail-status")


def test_email(to):
    return _request("POST", "/admin/test-email", json={"to": to})
