"""Virtual try-on on your own ComfyUI server. One provider per workflow.

ComfyUI has no "run workflow X" call: /prompt takes the whole graph in the
request body. The workflows a server stores are in UI format -- nodes, links,
canvas positions -- which /prompt rejects, and core ComfyUI ships no converter.
So the graphs live here, exported once with **Save (API Format)**, one file per
workflow in the workflow directory.

Each file becomes its own registry key, ``comfyui:<filename>``, exactly as each
rembg model is its own key. That way TRYON_PROVIDER_PRIORITY can order them, the
chain can fall through from one to the next, and ?provider= can force one.

Note that ComfyUI has no authentication of any kind. Anything that can reach
that host can queue work on it and read its outputs, and it will be receiving
photographs of you.
"""

from __future__ import annotations

import io
import json
import logging
import time
from pathlib import Path

import httpx
from PIL import Image

from ..ingest import flatten_on_white
from ..tryon import TryOnProvider, TryOnRequest
from ._http import raise_for_api_error

log = logging.getLogger(__name__)

KEY_PREFIX = "comfyui:"

# Substituted into the workflow text before it is parsed. The two image tokens
# are mandatory: a graph without them cannot be given anything to work on, which
# is also exactly what a UI-format export looks like.
PERSON_TOKEN = "__DIGICLOSET_PERSON__"
GARMENT_TOKEN = "__DIGICLOSET_GARMENT__"
PROMPT_TOKEN = "__DIGICLOSET_PROMPT__"
SEED_TOKEN = "__DIGICLOSET_SEED__"


class ComfyUITryOnProvider(TryOnProvider):
    def __init__(
        self,
        base_url: str,
        workflow_path: Path,
        timeout: float = 600.0,
        poll_interval: float = 2.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.workflow_path = Path(workflow_path)
        self.name = KEY_PREFIX + self.workflow_path.stem
        self.timeout = timeout
        self.poll_interval = poll_interval

    # --- availability ------------------------------------------------------

    def unavailable_reason(self) -> str | None:
        """Why this workflow cannot run, or None if it can.

        Checked at startup rather than per render, for the same reason the rembg
        provider checks for weights on disk: a graph exported in the wrong format
        fails identically every time, and one clear line at boot beats a 400 from
        /prompt on every attempt.
        """
        if not self.base_url:
            return "COMFYUI_URL is not set"
        if not self.workflow_path.is_file():
            return f"{self.workflow_path} is missing"
        try:
            text = self.workflow_path.read_text()
        except OSError as exc:
            return f"unreadable: {exc}"
        try:
            json.loads(text)
        except ValueError as exc:
            return f"not valid JSON: {exc}"
        missing = [t for t in (PERSON_TOKEN, GARMENT_TOKEN) if t not in text]
        if missing:
            return (
                f"no {' or '.join(missing)} token -- export it with "
                "'Save (API Format)' and wire the tokens into its image loaders"
            )
        return None

    def available(self) -> bool:
        return self.unavailable_reason() is None

    # --- inference ---------------------------------------------------------

    def render(self, request: TryOnRequest) -> Image.Image:
        garment = request.sheet or flatten_on_white(request.ordered()[0].cutout)
        with httpx.Client(base_url=self.base_url, timeout=self.timeout) as client:
            person_name = self._upload(client, request.person, "person")
            garment_name = self._upload(client, garment, "garment")
            prompt_id = self._queue(client, person_name, garment_name, request)
            return self._await_result(client, prompt_id)

    def _upload(self, client: httpx.Client, img: Image.Image, label: str) -> str:
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="PNG")
        buf.seek(0)
        resp = client.post(
            "/upload/image",
            files={"image": (f"digicloset_{label}.png", buf, "image/png")},
            data={"overwrite": "true"},
        )
        resp.raise_for_status()
        return resp.json()["name"]

    def _queue(self, client: httpx.Client, person: str, garment: str, request: TryOnRequest) -> str:
        # Substituted as raw text before parsing, so a token can sit anywhere in
        # the graph -- including inside a string a node expects.
        template = self.workflow_path.read_text()
        template = template.replace(PERSON_TOKEN, person)
        template = template.replace(GARMENT_TOKEN, garment)
        template = template.replace(PROMPT_TOKEN, json.dumps(request.prompt)[1:-1])
        template = template.replace(SEED_TOKEN, str(request.seed))

        # A graph ComfyUI will not accept explains itself here, at length --
        # usually a missing custom node. Passing that through beats "HTTP 400".
        resp = client.post("/prompt", json={"prompt": json.loads(template)})
        raise_for_api_error(resp, self.name)
        return resp.json()["prompt_id"]

    def _await_result(self, client: httpx.Client, prompt_id: str) -> Image.Image:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            entry = client.get(f"/history/{prompt_id}").json().get(prompt_id)
            if entry:
                for node in entry.get("outputs", {}).values():
                    for image in node.get("images", []):
                        raw = client.get(
                            "/view",
                            params={
                                "filename": image["filename"],
                                "subfolder": image.get("subfolder", ""),
                                "type": image.get("type", "output"),
                            },
                        )
                        raw.raise_for_status()
                        return Image.open(io.BytesIO(raw.content)).convert("RGB")
                raise RuntimeError("ComfyUI workflow produced no image output")
            time.sleep(self.poll_interval)
        raise TimeoutError(f"ComfyUI prompt {prompt_id} did not finish in {self.timeout}s")


def discover(base_url: str, workflow_dir: Path) -> dict[str, ComfyUITryOnProvider]:
    """One provider per *.json in the workflow directory, keyed by filename.

    Returns providers for files that exist even if they are unusable: reporting
    a broken workflow as unavailable-with-a-reason is more useful than pretending
    it was never there.
    """
    directory = Path(workflow_dir)
    if not directory.is_dir():
        return {}
    return {
        KEY_PREFIX + path.stem: ComfyUITryOnProvider(base_url, path)
        for path in sorted(directory.glob("*.json"))
    }
