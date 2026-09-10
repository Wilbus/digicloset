"""Application settings, loaded from environment / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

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

    # --- optional background-removal providers -----------------------------
    openai_api_key: str = ""
    comfyui_url: str = ""
    comfyui_workflow_path: str = ""

    # --- admin -------------------------------------------------------------
    admin_token: str = ""

    @field_validator("data_dir")
    @classmethod
    def _absolute_data_dir(cls, v: Path) -> Path:
        return v.expanduser().resolve()

    @property
    def provider_order(self) -> list[str]:
        return [p.strip() for p in self.bg_provider_priority.split(",") if p.strip()]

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
