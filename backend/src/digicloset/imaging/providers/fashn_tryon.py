"""FASHN virtual try-on. Dormant unless FASHN_API_KEY is set.

`tryon-max` is the default because it is the only FASHN model that covers this
app's whole category set: `tryon-v1.6` does tops, bottoms and one-pieces, so a
hat or a pair of shoes has nowhere to go.

Submits to /v1/run, then polls /v1/status until the prediction completes.
"""

from __future__ import annotations

import base64
import io
import time

import httpx
from PIL import Image

from ...models import Category
from ..tryon import TryOnProvider, TryOnRequest
from ._http import raise_for_api_error

BASE_URL = "https://api.fashn.ai/v1"

# tryon-v1.6 has no category for headwear or footwear; tryon-max wears anything.
MODEL_SUPPORT: dict[str, frozenset[Category]] = {
    "tryon-max": frozenset(Category),
    "tryon-v1.6": frozenset({Category.TOP, Category.BOTTOM}),
}

CATEGORY_PARAM = {Category.TOP: "tops", Category.BOTTOM: "bottoms"}


class FashnTryOnProvider(TryOnProvider):
    name = "fashn"

    def __init__(
        self,
        api_key: str,
        model: str = "tryon-max",
        mode: str = "balanced",
        resolution: str = "1k",
        timeout: float = 300.0,
        poll_interval: float = 2.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.mode = mode
        self.resolution = resolution
        self.timeout = timeout
        self.poll_interval = poll_interval
        self.supports = MODEL_SUPPORT.get(model, frozenset(Category))

    def available(self) -> bool:
        return bool(self.api_key)

    def render(self, request: TryOnRequest) -> Image.Image:
        garment = request.sheet or (request.ordered()[0].white or request.ordered()[0].cutout)

        inputs = {
            "model_image": _data_uri(request.person),
            "product_image": _data_uri(garment),
            "prompt": request.prompt,
            "seed": request.seed,
            "generation_mode": self.mode,
            "resolution": self.resolution,
            # The default hands back a public, unauthenticated CDN URL pointing
            # at a photograph of the user. Take the bytes instead.
            "return_base64": True,
        }
        if len(request.garments) == 1:
            category = CATEGORY_PARAM.get(request.garments[0].category)
            if category:
                inputs["category"] = category
                # We made this image; it is a flat lay, and saying so beats
                # letting the model guess.
                inputs["garment_photo_type"] = "flat-lay"

        headers = {"Authorization": f"Bearer {self.api_key}"}
        with httpx.Client(base_url=BASE_URL, timeout=self.timeout, headers=headers) as client:
            resp = client.post("/run", json={"model_name": self.model, "inputs": inputs})
            raise_for_api_error(resp, self.name)
            body = resp.json()
            if body.get("error"):
                raise RuntimeError(str(body["error"]))
            return self._await_result(client, body["id"])

    def _await_result(self, client: httpx.Client, prediction_id: str) -> Image.Image:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            resp = client.get(f"/status/{prediction_id}")
            raise_for_api_error(resp, self.name)
            body = resp.json()
            status = body.get("status")
            if status == "completed":
                output = body.get("output") or []
                if not output:
                    raise RuntimeError("FASHN returned no image")
                return _decode(output[0])
            if status == "failed":
                raise RuntimeError(str(body.get("error") or "FASHN reported a failure"))
            time.sleep(self.poll_interval)
        raise TimeoutError(f"FASHN prediction {prediction_id} did not finish in {self.timeout}s")


def _data_uri(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _decode(value: str) -> Image.Image:
    if value.startswith("data:"):
        value = value.split(",", 1)[1]
    return Image.open(io.BytesIO(base64.b64decode(value))).convert("RGB")
