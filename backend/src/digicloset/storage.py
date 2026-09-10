"""Filesystem layout and path discipline.

This is the ONLY module permitted to join paths against ``DATA_DIR``. Everything
stored in the database is a path *relative* to that root, which is what makes the
whole data tree relocatable to another host by plain copy.

Identifiers used as path segments are always server-generated UUID4 (see
``new_id``); a client-supplied string must never reach the filesystem.
"""

from __future__ import annotations

import os
import re
import shutil
import uuid
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

# Server-minted ids only: lowercase hex + hyphens. Anything else is rejected
# before it can be used as a directory name.
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# Fixed filenames inside an item directory. The extension of the original comes
# from the format Pillow sniffs, never from the client's filename.
CUTOUT_NAME = "cutout.png"
WHITE_NAME = "white.jpg"
THUMB_NAME = "thumb.webp"


def new_id() -> str:
    """Mint an identifier safe to use as a path segment.

    UUID4, lowercase: filesystem-safe, case-stable (so a restore onto a
    case-insensitive filesystem cannot collide), and opaque rather than
    sequential (an autoincrement key would leak item counts).
    """
    return str(uuid.uuid4())


def is_valid_id(value: str) -> bool:
    return bool(_UUID_RE.match(value))


def require_id(value: str) -> str:
    """Guard a value about to be used as a path segment."""
    if not is_valid_id(value):
        raise ValueError(f"refusing to use {value!r} as a path segment")
    return value


class Storage:
    """Resolves the on-disk layout beneath a single data root."""

    def __init__(self, data_dir: Path) -> None:
        self.root = Path(data_dir).expanduser().resolve()

    # --- absolute <-> relative ---------------------------------------------

    def abs_path(self, relative: str | PurePosixPath) -> Path:
        """Resolve a DB-stored relative path to a real one, refusing escapes."""
        rel = PurePosixPath(str(relative))
        if rel.is_absolute() or any(part == ".." for part in rel.parts):
            raise ValueError(f"unsafe stored path: {relative!r}")
        return self.root / rel

    def rel_path(self, absolute: Path) -> str:
        """Path to store in the database: relative, POSIX separators."""
        return absolute.resolve().relative_to(self.root).as_posix()

    # --- directory layout --------------------------------------------------

    def user_dir(self, user_id: str) -> Path:
        return self.root / "users" / require_id(user_id)

    def item_dir(self, user_id: str, item_id: str) -> Path:
        return self.user_dir(user_id) / "items" / require_id(item_id)

    def person_dir(self, user_id: str, person_id: str) -> Path:
        return self.user_dir(user_id) / "persons" / require_id(person_id)

    def outfit_dir(self, user_id: str, outfit_id: str) -> Path:
        return self.user_dir(user_id) / "outfits" / require_id(outfit_id)

    def backups_dir(self) -> Path:
        return self.root / "backups"

    def ensure(self, directory: Path) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    # --- writes ------------------------------------------------------------

    def write_stream(self, dest: Path, chunks: Iterable[bytes]) -> int:
        """Stream bytes to ``dest`` atomically, returning the byte count.

        Written to a temporary sibling then renamed, so a connection dropped
        mid-upload never leaves a half-file that later looks like a valid image.
        """
        self.ensure(dest.parent)
        tmp = dest.with_name(dest.name + ".part")
        total = 0
        try:
            with open(tmp, "wb") as fh:
                for chunk in chunks:
                    if chunk:
                        fh.write(chunk)
                        total += len(chunk)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, dest)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return total

    def write_bytes(self, dest: Path, payload: bytes) -> int:
        return self.write_stream(dest, [payload])

    # --- deletes -----------------------------------------------------------

    def remove_tree(self, directory: Path) -> None:
        """Delete a directory, refusing anything outside the data root."""
        resolved = directory.resolve()
        if resolved == self.root or self.root not in resolved.parents:
            raise ValueError(f"refusing to delete {resolved} (outside data root)")
        shutil.rmtree(resolved, ignore_errors=True)
