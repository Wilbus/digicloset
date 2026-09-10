# DigiCloset developer tasks.
#
# The virtualenv lives at the REPO ROOT (./.venv), one level above the Python
# project in backend/. uv would default to backend/.venv, so point it here.
# `uv run` reads this variable itself -- no `source .venv/bin/activate` needed.
export UV_PROJECT_ENVIRONMENT = ../.venv

# Host port. Reads .env so `make up` and `make run` agree with docker compose.
DIGICLOSET_PORT ?= $(shell sed -n 's/^DIGICLOSET_PORT=//p' .env 2>/dev/null | tail -1)
DIGICLOSET_PORT := $(if $(DIGICLOSET_PORT),$(DIGICLOSET_PORT),8000)

.PHONY: install test test-watch e2e lint fmt run build up down clean

install:  ## create ./.venv and sync dev dependencies from uv.lock
	cd backend && uv sync --extra dev --extra cv

test:  ## run the test suite in ./.venv
	cd backend && uv run pytest

test-watch:
	cd backend && uv run pytest -x --ff -q

e2e:  ## browser tests against a running container (make up first)
	@docker run --rm --network host -v "$(PWD)/e2e:/e2e" -w /e2e \
	  --user "$$(id -u):$$(id -g)" -e HOME=/tmp \
	  -e DIGICLOSET_URL="http://127.0.0.1:$(DIGICLOSET_PORT)" \
	  mcr.microsoft.com/playwright:v1.49.0-noble \
	  sh -c 'npm i --no-audit --no-fund >/dev/null 2>&1 && npx playwright test'

lint:
	cd backend && uv run ruff check . && uv run ruff format --check .

fmt:
	cd backend && uv run ruff check --fix . && uv run ruff format .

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
