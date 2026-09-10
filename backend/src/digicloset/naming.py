"""Default item names derived from the garment's own colour.

Camera-roll filenames (IMG_4821.HEIC) carry nothing useful, and typing on a
phone is the slowest part of filing a batch of photos. So an item the user did
not name gets one built from its dominant colour and its slot -- "Blue Top",
"Black Shoes". A name the user typed is never replaced; see name_source.
"""

from __future__ import annotations

from .db import Database
from .imaging.ingest import color_name
from .models import CATEGORY_LABELS, Category


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    v = value.lstrip("#")
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)


def suggest_name(db: Database, user_id: str, category: Category, dominant_hex: str | None) -> str:
    """Build "<Colour> <Slot>", numbered if the user already owns one."""
    label = CATEGORY_LABELS[category]
    if dominant_hex:
        try:
            base = f"{color_name(_hex_to_rgb(dominant_hex))} {label}"
        except (ValueError, IndexError):
            base = label
    else:
        # Colour is not known yet (cutout still processing) -- a plain slot name
        # is a placeholder the processing step will improve on.
        base = f"Untitled {label}"

    return _disambiguate(db, user_id, base)


def _disambiguate(db: Database, user_id: str, base: str) -> str:
    """Append a counter when the user already has an item of this name.

    Names are not unique in the schema -- owning two identical black tees is
    normal -- but auto-generated duplicates are just confusing, so they number.
    """
    rows = db.query(
        "SELECT name FROM items WHERE user_id = ? AND name IS NOT NULL AND"
        " (name = ? OR name LIKE ?)",
        (user_id, base, f"{base} %"),
    )
    taken = {r["name"] for r in rows}
    if base not in taken:
        return base
    n = 2
    while f"{base} {n}" in taken:
        n += 1
    return f"{base} {n}"
