"""Segmenting a photo of the wearer.

Runs once per upload, on the same background-removal chain the garments use, and
derives everything the try-on needs from that single pass:

    cutout      the person on transparency -- the canonical image when the user
                asked for the background to be removed
    alpha       where the body is, so a generative try-on can be composited back
                over the untouched original (it changes clothes, not backgrounds)
    body box    where to crop before handing the photo to a model, so it spends
                its resolution on the wearer rather than the room

This is what replaced hand-placed body anchors: the same measurement, taken for
the user rather than by them.
"""

from __future__ import annotations

import json
import logging

from ..db import Database
from ..storage import CUTOUT_NAME, Storage
from .bg_removal import ProviderChain
from .ingest import load_normalised

log = logging.getLogger(__name__)

# Below this, the "person" is almost certainly a segmentation failure rather
# than someone standing far away -- a blank wall yields a few stray pixels.
MIN_BODY_FRACTION = 0.02


def process_person(
    db: Database,
    storage: Storage,
    chain: ProviderChain,
    max_image_dim: int,
    person_id: str,
) -> None:
    """Segment one photo and record what the try-on needs.

    Never fatal: a photo that cannot be segmented stays perfectly usable, it
    just goes to the model whole and without background protection. Failure is
    recorded by leaving the columns NULL, which every reader already handles.
    """
    row = db.one("SELECT * FROM person_photos WHERE id = ?", (person_id,))
    if row is None:
        log.warning("process_person: %s vanished before processing", person_id)
        return

    try:
        source = load_normalised(storage.abs_path(row["image_path"]), max_image_dim)
        rgba, used = chain.remove(source)
        box = rgba.getchannel("A").getbbox()

        if box is None or _fraction(box, rgba.size) < MIN_BODY_FRACTION:
            log.warning(
                "process_person: %s segmented to nothing person-shaped (%s)", person_id, used
            )
            return

        person_dir = storage.ensure(storage.person_dir(row["user_id"], person_id))
        cutout = person_dir / CUTOUT_NAME
        tmp = cutout.with_suffix(".png.part")
        rgba.save(tmp, format="PNG")
        tmp.replace(cutout)

        # Normalised 0..1, like the anchors were, so re-encoding or resizing the
        # photo never invalidates them.
        w, h = rgba.size
        normalised = [box[0] / w, box[1] / h, box[2] / w, box[3] / h]

        # One statement, autocommit: this runs on a worker thread against the
        # shared connection, and the user may be renaming the photo meanwhile.
        db.execute(
            "UPDATE person_photos SET cutout_path=?, body_box_json=? WHERE id=?",
            (storage.rel_path(cutout), json.dumps(normalised), person_id),
        )
    except Exception as exc:  # noqa: BLE001 - a photo that will not segment is still usable
        log.exception("process_person: %s failed: %s", person_id, exc)


def _fraction(box: tuple[int, int, int, int], size: tuple[int, int]) -> float:
    area = (box[2] - box[0]) * (box[3] - box[1])
    return area / max(1, size[0] * size[1])


def body_box(body_box_json: str | None) -> list[float] | None:
    """The stored box, or None if this photo was never successfully segmented."""
    return json.loads(body_box_json) if body_box_json else None
