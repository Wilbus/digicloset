"""Outfit rendering: flat-lay on white, or composited onto a photo of the user."""

from __future__ import annotations

import io
import json

from fastapi import APIRouter, Depends, HTTPException, Response, status
from PIL import Image
from pydantic import BaseModel, Field

from ..auth import User, current_user
from ..config import Settings
from ..db import Database
from ..deps import get_db, get_settings, get_storage
from ..imaging import compose
from ..imaging.ingest import load_normalised
from ..imaging.tryon import DEFAULT_TRYON, MissingAnchors
from ..models import Category
from ..storage import Storage

router = APIRouter(prefix="/api", tags=["preview"])


class PreviewRequest(BaseModel):
    item_ids: list[str] = Field(min_length=1, max_length=20)
    person_id: str | None = None
    # Per-item transform overrides, keyed by item id.
    overrides: dict[str, dict] = Field(default_factory=dict)


@router.get("/layout-rules")
def get_layout_rules() -> dict:
    """Canvas geometry and the category list.

    Single source of truth: the SPA drives its live preview, closet tabs and
    triage buttons from this, so client and server cannot drift apart.
    """
    return compose.layout_rules()


def load_garments(
    db: Database,
    storage: Storage,
    user: User,
    item_ids: list[str],
    overrides: dict[str, dict],
) -> list[tuple[Category, Image.Image, dict | None]]:
    """Load each item's cutout, in head-to-toe order, scoped to the owner."""
    garments = []
    for item_id in item_ids:
        row = db.one(
            "SELECT id, category, cutout_path FROM items WHERE id = ? AND user_id = ?",
            (item_id, user.id),
        )
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no such item: {item_id}")
        if not row["cutout_path"]:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"item {item_id} has no cutout yet",
            )
        path = storage.abs_path(row["cutout_path"])
        if not path.is_file():
            raise HTTPException(status.HTTP_404_NOT_FOUND, "cutout file is missing")
        garments.append(
            (Category(row["category"]), Image.open(path).convert("RGBA"), overrides.get(item_id))
        )
    return garments


def as_png(img: Image.Image) -> Response:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return Response(
        buf.getvalue(),
        media_type="image/png",
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/preview/flatlay")
def preview_flatlay(
    body: PreviewRequest,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
) -> Response:
    garments = load_garments(db, storage, user, body.item_ids, body.overrides)
    return as_png(compose.render(garments))


@router.post("/preview/person")
def preview_on_person(
    body: PreviewRequest,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_settings),
) -> Response:
    if not body.person_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "person_id is required")

    row = db.one(
        "SELECT * FROM person_photos WHERE id = ? AND user_id = ?",
        (body.person_id, user.id),
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such photo")
    if not row["anchors_json"]:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "place the body anchors on this photo first",
        )

    person = load_normalised(storage.abs_path(row["image_path"]), settings.max_image_dim)
    garments = load_garments(db, storage, user, body.item_ids, body.overrides)

    try:
        rendered = DEFAULT_TRYON.render(person, garments, json.loads(row["anchors_json"]))
    except MissingAnchors as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return as_png(rendered)
