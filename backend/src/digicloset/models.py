"""Domain enums and API schemas.

The Category enum is the single source of truth for clothing slots: it backs the
DB CHECK constraint, FastAPI request validation, and the category list served to
the SPA at /api/layout-rules. Adding a slot means changing it here, adding a
migration, and giving it a band in imaging/compose.py -- not hunting hardcoded
strings through the frontend.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

NAME_MAX_LEN = 120


class Category(StrEnum):
    TOP = "top"
    BOTTOM = "bottom"
    SHOES = "shoes"
    HAT = "hat"


CATEGORY_LABELS: dict[Category, str] = {
    Category.HAT: "Hat",
    Category.TOP: "Top",
    Category.BOTTOM: "Bottom",
    Category.SHOES: "Shoes",
}

# Head-to-toe order, used for flat-lay bands and for the order of the triage
# buttons and closet tabs.
CATEGORY_ORDER: list[Category] = [
    Category.HAT,
    Category.TOP,
    Category.BOTTOM,
    Category.SHOES,
]


class ItemStatus(StrEnum):
    DRAFT = "draft"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


def clean_name(value: str | None) -> str | None:
    """Trim, collapse internal whitespace, cap length. Empty becomes None."""
    if value is None:
        return None
    collapsed = " ".join(value.split())
    return collapsed[:NAME_MAX_LEN] or None


# --- auth ------------------------------------------------------------------


class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=200)


class UserOut(BaseModel):
    id: str
    email: str


# --- items -----------------------------------------------------------------


class ItemOut(BaseModel):
    id: str
    status: ItemStatus
    category: Category | None = None
    name: str | None = None
    name_source: Literal["auto", "user"] = "auto"
    brand: str | None = None
    color: str | None = None
    dominant_hex: str | None = None
    notes: str | None = None
    bg_method: str | None = None
    error: str | None = None
    width: int | None = None
    height: int | None = None
    created_at: str


class ItemUpdate(BaseModel):
    """Triage and later edits both come through here.

    Every field is optional so the triage screen can send just a category, while
    the closet can send just a new name.
    """

    category: Category | None = None
    name: str | None = Field(default=None, max_length=NAME_MAX_LEN)
    brand: str | None = Field(default=None, max_length=NAME_MAX_LEN)
    color: str | None = Field(default=None, max_length=NAME_MAX_LEN)
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("name", "brand", "color")
    @classmethod
    def _tidy(cls, v: str | None) -> str | None:
        return clean_name(v)


class BulkUpdate(BaseModel):
    """Assign one category (and optionally a brand) across many items at once."""

    item_ids: list[str] = Field(min_length=1, max_length=500)
    category: Category | None = None
    brand: str | None = None


# --- persons ---------------------------------------------------------------

# Anchor names are fixed; each is stored normalised 0..1 against the photo.
ANCHOR_KEYS = [
    "head_top",
    "shoulder_l",
    "shoulder_r",
    "chest",
    "waist",
    "hips",
    "knee_l",
    "knee_r",
    "ankle_l",
    "ankle_r",
]


class Point(BaseModel):
    x: float = Field(ge=-0.5, le=1.5)
    y: float = Field(ge=-0.5, le=1.5)


class PersonOut(BaseModel):
    id: str
    name: str
    is_default: bool
    anchors: dict[str, Point] | None = None
    width: int | None = None
    height: int | None = None
    created_at: str


class PersonUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=NAME_MAX_LEN)
    is_default: bool | None = None
    anchors: dict[str, Point] | None = None

    @field_validator("anchors")
    @classmethod
    def _known_anchors(cls, v: dict[str, Point] | None) -> dict[str, Point] | None:
        if v is None:
            return None
        unknown = set(v) - set(ANCHOR_KEYS)
        if unknown:
            raise ValueError(f"unknown anchor(s): {sorted(unknown)}")
        return v


# --- outfits ---------------------------------------------------------------


class OutfitItemIn(BaseModel):
    item_id: str
    z_index: int | None = None
    x: float | None = None
    y: float | None = None
    scale: float | None = Field(default=None, gt=0, le=10)
    rotation: float | None = Field(default=None, ge=-360, le=360)


class OutfitIn(BaseModel):
    name: str = Field(default="Untitled outfit", max_length=NAME_MAX_LEN)
    person_photo_id: str | None = None
    items: list[OutfitItemIn] = Field(default_factory=list, max_length=50)


class OutfitOut(BaseModel):
    id: str
    name: str
    person_photo_id: str | None = None
    items: list[OutfitItemIn]
    created_at: str
    updated_at: str
