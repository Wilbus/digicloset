"""Previewing an outfit on a photo of the wearer.

The shipped implementation is deterministic anchor-based compositing: the user
marks a handful of body points once per photo, and garments are fitted to those
points. It runs on CPU, needs no model, and works the moment a photo is
uploaded.

TryOnProvider exists so a diffusion-based try-on (IDM-VTON on a ComfyUI
instance, say) can be dropped in later as a new file plus one env var, rather
than a rewrite.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from PIL import Image

from ..models import Category
from .compose import Placement

# Anchors are stored normalised 0..1 against the photo, so re-encoding or
# resizing it never invalidates them.
Anchors = dict[str, dict[str, float]]


@dataclass(frozen=True)
class FitRule:
    """How a slot maps onto the body.

    ``width_span`` is a multiple of the wearer's shoulder span -- the most
    reliable scale reference on a clothed body, since waist and hip widths vary
    with whatever is already being worn.

    Note these multipliers describe the *whole cutout*, not the torso of the
    garment. A flat-laid tee has its sleeves spread, so its total width is
    roughly twice the wearer's shoulder-to-shoulder distance; a multiplier
    tuned to the body rather than the photograph makes every garment look two
    sizes too small.

    ``scale_by`` picks which dimension is authoritative. For a top that is
    width (the shoulders set it, and length is whatever the garment is); for
    trousers it is height, because a leg that stops at mid-calf reads as wrong
    far more loudly than one that is slightly too wide.
    """

    width_span: float
    top_key: str | None
    bottom_key: str | None
    # Nudges as fractions of total body height, applied to the target box.
    top_offset: float = 0.0
    bottom_offset: float = 0.0
    anchor_to_top: bool = True
    z: int = 10
    scale_by: str = "width"
    # Cap for height-scaled garments, so an unusual aspect cannot balloon.
    max_width_span: float | None = None


FIT_RULES: dict[Category, FitRule] = {
    Category.BOTTOM: FitRule(
        1.55,
        "waist",
        "ankle",
        -0.01,
        0.0,
        True,
        z=10,
        scale_by="height",
        max_width_span=2.4,
    ),
    Category.TOP: FitRule(1.95, "shoulder", "hips", -0.05, 0.02, True, z=20),
    Category.SHOES: FitRule(1.10, "ankle", None, -0.01, 0.0, True, z=30),
    # Positive offset: the brim should sit ON the head, overlapping it slightly,
    # rather than hovering above the crown.
    Category.HAT: FitRule(0.72, "head_top", None, 0.03, 0.0, False, z=40),
}


class MissingAnchors(ValueError):
    """The photo has not been marked up yet."""


def _px(anchors: Anchors, key: str, size: tuple[int, int]) -> tuple[float, float]:
    p = anchors[key]
    return p["x"] * size[0], p["y"] * size[1]


def resolve_points(anchors: Anchors, size: tuple[int, int]) -> dict[str, float]:
    """Reduce the raw anchors to the few measurements the fit rules need."""
    required = {"shoulder_l", "shoulder_r", "head_top", "waist", "hips"}
    missing = required - set(anchors)
    if missing:
        raise MissingAnchors(f"place these anchors first: {sorted(missing)}")

    lx, ly = _px(anchors, "shoulder_l", size)
    rx, ry = _px(anchors, "shoulder_r", size)
    head_y = _px(anchors, "head_top", size)[1]

    # Ankles are optional: fall back to the bottom of the frame so a
    # half-marked photo still renders something sensible.
    ankles = [_px(anchors, k, size)[1] for k in ("ankle_l", "ankle_r") if k in anchors]
    ankle_y = sum(ankles) / len(ankles) if ankles else float(size[1])

    return {
        "span": max(abs(rx - lx), size[0] * 0.05),
        "mid_x": (lx + rx) / 2,
        "shoulder": (ly + ry) / 2,
        "head_top": head_y,
        "waist": _px(anchors, "waist", size)[1],
        "hips": _px(anchors, "hips", size)[1],
        "ankle": ankle_y,
        "body_h": max(ankle_y - head_y, size[1] * 0.1),
    }


def target_box(
    category: Category, points: dict[str, float], size: tuple[int, int]
) -> tuple[int, int, int, int]:
    """The rect a garment of this slot should occupy on the body."""
    rule = FIT_RULES[category]
    width = points["span"] * rule.width_span
    x0 = points["mid_x"] - width / 2

    top = points[rule.top_key] + rule.top_offset * points["body_h"] if rule.top_key else 0.0
    if rule.bottom_key:
        bottom = points[rule.bottom_key] + rule.bottom_offset * points["body_h"]
    elif rule.anchor_to_top:
        # Open-ended downward (shoes): give it a slice of body height to fill.
        bottom = top + points["body_h"] * 0.09
    else:
        # Open-ended upward (hat): the anchor is the BOTTOM of the box.
        bottom, top = top, top - points["body_h"] * 0.11

    return (int(x0), int(top), int(x0 + width), int(max(top + 1, bottom)))


class TryOnProvider(ABC):
    name = "base"

    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    def render(
        self,
        person: Image.Image,
        garments: list[tuple[Category, Image.Image, dict | None]],
        anchors: Anchors,
    ) -> Image.Image: ...


class AnchorCompositeTryOn(TryOnProvider):
    """Fit each garment to the anchor-derived box for its slot."""

    name = "anchors"

    def available(self) -> bool:
        return True

    def plan(
        self,
        person: Image.Image,
        garments: list[tuple[Category, Image.Image, dict | None]],
        anchors: Anchors,
    ) -> list[Placement]:
        size = person.size
        points = resolve_points(anchors, size)

        placements: list[Placement] = []
        for category, image, override in garments:
            box = target_box(category, points, size)
            rule = FIT_RULES[category]

            # One dimension is authoritative and the other follows the
            # garment's own aspect -- never a fit-inside-the-box scale, which
            # would let the box's height shrink the width too and make every
            # garment look two sizes too small.
            iw, ih = image.size
            if rule.scale_by == "height":
                h = max(1.0, float(box[3] - box[1]))
                w = h * iw / ih
                if rule.max_width_span:
                    capped = points["span"] * rule.max_width_span
                    if w > capped:
                        w, h = capped, capped * ih / iw
            else:
                w = max(1.0, float(box[2] - box[0]))
                h = w * ih / iw
            w, h = max(1, int(w)), max(1, int(h))

            # Centre on the body, not on the box: the two differ once the
            # authoritative dimension is height.
            x = int(points["mid_x"] - w / 2)

            # Anchored to one edge of the box rather than centred: a short
            # jacket should hang from the shoulders, not float mid-torso.
            y = box[1] if rule.anchor_to_top else box[3] - h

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
                    z=(override or {}).get("z_index") or rule.z,
                    x=x,
                    y=y,
                    width=w,
                    height=h,
                    rotation=(override or {}).get("rotation") or 0.0,
                )
            )
        return placements

    def render(
        self,
        person: Image.Image,
        garments: list[tuple[Category, Image.Image, dict | None]],
        anchors: Anchors,
    ) -> Image.Image:
        canvas = person.convert("RGB").copy()
        for p in sorted(self.plan(person, garments, anchors), key=lambda p: p.z):
            layer = p.image.convert("RGBA").resize((p.width, p.height), Image.LANCZOS)
            if p.rotation:
                layer = layer.rotate(p.rotation, expand=True, resample=Image.BICUBIC)
            canvas.paste(layer, (p.x, p.y), layer)
        return canvas


DEFAULT_TRYON = AnchorCompositeTryOn()
