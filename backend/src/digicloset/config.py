"""Application settings, loaded from environment / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .models import Strategy

# Sentinel used by .env.example. Booting with this in a non-debug run is refused.
INSECURE_SECRET = "change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- storage -----------------------------------------------------------
    # Every piece of mutable state lives under this one directory, so migrating
    # to another host is "copy DATA_DIR, docker compose up".
    data_dir: Path = Path("/data")

    # --- auth --------------------------------------------------------------
    session_secret: str = INSECURE_SECRET
    session_ttl_days: int = 30
    debug: bool = False
    # Off by default: the expected deployment is self-hosted over plain HTTP on
    # a LAN, where a Secure cookie is never sent back and login fails silently.
    # Turn on when serving behind TLS.
    cookie_secure: bool = False

    # --- uploads / imaging -------------------------------------------------
    max_upload_mb: int = 0  # 0 = unlimited (see plan: full-size uploads for now)
    max_image_dim: int = 2048
    # One by default: the quality models hold ~9GB while running, and the cost
    # is per concurrent job. A slow queue beats an OOM-killed worker.
    worker_threads: int = 1
    draft_ttl_hours: int = 24

    # Ordered fallback chain. First available provider that succeeds wins.
    # bria first: u2net segments at 320x320 and loses low-contrast edges.
    bg_provider_priority: str = "bria,u2net,opencv"

    # Uvicorn configures its own loggers and leaves the root one alone, so
    # without a handler of our own everything the app says below WARNING is
    # discarded -- including the startup summary of what actually came up.
    log_level: str = "INFO"

    # --- optional background-removal providers -----------------------------
    openai_api_key: str = ""
    comfyui_url: str = ""
    comfyui_workflow_path: str = ""

    # --- virtual try-on ----------------------------------------------------
    # Ordered fallback chain, hosted first. `comfyui:*` expands to every
    # workflow found in the workflow directory, in filename order, so dropping
    # one in makes it live without editing this.
    #
    # Every tier needs credentials or a ComfyUI box: with none configured the
    # chain is empty and the feature reports itself unavailable rather than
    # quietly doing something worse.
    tryon_provider_priority: str = "fashn,fashn-local,chatgpt,comfyui:*"
    tryon_strategy: Strategy = Strategy.SHEET
    tryon_seed: int = 42
    tryon_prompt: str = (
        "Edit the flat-laid clothing items onto the person in the image. Keep the "
        "person's face, hair, body shape, pose and background unchanged."
    )
    # How far past the wearer's silhouette a garment may spill before the
    # background composite clips it. A coat is wider than the tee it replaced.
    tryon_mask_dilate: float = 0.10
    tryon_max_queued: int = 3

    fashn_api_key: str = ""
    fashn_model: str = "tryon-max"
    fashn_mode: str = "balanced"
    fashn_resolution: str = "1k"

    # A FASHN VTON 1.5 server of your own. segmentation_free defaults to False
    # here though the server's own default is True: leaving the worn garment
    # unmasked shows trouser legs under a pair of shorts, and a closet cannot
    # know in advance whether a swap shrinks coverage.
    fashn_local_url: str = ""
    fashn_local_timesteps: int = 30
    fashn_local_guidance: float = 1.5
    fashn_local_segmentation_free: bool = False

    # Reuses openai_api_key. Separate model setting: the background-removal
    # provider pins its own and they upgrade independently.
    openai_tryon_model: str = "gpt-image-2"
    openai_input_fidelity: str = "high"

    # Reuses comfyui_url. One workflow per file, each exported with
    # "Save (API Format)" -- the UI format /prompt rejects.
    comfyui_tryon_workflow_dir: Path | None = None

    # --- admin -------------------------------------------------------------
    admin_token: str = ""

    @field_validator("data_dir")
    @classmethod
    def _absolute_data_dir(cls, v: Path) -> Path:
        return v.expanduser().resolve()

    @field_validator("comfyui_tryon_workflow_dir", mode="before")
    @classmethod
    def _blank_is_unset(cls, v: object) -> object:
        """An empty value in .env means "use the default", not the cwd.

        Every other optional setting here is a string, where empty reads as
        unset. This one is a Path, and Path("") is "." -- which would silently
        look for workflows in the working directory instead of under DATA_DIR.
        """
        return None if isinstance(v, str) and not v.strip() else v

    @property
    def provider_order(self) -> list[str]:
        return [p.strip() for p in self.bg_provider_priority.split(",") if p.strip()]

    @property
    def tryon_order(self) -> list[str]:
        return [p.strip() for p in self.tryon_provider_priority.split(",") if p.strip()]

    @property
    def tryon_workflow_dir(self) -> Path:
        return self.comfyui_tryon_workflow_dir or self.data_dir / "workflows" / "tryon"

    @property
    def max_upload_bytes(self) -> int | None:
        return self.max_upload_mb * 1024 * 1024 if self.max_upload_mb > 0 else None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "digicloset.db"

    def check_production_ready(self) -> None:
        """Refuse to serve real traffic with the example secret in place."""
        if not self.debug and self.session_secret == INSECURE_SECRET:
            raise RuntimeError(
                "SESSION_SECRET is still the placeholder value. Set a real secret "
                "(e.g. `openssl rand -hex 32`) before starting the server."
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()
