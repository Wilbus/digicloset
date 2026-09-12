"""Upgrading an existing database in place.

The fresh-database path is covered by every other test in the suite, which
starts from an empty tmp_path. This file covers the one that actually happens in
production: an old database with real rows in it, opened by new code.

It matters because migrations here are forward-only and run automatically at
boot -- Database.__init__ calls migrate() -- so a broken one is discovered by
the container failing to start, on the user's data.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from digicloset.db import MIGRATIONS_DIR, Database

TABLES = ("users", "items", "person_photos", "outfits", "outfit_items", "sessions")

# A row in every table that a real closet would have, including the parts most
# likely to be lost by a careless migration: a stored path, a placement nudge,
# and an outfit pointing at a photo.
SEED = """
INSERT INTO users VALUES ('u1','you@example.com','hash','2026-01-01T00:00:00+00:00');
INSERT INTO items (id,user_id,status,category,name,name_source,original_path,cutout_path,
                   white_path,thumb_path,bg_method,width,height,created_at,updated_at)
VALUES ('i1','u1','ready','top','Navy Top','user','users/u1/items/i1/orig.jpg',
        'users/u1/items/i1/cutout.png','users/u1/items/i1/white.jpg',
        'users/u1/items/i1/thumb.webp','bria',800,1000,
        '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00');
INSERT INTO person_photos (id,user_id,name,image_path,anchors_json,is_default,
                           width,height,created_at)
VALUES ('p1','u1','Photo 1','users/u1/persons/p1/photo.jpg',
        '{"head_top":{"x":0.5,"y":0.05}}',1,600,1000,'2026-01-01T00:00:00+00:00');
INSERT INTO outfits VALUES ('o1','u1','Friday','p1',
        '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00');
INSERT INTO outfit_items VALUES ('o1','i1',20,NULL,NULL,1.2,NULL);
INSERT INTO sessions VALUES ('s1','u1','2026-01-01T00:00:00+00:00',
        '2027-01-01T00:00:00+00:00','ua');
"""


@pytest.fixture
def v1_database(tmp_path) -> Path:
    """A database as the first released version would have left it."""
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript((MIGRATIONS_DIR / "001_init.sql").read_text())
    conn.execute("PRAGMA user_version=1")
    conn.executescript(SEED)
    conn.commit()
    conn.close()
    return path


def counts(db: Database) -> dict[str, int]:
    return {t: db.one(f"SELECT COUNT(*) AS n FROM {t}")["n"] for t in TABLES}


def latest_version() -> int:
    return max(int(p.name.split("_", 1)[0]) for p in MIGRATIONS_DIR.glob("*.sql"))


def test_opening_an_old_database_upgrades_it_in_place(v1_database):
    db = Database(v1_database)
    assert db.schema_version == latest_version()
    db.close()


def test_no_row_is_lost_on_the_way_up(v1_database):
    db = Database(v1_database)
    assert counts(db) == dict.fromkeys(TABLES, 1)

    # Not just present -- unchanged. A migration that rebuilt a table by
    # copying could drop a column's contents while keeping the row count.
    item = db.one("SELECT * FROM items WHERE id='i1'")
    assert item["name"] == "Navy Top"
    assert item["cutout_path"] == "users/u1/items/i1/cutout.png"
    assert item["bg_method"] == "bria"

    nudge = db.one("SELECT * FROM outfit_items WHERE outfit_id='o1'")
    assert nudge["scale"] == 1.2 and nudge["z_index"] == 20

    assert db.one("SELECT * FROM outfits WHERE id='o1'")["person_photo_id"] == "p1"
    db.close()


def test_booting_twice_is_a_no_op(v1_database):
    """The container restarts constantly. Re-running a migration would fail --
    DROP COLUMN on an already-dropped column is an error."""
    Database(v1_database).close()
    db = Database(v1_database)
    assert db.schema_version == latest_version()
    assert counts(db) == dict.fromkeys(TABLES, 1)
    db.close()


def test_the_try_on_schema_arrives(v1_database):
    db = Database(v1_database)

    columns = [r["name"] for r in db.query("PRAGMA table_info(person_photos)")]
    assert "anchors_json" not in columns  # hand-placed anchors are gone
    assert {"cutout_path", "body_box_json", "background_removed"} <= set(columns)

    assert db.one("SELECT name FROM sqlite_master WHERE type='table' AND name='tryon_jobs'")
    db.close()


def test_every_migration_is_numbered_uniquely_and_contiguously():
    """A duplicate number would silently skip a migration: migrate() compares
    against user_version, so the second file with a given number never runs."""
    versions = sorted(int(p.name.split("_", 1)[0]) for p in MIGRATIONS_DIR.glob("*.sql"))
    assert versions == list(range(1, len(versions) + 1)), versions
