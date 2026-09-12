"""Try-on via OpenAI image editing. Dormant unless OPENAI_API_KEY is set.

The same endpoint the background-removal provider uses, and the same key --
/v1/images/edits, which accepts several input images at once. So the wearer and
every garment go in one call, and the prompt is the edit instruction.

`input_fidelity="high"` is the reason this tier is worth having: it exists to
hold faces and logos through an edit, which is exactly what goes wrong when a
model redraws someone wearing something.

Its `mask` parameter is deliberately unused. The mask is alpha-channel and
OpenAI says it is followed loosely, so the background is protected by compositing
in tryon_service instead -- mechanically, rather than by request.
"""

from __future__ import annotations

import base64
import io

import httpx
from PIL import Image

from ..tryon import TryOnProvider, TryOnRequest
from ._http import raise_for_api_error

URL = "https://api.openai.com/v1/images/edits"

# Divisible by 16, aspect between 1:3 and 3:1 -- the API's constraint.
SIZE_MULTIPLE = 16


class OpenAITryOnProvider(TryOnProvider):
    name = "chatgpt"

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-image-2",
        input_fidelity: str = "high",
        timeout: float = 300.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.input_fidelity = input_fidelity
        self.timeout = timeout

    def available(self) -> bool:
        return bool(self.api_key)

    def render(self, request: TryOnRequest) -> Image.Image:
        # The wearer first: with several images the first is the one being
        # edited, and the rest are references.
        images: list[Image.Image] = [request.person]
        if request.sheet is not None:
            images.append(request.sheet)
        else:
            images.extend(g.white or g.cutout for g in request.ordered())

        files = [
            ("image[]", (f"image_{i}.png", _png(img), "image/png")) for i, img in enumerate(images)
        ]
        data = {
            "model": self.model,
            "prompt": request.prompt,
            "input_fidelity": self.input_fidelity,
            "size": _size_for(request.person),
            "n": 1,
        }

        resp = httpx.post(
            URL,
            headers={"Authorization": f"Bearer {self.api_key}"},
            files=files,
            data=data,
            timeout=self.timeout,
        )
        raise_for_api_error(resp, self.name)
        payload = resp.json()["data"][0]["b64_json"]
        return Image.open(io.BytesIO(base64.b64decode(payload))).convert("RGB")


def _png(img: Image.Image) -> io.BytesIO:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG")
    buf.seek(0)
    return buf


def _size_for(person: Image.Image) -> str:
    """Ask for the aspect we cropped to, rather than being squashed into a preset."""
    w, h = person.size
    scale = 1024 / max(w, h)
    out_w = max(SIZE_MULTIPLE, round(w * scale / SIZE_MULTIPLE) * SIZE_MULTIPLE)
    out_h = max(SIZE_MULTIPLE, round(h * scale / SIZE_MULTIPLE) * SIZE_MULTIPLE)
    return f"{out_w}x{out_h}"
