"""Background-removal providers and the fallback chain.

Providers are held in an explicit dict rather than registered by decorator or
discovered by module walk: with a handful of them, a literal mapping is easier
to read, to stub in tests, and to trace when one misbehaves.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod

from PIL import Image

log = logging.getLogger(__name__)


# Method names written to items.bg_method before models became individually
# addressable. Kept so reprocessing an older item still resolves.
LEGACY_ALIASES = {"rembg": "u2net"}


class BgRemovalError(RuntimeError):
    """No provider was able to produce a cutout."""


class BgRemovalProvider(ABC):
    name: str = "base"

    @abstractmethod
    def available(self) -> bool:
        """Whether this provider is configured and its dependencies import."""

    @abstractmethod
    def remove(self, img: Image.Image) -> Image.Image:
        """Return an RGBA image with the background made transparent."""


class ProviderChain:
    """Tries providers in configured order, falling back on failure."""

    def __init__(self, providers: dict[str, BgRemovalProvider], order: list[str]) -> None:
        self.providers = providers
        self.order = order

    def names(self) -> list[str]:
        """Configured providers that are actually usable right now."""
        return [n for n in self.order if n in self.providers and self.providers[n].available()]

    def resolve(self, name: str) -> str:
        """Map a stored or requested method name onto a live registry key.

        Rows written before models became individually addressable carry
        bg_method='rembg'; without this a reprocess of an older item would be
        rejected as an unknown method.
        """
        return LEGACY_ALIASES.get(name, name)

    def get(self, name: str) -> BgRemovalProvider | None:
        provider = self.providers.get(self.resolve(name))
        return provider if provider and provider.available() else None

    def remove(self, img: Image.Image, method: str | None = None) -> tuple[Image.Image, str]:
        """Cut out the background, returning (rgba_image, method_name).

        The name returned is the registry KEY, not the provider class's own
        attribute: that key is what BG_PROVIDER_PRIORITY lists and what the
        reprocess endpoint accepts, so it is what belongs in items.bg_method.

        ``method`` forces a single provider; without it the configured chain is
        walked in order, falling through on failure.
        """
        if method:
            if self.get(method) is None:
                raise BgRemovalError(f"background-removal method {method!r} is not available")
            candidates = [self.resolve(method)]
        else:
            candidates = self.names()

        if not candidates:
            raise BgRemovalError("no background-removal provider is available")

        errors: list[str] = []
        for name in candidates:
            try:
                result = self.providers[name].remove(img)
            except Exception as exc:  # noqa: BLE001 - fall through to the next provider
                log.warning("provider %s failed: %s", name, exc)
                errors.append(f"{name}: {exc}")
                continue
            if result.mode != "RGBA":
                result = result.convert("RGBA")
            return result, name

        raise BgRemovalError("; ".join(errors) or "all providers failed")


def build_chain(settings) -> ProviderChain:
    """Assemble the provider dict from settings.

    One registry key per rembg model, so each is addressable by name in
    BG_PROVIDER_PRIORITY and by the reprocess endpoint.

    Providers whose dependencies are missing, whose weights are not baked into
    the image, or whose config is absent simply report ``available() == False``;
    importing them must never hard-fail, so a container without the ML extras
    still boots and serves the closet.
    """
    from .providers.comfyui_provider import ComfyUIProvider
    from .providers.openai_provider import OpenAIProvider
    from .providers.opencv_provider import OpenCVProvider
    from .providers.rembg_provider import RembgProvider

    providers: dict[str, BgRemovalProvider] = {
        # Default. Holds low-contrast edges u2net loses -- see the module
        # docstring in rembg_provider.py for why.
        "bria": RembgProvider("bria-rmbg"),
        # Fast fallback, and the viable option on a memory-constrained host.
        "u2net": RembgProvider("u2net"),
        "opencv": OpenCVProvider(),
        "openai": OpenAIProvider(
            api_key=settings.openai_api_key,
        ),
        "comfyui": ComfyUIProvider(
            base_url=settings.comfyui_url,
            workflow_path=settings.comfyui_workflow_path,
        ),
    }
    return ProviderChain(providers, settings.provider_order)


def warn_about_memory(chain: ProviderChain, worker_threads: int) -> str | None:
    """Warn when the configured concurrency could exhaust memory.

    The quality models hold several GB each while running, and the cost is per
    concurrent job. An OOM-killed worker is a far worse failure than a queue
    that moves slowly, and this is easy to get wrong after moving hosts.
    """
    active = chain.names()
    if not active or worker_threads <= 1:
        return None
    provider = chain.providers[active[0]]
    if not getattr(provider, "is_heavy", False):
        return None
    total = provider.peak_gb * worker_threads
    return (
        f"WORKER_THREADS={worker_threads} with '{active[0]}' needs roughly "
        f"{total:.0f}GB of RAM ({provider.peak_gb:.0f}GB per concurrent job). "
        "Lower WORKER_THREADS to 1, or put a lighter model first in "
        "BG_PROVIDER_PRIORITY (u2net needs under 1GB)."
    )
