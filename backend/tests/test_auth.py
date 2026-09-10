"""Accounts, sessions, and per-user isolation."""

from __future__ import annotations


def test_register_signs_in_and_sets_cookie(client):
    resp = client.post(
        "/api/auth/register", json={"email": "a@example.com", "password": "hunter2hunter2"}
    )
    assert resp.status_code == 201
    assert "digicloset_session" in resp.cookies
    assert client.get("/api/auth/me").json()["email"] == "a@example.com"


def test_duplicate_email_is_rejected(client):
    body = {"email": "dup@example.com", "password": "hunter2hunter2"}
    assert client.post("/api/auth/register", json=body).status_code == 201
    assert client.post("/api/auth/register", json=body).status_code == 409


def test_login_logout_cycle(client):
    body = {"email": "b@example.com", "password": "hunter2hunter2"}
    client.post("/api/auth/register", json=body)

    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me").status_code == 401

    assert client.post("/api/auth/login", json=body).status_code == 200
    assert client.get("/api/auth/me").status_code == 200


def test_wrong_password_rejected_without_revealing_account(client):
    client.post("/api/auth/register", json={"email": "c@example.com", "password": "hunter2hunter2"})
    client.post("/api/auth/logout")

    wrong = client.post(
        "/api/auth/login", json={"email": "c@example.com", "password": "wrongwrongwrong"}
    )
    missing = client.post(
        "/api/auth/login", json={"email": "nobody@example.com", "password": "wrongwrongwrong"}
    )
    assert wrong.status_code == missing.status_code == 401
    assert wrong.json()["detail"] == missing.json()["detail"]


def test_session_token_is_not_stored_verbatim(client):
    """A leaked database must not yield usable session cookies."""
    resp = client.post(
        "/api/auth/register", json={"email": "d@example.com", "password": "hunter2hunter2"}
    )
    token = resp.cookies["digicloset_session"]
    stored = client.app_state.db.query("SELECT id FROM sessions")
    assert stored and all(row["id"] != token for row in stored)


def test_items_are_scoped_per_user(client, photo, drain):
    client.post(
        "/api/auth/register", json={"email": "owner@example.com", "password": "hunter2hunter2"}
    )
    item_id = client.post("/api/items", files={"file": ("shirt.jpg", photo, "image/jpeg")}).json()[
        "id"
    ]
    drain()
    client.post("/api/auth/logout")

    client.post(
        "/api/auth/register", json={"email": "other@example.com", "password": "hunter2hunter2"}
    )
    # Someone else's id must be indistinguishable from one that does not exist.
    assert client.get(f"/api/items/{item_id}").status_code == 404
    assert client.patch(f"/api/items/{item_id}", json={"category": "top"}).status_code == 404
    assert client.delete(f"/api/items/{item_id}").status_code == 404
    assert client.get("/api/items?include_drafts=true").json() == []
