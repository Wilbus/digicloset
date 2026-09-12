"""Periodic housekeeping: expired sessions and abandoned upload drafts."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from .auth import purge_expired_sessions
from .db import Database, utcnow
from .storage import Storage

log = logging.getLogger(__name__)


def sweep_drafts(db: Database, storage: Storage, ttl_hours: int) -> int:
    """Delete drafts older than the TTL, and their files.

    A draft is a file uploaded but never categorised -- a tab closed mid-triage.
    Without this they accumulate silently, since they are invisible in the UI.
    """
    cutoff = (datetime.now(UTC) - timedelta(hours=ttl_hours)).isoformat(timespec="seconds")
    rows = db.query(
        "SELECT id, user_id FROM items WHERE status='draft' AND created_at < ?",
        (cutoff,),
    )
    for row in rows:
        try:
            storage.remove_tree(storage.item_dir(row["user_id"], row["id"]))
        except (ValueError, OSError) as exc:
            log.warning("could not remove files for draft %s: %s", row["id"], exc)
        db.execute("DELETE FROM items WHERE id = ?", (row["id"],))
    if rows:
        log.info("swept %d abandoned draft(s)", len(rows))
    return len(rows)


def fail_interrupted_tryons(db: Database) -> int:
    """Mark try-on jobs that did not survive a restart.

    Deliberately not resubmitted: a boot that immediately starts several
    minute-long renders is a bad boot. The client polls, sees the failure, and
    offers to try again -- which is honest about what happened.
    """
    rows = db.query("SELECT signature FROM tryon_jobs WHERE status IN ('queued','running')")
    if rows:
        db.execute(
            "UPDATE tryon_jobs SET status='failed', error='interrupted by a restart',"
            " finished_at=? WHERE status IN ('queued','running')",
            (utcnow(),),
        )
        log.info("marked %d interrupted try-on job(s) as failed", len(rows))
    return len(rows)


def run_housekeeping(db: Database, storage: Storage, ttl_hours: int) -> dict[str, int]:
    return {
        "drafts": sweep_drafts(db, storage, ttl_hours),
        "sessions": purge_expired_sessions(db),
        "interrupted_tryons": fail_interrupted_tryons(db),
    }
