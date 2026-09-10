"""Admin endpoints, so a backup can be pulled without shell access.

Everything here 404s while ADMIN_TOKEN is unset -- an unconfigured instance
should not advertise that these routes exist.
"""

from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import FileResponse

from .. import backup as backup_mod
from ..config import Settings
from ..db import Database
from ..deps import get_db, get_settings, get_storage
from ..storage import Storage

router = APIRouter(prefix="/api/admin", tags=["admin"])


def require_admin(
    x_admin_token: str = Header(default=""),
    settings: Settings = Depends(get_settings),
) -> None:
    if not settings.admin_token:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    # Constant-time: a plain == leaks the token a byte at a time under timing.
    if not secrets.compare_digest(x_admin_token, settings.admin_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "bad admin token")


@router.post("/backup", dependencies=[Depends(require_admin)])
def create_backup(
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
) -> dict:
    archive = backup_mod.create(db, storage)
    return {
        "name": archive.name,
        "bytes": archive.stat().st_size,
        "download": f"/api/admin/backup/{archive.name}",
    }


@router.get("/backup", dependencies=[Depends(require_admin)])
def list_backups(storage: Storage = Depends(get_storage)) -> list[dict]:
    directory = storage.backups_dir()
    if not directory.is_dir():
        return []
    return [
        {"name": p.name, "bytes": p.stat().st_size, "modified": int(p.stat().st_mtime)}
        for p in sorted(directory.glob("digicloset-*.tar.gz"), reverse=True)
    ]


@router.get("/backup/{name}", dependencies=[Depends(require_admin)])
def download_backup(name: str, storage: Storage = Depends(get_storage)) -> FileResponse:
    # Reject anything that is not a plain archive filename: this value becomes
    # a path, and the caller is outside the normal user-scoped surface.
    if "/" in name or "\\" in name or not name.startswith("digicloset-"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such backup")
    path = storage.backups_dir() / name
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such backup")
    return FileResponse(path, media_type="application/gzip", filename=name)


@router.get("/verify", dependencies=[Depends(require_admin)])
def verify_files(
    db: Database = Depends(get_db), storage: Storage = Depends(get_storage)
) -> dict:
    report = backup_mod.verify(db, storage)
    return {
        "ok": report.ok,
        "checked": report.checked,
        "missing": report.missing,
        "orphans": report.orphans,
    }
