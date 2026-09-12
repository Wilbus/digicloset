"""Generative virtual try-on: the provider contract and the fallback chain.

Deliberately shaped like ``bg_removal.py`` -- same explicit provider dict, same
``names()``/``get()``/``resolve()``, and the same trap: the chain returns the
registry KEY, not the provider's own ``name``, because the key is what
TRYON_PROVIDER_PRIORITY lists and what a forced ``?provider=`` accepts.

Not generalised into one chain class shared with background removal, though.
The call shapes differ, and so do the policies: falling from bria to u2net costs
nine seconds, while falling from a hosted API to a local GPU box costs minutes
and may cost money. Two readable chains beat one clever one.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from PIL import Image

from ..models import CATEGORY_ORDER, Category, Strategy

log = logging.getLogger(__name__)


class TryOnError(RuntimeError):
    """No provider was able to produce a try-on."""


# What the user is told when there is nothing configured at all. Both the empty
# chain and the everything-failed case land here, because from the outside they
# are the same thing: the feature does not work yet.
UNAVAILABLE = "Virtual try-on isn't set up yet."


@dataclass(frozen=True)
class Garment:
    """One piece of an outfit, as a provider needs to see it."""

    category: Category
    name: str
    # Transparent cutout; `white` is the same thing flattened, which is what a
    # model trained on flat-lay product photos actually expects.
    cutout: Image.Image
    white: Image.Image | None = None


@dataclass(frozen=True)
class TryOnRequest:
    """Everything a provider might need, so none of them need the database.

    A provider ignores the fields it does not understand -- explicitly, in its
    own code, rather than by being handed a bag of kwargs.
    """

    person: Image.Image
    garments: list[Garment]
    prompt: str
    strategy: Strategy = Strategy.SHEET
    seed: int = 42
    # The whole outfit composed onto one white canvas: what `sheet` sends.
    sheet: Image.Image | None = None
    # Where the body is in `person`, normalised 0..1, if segmentation found it.
    body_box: list[float] | None = None

    def ordered(self) -> list[Garment]:
        """Garments innermost-first, so the last pass wins where they overlap."""
        order = {c: i for i, c in enumerate(CATEGORY_ORDER)}
        return sorted(self.garments, key=lambda g: -order[g.category])


class TryOnProvider(ABC):
    name: str = "base"

    # Categories this provider can actually wear. The chain skips the rest
    # rather than failing a whole outfit over one hat.
    supports: frozenset[Category] = frozenset(Category)

    @abstractmethod
    def available(self) -> bool:
        """Whether this provider is configured and its dependencies resolve."""

    @abstractmethod
    def render(self, request: TryOnRequest) -> Image.Image:
        """Return the person wearing the outfit, at the size of ``request.person``."""

    def unavailable_reason(self) -> str | None:
        """Why a tier someone evidently set up still cannot run, or None.

        None also covers "not configured at all". A dormant tier is the normal
        state of a fresh install and must not warn about itself -- the startup
        error for an empty chain already says the feature is not set up. This is
        for the other case: a URL with a typo in it, or a workflow exported in
        the wrong format, where something was asked for and is quietly broken.
        """
        return None


@dataclass
class TryOnResult:
    image: Image.Image
    provider: str
    # Categories this provider could not wear, so the caller can say so.
    skipped: list[Category] = field(default_factory=list)


class TryOnChain:
    """Tries providers in configured order, falling back on failure."""

    def __init__(self, providers: dict[str, TryOnProvider], order: list[str]) -> None:
        self.providers = providers
        self.order = order

    def names(self) -> list[str]:
        """Configured providers that are actually usable right now."""
        return [n for n in self.order if n in self.providers and self.providers[n].available()]

    def get(self, name: str) -> TryOnProvider | None:
        provider = self.providers.get(name)
        return provider if provider and provider.available() else None

    def render(self, request: TryOnRequest, provider: str | None = None) -> TryOnResult:
        """Render, returning the image and the registry KEY that produced it.

        ``provider`` forces one; without it the configured chain is walked in
        order, falling through on failure.
        """
        if provider:
            if self.get(provider) is None:
                raise TryOnError(f"try-on provider {provider!r} is not available")
            candidates = [provider]
        else:
            candidates = self.names()

        if not candidates:
            raise TryOnError(UNAVAILABLE)

        errors: list[str] = []
        for name in candidates:
            impl = self.providers[name]
            wearable = [g for g in request.garments if g.category in impl.supports]
            skipped = [g.category for g in request.garments if g.category not in impl.supports]
            if not wearable:
                errors.append(f"{name}: wears none of these categories")
                continue
            try:
                image = impl.render(
                    request if len(wearable) == len(request.garments) else _only(request, wearable)
                )
            except Exception as exc:  # noqa: BLE001 - fall through to the next provider
                log.warning("try-on provider %s failed: %s", name, exc)
                errors.append(f"{name}: {exc}")
                continue
            return TryOnResult(image=image, provider=name, skipped=skipped)

        raise TryOnError("; ".join(errors) or UNAVAILABLE)


def _only(request: TryOnRequest, garments: list[Garment]) -> TryOnRequest:
    """The same request with an unsupported category dropped.

    The sheet is discarded with it: it was composed from the full outfit and
    would still show the garment this provider cannot wear.
    """
    return TryOnRequest(
        person=request.person,
        garments=garments,
        prompt=request.prompt,
        strategy=request.strategy,
        seed=request.seed,
        sheet=None,
        body_box=request.body_box,
    )


# In the priority list, stands for every workflow found on disk, in filename
# order -- so dropping a workflow in does not also mean editing .env.
COMFYUI_WILDCARD = "comfyui:*"


def build_tryon_chain(settings) -> TryOnChain:
    """Assemble the provider dict from settings.

    Imports live in here, not at module scope: a provider whose dependency is
    missing must never stop the container booting and serving the closet.
    """
    from .providers.comfyui_tryon import discover
    from .providers.fashn_local_tryon import FashnLocalTryOnProvider
    from .providers.fashn_tryon import FashnTryOnProvider
    from .providers.openai_tryon import OpenAITryOnProvider

    workflows = discover(settings.comfyui_url, settings.tryon_workflow_dir)

    providers: dict[str, TryOnProvider] = {
        "fashn": FashnTryOnProvider(
            api_key=settings.fashn_api_key,
            model=settings.fashn_model,
            mode=settings.fashn_mode,
            resolution=settings.fashn_resolution,
        ),
        "fashn-local": FashnLocalTryOnProvider(
            base_url=settings.fashn_local_url,
            timesteps=settings.fashn_local_timesteps,
            guidance=settings.fashn_local_guidance,
            segmentation_free=settings.fashn_local_segmentation_free,
        ),
        "chatgpt": OpenAITryOnProvider(
            api_key=settings.openai_api_key,
            model=settings.openai_tryon_model,
            input_fidelity=settings.openai_input_fidelity,
        ),
    }
    providers.update(workflows)

    return TryOnChain(providers, expand_order(settings.tryon_order, sorted(workflows)))


def expand_order(order: list[str], workflow_keys: list[str]) -> list[str]:
    """Replace the comfyui:* wildcard with the workflows actually on disk.

    Workflows named explicitly keep the position they were given and are not
    repeated by the wildcard, so an explicit list still controls the order.
    """
    named = {k for k in order if k.startswith("comfyui:") and k != COMFYUI_WILDCARD}
    expanded: list[str] = []
    for entry in order:
        if entry == COMFYUI_WILDCARD:
            expanded.extend(k for k in workflow_keys if k not in named)
        else:
            expanded.append(entry)
    return expanded
