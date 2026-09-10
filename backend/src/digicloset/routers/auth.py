"""Register, sign in, sign out, and 'who am I'."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from ..auth import (
    SESSION_COOKIE,
    User,
    authenticate,
    clear_session_cookie,
    create_session,
    create_user,
    current_user,
    destroy_session,
    set_session_cookie,
)
from ..config import Settings
from ..db import Database
from ..deps import get_db, get_settings
from ..models import Credentials, UserOut

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(
    body: Credentials,
    request: Request,
    response: Response,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UserOut:
    try:
        user = create_user(db, body.email, body.password)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "that email is already registered") from exc

    token = create_session(db, settings, user.id, request.headers.get("user-agent"))
    set_session_cookie(response, token, settings)
    return UserOut(id=user.id, email=user.email)


@router.post("/login", response_model=UserOut)
def login(
    body: Credentials,
    request: Request,
    response: Response,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UserOut:
    user = authenticate(db, body.email, body.password)
    if user is None:
        # Same message either way: do not reveal which accounts exist.
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "incorrect email or password")
    token = create_session(db, settings, user.id, request.headers.get("user-agent"))
    set_session_cookie(response, token, settings)
    return UserOut(id=user.id, email=user.email)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> None:
    if token := request.cookies.get(SESSION_COOKIE):
        destroy_session(db, settings, token)
    clear_session_cookie(response)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)) -> UserOut:
    return UserOut(id=user.id, email=user.email)
