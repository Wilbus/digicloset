"""Saved outfits: a set of items plus any manual nudges to their placement."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, status

from ..auth import User, current_user
from ..db import Database, utcnow
from ..deps import get_db
from ..models import OutfitIn, OutfitItemIn, OutfitOut
from ..storage import is_valid_id, new_id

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
    db.execute(
        "UPDATE outfits SET name=?, person_photo_id=?, updated_at=? WHERE id=?",
        (body.name, body.person_photo_id, utcnow(), outfit_id),
    )
    _replace_items(db, user, outfit_id, body.items)
    return _load(db, user, outfit_id)


@router.delete("/{outfit_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_outfit(
    outfit_id: str, user: User = Depends(current_user), db: Database = Depends(get_db)
) -> None:
    _load(db, user, outfit_id)
    db.execute("DELETE FROM outfits WHERE id = ?", (outfit_id,))
