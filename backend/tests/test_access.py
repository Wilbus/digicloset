"""Every closet route requires a session, and health reports the chain.

The sweep exists so a route added later without `Depends(current_user)` fails
here rather than quietly serving one user's wardrobe to anyone who asks.
"""

from __future__ import annotations

import pytest

PROTECTED = [
    ("get", "/api/items"),
    ("post", "/api/items/bulk"),
    ("post", "/api/items/recut"),
    ("get", "/api/items/some-id"),
    ("patch", "/api/items/some-id"),
    ("delete", "/api/items/some-id"),
    ("get", "/api/items/some-id/image/thumb"),
    ("post", "/api/items/some-id/reprocess"),
    ("get", "/api/persons"),
    ("post", "/api/persons"),
    ("patch", "/api/persons/some-id"),
    ("delete", "/api/persons/some-id"),
    ("get", "/api/persons/some-id/image"),
    ("get", "/api/outfits"),
    ("post", "/api/outfits"),
    ("get", "/api/outfits/some-id"),
    ("put", "/api/outfits/some-id"),
    ("delete", "/api/outfits/some-id"),
    ("get", "/api/outfits/some-id/render/full"),
    ("post", "/api/preview/flatlay"),
    ("post", "/api/preview/person"),
    ("get", "/api/auth/me"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_signed_out_requests_are_rejected(client, method, path):
    resp = getattr(client, method)(path)

    # 401 before anything else: not a 404 that would confirm whether the id
    # exists, and not a 422 from validating a body we should never have read.
    assert resp.status_code == 401, f"{method.upper()} {path} returned {resp.status_code}"


def test_an_expired_session_cookie_is_rejected(client, auth_client):
    auth_client.post("/api/auth/logout")

    assert auth_client.get("/api/items").status_code == 401


def test_the_public_routes_stay_public(client):
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/layout-rules").status_code == 200


def test_health_reports_the_usable_providers(client):
    body = client.get("/api/health").json()

    assert body["status"] == "ok"
    assert body["schema_version"] >= 1
    # The list is the first thing to check when cutouts stop working: a
    # provider whose weights are unreadable drops off it silently.
    assert body["providers"] == ["fake"]
