"""Image normalisation, derivative rendering, and colour-derived naming.

Phone photos are the primary input, so two things are handled up front and
everywhere: HEIC decoding (iPhones shoot it by default) and EXIF orientation
(phones store the sensor image rotated with a flag, and ignoring it yields
sideways garments).
"""

from __future__ import annotations

import colorsys
import io
from collections import Counter
from pathlib import Path

from PIL import Image, ImageOps

THUMB_SIZE = 512
WHITE = (255, 255, 255)
# Alpha at or above this counts as "garment" when sampling colour.
OPAQUE = 200

_heif_registered = False


def register_heif() -> bool:
    """Teach Pillow to open HEIC/HEIF. Safe to call repeatedly."""
    global _heif_registered
    if _heif_registered:
        return True
    try:
        from pillow_heif import register_heif_opener

        register_heif_opener()
        _heif_registered = True
    except Exception:
        _heif_registered = False
    return _heif_registered


# --- format sniffing -------------------------------------------------------

# Extension used for the archived original, keyed by the format Pillow reports.
# The client's filename is never trusted for this: phone uploads arrive named
# IMG_4821.HEIC regardless of what the bytes actually are.
_EXT_BY_FORMAT = {
    "JPEG": ".jpg",
    "PNG": ".png",
    "HEIF": ".heic",
    "AVIF": ".avif",
    "WEBP": ".webp",
    "GIF": ".gif",
    "BMP": ".bmp",
    "TIFF": ".tiff",
}


def sniff(data: bytes) -> tuple[str, str, tuple[int, int]]:
    """Return (pillow_format, extension, (width, height)) or raise ValueError."""
    register_heif()
    try:
        with Image.open(io.BytesIO(data)) as probe:
            fmt = (probe.format or "").upper()
            size = probe.size
    except Exception as exc:
        raise ValueError(f"not a readable image: {exc}") from exc
    if fmt not in _EXT_BY_FORMAT:
        raise ValueError(f"unsupported image format: {fmt or 'unknown'}")
    return fmt, _EXT_BY_FORMAT[fmt], size


def load_normalised(path: Path, max_dim: int) -> Image.Image:
    """Open a stored original as an upright, size-bounded RGB working copy."""
    register_heif()
    with Image.open(path) as raw:
        img = ImageOps.exif_transpose(raw)
        img = img.convert("RGBA") if img.mode in ("RGBA", "LA", "P") else img.convert("RGB")
        if max_dim and max(img.size) > max_dim:
            img.thumbnail((max_dim, max_dim), Image.LANCZOS)
        return img.copy()


# --- derivatives -----------------------------------------------------------


def autocrop_alpha(rgba: Image.Image, padding_ratio: float = 0.02) -> tuple[Image.Image, tuple]:
    """Trim to the garment's alpha bounding box, keeping a small margin.

    Returns (cropped, bbox_in_source_coords). A fully transparent cutout is
    returned untouched rather than collapsing to a zero-size image.
    """
    bbox = rgba.getchannel("A").getbbox()
    if not bbox:
        return rgba, (0, 0, rgba.width, rgba.height)
    pad = int(max(rgba.size) * padding_ratio)
    left = max(0, bbox[0] - pad)
    top = max(0, bbox[1] - pad)
    right = min(rgba.width, bbox[2] + pad)
    bottom = min(rgba.height, bbox[3] + pad)
    return rgba.crop((left, top, right, bottom)), (left, top, right, bottom)


def flatten_on_white(rgba: Image.Image) -> Image.Image:
    """The display asset: the cutout composited onto a blank white background."""
    canvas = Image.new("RGB", rgba.size, WHITE)
    canvas.paste(rgba, mask=rgba.getchannel("A"))
    return canvas


def make_thumbnail(rgb: Image.Image, size: int = THUMB_SIZE) -> Image.Image:
    thumb = rgb.copy()
    thumb.thumbnail((size, size), Image.LANCZOS)
    return thumb


# --- colour ----------------------------------------------------------------

# Deliberately small and wardrobe-shaped: these become item names, so "Navy"
# and "Beige" are more useful than a precise but unfamiliar colour term.
#
# Split into achromatic (matched on lightness) and chromatic (matched on hue).
# Matching everything by RGB distance instead gets hue badly wrong -- a slate
# blue at hue 224 deg lands nearer "Purple" than "Navy" in RGB space, because
# the channel arithmetic ignores that purple's defining trait is R > G.
_NEUTRALS: list[tuple[str, float]] = [
    ("Black", 0.10),
    ("Charcoal", 0.28),
    ("Grey", 0.55),
    ("White", 0.95),
]

_CHROMATICS: list[tuple[str, tuple[int, int, int]]] = [
    ("Cream", (238, 228, 205)),
    ("Beige", (206, 185, 152)),
    ("Brown", (110, 78, 50)),
    ("Tan", (176, 137, 92)),
    ("Navy", (32, 44, 82)),
    ("Blue", (52, 96, 186)),
    ("Light Blue", (140, 187, 226)),
    ("Teal", (36, 130, 130)),
    ("Green", (58, 132, 68)),
    ("Olive", (110, 116, 62)),
    ("Yellow", (226, 194, 64)),
    ("Orange", (222, 128, 48)),
    ("Red", (186, 46, 46)),
    ("Burgundy", (110, 34, 46)),
    ("Pink", (226, 152, 176)),
    ("Purple", (108, 66, 150)),
]

# Below this saturation a colour reads as a neutral regardless of its hue.
_NEUTRAL_SAT = 0.16
# Below this brightness everything reads as black.
_BLACK_VALUE = 0.13


def dominant_color(rgba: Image.Image) -> tuple[int, int, int] | None:
    """Most common garment colour, ignoring transparent pixels.

    Buckets pixels coarsely and returns the mean of the winning bucket, which is
    more representative than a per-channel average across a patterned garment.
    """
    small = rgba.copy()
    small.thumbnail((128, 128), Image.LANCZOS)
    # tobytes() rather than getdata(): getdata() is deprecated in Pillow 13.
    raw = small.convert("RGBA").tobytes()
    pixels = [
        (raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw), 4) if raw[i + 3] >= OPAQUE
    ]
    if not pixels:
        return None

    buckets = Counter((r >> 4, g >> 4, b >> 4) for r, g, b in pixels)
    winner, _ = buckets.most_common(1)[0]
    members = [px for px in pixels if (px[0] >> 4, px[1] >> 4, px[2] >> 4) == winner]
    n = len(members)
    return (
        sum(p[0] for p in members) // n,
        sum(p[1] for p in members) // n,
        sum(p[2] for p in members) // n,
    )


def to_hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def _hue_gap(a: float, b: float) -> float:
    """Shortest distance between two hues on the colour wheel, in degrees."""
    return min(abs(a - b), 360 - abs(a - b))


def color_name(rgb: tuple[int, int, int]) -> str:
    """Nearest wardrobe colour name.

    Hue is matched first and lightness only breaks ties, which is what keeps
    "Navy", "Blue" and "Light Blue" apart while never confusing any of them
    with "Purple".
    """
    h, s, v = colorsys.rgb_to_hsv(*[c / 255 for c in rgb])
    hue = h * 360

    # Near-black has wildly unreliable saturation -- a handful of quantisation
    # levels between the channels reads as a strong hue -- so lightness decides
    # first. Without this, a black tee at (18,20,24) comes out "Navy".
    if v < _BLACK_VALUE:
        return "Black"

    # Washed-out colours are neutrals, whatever hue survives the noise.
    if s < _NEUTRAL_SAT:
        # A warm, pale, faintly saturated colour is cream rather than white.
        if v > 0.82 and s > 0.06 and (hue < 70 or hue > 320):
            return "Cream"
        return min(_NEUTRALS, key=lambda n: abs(v - n[1]))[0]

    best_name, best_score = "Grey", None
    for name, ref in _CHROMATICS:
        rh, rs, rv = colorsys.rgb_to_hsv(*[c / 255 for c in ref])
        score = (
            _hue_gap(hue, rh * 360) / 180.0  # dominant term
            + abs(v - rv) * 0.60             # separates Navy / Blue / Light Blue
            + abs(s - rs) * 0.35             # separates Beige / Tan / Brown
        )
        if best_score is None or score < best_score:
            best_name, best_score = name, score
    return best_name
