"""Live flat-lay preview.

The builder polls this on a debounce while you assemble an outfit, so it is
deliberately cheap and synchronous. Rendering an outfit onto a photo of the
wearer is a generative try-on: slow enough to need a job, so it lives in
``routers/tryon.py`` rather than here.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from ..auth import User, current_user
from ..db import Database
from ..deps import get_db, get_storage
from ..imaging import compose
from ..rendering import as_png, render_outfit
from ..storage import Storage

router = APIRouter(prefix="/api", tags=["preview"])


class PreviewRequest(BaseModel):
    item_ids: list[str] = Field(min_length=1, max_length=20)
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
) -> Response:
    return as_png(
        render_outfit(
            db,
            storage,
            user,
            item_ids=body.item_ids,
            overrides=body.overrides,
        )
    )
