# DigiCloset developer tasks.
#
# The virtualenv lives at the REPO ROOT (./.venv), one level above the Python
# project in backend/. uv would default to backend/.venv, so point it here.
# `uv run` reads this variable itself -- no `source .venv/bin/activate` needed.
export UV_PROJECT_ENVIRONMENT = ../.venv

# Host port. Reads .env so `make up` and `make run` agree with docker compose.
DIGICLOSET_PORT ?= $(shell sed -n 's/^DIGICLOSET_PORT=//p' .env 2>/dev/null | tail -1)
DIGICLOSET_PORT := $(if $(DIGICLOSET_PORT),$(DIGICLOSET_PORT),8000)

.PHONY: install test test-watch test-frontend e2e lint fmt run dev-frontend build up down clean

install:  ## create ./.venv and sync dev dependencies from uv.lock
	cd backend && uv sync --extra dev --extra cv

test:  ## run the test suite in ./.venv
	cd backend && uv run pytest

test-watch:
	cd backend && uv run pytest -x --ff -q

test-frontend:  ## vitest unit tests (local node is too old -- use the build image)
	@docker run --rm -v "$(PWD)/frontend:/app" -w /app \
	  --user "$$(id -u):$$(id -g)" -e HOME=/tmp \
	  node:20-alpine \
	  sh -c 'npm i --no-audit --no-fund >/dev/null 2>&1 && npx vitest run'

# Background-removal provider used by the browser tests, and the ceiling for
# anything that waits on a cutout.
#
# u2net segments in ~0.2s against bria's ~10s, and since WORKER_THREADS=1 every
# spec's cutouts queue behind the same worker, that is the difference between a
# suite that can grow and one that cannot. The specs assert flow, not cutout
# quality, so the cheap model is the right default -- run
# `make e2e E2E_BG_PROVIDER=bria` to exercise the production path and its real
# timing.
E2E_BG_PROVIDER ?= u2net,opencv
E2E_TIMEOUT_MS  ?= 300000

e2e:  ## browser tests against a running container (make up first)
	@BG_PROVIDER_PRIORITY="$(E2E_BG_PROVIDER)" docker compose up -d
	@# Recreating the container to switch provider means the first navigation
	@# can otherwise arrive before uvicorn is accepting connections, which
	@# surfaces as a "Connection reset by peer" in whichever spec ran first.
	@printf 'waiting for the app '; \
	for i in $$(seq 1 60); do \
	  curl -sf "http://127.0.0.1:$(DIGICLOSET_PORT)/api/health" >/dev/null && break; \
	  printf '.'; sleep 1; \
	  if [ $$i = 60 ]; then echo " never came up"; exit 1; fi; \
	done; echo " ok"
	@docker run --rm --network host -v "$(PWD)/e2e:/e2e" -w /e2e \
	  --user "$$(id -u):$$(id -g)" -e HOME=/tmp \
	  -e DIGICLOSET_URL="http://127.0.0.1:$(DIGICLOSET_PORT)" \
	  -e E2E_TIMEOUT_MS="$(E2E_TIMEOUT_MS)" \
	  mcr.microsoft.com/playwright:v1.49.0-noble \
	  sh -c 'npm i --no-audit --no-fund >/dev/null 2>&1 && npx playwright test'

lint:
	cd backend && uv run ruff check . && uv run ruff format --check .

fmt:
	cd backend && uv run ruff check --fix . && uv run ruff format .

dev-frontend:  ## vite dev server on :5173, proxying /api to the running app
	@# The whole repo is mounted, not just frontend/: vite.config.ts reads the
	@# repo-root .env one level up to learn which port to proxy /api to.
	@docker run --rm --network host -v "$(PWD):/repo" -w /repo/frontend \
	  --user "$$(id -u):$$(id -g)" -e HOME=/tmp \
	  node:20-alpine \
	  sh -c 'npm i --no-audit --no-fund >/dev/null 2>&1 && npx vite --host'

run:  ## run the API locally against ./data (frontend served by vite separately)
	cd backend && DATA_DIR=../data uv run uvicorn digicloset.main:app --reload \
	  --host 0.0.0.0 --port $(DIGICLOSET_PORT)

build:
	docker compose build

up:
	@mkdir -p data   # create as the host user; compose would create it as root
	docker compose up -d
	@echo "DigiCloset on http://localhost:$(DIGICLOSET_PORT)"
	@docker compose logs -f

down:
	docker compose down

clean:
	rm -rf .venv backend/.venv frontend/node_modules frontend/dist
