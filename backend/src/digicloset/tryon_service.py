"""Running a try-on: signature, job lifecycle, and the background guarantee.

The promise this module keeps is narrow and mechanical: **a try-on changes the
clothes and nothing else.** It is not delegated to the model. No provider's mask
parameter is trustworthy for it -- OpenAI documents theirs as followed loosely,
and a ComfyUI graph does whatever it was wired to do -- so the background is
protected here, in two layers:

1. Outside the body crop the original file's pixels are pasted back untouched,
   so they are byte-identical by construction.
2. Inside it, the generated image is composited through the wearer's own mask,
   dilated so a coat may be wider than the tee it replaced.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging

from PIL import Image, ImageChops, ImageFilter

from . import __version__
from .auth import User
from .config import Settings
from .db import Database, utcnow
from .imaging import compose
from .imaging.ingest import flatten_on_white, load_normalised
from .imaging.tryon import Garment, TryOnChain, TryOnError, TryOnRequest, TryOnResult
from .models import Category, OutfitOut, Strategy
from .storage import Storage

log = logging.getLogger(__name__)

# The aspect try-on models are trained on. A 4:3 selfie squashed into it is a
# worse picture of you than a 3:4 crop of the same photo.
TARGET_ASPECT = 3 / 4
# Breathing room above the head and below the feet, as a fraction of body height.
CROP_PAD = 0.06


def tryon_signature(
    db: Database,
    outfit: OutfitOut,
    *,
    person_photo_id: str,
    strategy: Strategy,
    seed: int,
    prompt: str,
    requested: str,
) -> str:
    """Hash every input the generated picture is made from.

    Excludes the outfit's name and updated_at, and the per-item placement
    nudges: those move a flat lay around, and mean nothing to a model being
    asked to dress someone. Renaming an outfit must not throw away a render
    that cost a minute and possibly money.
    """
    person = db.one(
        "SELECT background_removed, body_box_json, cutout_path FROM person_photos WHERE id = ?",
        (person_photo_id,),
    )
    rows = db.query(
        "SELECT oi.item_id, i.cutout_path, i.updated_at"
        " FROM outfit_items oi JOIN items i ON i.id = oi.item_id"
        " WHERE oi.outfit_id = ? ORDER BY oi.item_id",
        (outfit.id,),
    )
    payload = json.dumps(
        {
            "version": __version__,
            "person": [list(person)] if person else None,
            "items": [list(row) for row in rows],
            "strategy": strategy.value,
            "seed": seed,
            "prompt": prompt,
            "requested": requested,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def result_name(signature: str) -> str:
    return f"tryon-{signature}.webp"


# --- building the request ---------------------------------------------------


def load_person(
    storage: Storage, settings: Settings, row
) -> tuple[Image.Image, Image.Image | None]:
    """The canonical photo, and the wearer's mask if we have one.

    With background removal on, the cutout is flattened onto plain white -- what
    every try-on model is trained on, and opaque, which all of them require.

    Note the working size: the photo comes back capped at ``max_image_dim``, so
    that is the resolution a try-on is produced at, not the raw file's. The cap
    exists to bound memory, and a 4000px phone photo would in any case be
    downscaled by every provider before it saw it.
    """
    mask = None
    if row["cutout_path"]:
        cutout = Image.open(storage.abs_path(row["cutout_path"])).convert("RGBA")
        mask = cutout.getchannel("A")
        if row["background_removed"]:
            return flatten_on_white(cutout), mask

    person = load_normalised(storage.abs_path(row["image_path"]), settings.max_image_dim)
    person = person.convert("RGB")
    if mask is not None and mask.size != person.size:
        mask = mask.resize(person.size, Image.LANCZOS)
    return person, mask


def load_outfit_garments(db: Database, storage: Storage, user: User, outfit: OutfitOut):
    """Each garment as a provider needs it: cutout plus its flat-lay-on-white."""
    garments = []
    for entry in outfit.items:
        row = db.one(
            "SELECT category, name, cutout_path, white_path FROM items"
            " WHERE id = ? AND user_id = ?",
            (entry.item_id, user.id),
        )
        if row is None or not row["cutout_path"]:
            continue
        cutout = Image.open(storage.abs_path(row["cutout_path"])).convert("RGBA")
        white = None
        if row["white_path"]:
            path = storage.abs_path(row["white_path"])
            if path.is_file():
                white = Image.open(path).convert("RGB")
        garments.append(
            Garment(
                category=Category(row["category"]),
                name=row["name"] or row["category"],
                cutout=cutout,
                white=white or flatten_on_white(cutout),
            )
        )
    return garments


def build_sheet(garments: list[Garment]) -> Image.Image:
    """The whole outfit on one white canvas, trimmed to what is on it.

    Composed from the *cutouts*, never the white variants: compose.render pastes
    with the alpha as its mask, so an opaque source would paste as a white
    rectangle and the top would cover the waistband beneath it.

    Trimmed by geometry rather than by looking for white pixels -- searching for
    white would eat a white shirt.
    """
    placements = [(g.category, g.cutout, None) for g in garments]
    sheet = compose.render(placements)

    boxes = compose.plan(placements)
    if not boxes:
        return sheet
    x0 = min(p.x for p in boxes)
    y0 = min(p.y for p in boxes)
    x1 = max(p.x + p.width for p in boxes)
    y1 = max(p.y + p.height for p in boxes)
    pad = int(0.03 * max(x1 - x0, y1 - y0))
    return sheet.crop(
        (
            max(0, x0 - pad),
            max(0, y0 - pad),
            min(sheet.width, x1 + pad),
            min(sheet.height, y1 + pad),
        )
    )


def body_crop_box(person: Image.Image, body_box: list[float] | None) -> tuple[int, int, int, int]:
    """A 3:4 box around the wearer, clamped to the frame.

    Without a segmented box this is the whole photo: the model still works, it
    just spends resolution on the room as well as on you.
    """
    w, h = person.size
    if not body_box:
        return (0, 0, w, h)

    x0, y0, x1, y1 = (body_box[0] * w, body_box[1] * h, body_box[2] * w, body_box[3] * h)
    pad = (y1 - y0) * CROP_PAD
    y0, y1 = y0 - pad, y1 + pad

    # Widen or heighten to the target aspect around the same centre.
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    box_h = max(1.0, y1 - y0)
    box_w = max(1.0, x1 - x0)
    if box_w / box_h < TARGET_ASPECT:
        box_w = box_h * TARGET_ASPECT
    else:
        box_h = box_w / TARGET_ASPECT

    left = int(max(0, min(w - 1, cx - box_w / 2)))
    top = int(max(0, min(h - 1, cy - box_h / 2)))
    right = int(min(w, max(left + 1, cx + box_w / 2)))
    bottom = int(min(h, max(top + 1, cy + box_h / 2)))
    return (left, top, right, bottom)


def compose_over_original(
    original: Image.Image,
    generated: Image.Image,
    crop: tuple[int, int, int, int],
    mask: Image.Image | None,
    dilate: float,
) -> Image.Image:
    """Put the generated body back into the untouched photograph.

    This is the background guarantee. Outside ``crop`` nothing is copied at all,
    so those pixels are the original's. Inside it, the wearer's mask decides what
    comes from the generation -- dilated, because the new garment may legitimately
    sit outside the silhouette of the old one.
    """
    out = original.copy()
    generated = generated.convert("RGB").resize(
        (crop[2] - crop[0], crop[3] - crop[1]), Image.LANCZOS
    )

    if mask is None:
        out.paste(generated, (crop[0], crop[1]))
        return out

    window = mask.crop(crop)
    if dilate > 0:
        radius = max(1, int(dilate * window.width))
        # MaxFilter needs an odd window, and grows the mask by radius pixels.
        window = window.filter(ImageFilter.MaxFilter(radius * 2 + 1))
    # Feather so the seam is not a hard edge against the original photo.
    window = window.filter(ImageFilter.GaussianBlur(radius=4))

    out.paste(generated, (crop[0], crop[1]), window)
    return out


def background_changed(before: Image.Image, after: Image.Image, crop) -> bool:
    """Whether anything outside the crop moved. Used by tests, and cheap."""
    for box in _outside(crop, before.size):
        if box[2] <= box[0] or box[3] <= box[1]:
            continue
        if ImageChops.difference(before.crop(box), after.crop(box)).getbbox() is not None:
            return True
    return False


def _outside(crop, size):
    w, h = size
    left, top, right, bottom = crop
    return [(0, 0, w, top), (0, bottom, w, h), (0, top, left, bottom), (right, top, w, bottom)]


# --- running ----------------------------------------------------------------


def render_tryon(
    chain: TryOnChain,
    request: TryOnRequest,
    *,
    provider: str | None,
    dilate: float,
    original: Image.Image,
    crop: tuple[int, int, int, int],
    mask: Image.Image | None,
) -> TryOnResult:
    """Run the chain over the cropped body, then put it back in the photo."""
    if request.strategy is Strategy.LAYERED:
        result = _render_layered(chain, request, provider)
    else:
        result = chain.render(request, provider=provider)

    result.image = compose_over_original(original, result.image, crop, mask, dilate)
    return result


def _render_layered(chain: TryOnChain, request: TryOnRequest, provider: str | None) -> TryOnResult:
    """One pass per garment, innermost first, each wearing the last one's output.

    Worse for identity than a single pass -- the wearer is re-rendered once per
    garment -- but better per-garment fidelity, which is the trade being offered.
    """
    person = request.person
    skipped: list[Category] = []
    winner = ""
    for garment in request.ordered():
        step = TryOnRequest(
            person=person,
            garments=[garment],
            prompt=request.prompt,
            strategy=Strategy.LAYERED,
            seed=request.seed,
            sheet=None,
            body_box=request.body_box,
        )
        try:
            result = chain.render(step, provider=provider)
        except TryOnError:
            if not winner:
                raise
            # Keep what already worked rather than discarding minutes of it.
            log.warning("layered try-on stopped at %s", garment.category)
            skipped.append(garment.category)
            break
        person = result.image
        winner = result.provider
        skipped.extend(result.skipped)

    return TryOnResult(image=person, provider=winner, skipped=skipped)


def encode(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="WEBP", quality=88, method=4)
    return buf.getvalue()


def mark_running(db: Database, signature: str) -> None:
    db.execute(
        "UPDATE tryon_jobs SET status='running', started_at=?, attempts=attempts+1"
        " WHERE signature=?",
        (utcnow(), signature),
    )


def mark_done(db: Database, signature: str, provider: str, path: str, skipped) -> None:
    db.execute(
        "UPDATE tryon_jobs SET status='done', provider=?, result_path=?, skipped_json=?,"
        " error=NULL, finished_at=? WHERE signature=?",
        (provider, path, json.dumps([c.value for c in skipped]), utcnow(), signature),
    )


def mark_failed(db: Database, signature: str, error: str) -> None:
    db.execute(
        "UPDATE tryon_jobs SET status='failed', error=?, finished_at=? WHERE signature=?",
        (error[:500], utcnow(), signature),
    )
