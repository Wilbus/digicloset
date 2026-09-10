"""Image normalisation, derivative rendering, and colour-derived naming.

Phone photos are the primary input, so two things are handled up front and
everywhere: HEIC decoding (iPhones shoot it by default) and EXIF orientation
(phones store the sensor image rotated with a flag, and ignoring it yields
sideways garments).
"""

from __future__ import annotations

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
_PALETTE: list[tuple[str, tuple[int, int, int]]] = [
    ("Black", (20, 20, 22)),
    ("Charcoal", (60, 62, 66)),
    ("Grey", (140, 142, 146)),
    ("White", (245, 245, 243)),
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


def color_name(rgb: tuple[int, int, int]) -> str:
    """Nearest wardrobe colour name.

    Channel weights approximate human luminance sensitivity, so a near-black
    navy reads as "Navy" rather than snapping to "Black".
    """
    r, g, b = rgb
    best_name, best_dist = "Grey", None
    for name, (pr, pg, pb) in _PALETTE:
        dist = 2 * (r - pr) ** 2 + 4 * (g - pg) ** 2 + 3 * (b - pb) ** 2
        if best_dist is None or dist < best_dist:
            best_name, best_dist = name, dist
    return best_name
