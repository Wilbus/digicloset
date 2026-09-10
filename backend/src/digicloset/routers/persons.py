"""Photos of the wearer, and the body anchors garments are fitted to."""

from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse

from ..auth import User, current_user
from ..config import Settings
from ..db import Database, utcnow
from ..deps import get_db, get_settings, get_storage
from ..imaging.ingest import load_normalised, sniff
from ..models import PersonOut, PersonUpdate
from ..routers.items import MEDIA_TYPES, _stream_to_disk
from ..storage import Storage, is_valid_id, new_id

router = APIRouter(prefix="/api/persons", tags=["persons"])


def _row_to_person(row: sqlite3.Row) -> PersonOut:
    return PersonOut(
        id=row["id"],
        name=row["name"],
        is_default=bool(row["is_default"]),
        anchors=json.loads(row["anchors_json"]) if row["anchors_json"] else None,
        width=row["width"],
        height=row["height"],
        created_at=row["created_at"],
    )


def _owned(db: Database, user: User, person_id: str) -> sqlite3.Row:
    if not is_valid_id(person_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such photo")
    row = db.one("SELECT * FROM person_photos WHERE id = ? AND user_id = ?", (person_id, user.id))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such photo")
    return row


@router.post("", response_model=PersonOut, status_code=status.HTTP_201_CREATED)
async def upload_person(
    file: UploadFile = File(...),
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_settings),
) -> PersonOut:
    person_id = new_id()
    person_dir = storage.ensure(storage.person_dir(user.id, person_id))
    staged = person_dir / "upload.part"

    await _stream_to_disk(file, staged, settings.max_upload_bytes)
    try:
        with open(staged, "rb") as fh:
            _, ext, size = sniff(fh.read(65536))
    except ValueError as exc:
        staged.unlink(missing_ok=True)
        storage.remove_tree(person_dir)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc

    photo = person_dir / f"photo{ext}"
    staged.replace(photo)

    # Anchors are normalised against the *displayed* (EXIF-corrected) image, so
    # record those dimensions rather than the raw ones.
    upright = load_normalised(photo, settings.max_image_dim)

    existing = db.query("SELECT id FROM person_photos WHERE user_id = ?", (user.id,))
    db.execute(
        "INSERT INTO person_photos (id, user_id, name, image_path, is_default,"
        " width, height, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (
            person_id,
            user.id,
            f"Photo {len(existing) + 1}",
            storage.rel_path(photo),
            0 if existing else 1,  # the first photo becomes the default
            upright.width,
            upright.height,
            utcnow(),
        ),
    )
    return _row_to_person(db.one("SELECT * FROM person_photos WHERE id = ?", (person_id,)))


@router.get("", response_model=list[PersonOut])
def list_persons(
    user: User = Depends(current_user), db: Database = Depends(get_db)
) -> list[PersonOut]:
    return [
        _row_to_person(r)
        for r in db.query(
            "SELECT * FROM person_photos WHERE user_id = ? ORDER BY is_default DESC,"
            " created_at DESC",
            (user.id,),
        )
    ]


@router.patch("/{person_id}", response_model=PersonOut)
def update_person(
    person_id: str,
    body: PersonUpdate,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
) -> PersonOut:
    row = _owned(db, user, person_id)
    fields = body.model_dump(exclude_unset=True)

    anchors_json = row["anchors_json"]
    if "anchors" in fields and fields["anchors"] is not None:
        anchors_json = json.dumps(
            {k: {"x": v["x"], "y": v["y"]} for k, v in fields["anchors"].items()}
        )

    is_default = row["is_default"]
    if fields.get("is_default"):
        # Exactly one default per user.
        db.execute("UPDATE person_photos SET is_default=0 WHERE user_id=?", (user.id,))
        is_default = 1

    db.execute(
        "UPDATE person_photos SET name=?, anchors_json=?, is_default=? WHERE id=?",
        (fields.get("name") or row["name"], anchors_json, is_default, person_id),
    )
    return _row_to_person(db.one("SELECT * FROM person_photos WHERE id = ?", (person_id,)))


@router.get("/{person_id}/image")
def get_person_image(
    person_id: str,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
) -> FileResponse:
    row = _owned(db, user, person_id)
    path = storage.abs_path(row["image_path"])
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "image file is missing")
    return FileResponse(
        path,
        media_type=MEDIA_TYPES.get(path.suffix.lower()),
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.delete("/{person_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_person(
    person_id: str,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
) -> None:
    _owned(db, user, person_id)
    storage.remove_tree(storage.person_dir(user.id, person_id))
    db.execute("DELETE FROM person_photos WHERE id = ?", (person_id,))
