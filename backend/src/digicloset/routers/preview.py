"""Live outfit preview: flat-lay on white, or composited onto a photo.

The rendering itself lives in ``rendering.py`` because the saved-outfit picture
needs the same code; these routes are the uncached, render-per-keystroke half
that the builder polls while you nudge sliders.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from ..auth import User, current_user
from ..config import Settings
from ..db import Database
from ..deps import get_db, get_settings, get_storage
from ..imaging import compose
from ..rendering import as_png, render_outfit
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


@router.post("/preview/flatlay")
def preview_flatlay(
    body: PreviewRequest,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_settings),
) -> Response:
    return as_png(
        render_outfit(
            db,
            storage,
            settings,
            user,
            item_ids=body.item_ids,
            overrides=body.overrides,
            person_id=None,
        )
    )


@router.post("/preview/person")
def preview_on_person(
    body: PreviewRequest,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_settings),
) -> Response:
    # A request-shape error, not a rendering one, so it stays in the route.
    if not body.person_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "person_id is required")

    return as_png(
        render_outfit(
            db,
            storage,
            settings,
            user,
            item_ids=body.item_ids,
            overrides=body.overrides,
            person_id=body.person_id,
        )
    )
