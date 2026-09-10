"""The per-item processing job: original on disk -> cutout, white, thumbnail.

Queued the moment a file lands, before the user has chosen a category, so that
network transfer, model inference and human triage all overlap.
"""

from __future__ import annotations

import logging
import traceback

from ..db import Database, utcnow
from ..models import Category
from ..naming import suggest_name
from ..storage import CUTOUT_NAME, THUMB_NAME, WHITE_NAME, Storage
from .bg_removal import ProviderChain
from .ingest import (
    autocrop_alpha,
    dominant_color,
    flatten_on_white,
    load_normalised,
    make_thumbnail,
    to_hex,
)

log = logging.getLogger(__name__)


def process_item(
    db: Database,
    storage: Storage,
    chain: ProviderChain,
    max_image_dim: int,
    item_id: str,
    method: str | None = None,
) -> None:
    """Cut out one item's background and write its derivatives.

    Always leaves the row in a terminal state: 'ready' or 'failed'. The original
    is never touched, so a failure can be retried with another provider.
    """
    row = db.one("SELECT * FROM items WHERE id = ?", (item_id,))
    if row is None:
        log.warning("process_item: %s vanished before processing", item_id)
        return

    try:
        source = load_normalised(storage.abs_path(row["original_path"]), max_image_dim)
        rgba, used_method = chain.remove(source, method=method)
        cropped, bbox = autocrop_alpha(rgba)

        white = flatten_on_white(cropped)
        thumb = make_thumbnail(white)

        item_dir = storage.ensure(storage.item_dir(row["user_id"], item_id))
        _save(cropped, item_dir / CUTOUT_NAME, "PNG")
        _save(white, item_dir / WHITE_NAME, "JPEG", quality=90, optimize=True)
        _save(thumb, item_dir / THUMB_NAME, "WEBP", quality=82, method=4)

        rgb = dominant_color(cropped)
        hex_colour = to_hex(rgb) if rgb else None

        _finalise(db, storage, row, item_dir, bbox, cropped.size, used_method, hex_colour)

    except Exception as exc:  # noqa: BLE001 - the failure belongs on the row
        log.exception("processing failed for item %s", item_id)
        # An un-triaged item stays a draft: it is still waiting on the user, and
        # the schema forbids leaving draft without a category. Either way the
        # error is recorded so the UI can offer a retry, and the archived
        # original is untouched so another provider can rescue it.
        filed = row["category"] is not None and row["name"] is not None
        db.execute(
            "UPDATE items SET status=?, error=?, updated_at=? WHERE id=?",
            (
                "failed" if filed else "draft",
                f"{type(exc).__name__}: {exc}"[:500],
                utcnow(),
                item_id,
            ),
        )
        log.debug(traceback.format_exc())


def _save(img, path, fmt: str, **kwargs) -> None:
    tmp = path.with_name(path.name + ".part")
    img.save(tmp, format=fmt, **kwargs)
    tmp.replace(path)


def _finalise(db, storage, row, item_dir, bbox, size, used_method, hex_colour) -> None:
    """Write results back without clobbering concurrent triage edits.

    Processing starts before the user has categorised the photo, so by the time
    it finishes they may have typed a name and picked a slot. Writing back the
    row as it looked when the job started would erase that. Instead each field
    is written with a guard in SQL, so the user's edit always wins regardless of
    which finished first.
    """
    import json

    item_id, user_id = row["id"], row["user_id"]

    # 1. Derived image assets -- always ours to set, never user-editable.
    db.execute(
        "UPDATE items SET cutout_path=?, white_path=?, thumb_path=?, bg_method=?,"
        " dominant_hex=?, content_bbox_json=?, width=?, height=?, error=NULL,"
        " updated_at=? WHERE id=?",
        (
            storage.rel_path(item_dir / CUTOUT_NAME),
            storage.rel_path(item_dir / WHITE_NAME),
            storage.rel_path(item_dir / THUMB_NAME),
            used_method,
            hex_colour,
            json.dumps(list(bbox)),
            size[0],
            size[1],
            utcnow(),
            item_id,
        ),
    )

    # 2. Improve the placeholder name now that the garment's colour is known --
    #    but only where the user has not typed one (name_source guards it) and
    #    only once a slot exists to name it after.
    fresh = db.one("SELECT category, name_source FROM items WHERE id = ?", (item_id,))
    if fresh and fresh["category"] and fresh["name_source"] == "auto":
        db.execute(
            "UPDATE items SET name=? WHERE id=? AND name_source='auto'",
            (
                suggest_name(db, user_id, Category(fresh["category"]), hex_colour),
                item_id,
            ),
        )

    # 3. Promote to ready only if the user has finished triaging it. An item
    #    still lacking a slot stays a draft.
    db.execute(
        "UPDATE items SET status='ready' WHERE id=? AND category IS NOT NULL"
        " AND name IS NOT NULL AND status != 'ready'",
        (item_id,),
    )
