"""Closet items: upload, triage, edit, reprocess, and image delivery.

Upload is deliberately two-phase. Phase 1 takes the bytes alone and creates a
'draft', queueing background removal immediately; phase 2 (PATCH) attaches the
category and name the user chooses while those bytes are still in flight. That
overlap is what makes a 20-photo album upload from a phone bearable.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse

from ..auth import User, current_user
from ..config import Settings
from ..db import Database, utcnow
from ..deps import get_chain, get_db, get_settings, get_storage, get_worker
from ..imaging.bg_removal import ProviderChain
from ..imaging.ingest import sniff
from ..imaging.pipeline import process_item
from ..models import BulkUpdate, Category, ItemOut, ItemUpdate
from ..naming import suggest_name
from ..storage import Storage, is_valid_id, new_id
from ..worker import Worker

router = APIRouter(prefix="/api/items", tags=["items"])

CHUNK = 1024 * 1024

# Which stored file each ?variant= maps to. 'original' is included so a future
# reprocess or export can reach it, but the UI uses white/thumb.
VARIANTS = {
    "thumb": "thumb_path",
    "white": "white_path",
    "cutout": "cutout_path",
    "original": "original_path",
}

# Python's mimetypes table does not know webp or heic on a slim base image, and
# FileResponse would fall back to application/octet-stream.
MEDIA_TYPES = {
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".avif": "image/avif",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".tiff": "image/tiff",
}


def _row_to_item(row: sqlite3.Row) -> ItemOut:
    return ItemOut(
        id=row["id"],
        status=row["status"],
        category=row["category"],
        name=row["name"],
        name_source=row["name_source"],
        brand=row["brand"],
        color=row["color"],
        dominant_hex=row["dominant_hex"],
        notes=row["notes"],
        bg_method=row["bg_method"],
        error=row["error"],
        width=row["width"],
        height=row["height"],
        created_at=row["created_at"],
    )


def _owned(db: Database, user: User, item_id: str) -> sqlite3.Row:
    """Fetch an item the caller owns, or 404.

    Someone else's id returns 404 rather than 403: a 403 would confirm the item
    exists.
    """
    if not is_valid_id(item_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such item")
    row = db.one("SELECT * FROM items WHERE id = ? AND user_id = ?", (item_id, user.id))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such item")
    return row


# --- phase 1: the bytes ----------------------------------------------------


@router.post("", response_model=ItemOut, status_code=status.HTTP_201_CREATED)
async def upload_item(
    file: UploadFile = File(...),
    upload_key: str | None = Form(default=None),
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
    chain: ProviderChain = Depends(get_chain),
    worker: Worker = Depends(get_worker),
    settings: Settings = Depends(get_settings),
) -> ItemOut:
    existing = None
    if upload_key:
        # Retry idempotency: the same key resolves to the same row rather than
        # creating a duplicate item when a flaky upload succeeds on attempt two.
        existing = db.one(
            "SELECT * FROM items WHERE user_id = ? AND upload_key = ?",
            (user.id, upload_key),
        )

    item_id = existing["id"] if existing else new_id()
    item_dir = storage.ensure(storage.item_dir(user.id, item_id))
    staged = item_dir / "upload.part"

    await _stream_to_disk(file, staged, settings.max_upload_bytes)

    try:
        with open(staged, "rb") as fh:
            fmt, ext, dimensions = sniff(fh.read(65536))
    except ValueError as exc:
        staged.unlink(missing_ok=True)
        if not existing:
            storage.remove_tree(item_dir)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc

    # Extension comes from the sniffed format, never the client's filename:
    # phone uploads arrive named IMG_4821.HEIC whatever the bytes really are.
    original = item_dir / f"original{ext}"
    for stale in item_dir.glob("original.*"):
        if stale != original:
            stale.unlink(missing_ok=True)
    os.replace(staged, original)

    now = utcnow()
    if existing:
        db.execute(
            "UPDATE items SET status='draft', original_path=?, error=NULL, updated_at=? WHERE id=?",
            (storage.rel_path(original), now, item_id),
        )
    else:
        db.execute(
            "INSERT INTO items (id, user_id, upload_key, status, original_path,"
            " width, height, created_at, updated_at) VALUES (?,?,?,'draft',?,?,?,?,?)",
            (
                item_id,
                user.id,
                upload_key,
                storage.rel_path(original),
                dimensions[0],
                dimensions[1],
                now,
                now,
            ),
        )

    # Background removal needs no metadata, so start it now -- it runs while the
    # user is still tapping through the triage cards.
    worker.submit(process_item, db, storage, chain, settings.max_image_dim, item_id, None)

    return _row_to_item(db.one("SELECT * FROM items WHERE id = ?", (item_id,)))


async def _stream_to_disk(file: UploadFile, dest: Path, max_bytes: int | None) -> int:
    """Write the upload in chunks.

    Never buffers the whole photo: a full-size phone image is several MB and
    concurrent uploads would otherwise multiply that in RAM.
    """
    total = 0
    try:
        with open(dest, "wb") as fh:
            while chunk := await file.read(CHUNK):
                total += len(chunk)
                if max_bytes and total > max_bytes:
                    raise HTTPException(
                        status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        f"file exceeds the {max_bytes // (1024 * 1024)}MB limit",
                    )
                fh.write(chunk)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    if total == 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "empty upload")
    return total


# --- phase 2: the metadata -------------------------------------------------


@router.patch("/{item_id}", response_model=ItemOut)
def update_item(
    item_id: str,
    body: ItemUpdate,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
) -> ItemOut:
    """Attach or change a category, name, brand, colour or notes.

    Serves both the triage screen (usually just a category) and later edits from
    the closet (usually just a name).
    """
    row = _owned(db, user, item_id)
    fields = body.model_dump(exclude_unset=True)

    category = fields.get("category", row["category"] and Category(row["category"]))
    name = fields.get("name", row["name"])
    name_source = row["name_source"]

    if "name" in fields and fields["name"]:
        # Anything typed is authoritative from here on.
        name_source = "user"
    elif category is not None and not name:
        name = suggest_name(db, user.id, category, row["dominant_hex"])
        name_source = "auto"

    # Leaving draft requires a slot. A cutout still in flight shows as
    # 'processing' so the closet can render a placeholder; one that already
    # failed shows as 'failed' so the user is offered a retry rather than a
    # spinner that never resolves.
    status_value = row["status"]
    if status_value == "draft" and category is not None and name:
        if row["cutout_path"]:
            status_value = "ready"
        elif row["error"]:
            status_value = "failed"
        else:
            status_value = "processing"

    db.execute(
        "UPDATE items SET category=?, name=?, name_source=?, brand=?, color=?,"
        " notes=?, status=?, updated_at=? WHERE id=?",
        (
            category.value if category else None,
            name,
            name_source,
            fields.get("brand", row["brand"]),
            fields.get("color", row["color"]),
            fields.get("notes", row["notes"]),
            status_value,
            utcnow(),
            item_id,
        ),
    )
    return _row_to_item(db.one("SELECT * FROM items WHERE id = ?", (item_id,)))


@router.post("/bulk", response_model=list[ItemOut])
def bulk_update(
    body: BulkUpdate,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
) -> list[ItemOut]:
    """Assign one category across a selection -- the 'set all to...' control."""
    updated: list[ItemOut] = []
    for item_id in body.item_ids:
        row = db.one("SELECT * FROM items WHERE id = ? AND user_id = ?", (item_id, user.id))
        if row is None:
            continue
        patch = ItemUpdate(category=body.category, brand=body.brand)
        # Reuse the single-item path so naming and draft-promotion stay in one place.
        updated.append(update_item(item_id, patch, user=user, db=db))
    return updated


# --- listing and delivery --------------------------------------------------


@router.post("/recut")
def recut_all(
    method: str | None = None,
    only_stale: bool = True,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
    chain: ProviderChain = Depends(get_chain),
    worker: Worker = Depends(get_worker),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Re-cut the whole closet against the archived originals.

    Changing the default model only affects new uploads, so this exists to bring
    an existing closet forward without re-photographing anything.

    ``only_stale`` skips items already cut with the target method, which makes
    running this twice cheap and makes it safe to offer as a plain button.
    """
    target = chain.resolve(method) if method else (chain.names() or [None])[0]
    if target is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "no background-removal provider is available"
        )
    if chain.get(target) is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"method {target!r} is not available; have: {chain.names()}",
        )

    rows = db.query(
        "SELECT id, bg_method, original_path FROM items"
        " WHERE user_id = ? AND status != 'draft' ORDER BY created_at",
        (user.id,),
    )

    queued, skipped = 0, 0
    for row in rows:
        # An item with no archived original cannot be re-cut; skipping beats
        # failing the whole batch for one bad row.
        if not row["original_path"]:
            skipped += 1
            continue
        if only_stale and chain.resolve(row["bg_method"] or "") == target:
            skipped += 1
            continue
        db.execute(
            "UPDATE items SET status='processing', error=NULL, updated_at=? WHERE id=?",
            (utcnow(), row["id"]),
        )
        worker.submit(process_item, db, storage, chain, settings.max_image_dim, row["id"], target)
        queued += 1

    return {"queued": queued, "skipped": skipped, "method": target}


@router.get("", response_model=list[ItemOut])
def list_items(
    category: Category | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    include_drafts: bool = False,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
) -> list[ItemOut]:
    sql = "SELECT * FROM items WHERE user_id = ?"
    params: list = [user.id]

    if status_filter:
        sql += " AND status = ?"
        params.append(status_filter)
    elif not include_drafts:
        # Drafts are half-filed uploads; they belong to the triage screen, not
        # the closet.
        sql += " AND status != 'draft'"

    if category:
        sql += " AND category = ?"
        params.append(category.value)

    sql += " ORDER BY created_at DESC"
    return [_row_to_item(r) for r in db.query(sql, tuple(params))]


@router.get("/{item_id}", response_model=ItemOut)
def get_item(
    item_id: str,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
) -> ItemOut:
    return _row_to_item(_owned(db, user, item_id))


@router.get("/{item_id}/image/{variant}")
def get_item_image(
    item_id: str,
    variant: str,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
) -> FileResponse:
    if variant not in VARIANTS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such image variant")
    row = _owned(db, user, item_id)
    stored = row[VARIANTS[variant]]
    if not stored:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{variant} not generated yet")

    path = storage.abs_path(stored)
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "image file is missing")
    # Private to one user; never let a shared cache hold it.
    return FileResponse(
        path,
        media_type=MEDIA_TYPES.get(path.suffix.lower()),
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.post("/{item_id}/reprocess", response_model=ItemOut)
def reprocess_item(
    item_id: str,
    method: str | None = None,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
    chain: ProviderChain = Depends(get_chain),
    worker: Worker = Depends(get_worker),
    settings: Settings = Depends(get_settings),
) -> ItemOut:
    """Re-run background removal on the archived original with another method."""
    row = _owned(db, user, item_id)
    if method and chain.get(method) is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"method {method!r} is not available; have: {chain.names()}",
        )
    if not row["original_path"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "item has no stored original")

    if row["status"] != "draft":
        db.execute(
            "UPDATE items SET status='processing', error=NULL, updated_at=? WHERE id=?",
            (utcnow(), item_id),
        )
    worker.submit(process_item, db, storage, chain, settings.max_image_dim, item_id, method)
    return _row_to_item(db.one("SELECT * FROM items WHERE id = ?", (item_id,)))


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(
    item_id: str,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
) -> None:
    _owned(db, user, item_id)
    storage.remove_tree(storage.item_dir(user.id, item_id))
    db.execute("DELETE FROM items WHERE id = ?", (item_id,))
