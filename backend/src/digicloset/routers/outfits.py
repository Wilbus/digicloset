"""Saved outfits: a set of items plus any manual nudges to their placement."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import FileResponse

from ..auth import User, current_user
from ..config import Settings
from ..db import Database, utcnow
from ..deps import get_db, get_settings, get_storage
from ..models import OutfitIn, OutfitItemIn, OutfitOut
from ..rendering import (
    CACHE_CONTROL,
    RENDER_MEDIA_TYPE,
    VARIANTS,
    cached_render,
    etag_matches,
    outfit_item_ids,
    outfit_overrides,
    render_outfit,
    render_signature,
    write_renders,
)
from ..storage import Storage, is_valid_id, new_id

router = APIRouter(prefix="/api/outfits", tags=["outfits"])


def _load(db: Database, user: User, outfit_id: str) -> OutfitOut:
    if not is_valid_id(outfit_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such outfit")
    row = db.one("SELECT * FROM outfits WHERE id = ? AND user_id = ?", (outfit_id, user.id))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such outfit")
    return _to_outfit(db, row)


def _to_outfit(db: Database, row: sqlite3.Row) -> OutfitOut:
    items = db.query(
        "SELECT item_id, z_index, x, y, scale, rotation FROM outfit_items WHERE outfit_id = ?",
        (row["id"],),
    )
    return OutfitOut(
        id=row["id"],
        name=row["name"],
        person_photo_id=row["person_photo_id"],
        items=[OutfitItemIn(**dict(i)) for i in items],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _replace_items(db: Database, user: User, outfit_id: str, items: list[OutfitItemIn]) -> None:
    db.execute("DELETE FROM outfit_items WHERE outfit_id = ?", (outfit_id,))
    for entry in items:
        owned = db.one(
            "SELECT id FROM items WHERE id = ? AND user_id = ?", (entry.item_id, user.id)
        )
        if owned is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no such item: {entry.item_id}")
        db.execute(
            "INSERT INTO outfit_items (outfit_id, item_id, z_index, x, y, scale, rotation)"
            " VALUES (?,?,?,?,?,?,?)",
            (
                outfit_id,
                entry.item_id,
                entry.z_index,
                entry.x,
                entry.y,
                entry.scale,
                entry.rotation,
            ),
        )


@router.post("", response_model=OutfitOut, status_code=status.HTTP_201_CREATED)
def create_outfit(
    body: OutfitIn,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
) -> OutfitOut:
    outfit_id = new_id()
    now = utcnow()
    db.execute(
        "INSERT INTO outfits (id, user_id, name, person_photo_id, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?)",
        (outfit_id, user.id, body.name, body.person_photo_id, now, now),
    )
    _replace_items(db, user, outfit_id, body.items)
    return _load(db, user, outfit_id)


@router.get("", response_model=list[OutfitOut])
def list_outfits(
    user: User = Depends(current_user), db: Database = Depends(get_db)
) -> list[OutfitOut]:
    rows = db.query("SELECT * FROM outfits WHERE user_id = ? ORDER BY updated_at DESC", (user.id,))
    return [_to_outfit(db, r) for r in rows]


@router.get("/{outfit_id}", response_model=OutfitOut)
def get_outfit(
    outfit_id: str, user: User = Depends(current_user), db: Database = Depends(get_db)
) -> OutfitOut:
    return _load(db, user, outfit_id)


@router.put("/{outfit_id}", response_model=OutfitOut)
def replace_outfit(
    outfit_id: str,
    body: OutfitIn,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
) -> OutfitOut:
    _load(db, user, outfit_id)
    # One transaction: _replace_items deletes before it re-inserts, so an
    # unknown item id halfway through would otherwise leave the outfit gutted.
    with db.transaction():
        db.execute(
            "UPDATE outfits SET name=?, person_photo_id=?, updated_at=? WHERE id=?",
            (body.name, body.person_photo_id, utcnow(), outfit_id),
        )
        _replace_items(db, user, outfit_id, body.items)
    return _load(db, user, outfit_id)


@router.delete("/{outfit_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_outfit(
    outfit_id: str,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
) -> None:
    _load(db, user, outfit_id)
    # Files then rows, as in delete_item/delete_person: nothing else ever sweeps
    # an outfit directory, so a row deleted first would strand its renders.
    storage.remove_tree(storage.outfit_dir(user.id, outfit_id))
    db.execute("DELETE FROM outfits WHERE id = ?", (outfit_id,))


@router.get("/{outfit_id}/render/{variant}")
def render_saved_outfit(
    outfit_id: str,
    variant: str,
    request: Request,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_settings),
) -> Response:
    """The saved outfit's picture, cached under a content-addressed name.

    Served with an ETag and no-cache rather than a max-age: the signature is a
    query and a hash, so revalidating every card on every load is cheap, and it
    is the only way the grid can never show the picture of an outfit as it was
    before the edit you just made.
    """
    if variant not in VARIANTS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such render variant")

    # Before anything touches outfit_dir(): _load validates the id, and
    # storage.require_id raises ValueError (a 500) rather than a 404.
    outfit = _load(db, user, outfit_id)
    sig = render_signature(db, outfit)
    etag = f'"{sig}"'
    headers = {"ETag": etag, "Cache-Control": CACHE_CONTROL}

    if etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)

    path = cached_render(storage, user.id, outfit_id, sig, variant)
    if not path.is_file():
        image = render_outfit(
            db,
            storage,
            settings,
            user,
            item_ids=outfit_item_ids(outfit),
            overrides=outfit_overrides(outfit),
            person_id=outfit.person_photo_id,
        )
        write_renders(storage, user.id, outfit_id, sig, image)

    return FileResponse(path, media_type=RENDER_MEDIA_TYPE, headers=headers)
