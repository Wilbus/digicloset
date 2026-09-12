"""Shared FastAPI dependencies."""

from __future__ import annotations

from fastapi import Request

from .config import Settings
from .db import Database
from .imaging.bg_removal import ProviderChain
from .imaging.tryon import TryOnChain
from .storage import Storage
from .worker import Worker


def get_settings(request: Request) -> Settings:
    """Settings for the running app.

    Deliberately NOT config.get_settings(): that is an lru_cache'd factory
    reading the environment, so routes depending on it would silently ignore the
    Settings instance passed to create_app().
    """
    return request.app.state.settings


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_storage(request: Request) -> Storage:
    return request.app.state.storage


def get_chain(request: Request) -> ProviderChain:
    return request.app.state.chain


def get_worker(request: Request) -> Worker:
    return request.app.state.worker


def get_tryon_chain(request: Request) -> TryOnChain:
    return request.app.state.tryon_chain


def get_tryon_worker(request: Request) -> Worker:
    """A pool of its own: a try-on is a minute of network wait, and queueing it
    behind background removal (or vice versa) would stall the other."""
    return request.app.state.tryon_worker
