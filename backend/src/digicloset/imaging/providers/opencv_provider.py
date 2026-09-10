"""Classical GrabCut fallback -- no model, no network.

Quality is mediocre against a busy background, but it needs no download and
works anywhere, which makes it a useful last resort behind rembg.
"""

from __future__ import annotations

from PIL import Image

from ..bg_removal import BgRemovalProvider


class OpenCVProvider(BgRemovalProvider):
    name = "opencv"

    def available(self) -> bool:
        try:
            import cv2  # noqa: F401
            import numpy  # noqa: F401
        except Exception:
            return False
        return True

    def remove(self, img: Image.Image) -> Image.Image:
        import cv2
        import numpy as np

        rgb = np.array(img.convert("RGB"))
        h, w = rgb.shape[:2]

        # Seed GrabCut with a rectangle inset from the border: the garment is
        # assumed to be roughly centred, the frame edges assumed background.
        inset_x, inset_y = max(1, w // 12), max(1, h // 12)
        rect = (inset_x, inset_y, w - 2 * inset_x, h - 2 * inset_y)

        mask = np.zeros((h, w), np.uint8)
        bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
        cv2.grabCut(rgb, mask, rect, bgd, fgd, 5, cv2.GC_INIT_WITH_RECT)

        binary = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype("uint8")
        # Close pinholes, then feather so the edge does not look cut with scissors.
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel, iterations=2)
        binary = cv2.GaussianBlur(binary, (5, 5), 0)

        out = np.dstack([rgb, binary])
        return Image.fromarray(out, mode="RGBA")
