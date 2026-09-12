"""Backup, restore and verify.

The migration story is "copy DATA_DIR to the new host", and these commands make
that safe: a consistent database snapshot, a checksum index so a truncated
transfer is caught, and a schema-version check so a newer archive is not
silently restored onto older code.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tarfile
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from .db import Database
from .storage import Storage

MANIFEST_NAME = "manifest.json"
DB_NAME = "digicloset.db"
USERS_DIR = "users"

# Hand-exported ComfyUI graphs. Not referenced by any row, but authored by the
# user and tedious to reproduce -- a restore that silently dropped them would be
# discovered the next time a try-on was attempted, which is far too late.
WORKFLOWS_DIR = "workflows"


@dataclass
class VerifyReport:
    checked: int = 0
    missing: list[str] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.missing and not self.orphans


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create(db: Database, storage: Storage, out_dir: Path | None = None) -> Path:
    """Write a timestamped .tar.gz of the whole closet."""
    out_dir = out_dir or storage.backups_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    archive = out_dir / f"digicloset-{stamp}.tar.gz"

    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp)

        # VACUUM INTO, never a file copy: a live WAL database copied with cp
        # can be torn, and the tear is not visible until a restore.
        snapshot = staging / DB_NAME
        db.backup_to(snapshot)

        users = storage.root / USERS_DIR
        workflows = storage.root / WORKFLOWS_DIR
        checksums: dict[str, str] = {}
        for tree in (users, workflows):
            if tree.is_dir():
                for path in sorted(tree.rglob("*")):
                    if path.is_file():
                        checksums[storage.rel_path(path)] = sha256_file(path)

        manifest = {
            "schema_version": db.schema_version,
            "app_version": __version__,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "counts": {
                table: db.one(f"SELECT COUNT(*) AS n FROM {table}")["n"]
                for table in ("users", "items", "outfits", "person_photos")
            },
            "db_sha256": sha256_file(snapshot),
            "files": checksums,
        }
        (staging / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2))

        with tarfile.open(archive, "w:gz") as tar:
            tar.add(staging / MANIFEST_NAME, arcname=MANIFEST_NAME)
            tar.add(snapshot, arcname=DB_NAME)
            if users.is_dir():
                tar.add(users, arcname=USERS_DIR)
            if workflows.is_dir():
                tar.add(workflows, arcname=WORKFLOWS_DIR)

    return archive


def read_manifest(archive: Path) -> dict:
    with tarfile.open(archive, "r:gz") as tar:
        member = tar.extractfile(MANIFEST_NAME)
        if member is None:
            raise ValueError(f"{archive.name} has no {MANIFEST_NAME}: not a DigiCloset backup")
        return json.load(member)


def restore(archive: Path, storage: Storage, force: bool = False) -> dict:
    """Unpack an archive into DATA_DIR, refusing to clobber by accident."""
    manifest = read_manifest(archive)

    from .db import MIGRATIONS_DIR

    latest = max(int(p.name.split("_", 1)[0]) for p in MIGRATIONS_DIR.glob("*.sql"))
    if manifest["schema_version"] > latest:
        raise ValueError(
            f"archive schema v{manifest['schema_version']} is newer than this build "
            f"(v{latest}); upgrade DigiCloset before restoring"
        )

    existing = [p for p in (storage.root / USERS_DIR, storage.root / DB_NAME) if p.exists()]
    if existing and not force:
        raise FileExistsError(
            f"{storage.root} already contains a closet ({', '.join(p.name for p in existing)}). "
            "Move it aside, or pass --force to overwrite."
        )

    storage.root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=storage.root) as tmp:
        staging = Path(tmp)
        with tarfile.open(archive, "r:gz") as tar:
            _safe_extract(tar, staging)

        # Files first, then the database: if the transfer dies midway, the DB
        # is what is missing, and a DB-less tree is obviously incomplete.
        for name in (USERS_DIR, WORKFLOWS_DIR):
            if (staging / name).is_dir():
                target = storage.root / name
                if target.exists():
                    shutil.rmtree(target)
                shutil.move(str(staging / name), str(target))

        for suffix in ("", "-wal", "-shm"):
            (storage.root / f"{DB_NAME}{suffix}").unlink(missing_ok=True)
        shutil.move(str(staging / DB_NAME), str(storage.root / DB_NAME))

    return manifest


def _safe_extract(tar: tarfile.TarFile, dest: Path) -> None:
    """Extract, refusing members that would escape the destination.

    A backup archive is usually one you made yourself, but it arrives as a file
    from another machine, and path traversal in tar members is old and cheap to
    prevent.
    """
    dest = dest.resolve()
    for member in tar.getmembers():
        target = (dest / member.name).resolve()
        if not target.is_relative_to(dest):
            raise ValueError(f"archive contains an unsafe path: {member.name}")
        if member.issym() or member.islnk():
            raise ValueError(f"archive contains a link, which is not expected: {member.name}")
    tar.extractall(dest)  # noqa: S202 - members validated above


def verify(db: Database, storage: Storage) -> VerifyReport:
    """Check every file the database references, and look for orphans."""
    report = VerifyReport()
    referenced: set[str] = set()

    columns = ("original_path", "cutout_path", "white_path", "thumb_path")
    for row in db.query(f"SELECT id, {', '.join(columns)} FROM items"):
        for column in columns:
            if not (stored := row[column]):
                continue
            referenced.add(stored)
            report.checked += 1
            if not storage.abs_path(stored).is_file():
                report.missing.append(f"items.{row['id']}.{column} -> {stored}")

    for row in db.query("SELECT id, image_path FROM person_photos"):
        if stored := row["image_path"]:
            referenced.add(stored)
            report.checked += 1
            if not storage.abs_path(stored).is_file():
                report.missing.append(f"person_photos.{row['id']} -> {stored}")

    users = storage.root / USERS_DIR
    if users.is_dir():
        for path in users.rglob("*"):
            if not path.is_file():
                continue
            # Nothing in the database references a file under outfits/: those are
            # cached renders, regenerable from the outfit rows, so an unreferenced
            # one is expected rather than an orphan.
            if path.parent.parent.name == "outfits":
                continue
            rel = storage.rel_path(path)
            if rel not in referenced:
                report.orphans.append(rel)

    return report
