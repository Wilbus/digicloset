"""Flat-lay outfit rendering.

The layout constants live here and are served to the SPA at /api/layout-rules.
The client renders live for instant drag feedback while the server renders the
authoritative saved PNG; if both hardcoded the numbers they would drift, so
there is exactly one source of truth and it is this module.
"""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image

from ..models import CATEGORY_LABELS, CATEGORY_ORDER, Category

CANVAS = (1000, 1400)
WHITE = (255, 255, 255)


@dataclass(frozen=True)
class Band:
    """Where a slot sits on the canvas, as fractions of width/height."""

    x0: float
    y0: float
    x1: float
    y1: float
    z: int

    def to_px(self, size: tuple[int, int]) -> tuple[int, int, int, int]:
        w, h = size
        return (int(self.x0 * w), int(self.y0 * h), int(self.x1 * w), int(self.y1 * h))


# Head to toe. z gives paint order: bottoms first, then the top over the
# waistband, then shoes, then the hat.
BANDS: dict[Category, Band] = {
    Category.HAT: Band(0.31, 0.015, 0.69, 0.150, z=40),
    Category.TOP: Band(0.15, 0.165, 0.85, 0.510, z=20),
    Category.BOTTOM: Band(0.22, 0.520, 0.78, 0.850, z=10),
    Category.SHOES: Band(0.27, 0.860, 0.73, 0.985, z=30),
}


def layout_rules() -> dict:
    """The contract the SPA fetches at boot."""
    return {
        "canvas": {"width": CANVAS[0], "height": CANVAS[1]},
        "categories": [
            {
                "slug": c.value,
                "label": CATEGORY_LABELS[c],
                "order": i,
                "band": {
                    "x0": BANDS[c].x0,
                    "y0": BANDS[c].y0,
                    "x1": BANDS[c].x1,
                    "y1": BANDS[c].y1,
                    "z": BANDS[c].z,
                },
            }
            for i, c in enumerate(CATEGORY_ORDER)
        ],
    }


def fit_into(
    img_size: tuple[int, int], box: tuple[int, int, int, int]
) -> tuple[int, int, int, int]:
    """Largest rect with the image's aspect that fits in ``box``, centred.

    Preserving aspect matters: stretching a garment to fill its band makes
    every shirt look like a different shirt.
    """
    iw, ih = img_size
    bx0, by0, bx1, by1 = box
    bw, bh = max(1, bx1 - bx0), max(1, by1 - by0)
    scale = min(bw / iw, bh / ih)
    w, h = max(1, int(iw * scale)), max(1, int(ih * scale))
    return (bx0 + (bw - w) // 2, by0 + (bh - h) // 2, w, h)


@dataclass
class Placement:
    """One garment positioned on the canvas."""

    category: Category
    image: Image.Image
    z: int
    x: int
    y: int
    width: int
    height: int
    rotation: float = 0.0


def plan(
    garments: list[tuple[Category, Image.Image, dict | None]],
    size: tuple[int, int] = CANVAS,
) -> list[Placement]:
    """Work out where each garment goes, honouring per-item overrides.

    An override's x/y/scale are normalised (0..1 of canvas, 1.0 = automatic
    scale) so a saved outfit survives a change of canvas size.
    """
    placements: list[Placement] = []
    for category, image, override in garments:
        band = BANDS[category]
        x, y, w, h = fit_into(image.size, band.to_px(size))

        if override:
            if (scale := override.get("scale")) not in (None, 1.0):
                cx, cy = x + w / 2, y + h / 2
                w, h = max(1, int(w * scale)), max(1, int(h * scale))
                x, y = int(cx - w / 2), int(cy - h / 2)
            if (ox := override.get("x")) is not None:
                x = int(ox * size[0] - w / 2)
            if (oy := override.get("y")) is not None:
                y = int(oy * size[1] - h / 2)

        placements.append(
            Placement(
                category=category,
                image=image,
                z=(override or {}).get("z_index") or band.z,
                x=x,
                y=y,
                width=w,
                height=h,
                rotation=(override or {}).get("rotation") or 0.0,
            )
        )
    return placements


def render(
    garments: list[tuple[Category, Image.Image, dict | None]],
    size: tuple[int, int] = CANVAS,
    background: Image.Image | None = None,
) -> Image.Image:
    """Paint the outfit, either flat-lay on white or over a person photo."""
    canvas = (
        background.convert("RGB").copy()
        if background is not None
        else Image.new("RGB", size, WHITE)
    )
    for p in sorted(plan(garments, size), key=lambda p: p.z):
        layer = p.image.convert("RGBA").resize((p.width, p.height), Image.LANCZOS)
        if p.rotation:
            layer = layer.rotate(p.rotation, expand=True, resample=Image.BICUBIC)
        canvas.paste(layer, (p.x, p.y), layer)
    return canvas
