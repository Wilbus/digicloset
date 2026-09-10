# ---------------------------------------------------------------------------
# Stage 1: build the SPA
# ---------------------------------------------------------------------------
FROM node:20-alpine AS frontend

WORKDIR /build
# Copy manifests first so npm ci is cached independently of source edits.
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------------------------------------------------------------------------
# Stage 2: runtime
# ---------------------------------------------------------------------------
FROM python:3.11-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data \
    U2NET_HOME=/models \
    HOME=/tmp \
    NUMBA_CACHE_DIR=/cache/numba \
    MPLCONFIGDIR=/cache/mpl

# libgomp is required by onnxruntime; libglib by opencv-python-headless.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgomp1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# Writable scratch for libraries that insist on a cache directory. numba (via
# rembg -> pymatting) compiles with cache=True at import time and raises if it
# cannot find a writable location -- and the runtime uid is overridden by
# compose, so these must be writable by *any* user, like /tmp.
RUN mkdir -p /cache/numba /cache/mpl && chmod -R 1777 /cache

# uv from PyPI rather than ghcr.io: rebuilding on a new host is part of the
# migration story, and depending on a second registry is one more thing that
# can be unreachable when you most need the rebuild to work.
RUN pip install --no-cache-dir "uv==0.11.3"

WORKDIR /app

# Dependency layer: changes only when the lockfile does.
COPY backend/pyproject.toml backend/uv.lock backend/README.md* ./
RUN uv sync --frozen --no-install-project --extra ml --extra cv

COPY backend/src ./src
RUN uv sync --frozen --extra ml --extra cv

# Bake the U2Net weights into the image so the container never needs network
# access at runtime and a cold start is not a 176MB download.
# bria-rmbg is the default (it holds low-contrast edges that u2net's 320x320
# working resolution loses); u2net stays as a fast, low-memory fallback.
# /models is read-only at runtime -- compose overrides the uid -- so anything
# not baked here can never be fetched later.
RUN mkdir -p /models && \
    uv run python -c "\
from rembg import new_session; \
[new_session(m) for m in ('bria-rmbg', 'u2net')]" && \
    du -sh /models && \
    # pooch writes the weights mode 600 and this ran as root, so without this
    # the runtime uid cannot READ them: onnxruntime fails with "system error
    # number 13" per image. Same layer, so it costs no extra size.
    chmod -R a+rX /models && \
    # That import also populated /cache with root-owned subdirs. Re-open them
    # so the (overridable) runtime uid can still write there.
    chmod -R a+rwX /cache

# The built SPA is served by FastAPI from the same origin as /api.
COPY --from=frontend /build/dist ./src/digicloset/static

# Only /data changes hands. Files written by root during the build are already
# mode 755/644, so the (compose-overridable) runtime uid can read /models and
# /app as they are -- and a chown -R over them would rewrite every file into a
# new layer, duplicating gigabytes of model weights and venv for nothing.
RUN useradd --create-home --uid 10001 digicloset \
    && mkdir -p /data \
    && chown -R digicloset:digicloset /data
USER digicloset

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=4).status==200 else 1)"

CMD ["uvicorn", "digicloset.main:app", "--host", "0.0.0.0", "--port", "8000"]
