"""SQLite access: connection setup, migrations, small query helpers.

SQLite (rather than a separate database service) is what keeps the migration
story to "copy one directory". WAL mode gives us concurrent readers alongside
the background image workers.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def utcnow() -> str:
    """Timestamps are ISO-8601 UTC strings: portable across a DB copy."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


class Database:
    """Owns the connection and the schema version."""

    def __init__(self, db_path: Path) -> None:
        self.path = db_path
        self.conn = connect(db_path)
        self.migrate()

    # --- migrations --------------------------------------------------------

    @property
    def schema_version(self) -> int:
        return int(self.conn.execute("PRAGMA user_version").fetchone()[0])

    def migrate(self) -> None:
        """Apply any .sql files newer than the recorded user_version, in order."""
        applied = self.schema_version
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            version = int(path.name.split("_", 1)[0])
            if version <= applied:
                continue
            # executescript() implicitly commits any open transaction, so it
            # cannot be wrapped in one of ours. It is atomic per-script anyway.
            self.conn.executescript(path.read_text())
            self.conn.execute(f"PRAGMA user_version={version}")

    # --- helpers -----------------------------------------------------------

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield self.conn
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()

    def one(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, params).fetchone()

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        return self.conn.execute(sql, params)

    def backup_to(self, dest: Path) -> None:
        """Consistent snapshot via VACUUM INTO.

        A plain file copy of a WAL database can be torn; VACUUM INTO produces a
        clean single-file image without stopping the app.
        """
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.unlink(missing_ok=True)
        self.conn.execute("VACUUM INTO ?", (str(dest),))

    def close(self) -> None:
        self.conn.close()
