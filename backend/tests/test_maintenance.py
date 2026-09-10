"""Housekeeping: abandoned drafts and expired sessions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from digicloset.maintenance import run_housekeeping, sweep_drafts
from digicloset.storage import Storage
from test_items import upload


def _age(db, item_id: str, hours: int) -> None:
    old = (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds")
    db.execute("UPDATE items SET created_at=? WHERE id=?", (old, item_id))


def test_sweep_removes_old_drafts_and_their_files(auth_client, drain, settings):
    """A tab closed mid-triage must not leak disk forever."""
    stale = upload(auth_client).json()["id"]
    fresh = upload(auth_client).json()["id"]
    drain()

    db, storage = auth_client.app_state.db, Storage(settings.data_dir)
    _age(db, stale, hours=48)
    stale_dir = storage.item_dir(auth_client.user_id, stale)
    assert stale_dir.exists()

    assert sweep_drafts(db, storage, ttl_hours=24) == 1
    assert not stale_dir.exists()
    assert storage.item_dir(auth_client.user_id, fresh).exists()
    assert [i["id"] for i in auth_client.get("/api/items?include_drafts=true").json()] == [fresh]


def test_sweep_never_touches_a_filed_item(auth_client, drain, settings):
    item_id = upload(auth_client).json()["id"]
    drain()
    auth_client.patch(f"/api/items/{item_id}", json={"category": "top"})

    db, storage = auth_client.app_state.db, Storage(settings.data_dir)
    _age(db, item_id, hours=24 * 365)

    assert sweep_drafts(db, storage, ttl_hours=24) == 0
    assert storage.item_dir(auth_client.user_id, item_id).exists()
    assert len(auth_client.get("/api/items").json()) == 1


def test_expired_sessions_are_purged(auth_client, settings):
    db = auth_client.app_state.db
    db.execute(
        "UPDATE sessions SET expires_at=?",
        ((datetime.now(UTC) - timedelta(days=1)).isoformat(timespec="seconds"),),
    )
    # An expired cookie must stop working...
    assert auth_client.get("/api/auth/me").status_code == 401
    # ...and the row must not linger.
    result = run_housekeeping(db, Storage(settings.data_dir), settings.draft_ttl_hours)
    assert db.query("SELECT id FROM sessions") == []
    assert result["sessions"] >= 0
