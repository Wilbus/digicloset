"""FASHN VTON 1.5 on your own GPU box. Dormant unless FASHN_LOCAL_URL is set.

The same model family as the hosted `fashn` tier, self-hosted, which makes it the
only tier that sends a photograph of you nowhere but your own LAN. It sits right
after `fashn` in the default priority so the hosted tier still wins when its key
is set, and this catches the fall instead of OpenAI.

Three ways it differs from the hosted sibling, all of them load-bearing:

**Synchronous.** POST /tryon blocks until the image is ready and returns it --
there is no prediction id and nothing to poll. Roughly 40s per pass at 30
timesteps on an RTX 3090.

**One garment per call.** `category` is a required form field with no value
meaning "all of it", so the sheet strategy's whole-outfit canvas has nothing to
be sent as; it would ask the model to inpaint every garment onto the torso. We
ignore ``request.sheet`` and chain a pass per garment instead, feeding each
result forward as the next pass's person. That is what upstream's integration
notes recommend, and it caps at two passes here because `supports` is tops and
bottoms only.

**Segmentation is on by default, unlike upstream.** The server defaults
`segmentation_free=True`, which leaves the garment already in the photo unmasked.
That is fine swapping a tee for a tee and wrong whenever the new garment covers
less than the old one -- shorts over trousers render with the trouser legs still
showing. A closet swaps arbitrary garments onto one photo, so that case is
ordinary rather than exotic, and nothing here can measure coverage to decide per
request. FASHN_LOCAL_SEGMENTATION_FREE flips it back.
"""

from __future__ import annotations

import io

import httpx
from PIL import Image

from ...models import Category
from ..ingest import flatten_on_white
from ..tryon import Garment, TryOnProvider, TryOnRequest
from ._http import raise_for_api_error
from .fashn_tryon import CATEGORY_PARAM, _decode


class FashnLocalTryOnProvider(TryOnProvider):
    name = "fashn-local"

    # The server's categories are tops, bottoms and one-pieces. A hat or a pair
    # of shoes has nowhere to go, exactly as with FASHN's own tryon-v1.6.
    supports = frozenset({Category.TOP, Category.BOTTOM})

    def __init__(
        self,
        base_url: str,
        timesteps: int = 30,
        guidance: float = 1.5,
        segmentation_free: bool = False,
        timeout: float = 300.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timesteps = timesteps
        self.guidance = guidance
        self.segmentation_free = segmentation_free
        self.timeout = timeout

    def unavailable_reason(self) -> str | None:
        if not self.base_url:
            return None  # dormant, which is the default and not worth a warning
        if not self.base_url.startswith(("http://", "https://")):
            # Checked here rather than left to httpx, which only objects when a
            # request is built. Without this a host:port with the scheme left
            # off reports healthy at startup and in /api/health, then fails
            # every render -- the expensive way to find a typo.
            return f"FASHN_LOCAL_URL is {self.base_url!r}, which has no http:// or https:// scheme"
        return None

    def available(self) -> bool:
        return bool(self.base_url) and self.unavailable_reason() is None

    def render(self, request: TryOnRequest) -> Image.Image:
        """One pass per garment, innermost first, each worn over the last.

        ``request.sheet`` is deliberately unused -- see the module docstring --
        and so is ``request.prompt``: this server takes no text conditioning.
        """
        with httpx.Client(base_url=self.base_url, timeout=self.timeout) as client:
            person = request.person
            for garment in request.ordered():
                person = self._wear(client, person, garment, request)
            return person

    def _wear(
        self,
        client: httpx.Client,
        person: Image.Image,
        garment: Garment,
        request: TryOnRequest,
    ) -> Image.Image:
        """Put one garment on one person. The only call that touches the network."""
        flat = garment.white or flatten_on_white(garment.cutout)
        resp = client.post(
            "/tryon",
            files={
                "person_image": ("person.png", _png_bytes(person), "image/png"),
                "garment_image": ("garment.png", _png_bytes(flat), "image/png"),
            },
            data={
                "category": CATEGORY_PARAM[garment.category],
                # Cutouts are autocropped to their alpha bbox at ingest, so what
                # we send really is a flat lay, and saying so skips the garment
                # pose detection that would otherwise run on it.
                "garment_photo_type": "flat-lay",
                "num_timesteps": self.timesteps,
                "guidance_scale": self.guidance,
                # Spelled out rather than left to str(False) -> "False".
                "segmentation_free": "true" if self.segmentation_free else "false",
                "seed": request.seed,
                # Only images[0] is ever read; more samples would be GPU time
                # spent on pictures we throw away.
                "num_samples": 1,
            },
        )
        raise_for_api_error(resp, self.name)
        images = resp.json().get("images") or []
        if not images:
            raise RuntimeError("the FASHN VTON server returned no image")
        return _decode(images[0])


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()
