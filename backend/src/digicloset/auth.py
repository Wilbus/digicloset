"""Accounts and sessions.

Sessions are server-side rows keyed by an opaque random token, so logging out
genuinely revokes access (a self-contained signed cookie could not). The token
handed to the browser is never stored: the table holds an HMAC of it under
``SESSION_SECRET``, so a leaked database copy does not yield usable sessions.
"""

from __future__ import annotations

import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, HTTPException, Request, Response, status

from .config import Settings
from .db import Database, utcnow
from .deps import get_settings
from .storage import new_id

SESSION_COOKIE = "digicloset_session"

_hasher = PasswordHasher()


@dataclass(frozen=True)
class User:
    id: str
    email: str


# --- passwords -------------------------------------------------------------


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        _hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False
    except Exception:
        # A malformed stored hash must read as "wrong password", not a 500.
        return False
    return True


# --- session tokens --------------------------------------------------------


def _token_digest(token: str, secret: str) -> str:
    return hmac.new(secret.encode(), token.encode(), sha256).hexdigest()


def create_session(db: Database, settings: Settings, user_id: str, user_agent: str | None) -> str:
    """Create a session row, returning the raw token for the cookie."""
    token = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(days=settings.session_ttl_days)
    db.execute(
        "INSERT INTO sessions (id, user_id, created_at, expires_at, user_agent) VALUES (?,?,?,?,?)",
        (
            _token_digest(token, settings.session_secret),
            user_id,
            utcnow(),
            expires.isoformat(timespec="seconds"),
            (user_agent or "")[:200],
        ),
    )
    return token


def destroy_session(db: Database, settings: Settings, token: str) -> None:
    db.execute(
        "DELETE FROM sessions WHERE id = ?",
        (_token_digest(token, settings.session_secret),),
    )


def purge_expired_sessions(db: Database) -> int:
    cur = db.execute("DELETE FROM sessions WHERE expires_at < ?", (utcnow(),))
    return cur.rowcount


def set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_ttl_days * 86400,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


# --- users -----------------------------------------------------------------


def create_user(db: Database, email: str, password: str) -> User:
    user_id = new_id()
    db.execute(
        "INSERT INTO users (id, email, password_hash, created_at) VALUES (?,?,?,?)",
        (user_id, email.strip().lower(), hash_password(password), utcnow()),
    )
    return User(id=user_id, email=email.strip().lower())


def authenticate(db: Database, email: str, password: str) -> User | None:
    row = db.one(
        "SELECT id, email, password_hash FROM users WHERE email = ?",
        (email.strip().lower(),),
    )
    if row is None:
        # Hash anyway so a missing account and a wrong password take
        # indistinguishable time.
        _hasher.hash(password)
        return None
    if not verify_password(row["password_hash"], password):
        return None
    return User(id=row["id"], email=row["email"])


# --- FastAPI dependencies --------------------------------------------------


def current_user(request: Request, settings: Settings = Depends(get_settings)) -> User:
    """Resolve the signed-in user, or 401.

    Every data query in the app scopes on the id this returns; a client-supplied
    owner id is never trusted.
    """
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not signed in")

    db: Database = request.app.state.db
    row = db.one(
        "SELECT s.user_id, s.expires_at, u.email"
        " FROM sessions s JOIN users u ON u.id = s.user_id"
        " WHERE s.id = ?",
        (_token_digest(token, settings.session_secret),),
    )
    if row is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "session not found")
    if row["expires_at"] < utcnow():
        db.execute(
            "DELETE FROM sessions WHERE id = ?",
            (_token_digest(token, settings.session_secret),),
        )
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "session expired")
    return User(id=row["user_id"], email=row["email"])
