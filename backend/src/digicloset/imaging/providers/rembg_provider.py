"""U2Net (via rembg) on CPU -- the default provider.

Imported lazily and defensively: the ML extras are installed in the Docker image
but not in the local dev venv, and a container without them must still boot.
"""

from __future__ import annotations

import threading

from PIL import Image

from ..bg_removal import BgRemovalProvider


class RembgProvider(BgRemovalProvider):
    name = "rembg"

    def __init__(self, model: str = "u2net") -> None:
        self.model = model
        self._session = None
        # Session creation is expensive (loads the ONNX graph); build it once
        # and guard it, since the worker pool calls remove() from threads.
        self._lock = threading.Lock()

    def available(self) -> bool:
        try:
            import rembg  # noqa: F401
        except Exception:
            return False
        return True

    def _get_session(self):
        if self._session is None:
            with self._lock:
                if self._session is None:
                    from rembg import new_session

                    self._session = new_session(self.model)
        return self._session

    def remove(self, img: Image.Image) -> Image.Image:
        from rembg import remove as rembg_remove

        return rembg_remove(img, session=self._get_session())
