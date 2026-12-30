import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from . import db
from .config import settings

ITERATIONS = 310_000
STAFF = ("agent", "supervisor", "relationship_manager")
bearer = HTTPBearer(auto_error=False)


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2${ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password, stored):
    try:
        _, rounds, salt, digest = stored.split("$")
        check = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(rounds))
    except (ValueError, AttributeError):
        return False
    return hmac.compare_digest(check.hex(), digest)


def password_problem(password, name="", email=""):
    if not 10 <= len(password) <= 128:
        return "Password must be 10 to 128 characters."
    classes = sum(bool(re.search(p, password)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    if classes < 3:
        return "Use at least 3 of: lowercase, uppercase, digit, symbol."
    words = [w for w in re.split(r"[\s.@_]+", name.lower()) + [email.split("@")[0].lower()] if len(w) >= 3]
    if any(w in password.lower() for w in words):
        return "Password must not contain your name or e-mail."
    return None


def make_token(user):
    expires = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_minutes)
    return jwt.encode({"sub": user["user_id"], "ver": user["token_version"], "exp": expires},
                      settings.jwt_secret, algorithm="HS256")


def public_user(user):
    return {k: user.get(k) for k in ("user_id", "name", "email", "role", "status", "customer_id")}


def current_user(credentials: HTTPAuthorizationCredentials = Depends(bearer)):
    expired = HTTPException(401, "Your session is invalid or has expired.")
    if not credentials:
        raise expired
    try:
        claims = jwt.decode(credentials.credentials, settings.jwt_secret, algorithms=["HS256"],
                            options={"require": ["exp", "sub", "ver"]})
    except jwt.PyJWTError:
        raise expired
    with db.engine.connect() as conn:
        user = db.one(conn, select(db.users).where(db.users.c.user_id == claims["sub"]))
    if not user or user["status"] != "active" or user["token_version"] != claims["ver"]:
        raise expired
    return user


def require(*roles):
    def check(user=Depends(current_user)):
        if user["role"] not in roles:
            raise HTTPException(403, "Your role does not allow this.")
        return user
    return check


staff_only = require(*STAFF)
admin_only = require("admin")
