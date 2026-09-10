"""Outfit rendering, and the cache of rendered outfits.

Rendering lives here rather than in a router because two routers need it: the
live preview the builder polls while you nudge sliders, and the saved picture the
outfits grid shows. Only the second is cached.

Cache names are content-addressed -- ``render-<signature>.webp``, where the
signature covers every input the picture is made from. A stale render is
therefore unreachable rather than merely unlikely: change a garment and the name
you look for changes with it, so the old file is never served and no invalidation
hook has to fire from the routes that edit items, anchors or outfits.
"""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

from fastapi import HTTPException, Response, status
from PIL import Image

from . import __version__
from .auth import User
from .config import Settings
from .db import Database
from .imaging import compose
from .imaging.ingest import THUMB_SIZE, load_normalised, make_thumbnail
from .imaging.tryon import DEFAULT_TRYON, MissingAnchors
from .models import Category, OutfitOut
from .storage import Storage

RENDER_MEDIA_TYPE = "image/webp"

# Always revalidate. The signature makes that cheap (one query, one hash) and it
# means the grid can never show yesterday's picture of an outfit edited a second
# ago -- which is precisely the moment someone is looking at it.
CACHE_CONTROL = "private, no-cache"

VARIANTS = ("full", "thumb")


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


def render_outfit(
    db: Database,
    storage: Storage,
    settings: Settings,
    user: User,
    *,
    item_ids: list[str],
    overrides: dict[str, dict],
    person_id: str | None,
) -> Image.Image:
    """Paint an outfit: flat-lay on white, or composited onto a photo."""
    if not person_id:
        return compose.render(load_garments(db, storage, user, item_ids, overrides))

    row = db.one(
        "SELECT * FROM person_photos WHERE id = ? AND user_id = ?",
        (person_id, user.id),
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such photo")
    if not row["anchors_json"]:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "place the body anchors on this photo first",
        )

    person = load_normalised(storage.abs_path(row["image_path"]), settings.max_image_dim)
    garments = load_garments(db, storage, user, item_ids, overrides)

    try:
        return DEFAULT_TRYON.render(person, garments, json.loads(row["anchors_json"]))
    except MissingAnchors as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


# --- the cache --------------------------------------------------------------


def outfit_overrides(outfit: OutfitOut) -> dict[str, dict]:
    """The per-item transforms, keyed the way the renderers expect them.

    Only the fields that were actually set: ``compose.plan`` treats a missing key
    and an explicit ``None`` the same, but leaving the Nones out keeps what gets
    hashed identical to what gets painted.
    """
    return {
        entry.item_id: {
            key: value
            for key, value in (
                ("z_index", entry.z_index),
                ("x", entry.x),
                ("y", entry.y),
                ("scale", entry.scale),
                ("rotation", entry.rotation),
            )
            if value is not None
        }
        for entry in outfit.items
    }


def outfit_item_ids(outfit: OutfitOut) -> list[str]:
    """Item ids in a stable order, so the same outfit always hashes the same.

    ``outfit_items`` has no ordering column and paint order comes from ``z``, so
    this only settles ties within a category.
    """
    return sorted(entry.item_id for entry in outfit.items)


def render_signature(db: Database, outfit: OutfitOut) -> str:
    """Hash every input the rendered picture is made from.

    Deliberately NOT ``outfits.updated_at``: renaming an outfit bumps it without
    changing a pixel, and throwing away a good render on every rename would make
    the grid rebuild itself for nothing.

    ``items.updated_at`` stands in for the cutout's own mtime -- pipeline
    ``_finalise`` writes ``cutout_path`` and ``updated_at`` in one statement, so
    no reprocess can slip past it -- which keeps this to a single query with no
    filesystem access, worth having on a path that runs once per card per load.
    """
    person = None
    if outfit.person_photo_id:
        row = db.one(
            "SELECT anchors_json FROM person_photos WHERE id = ?",
            (outfit.person_photo_id,),
        )
        person = row["anchors_json"] if row else None

    rows = db.query(
        "SELECT oi.item_id, oi.z_index, oi.x, oi.y, oi.scale, oi.rotation,"
        " i.cutout_path, i.updated_at"
        " FROM outfit_items oi JOIN items i ON i.id = oi.item_id"
        " WHERE oi.outfit_id = ? ORDER BY oi.item_id",
        (outfit.id,),
    )

    payload = json.dumps(
        {
            "version": __version__,
            "person_photo_id": outfit.person_photo_id,
            "anchors": person,
            "items": [list(row) for row in rows],
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def render_names(sig: str) -> dict[str, str]:
    return {"full": f"render-{sig}.webp", "thumb": f"render-thumb-{sig}.webp"}


def write_renders(
    storage: Storage, user_id: str, outfit_id: str, sig: str, img: Image.Image
) -> None:
    """Cache both variants, then drop any render left over from an older state.

    New files first: a crash between the two writes leaves a directory with one
    fresh file and some stale ones, which the next request simply re-renders past
    -- whereas sweeping first could leave it empty. The glob only matches
    ``.webp`` so it can never delete a ``.part`` temporary mid-write.
    """
    directory = storage.outfit_dir(user_id, outfit_id)
    names = render_names(sig)

    storage.write_bytes(directory / names["full"], _encode(img, quality=85))
    storage.write_bytes(
        directory / names["thumb"], _encode(make_thumbnail(img, THUMB_SIZE), quality=82)
    )

    keep = set(names.values())
    for stale in directory.glob("render-*.webp"):
        if stale.name not in keep:
            stale.unlink(missing_ok=True)


def _encode(img: Image.Image, quality: int) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="WEBP", quality=quality, method=4)
    return buf.getvalue()


def cached_render(storage: Storage, user_id: str, outfit_id: str, sig: str, variant: str) -> Path:
    return storage.outfit_dir(user_id, outfit_id) / render_names(sig)[variant]


def etag_matches(header: str | None, etag: str) -> bool:
    """Whether an If-None-Match header covers ``etag``."""
    if not header:
        return False
    return any(tag.strip().removeprefix("W/") == etag for tag in header.split(","))
