"""Trying a saved outfit on a photo of yourself.

A job rather than a request: every provider is a network call of ten seconds to
a minute, which is too long for a phone to hold a connection open. The result is
cached against the outfit, so the wait happens once and reopening is instant.

Keyed by signature throughout. That makes a duplicate press a primary-key
conflict rather than a lock, and a cache hit a file that is simply already there.
"""

from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import tryon_service as svc
from ..auth import User, current_user
from ..config import Settings
from ..db import Database, utcnow
from ..deps import get_db, get_settings, get_storage, get_tryon_chain, get_tryon_worker
from ..imaging.tryon import UNAVAILABLE, TryOnChain, TryOnError, TryOnRequest
from ..models import OutfitOut, Strategy
from ..rendering import CACHE_CONTROL, RENDER_MEDIA_TYPE
from ..storage import Storage
from ..worker import Worker
from .outfits import _load

router = APIRouter(prefix="/api", tags=["tryon"])

# A signature is not a UUID, so storage.require_id would reject it -- yet it
# becomes a filename. Every lookup is scoped by user first and uses the value
# from the row, but this guards the shape as well.
SIGNATURE_RE = re.compile(r"^[0-9a-f]{16}$")


class TryOnStart(BaseModel):
    strategy: Strategy | None = None
    seed: int | None = None
    provider: str | None = None
    person_id: str | None = None


class TryOnJob(BaseModel):
    signature: str
    outfit_id: str
    status: str
    strategy: Strategy
    seed: int
    provider: str | None = None
    skipped: list[str] = []
    error: str | None = None
    attempts: int = 0


def _job(row) -> TryOnJob:
    return TryOnJob(
        signature=row["signature"],
        outfit_id=row["outfit_id"],
        status=row["status"],
        strategy=Strategy(row["strategy"]),
        seed=row["seed"],
        provider=row["provider"],
        skipped=json.loads(row["skipped_json"]) if row["skipped_json"] else [],
        error=row["error"],
        attempts=row["attempts"],
    )


def _pick_photo(db: Database, user: User, outfit: OutfitOut, requested: str | None):
    """The photo to wear this on, chosen without asking.

    The outfit's own, then the default, then whatever there is. Being asked
    "which photo?" every time is exactly the friction this feature exists to
    remove.
    """
    if requested:
        row = db.one(
            "SELECT * FROM person_photos WHERE id = ? AND user_id = ?", (requested, user.id)
        )
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such photo")
        return row

    for candidate in (outfit.person_photo_id, None):
        if candidate:
            row = db.one(
                "SELECT * FROM person_photos WHERE id = ? AND user_id = ?",
                (candidate, user.id),
            )
            if row is not None:
                return row

    row = db.one(
        "SELECT * FROM person_photos WHERE user_id = ? ORDER BY is_default DESC, created_at",
        (user.id,),
    )
    if row is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "add a photo of yourself first",
        )
    return row


@router.post("/outfits/{outfit_id}/tryon", response_model=TryOnJob)
def start_tryon(
    outfit_id: str,
    body: TryOnStart,
    response: Response,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_settings),
    chain: TryOnChain = Depends(get_tryon_chain),
    worker: Worker = Depends(get_tryon_worker),
) -> TryOnJob:
    outfit = _load(db, user, outfit_id)
    if not outfit.items:
        raise HTTPException(status.HTTP_409_CONFLICT, "this outfit has nothing in it")

    if not chain.names() and not body.provider:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE)

    person = _pick_photo(db, user, outfit, body.person_id)
    strategy = body.strategy or settings.tryon_strategy
    seed = settings.tryon_seed if body.seed is None else body.seed
    requested = body.provider or ",".join(chain.names())

    signature = svc.tryon_signature(
        db,
        outfit,
        person_photo_id=person["id"],
        strategy=strategy,
        seed=seed,
        prompt=settings.tryon_prompt,
        requested=requested,
    )

    existing = db.one("SELECT * FROM tryon_jobs WHERE signature = ?", (signature,))
    if existing is not None and existing["status"] == "done":
        return _job(existing)
    if existing is not None and existing["status"] in ("queued", "running"):
        response.status_code = status.HTTP_202_ACCEPTED
        return _job(existing)
    if existing is not None and existing["attempts"] >= 5:
        return _job(existing)

    queued = db.query(
        "SELECT signature FROM tryon_jobs WHERE user_id = ? AND status IN ('queued','running')",
        (user.id,),
    )
    if len(queued) >= settings.tryon_max_queued:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"{len(queued)} try-ons are already running; wait for one to finish",
        )

    if existing is None:
        db.execute(
            "INSERT INTO tryon_jobs (signature, user_id, outfit_id, person_photo_id, strategy,"
            " seed, requested, prompt, status, created_at) VALUES (?,?,?,?,?,?,?,?,'queued',?)"
            " ON CONFLICT(signature) DO NOTHING",
            (
                signature,
                user.id,
                outfit_id,
                person["id"],
                strategy.value,
                seed,
                requested,
                settings.tryon_prompt,
                utcnow(),
            ),
        )
    else:
        # A previous attempt failed. Re-queue rather than leaving it stuck.
        db.execute(
            "UPDATE tryon_jobs SET status='queued', error=NULL, finished_at=NULL WHERE signature=?",
            (signature,),
        )

    worker.submit(
        run_tryon_job, db, storage, settings, chain, user, outfit_id, signature, body.provider
    )
    response.status_code = status.HTTP_202_ACCEPTED
    return _job(db.one("SELECT * FROM tryon_jobs WHERE signature = ?", (signature,)))


def run_tryon_job(
    db: Database,
    storage: Storage,
    settings: Settings,
    chain: TryOnChain,
    user: User,
    outfit_id: str,
    signature: str,
    provider: str | None,
) -> None:
    """The job itself. Always leaves the row terminal: 'done' or 'failed'."""
    svc.mark_running(db, signature)
    try:
        row = db.one("SELECT * FROM tryon_jobs WHERE signature = ?", (signature,))
        outfit = _load(db, user, outfit_id)
        photo = db.one("SELECT * FROM person_photos WHERE id = ?", (row["person_photo_id"],))

        original, mask = svc.load_person(storage, settings, photo)
        garments = svc.load_outfit_garments(db, storage, user, outfit)
        if not garments:
            raise TryOnError("none of this outfit's garments have been cut out yet")

        box = svc.body_crop_box(original, json.loads(photo["body_box_json"] or "null"))
        strategy = Strategy(row["strategy"])

        request = TryOnRequest(
            person=original.crop(box),
            garments=garments,
            prompt=row["prompt"] or settings.tryon_prompt,
            strategy=strategy,
            seed=row["seed"],
            sheet=svc.build_sheet(garments) if strategy is Strategy.SHEET else None,
            body_box=json.loads(photo["body_box_json"] or "null"),
        )

        result = svc.render_tryon(
            chain,
            request,
            provider=provider,
            dilate=settings.tryon_mask_dilate,
            original=original,
            crop=box,
            mask=mask,
        )

        path = storage.outfit_dir(user.id, outfit_id) / svc.result_name(signature)
        storage.write_bytes(path, svc.encode(result.image))
        svc.mark_done(db, signature, result.provider, storage.rel_path(path), result.skipped)
    except Exception as exc:  # noqa: BLE001 - the row carries the failure
        log_error = f"{type(exc).__name__}: {exc}" if not isinstance(exc, TryOnError) else str(exc)
        svc.mark_failed(db, signature, log_error)


def _owned_job(db: Database, user: User, signature: str):
    if not SIGNATURE_RE.match(signature):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such try-on")
    row = db.one(
        "SELECT * FROM tryon_jobs WHERE signature = ? AND user_id = ?", (signature, user.id)
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such try-on")
    return row


@router.get("/tryon/{signature}", response_model=TryOnJob)
def get_tryon(
    signature: str,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
) -> TryOnJob:
    return _job(_owned_job(db, user, signature))


@router.get("/tryon/{signature}/image")
def get_tryon_image(
    signature: str,
    request: Request,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
) -> Response:
    row = _owned_job(db, user, signature)
    if row["status"] != "done" or not row["result_path"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "this try-on has no picture yet")

    etag = f'"{row["signature"]}"'
    headers = {"ETag": etag, "Cache-Control": CACHE_CONTROL}
    if (request.headers.get("if-none-match") or "").strip().removeprefix("W/") == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)

    path = storage.abs_path(row["result_path"])
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "the try-on file is missing")
    return FileResponse(path, media_type=RENDER_MEDIA_TYPE, headers=headers)
