"""Bounded background worker for image processing.

onnxruntime blocks, so inference must not run on the event loop. A small fixed
pool also caps memory: each in-flight job holds a decoded full-size photo.
"""

from __future__ import annotations

import contextlib
import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, max_workers: int = 2) -> None:
        self._pool = ThreadPoolExecutor(
            max_workers=max(1, max_workers), thread_name_prefix="digicloset-img"
        )
        self._inflight: set[Future] = set()
        self._lock = threading.Lock()

    def submit(self, fn, *args, **kwargs) -> Future:
        future = self._pool.submit(fn, *args, **kwargs)
        with self._lock:
            self._inflight.add(future)
        future.add_done_callback(self._discard)
        return future

    def _discard(self, future: Future) -> None:
        with self._lock:
            self._inflight.discard(future)
        if (exc := future.exception()) is not None:
            log.error("background job raised: %r", exc)

    def drain(self, timeout: float | None = None) -> None:
        """Block until queued work finishes -- used by tests and shutdown."""
        with self._lock:
            pending = list(self._inflight)
        for future in pending:
            # Failures are already logged by _discard; drain only waits.
            with contextlib.suppress(Exception):
                future.result(timeout=timeout)

    def shutdown(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=False)
