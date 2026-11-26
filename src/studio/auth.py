"""Registration and login. Passwords are hashed with scrypt; failed logins are rate limited."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import sqlite3
from datetime import timedelta
from zoneinfo import ZoneInfo, available_timezones

from .db import Database, from_iso, to_iso, utcnow

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_FAILURES, LOCK_MINUTES = 5, 10
N, R, P = 2 ** 14, 8, 1
GENERIC_FAIL = "Incorrect email or password."


class AuthError(Exception):
    pass


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P, dklen=32)
    return "scrypt${}${}${}${}${}".format(N, R, P, base64.b64encode(salt).decode(), base64.b64encode(h).decode())


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, h = stored.split("$")
        calc = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(calc, base64.b64decode(h))
    except (ValueError, TypeError):
        return False


_DUMMY = hash_password("dummy-password-for-timing")


def check_password_strength(password: str) -> str | None:
    if len(password) < 8:
        return "Use at least 8 characters."
    if not (re.search(r"[A-Za-z]", password) and re.search(r"\d", password)):
        return "Use letters and at least one number."
    if len(password) > 200:
        return "That password is too long."
    return None


def valid_timezone(name: str) -> bool:
    return name in available_timezones()


def register(db: Database, email: str, name: str, password: str, tz: str = "Asia/Karachi") -> int:
    email = email.strip().lower()
    name = " ".join(name.split())
    if not EMAIL_RE.match(email) or len(email) > 254:
        raise AuthError("Enter a valid email address.")
    if not (1 <= len(name) <= 80):
        raise AuthError("Enter your name (up to 80 characters).")
    problem = check_password_strength(password)
    if problem:
        raise AuthError(problem)
    if not valid_timezone(tz):
        tz = "Asia/Karachi"
    try:
        with db.tx() as con:
            cur = con.execute("INSERT INTO users(email,name,pw_hash,tz,created_at) VALUES (?,?,?,?,?)",
                              (email, name, hash_password(password), tz, to_iso(utcnow())))
            return int(cur.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise AuthError("An account with this email already exists.") from exc


def _recent_failures(db: Database, email: str) -> int:
    since = to_iso(utcnow() - timedelta(minutes=LOCK_MINUTES))
    return int(db.one("SELECT COUNT(*) c FROM login_attempts WHERE email=? AND at>=?", (email, since))["c"])


def login(db: Database, email: str, password: str) -> dict:
    email = email.strip().lower()
    if _recent_failures(db, email) >= MAX_FAILURES:
        raise AuthError(f"Too many attempts. Try again in {LOCK_MINUTES} minutes.")
    row = db.one("SELECT * FROM users WHERE email=?", (email,))
    ok = verify_password(password, row["pw_hash"] if row else _DUMMY)   # same work either way
    if not (row and ok):
        with db.tx() as con:
            con.execute("INSERT INTO login_attempts(email,at) VALUES (?,?)", (email, to_iso(utcnow())))
        raise AuthError(GENERIC_FAIL)
    with db.tx() as con:
        con.execute("DELETE FROM login_attempts WHERE email=?", (email,))
    return {"id": row["id"], "email": row["email"], "name": row["name"], "tz": row["tz"]}


def set_timezone(db: Database, user_id: int, tz: str) -> None:
    if not valid_timezone(tz):
        raise AuthError("Unknown time zone.")
    with db.tx() as con:
        con.execute("UPDATE users SET tz=? WHERE id=?", (tz, user_id))


def zone(tz: str) -> ZoneInfo:
    return ZoneInfo(tz if valid_timezone(tz) else "Asia/Karachi")
