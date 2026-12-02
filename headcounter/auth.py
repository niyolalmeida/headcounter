"""Dashboard accounts and sessions.

Passwords are bcrypt hashes. The browser cookie holds a random token; the
sessions table stores only the hash of that token. admin and user can both
open every page. The role is stored so a later change can tell them apart.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

import bcrypt

SESSION_COOKIE = "hc_session"
SESSION_DAYS = 7
# A hash to check when the username is unknown, so that case takes about as
# long as a real password check.
_DUMMY_HASH = bcrypt.hashpw(b"not-a-real-password", bcrypt.gensalt()).decode("ascii")


def hash_password(password: str, rounds: int = 12) -> str:
    raw = password.encode("utf-8")
    if len(raw) > 72:
        raise ValueError("password must be at most 72 bytes")
    return bcrypt.hashpw(raw, bcrypt.gensalt(rounds=rounds)).decode("ascii")


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("ascii"))
    except (ValueError, TypeError):
        return False


def _token_id(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def safe_next(value: str | None) -> str:
    """A same-site path to return to after login. Anything else goes home."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    return value


def ensure_admin(db, username: str, password: str) -> bool:
    """Create the first admin when the users table is empty.

    Later sign-ins use the table. Changing DASHBOARD_PASSWORD in .env does
    not change an account that already exists.
    """
    username = (username or "").strip()
    if not username or not password or len(username) > 64:
        return False
    count = db.execute("SELECT count(*) FROM users", fetch="one")[0]
    if count:
        return False
    db.execute(
        """INSERT INTO users (username, password_hash, role) VALUES (%s, %s, 'admin')
           ON CONFLICT (username) DO NOTHING""",
        (username, hash_password(password)),
    )
    return True


def set_password(db, username: str, password: str, role: str = "admin", rounds: int = 12) -> None:
    """Create or replace one account's password and drop its sessions."""
    username = (username or "").strip()
    if not username or len(username) > 64:
        raise ValueError("username is required")
    if role not in ("admin", "user"):
        raise ValueError("role must be admin or user")
    hashed = hash_password(password, rounds=rounds)
    db.execute(
        """INSERT INTO users (username, password_hash, role) VALUES (%s, %s, %s)
           ON CONFLICT (username) DO UPDATE SET password_hash = EXCLUDED.password_hash""",
        (username, hashed, role),
    )
    db.execute("DELETE FROM sessions WHERE user_id = (SELECT id FROM users WHERE username = %s)", (username,))


def authenticate(db, username: str, password: str) -> dict | None:
    username = (username or "").strip()
    if not username or not password:
        verify_password(password or "x", _DUMMY_HASH)
        return None
    row = db.execute(
        "SELECT id, username, password_hash, role FROM users WHERE username = %s",
        (username,),
        fetch="one",
    )
    if row is None:
        verify_password(password, _DUMMY_HASH)
        return None
    if not verify_password(password, row[2]):
        return None
    return {"id": row[0], "username": row[1], "role": row[3]}


def create_session(db, user_id: int, days: int = SESSION_DAYS) -> str:
    token = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO sessions (id, user_id, expires_at) VALUES (%s, %s, now() + %s)",
        (_token_id(token), user_id, timedelta(days=days)),
    )
    return token


def delete_session(db, token: str) -> None:
    if token:
        db.execute("DELETE FROM sessions WHERE id = %s", (_token_id(token),))


def user_from_token(db, token: str) -> dict | None:
    if not token:
        return None
    row = db.execute(
        """SELECT u.id, u.username, u.role FROM sessions s
           JOIN users u ON u.id = s.user_id
           WHERE s.id = %s AND s.expires_at > now()""",
        (_token_id(token),),
        fetch="one",
    )
    if not row:
        return None
    return {"id": row[0], "username": row[1], "role": row[2]}
