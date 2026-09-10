"""ComfyUI background removal. Dormant unless COMFYUI_URL is set.

Posts a user-supplied workflow JSON template with the uploaded image
substituted in, polls /history for completion, then fetches the output image.
The template is deliberately opaque to us -- point it at whatever matting or
segmentation graph your instance runs.
"""

from __future__ import annotations

import io
import json
import time
from pathlib import Path

import httpx
from PIL import Image

from ..bg_removal import BgRemovalProvider

# Token replaced in the workflow template with the uploaded filename.
IMAGE_PLACEHOLDER = "__DIGICLOSET_INPUT__"


class ComfyUIProvider(BgRemovalProvider):
    name = "comfyui"

    def __init__(
        self,
        base_url: str,
        workflow_path: str,
        timeout: float = 300.0,
        poll_interval: float = 1.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.workflow_path = workflow_path
        self.timeout = timeout
        self.poll_interval = poll_interval

    def available(self) -> bool:
        return bool(self.base_url and self.workflow_path and Path(self.workflow_path).is_file())

    def remove(self, img: Image.Image) -> Image.Image:
        with httpx.Client(base_url=self.base_url, timeout=self.timeout) as client:
            filename = self._upload(client, img)
            prompt_id = self._queue(client, filename)
            return self._await_result(client, prompt_id)

    # --- steps -------------------------------------------------------------

    def _upload(self, client: httpx.Client, img: Image.Image) -> str:
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="PNG")
        buf.seek(0)
        resp = client.post(
            "/upload/image",
            files={"image": ("digicloset_input.png", buf, "image/png")},
            data={"overwrite": "true"},
        )
        resp.raise_for_status()
        return resp.json()["name"]

    def _queue(self, client: httpx.Client, filename: str) -> str:
        template = Path(self.workflow_path).read_text()
        workflow = json.loads(template.replace(IMAGE_PLACEHOLDER, filename))
        resp = client.post("/prompt", json={"prompt": workflow})
        resp.raise_for_status()
        return resp.json()["prompt_id"]

    def _await_result(self, client: httpx.Client, prompt_id: str) -> Image.Image:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            history = client.get(f"/history/{prompt_id}").json()
            entry = history.get(prompt_id)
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
                        return Image.open(io.BytesIO(raw.content)).convert("RGBA")
                raise RuntimeError("ComfyUI workflow produced no image output")
            time.sleep(self.poll_interval)
        raise TimeoutError(f"ComfyUI prompt {prompt_id} did not finish in {self.timeout}s")
