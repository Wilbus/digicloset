"""Hosted image-edit background removal. Dormant unless OPENAI_API_KEY is set."""

from __future__ import annotations

import base64
import io

import httpx
from PIL import Image

from ..bg_removal import BgRemovalProvider

_PROMPT = (
    "Remove the background completely, leaving only the clothing item on a "
    "fully transparent background. Do not alter the garment itself."
)


class OpenAIProvider(BgRemovalProvider):
    name = "openai"

    def __init__(self, api_key: str, model: str = "gpt-image-1", timeout: float = 120.0) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def available(self) -> bool:
        return bool(self.api_key)

    def remove(self, img: Image.Image) -> Image.Image:
        buf = io.BytesIO()
        img.convert("RGBA").save(buf, format="PNG")
        buf.seek(0)

        response = httpx.post(
            "https://api.openai.com/v1/images/edits",
            headers={"Authorization": f"Bearer {self.api_key}"},
            files={"image": ("item.png", buf, "image/png")},
            data={
                "model": self.model,
                "prompt": _PROMPT,
                "background": "transparent",
                "size": "auto",
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()["data"][0]["b64_json"]
        return Image.open(io.BytesIO(base64.b64decode(payload))).convert("RGBA")
