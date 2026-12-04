"""Login: users and sessions in SQLite, no outside accounts.

- Passwords are stored as scrypt hashes with a random salt (Python standard library).
- Logging in creates a random session token, kept in an HTTP-only, SameSite=Lax cookie.
- After MAX_FAILED wrong passwords a username is locked for LOCK_MINUTES.
- Two roles: "responder" (everything) and "admin" (also manages users).

AUTH_ENABLED=false turns all of this off (the X-User header, or "anonymous", is then
recorded as the user), which is how the offline tests and local hacking run.
"""
import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, HTTPException, Request

from app.config import get_settings
from app.db.session import get_conn

COOKIE = "copilot_session"
MAX_FAILED = 5
LOCK_MINUTES = 15
ROLES = ("responder", "admin")

_failed: dict = {}  # username -> (count, first_failure_ts); per process, resets on restart


# ---------- passwords ----------
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(digest.hex(), digest_hex)


def validate_new_password(password: str) -> None:
    if len(password) < 10:
        raise ValueError("Password must be at least 10 characters")


# ---------- users ----------
def create_user(username: str, password: str, role: str = "responder") -> dict:
    username = username.strip().lower()
    if not username or len(username) > 40 or not username.replace("-", "").replace("_", "").replace(".", "").isalnum():
        raise ValueError("Username: 1-40 letters, digits, '.', '-' or '_'")
    if role not in ROLES:
        raise ValueError(f"Role must be one of {ROLES}")
    validate_new_password(password)
    with get_conn() as conn:
        if conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            raise ValueError(f"User '{username}' already exists")
        conn.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES (?,?,?,?)",
                     (username, hash_password(password), role, _now().isoformat()))
    return {"username": username, "role": role}


def set_password(username: str, password: str) -> None:
    validate_new_password(password)
    with get_conn() as conn:
        cur = conn.execute("UPDATE users SET password_hash=? WHERE username=?",
                           (hash_password(password), username.strip().lower()))
        if cur.rowcount == 0:
            raise ValueError(f"No user '{username}'")
        conn.execute("DELETE FROM sessions WHERE username=?", (username.strip().lower(),))


def list_users() -> list:
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT username, role, created_at, last_login FROM users ORDER BY username")]


def user_count() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]


# ---------- login / sessions ----------
def _now() -> datetime:
    return datetime.now(timezone.utc)


def is_locked(username: str) -> bool:
    count, since = _failed.get(username, (0, 0))
    if count >= MAX_FAILED and time.time() - since < LOCK_MINUTES * 60:
        return True
    if count and time.time() - since >= LOCK_MINUTES * 60:
        _failed.pop(username, None)
    return False


def authenticate(username: str, password: str) -> Optional[dict]:
    """Return the user on success, None on a wrong username or password."""
    username = username.strip().lower()
    with get_conn() as conn:
        row = conn.execute("SELECT username, password_hash, role FROM users WHERE username=?",
                           (username,)).fetchone()
    # Verify against a dummy hash when the user doesn't exist, so timing doesn't reveal it.
    ok = verify_password(password, row["password_hash"] if row else hash_password("x" * 12))
    if not (row and ok):
        count, since = _failed.get(username, (0, time.time()))
        _failed[username] = (count + 1, since)
        return None
    _failed.pop(username, None)
    return {"username": row["username"], "role": row["role"]}


def start_session(username: str) -> str:
    token = secrets.token_urlsafe(32)
    hours = get_settings().session_hours
    with get_conn() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (_now().isoformat(),))
        conn.execute("INSERT INTO sessions (token_hash, username, expires_at) VALUES (?,?,?)",
                     (_token_hash(token), username, (_now() + timedelta(hours=hours)).isoformat()))
        conn.execute("UPDATE users SET last_login=? WHERE username=?", (_now().isoformat(), username))
    return token


def end_session(token: Optional[str]) -> None:
    if token:
        with get_conn() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))


def _token_hash(token: str) -> str:
    # Only a hash of the token is stored, so a copy of the database can't be used to log in.
    return hashlib.sha256(token.encode()).hexdigest()


def session_user(token: Optional[str]) -> Optional[dict]:
    if not token:
        return None
    with get_conn() as conn:
        row = conn.execute(
            "SELECT u.username, u.role, s.expires_at FROM sessions s JOIN users u USING (username) "
            "WHERE s.token_hash=?", (_token_hash(token),)).fetchone()
    if not row or row["expires_at"] < _now().isoformat():
        return None
    return {"username": row["username"], "role": row["role"]}


# ---------- FastAPI dependencies ----------
def current_user(request: Request) -> dict:
    """Every protected route depends on this. 401 when not logged in."""
    if not get_settings().auth_enabled:
        name = (request.headers.get("x-user") or "anonymous").strip()[:40] or "anonymous"
        return {"username": name, "role": "admin"}
    user = session_user(request.cookies.get(COOKIE))
    if not user:
        raise HTTPException(401, "Not logged in")
    return user


def require_admin(user: dict = Depends(current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "Admins only")
    return user
