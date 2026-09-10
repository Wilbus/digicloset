"""Test fixtures.

The suite runs against the repo-root .venv with no ONNX model present: a fake
background-removal provider stands in, so the pipeline is exercised end to end
without a 176MB download or seconds of inference per test.
"""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from digicloset.config import Settings
from digicloset.imaging.bg_removal import BgRemovalProvider, ProviderChain
from digicloset.main import create_app


class FakeProvider(BgRemovalProvider):
    """Makes the image's corner colour transparent. Deterministic and instant."""

    name = "fake"

    def __init__(self, *, works: bool = True) -> None:
        self.works = works
        self.calls = 0

    def available(self) -> bool:
        return True

    def remove(self, img: Image.Image) -> Image.Image:
        self.calls += 1
        if not self.works:
            raise RuntimeError("fake provider failure")
        rgba = img.convert("RGBA")
        background = rgba.getpixel((0, 0))[:3]
        raw = bytearray(rgba.tobytes())
        for i in range(0, len(raw), 4):
            opaque = (raw[i], raw[i + 1], raw[i + 2]) != background
            raw[i + 3] = 255 if opaque else 0
        return Image.frombytes("RGBA", rgba.size, bytes(raw))


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        session_secret="test-secret-not-the-placeholder",
        debug=True,
        worker_threads=1,
        max_image_dim=512,
        bg_provider_priority="fake",
    )


@pytest.fixture
def fake_provider() -> FakeProvider:
    return FakeProvider()


@pytest.fixture
def client(settings, fake_provider):
    app = create_app(settings)
    with TestClient(app) as c:
        # Swap in the fake chain after lifespan built the real one.
        app.state.chain = ProviderChain({"fake": fake_provider}, ["fake"])
        c.app_state = app.state
        yield c


@pytest.fixture
def drain(client):
    """Wait for queued background image jobs to finish."""

    def _drain():
        client.app_state.worker.drain(timeout=30)

    return _drain


# --- image helpers ---------------------------------------------------------


def make_photo(size=(400, 600), bg=(255, 255, 255), fg=(40, 90, 180), fmt="JPEG") -> bytes:
    """A garment-ish blob on a flat background, in the requested format."""
    img = Image.new("RGB", size, bg)
    w, h = size
    img.paste(fg, (w // 4, h // 4, 3 * w // 4, 3 * h // 4))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


@pytest.fixture
def photo() -> bytes:
    return make_photo()


@pytest.fixture
def auth_client(client):
    """A client with a registered, signed-in user."""
    resp = client.post(
        "/api/auth/register",
        json={"email": "wearer@example.com", "password": "correct-horse-battery"},
    )
    assert resp.status_code == 201, resp.text
    client.user_id = resp.json()["id"]
    return client
