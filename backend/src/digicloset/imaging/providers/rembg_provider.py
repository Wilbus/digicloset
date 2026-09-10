"""rembg models on CPU.

One instance per model, so each is addressable by name in BG_PROVIDER_PRIORITY
and by the reprocess endpoint. Imported lazily and defensively: the ML extras
are installed in the Docker image but not in the local dev venv, and a container
without them must still boot.

Model choice is the single biggest lever on cutout quality, and the reason is
working resolution rather than cleverness:

    u2net                  320x320       0.2s   0.9GB RAM
    birefnet-general-lite  1024x1024     6.7s   7.7GB RAM
    bria-rmbg              fixed         9.2s   9.1GB RAM

u2net squashes a 1536x2048 photo to 320px before computing the mask, so a
low-contrast boundary -- grey shorts on grey carpet -- simply is not there to
be found. That is what eats waistbands and hems.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

from PIL import Image

from ..bg_removal import BgRemovalProvider

log = logging.getLogger(__name__)

# Rough peak RSS per concurrent job, used to warn about WORKER_THREADS.
MODEL_PEAK_GB: dict[str, float] = {
    "u2net": 0.9,
    "u2netp": 0.5,
    "silueta": 0.7,
    "isnet-general-use": 7.0,
    "birefnet-general-lite": 7.7,
    "birefnet-general": 9.5,
    "bria-rmbg": 9.1,
}

HEAVY_GB = 4.0


class RembgProvider(BgRemovalProvider):
    def __init__(self, model: str = "u2net") -> None:
        self.model = model
        self.name = model
        self._session = None
        # Session creation is expensive (loads the ONNX graph); build it once
        # and guard it, since the worker pool calls remove() from threads.
        self._lock = threading.Lock()

    # --- availability ------------------------------------------------------

    @property
    def peak_gb(self) -> float:
        return MODEL_PEAK_GB.get(self.model, 1.0)

    @property
    def is_heavy(self) -> bool:
        return self.peak_gb >= HEAVY_GB

    def weights_path(self) -> Path | None:
        """Where rembg keeps this model's weights, if they are already there.

        rembg exposes no public path API, so this checks the layout it actually
        uses -- $U2NET_HOME/models/<name>/<name>.onnx -- with a glob fallback in
        case a future version renames the file.
        """
        home = Path(os.environ.get("U2NET_HOME", Path.home() / ".u2net"))
        exact = home / "models" / self.model / f"{self.model}.onnx"
        candidates = [exact, *sorted((home / "models" / self.model).glob("*.onnx"))]
        for path in candidates:
            # os.access rather than is_file(): weights are baked as root and
            # served under an overridable uid, so "present" and "readable" are
            # genuinely different questions here. A mode-600 model otherwise
            # looks healthy and fails at inference with an opaque
            # "system error number 13" from onnxruntime.
            if path.is_file() and os.access(path, os.R_OK):
                return path
        return None

    def available(self) -> bool:
        """True only if rembg imports AND the weights are already on disk.

        The disk check is not redundant. /models is baked at build time and is
        NOT writable at runtime (compose overrides the uid), so a model that is
        not baked cannot be downloaded -- it fails per-image with a PermissionError
        from pooch that says nothing about the real cause. Reporting unavailable
        up front turns that into one clear line at startup.
        """
        try:
            import rembg  # noqa: F401
        except Exception:
            return False
        return self.weights_path() is not None

    # --- inference ---------------------------------------------------------

    def _get_session(self):
        if self._session is None:
            with self._lock:
                if self._session is None:
                    from rembg import new_session

                    log.info("loading rembg model %s", self.model)
                    self._session = new_session(self.model)
        return self._session

    def remove(self, img: Image.Image) -> Image.Image:
        from rembg import remove as rembg_remove

        return rembg_remove(img, session=self._get_session())
