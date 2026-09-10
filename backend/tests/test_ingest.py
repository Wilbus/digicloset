"""Formats and orientation as they actually arrive from a phone.

HEIC is the iPhone default and Safari does not reliably transcode it on
multi-select, so it is exercised with a real encoded fixture rather than a mock.
"""

from __future__ import annotations

import io

import pytest
from PIL import Image

from conftest import make_photo
from digicloset.imaging.ingest import register_heif, sniff
from digicloset.storage import Storage
from test_items import upload

heic_available = pytest.mark.skipif(not register_heif(), reason="pillow-heif not installed")


def heic_bytes(size=(400, 600)) -> bytes:
    register_heif()
    img = Image.new("RGB", size, (255, 255, 255))
    img.paste((40, 90, 180), (100, 150, 300, 450))
    buf = io.BytesIO()
    img.save(buf, format="HEIF")
    return buf.getvalue()


# --- sniffing --------------------------------------------------------------


def test_sniff_identifies_formats():
    assert sniff(make_photo(fmt="JPEG"))[:2] == ("JPEG", ".jpg")
    assert sniff(make_photo(fmt="PNG"))[:2] == ("PNG", ".png")


def test_sniff_rejects_non_images():
    with pytest.raises(ValueError):
        sniff(b"definitely not an image")


@heic_available
def test_sniff_identifies_heic():
    fmt, ext, size = sniff(heic_bytes())
    assert (fmt, ext) == ("HEIF", ".heic")
    assert size == (400, 600)


# --- the archived original -------------------------------------------------


@heic_available
def test_heic_round_trip(auth_client, drain, settings):
    """iPhone's default format must survive upload and produce web assets."""
    raw = heic_bytes()
    item_id = upload(auth_client, data=raw, filename="IMG_4821.HEIC").json()["id"]
    drain()

    item_dir = Storage(settings.data_dir).item_dir(auth_client.user_id, item_id)
    original = item_dir / "original.heic"
    assert original.is_file()
    # Archived byte-for-byte: a future provider re-runs against the true original.
    assert original.read_bytes() == raw

    # Derived assets are browser-displayable formats, not HEIC.
    white = Image.open(io.BytesIO(auth_client.get(f"/api/items/{item_id}/image/white").content))
    thumb = Image.open(io.BytesIO(auth_client.get(f"/api/items/{item_id}/image/thumb").content))
    assert white.format == "JPEG"
    assert thumb.format == "WEBP"


def test_extension_comes_from_content_not_filename(auth_client, drain, settings):
    """A phone sends IMG_4821.HEIC regardless of what the bytes really are."""
    item_id = upload(auth_client, data=make_photo(fmt="PNG"), filename="IMG_4821.HEIC").json()["id"]
    drain()

    item_dir = Storage(settings.data_dir).item_dir(auth_client.user_id, item_id)
    assert (item_dir / "original.png").is_file()
    assert not (item_dir / "original.HEIC").exists()


@pytest.mark.parametrize("evil", ["../../evil.jpg", "..\\..\\evil.jpg", "/etc/passwd"])
def test_hostile_filenames_cannot_escape_the_item_directory(auth_client, drain, settings, evil):
    item_id = upload(auth_client, filename=evil).json()["id"]
    drain()

    storage = Storage(settings.data_dir)
    item_dir = storage.item_dir(auth_client.user_id, item_id)
    assert sorted(p.name for p in item_dir.iterdir()) == [
        "cutout.png",
        "original.jpg",
        "thumb.webp",
        "white.jpg",
    ]
    # Nothing written outside the data root.
    assert not (settings.data_dir.parent / "evil.jpg").exists()


# --- orientation -----------------------------------------------------------


def test_exif_rotation_is_applied(auth_client, drain):
    """Phones store the sensor image rotated with a flag; ignoring it yields
    sideways garments."""
    # A portrait image tagged Orientation=6 (rotate 90 CW on display), so the
    # rendered result must come out landscape.
    img = Image.new("RGB", (400, 800), (255, 255, 255))
    img.paste((40, 90, 180), (50, 100, 350, 700))
    exif = img.getexif()
    exif[274] = 6
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif)

    item_id = upload(auth_client, data=buf.getvalue()).json()["id"]
    drain()

    white = Image.open(io.BytesIO(auth_client.get(f"/api/items/{item_id}/image/white").content))
    assert white.width > white.height, "EXIF orientation was not applied"


# --- path discipline -------------------------------------------------------


def test_stored_paths_are_relative(auth_client, drain):
    """The rule that makes the whole data tree relocatable by plain copy."""
    upload(auth_client)
    drain()

    rows = auth_client.app_state.db.query(
        "SELECT original_path, cutout_path, white_path, thumb_path FROM items"
    )
    assert rows
    for row in rows:
        for value in row:
            assert value is not None
            assert not value.startswith("/"), f"absolute path stored: {value}"
            assert ".." not in value
