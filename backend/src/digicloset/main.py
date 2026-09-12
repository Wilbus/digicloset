"""FastAPI application factory.

Serves the API under /api and the built SPA from the same origin, so the session
cookie needs no CORS handling and dev and production share one origin model.
"""

from __future__ import annotations

import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import Settings, get_settings
from .db import Database
from .imaging.bg_removal import build_chain, warn_about_memory
from .imaging.ingest import register_heif
from .imaging.tryon import build_tryon_chain
from .maintenance import run_housekeeping
from .models import Strategy
from .storage import Storage
from .worker import Worker

log = logging.getLogger(__name__)

# Where the Docker image drops the built SPA.
FRONTEND_DIST = Path(__file__).parent / "static"


def configure_logging(level: str) -> None:
    """Give the root logger a handler so the app's own lines are not thrown away.

    Uvicorn's logging config covers the `uvicorn.*` loggers and nothing else, so
    an app that never configures logging falls back to logging's last-resort
    handler: WARNING and above, to stderr, with no timestamp or logger name.
    Every INFO line -- which providers came up, what the data dir is -- is
    silently dropped, and `docker compose logs` shows a container that looks
    like it booted without saying anything.

    basicConfig is deliberate rather than a dictConfig: it is a no-op when the
    root logger already has handlers, which leaves pytest's capture and any
    embedding application in charge of their own logging.
    """
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        stream=sys.stdout,
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.check_production_ready()

        # Teach Pillow about HEIC before anything decodes an image: iPhones
        # shoot it by default and it is the single most common upload format.
        if not register_heif():
            log.warning("pillow-heif unavailable: HEIC uploads will be rejected")

        app.state.storage = Storage(settings.data_dir)
        app.state.storage.ensure(settings.data_dir)
        _require_writable(settings.data_dir)
        app.state.db = Database(settings.db_path)
        app.state.chain = build_chain(settings)
        app.state.tryon_chain = build_tryon_chain(settings)
        app.state.worker = Worker(settings.worker_threads)
        # I/O-bound, and holds no model: one is plenty and costs no memory.
        app.state.tryon_worker = Worker(1)

        log.info(
            "digicloset %s ready; data=%s providers=%s",
            __version__,
            settings.data_dir,
            app.state.chain.names() or "NONE",
        )
        # Name what is configured but unusable. Weights are baked at build time
        # and /models is read-only at runtime, so an unbaked model can never
        # recover on its own -- saying so once here beats a PermissionError per
        # image that points at pooch rather than the cause.
        if unavailable := [n for n in settings.provider_order if n not in app.state.chain.names()]:
            log.warning(
                "configured but unavailable: %s (missing weights, dependencies or configuration)",
                ", ".join(unavailable),
            )
        if warning := warn_about_memory(app.state.chain, settings.worker_threads):
            log.warning(warning)

        # Say so loudly. Every try-on tier needs a credential or a ComfyUI box,
        # so an untouched install has none -- and a feature that silently does
        # nothing is worse than one that says it is not set up.
        if tryon := app.state.tryon_chain.names():
            log.info("virtual try-on providers: %s", ", ".join(tryon))
        else:
            log.error(
                "virtual try-on is unavailable: no provider is configured. Set "
                "FASHN_API_KEY, FASHN_LOCAL_URL or OPENAI_API_KEY, or point "
                "COMFYUI_URL at a ComfyUI server and add a workflow to %s",
                settings.tryon_workflow_dir,
            )
        # Name the tiers that were set up and still cannot run, with the reason.
        # A workflow exported in the UI format or a URL missing its scheme is
        # otherwise invisible until it fails a render, which is the expensive
        # place to discover a typo.
        for key in app.state.tryon_chain.order:
            provider = app.state.tryon_chain.providers.get(key)
            if provider is None:
                # A key nobody registers is otherwise dropped in silence, which
                # looks exactly like the provider being tried and losing: an
                # image built before the provider existed, or a typo.
                log.warning(
                    "try-on provider %s is listed in TRYON_PROVIDER_PRIORITY but "
                    "no such provider exists; it is being ignored",
                    key,
                )
                continue
            if provider.available():
                continue
            if reason := provider.unavailable_reason():
                log.warning("try-on provider %s is unavailable: %s", key, reason)
        run_housekeeping(app.state.db, app.state.storage, settings.draft_ttl_hours)

        try:
            yield
        finally:
            app.state.tryon_worker.shutdown()
            app.state.worker.shutdown()
            app.state.db.close()

    app = FastAPI(
        title="DigiCloset",
        version=__version__,
        lifespan=lifespan,
        # The SPA owns /docs-free routing; keep the API surface documented anyway.
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )

    app.state.settings = settings

    from .routers import admin, auth, items, outfits, persons, preview, tryon

    app.include_router(admin.router)
    app.include_router(auth.router)
    app.include_router(items.router)
    app.include_router(persons.router)
    app.include_router(outfits.router)
    app.include_router(preview.router)
    app.include_router(tryon.router)

    @app.get("/api/health")
    def health() -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "version": __version__,
                "providers": app.state.chain.names(),
                "tryon_providers": app.state.tryon_chain.names(),
                "tryon_strategies": [s.value for s in Strategy],
                "tryon_default_strategy": settings.tryon_strategy.value,
                "schema_version": app.state.db.schema_version,
            }
        )

    _mount_spa(app)
    return app


def _require_writable(data_dir: Path) -> None:
    """Fail fast with an actionable message.

    A bind-mounted data directory owned by the wrong uid is the single most
    likely first-run problem, and the raw sqlite error ("unable to open
    database file") says nothing useful about the cause.
    """
    probe = data_dir / ".write-test"
    try:
        probe.touch()
        probe.unlink()
    except OSError as exc:
        raise RuntimeError(
            f"DATA_DIR {data_dir} is not writable by uid {os.getuid()}: {exc}. "
            "If running under docker compose, set DC_UID/DC_GID in .env to your "
            "host user (id -u / id -g), or chown the ./data directory to match."
        ) from exc


def _mount_spa(app: FastAPI) -> None:
    """Serve the built SPA, falling back to index.html for client-side routes."""
    if not FRONTEND_DIST.is_dir():
        log.warning("no built frontend at %s (API-only mode)", FRONTEND_DIST)
        return

    assets = FRONTEND_DIST / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    index = FRONTEND_DIST / "index.html"

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str) -> FileResponse:
        # A real file (favicon, manifest, icons) wins; everything else is a
        # client-side route and gets the shell.
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file() and candidate.resolve().is_relative_to(FRONTEND_DIST):
            return FileResponse(candidate)
        return FileResponse(index)


app = create_app()
