"""Every closet route requires a session, and health reports the chain.

The sweep exists so a route added later without `Depends(current_user)` fails
here rather than quietly serving one user's wardrobe to anyone who asks.
"""

from __future__ import annotations

import logging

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


# --- logging ----------------------------------------------------------------
#
# Uvicorn configures only its own loggers, so an app that configures none of its
# own gets logging's last-resort handler: WARNING and above, no timestamp. The
# startup summary of which providers came up is INFO, so it was being written
# and thrown away, and `docker compose logs` showed a silent boot.


def test_the_apps_own_info_lines_are_not_thrown_away():
    from digicloset.main import configure_logging

    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    for handler in saved_handlers:
        root.removeHandler(handler)
    # No handler and WARNING: the state uvicorn leaves the root logger in.
    root.setLevel(logging.WARNING)
    try:
        assert not logging.getLogger("digicloset.main").isEnabledFor(logging.INFO)

        configure_logging("INFO")

        assert root.handlers, "the root logger still has no handler of its own"
        assert logging.getLogger("digicloset.main").isEnabledFor(logging.INFO)
    finally:
        for handler in root.handlers[:]:
            root.removeHandler(handler)
        for handler in saved_handlers:
            root.addHandler(handler)
        root.setLevel(saved_level)


def test_an_embedding_application_keeps_its_own_logging():
    """basicConfig no-ops when handlers exist. That is what leaves pytest's own
    capture -- and anyone embedding this app -- in charge."""
    from digicloset.main import configure_logging

    root = logging.getLogger()
    before = root.handlers[:]

    configure_logging("DEBUG")

    assert root.handlers == before
