# CLAUDE.md

Guidance for working in this repository.

## Commands

```bash
make install       # create ./.venv at the REPO ROOT (not backend/) and sync deps
make test          # pytest against that venv; uses a fake bg provider, no model needed
make test-frontend # vitest, in the node:20 image (see below)
make lint / fmt    # ruff
make up / down     # docker compose (creates ./data as the host user first)
```

The virtualenv lives at `./.venv`, one level above the Python project in
`backend/`. `UV_PROJECT_ENVIRONMENT=../.venv` in the Makefile does that; `uv`
would otherwise create `backend/.venv`.

Frontend typecheck (local node is too old, so use the build image):

```bash
docker run --rm -v "$(pwd)/frontend:/app" -w /app node:20-alpine npx tsc -b
```

`make test-frontend` runs vitest the same containerised way -- the local node
cannot run it either. Those tests are where the client logic is pinned: the
upload queue's retry/idempotency, the triage decision path, and the closet and
outfit edit forms. They need no server and finish in about two seconds.

`make e2e` runs Playwright against a running container (`make up` first). It
recreates the container with `BG_PROVIDER_PRIORITY=$(E2E_BG_PROVIDER)` first,
defaulting to **u2net** -- browser specs assert flow, not cutout quality, and
u2net's ~0.2s against bria's ~10s is the difference between a suite that can
grow and one that cannot. `make e2e E2E_BG_PROVIDER=bria` exercises the
production path. Waits that depend on a cutout read `E2E_TIMEOUT_MS` (default
300000) rather than a figure computed from the current number of specs -- that
arithmetic goes stale as soon as a spec is added.

Two consequences of that recreate. The container is left running whichever
provider the last `make e2e` chose, so `docker compose up -d` (or `make up`)
afterwards to put the `.env` one back. And the target waits on `/api/health`
before starting Playwright -- without that the first spec navigates into a
container that has not finished booting and fails with "Connection reset by
peer", which looks like a product bug and is not one.

## The browser runs in a NON-SECURE context

The app is served over plain HTTP on a LAN address -- that is the documented
deployment, because the client is a phone. A set of web APIs exist on
`localhost` but are `undefined` there, so anything that works in local testing
can still be dead on the actual target:

- `crypto.randomUUID()` -- absent. Use the `uuid4()` helper in `uploadQueue.ts`,
  which falls back to `crypto.getRandomValues()` (that one is *not* gated).
- `crypto.subtle`, service workers, geolocation, clipboard -- all gated too.

This already cost one silent failure: `randomUUID` threw inside the file-picker
handler before `navigate()` ran, so "choose photos" did nothing at all, with no
error. The e2e suite deletes `Crypto.prototype.randomUUID` to reproduce that
context -- note it is on the prototype, so deleting it off `window.crypto` is a
no-op that would make the test pass against the bug.

Handlers behind a primary action should surface their errors rather than
letting a throw look like a dead button.

## Invariants

Four rules the code depends on. Breaking any of them fails quietly, months
later, rather than at the point of the mistake.

1. **Stored paths are relative to `DATA_DIR`.** `storage.py` is the only module
   permitted to join against the root. This is what makes the data tree
   copyable to another host, which is a stated product requirement. A test
   asserts no stored path starts with `/`.
2. **Ids that become path segments are server-generated UUID4.** The client's
   `upload_key` is client-supplied and must only ever be a bound query
   parameter, never a filesystem component.
3. **Migrations are forward-only and run at boot.** `Database.__init__` calls
   `migrate()`, so an upgrade happens the moment the new image starts. Adding a
   column is safe; dropping one strands the previous image, which will crash
   reading it. `test_migrations.py` boots the current code against a seeded v1
   database and asserts nothing is lost.
4. **`name_source='user'` is permanent.** Background removal finishes *after*
   the user has often already typed a name, so the pipeline writes back with
   per-field SQL guards rather than saving a row snapshot it read earlier.

## Shape of things

Upload is two-phase because uploading and triaging overlap on purpose:
`POST /api/items` takes bytes alone and creates a `draft`, queueing background
removal immediately; `PATCH /api/items/{id}` attaches the category and name.
The schema enforces this — a CHECK constraint permits a missing category only
while `status='draft'`.

A draft whose cutout fails stays a draft with `error` set, rather than becoming
`failed`; it is still waiting on the user, and the CHECK forbids leaving draft
without a category.

Background-removal providers live in an explicit dict in `imaging/bg_removal.py`
(not decorator registration). The chain returns the registry *key*, not the
provider's `name` attribute — that key is what `BG_PROVIDER_PRIORITY` lists and
what `?method=` accepts, so it is what belongs in `items.bg_method`.

`imaging/tryon.py` mirrors that file for virtual try-on, deliberately rather than
sharing a generic chain: the call shapes differ, and so do the policies — falling
bria→u2net costs nine seconds, falling fashn→ComfyUI costs minutes and may cost
money. Same trap applies, same rule: it returns the registry key.

Each ComfyUI try-on workflow is its own registry key (`comfyui:<filename>`),
built by globbing `DATA_DIR/workflows/tryon`, the way `bria` and `u2net` are two
keys over one `RembgProvider`. `comfyui:*` in the priority list expands to
whatever is on disk. Graphs must be exported **Save (API Format)** — the UI
format has no substitution tokens and `/prompt` rejects it — and `available()`
checks for the tokens so that failure is one startup line, not a 400 per render.

A try-on is a job, not a request (`tryon_jobs`, keyed by signature). Two things
follow: duplicate presses are a primary-key conflict rather than a lock, and the
background guarantee lives in `tryon_service.py`, not in any provider — only a
crop around the body is sent, and it is composited back through the wearer's
mask. No provider's own mask parameter is trusted for this.

Layout constants live in `imaging/compose.py` and are served at
`/api/layout-rules` along with the category list. The SPA drives its tabs,
triage buttons and previews from that endpoint, so client and server geometry
cannot drift. Previews are rendered server-side only, for the same reason.

## Background removal

Model choice is the biggest lever on cutout quality, and the reason is working
resolution, not cleverness:

    u2net                  320x320    0.2s   0.9GB RAM   168MB
    birefnet-general-lite  1024x1024  6.7s   7.7GB RAM   214MB
    bria-rmbg (default)    fixed      9.2s   9.1GB RAM   977MB

u2net squashes a 1536x2048 photo to 320px before computing the mask, so a
low-contrast boundary -- a grey garment on a grey carpet -- is not there to be
found. That is what ate waistbands and hems. bria does NOT run at native
resolution despite its dynamic ONNX input shape: its cost is identical at 1024px
and 2048px input, so capping MAX_IMAGE_DIM does not make it cheaper.

Consequences worth knowing:

- `WORKER_THREADS` defaults to **1**. The RAM cost is per concurrent job, so 2
  workers with bria needs ~18GB. The app warns at startup if this looks unsafe.
- The first cutout after a restart pays a ~10s ONNX session load. The session is
  then cached and holds ~1.65GB; an idle container that has cut nothing sits at
  ~145MB.
- Weights are baked at build time and `/models` is **read-only at runtime**
  (compose overrides the uid), so a model that is not baked can never download
  itself. `RembgProvider.available()` therefore checks the weights are present
  AND readable with `os.access` -- pooch writes them mode 600, and `is_file()`
  alone reports healthy for a file the runtime uid cannot read, failing later
  with an opaque onnxruntime "system error number 13".
- e2e timing depends on all this: the closet shows an item as soon as it is
  FILED, with a "Cutting out..." badge, while the builder only offers items
  whose cutout has FINISHED. Any helper that waits on a name alone is racing.
- The e2e suite runs `workers: 1`. Parallel browser workers buy nothing --
  every spec's cutouts queue behind the same single server worker -- and the
  extra load makes interactions flaky.

## Triage: the decision path

Tapping a slot is meant to outrun the network, which makes the handoff subtle:

- A decision is held by the **upload queue**, not the Triage page. The screen
  invites you to leave the moment the last card is sorted ("All sorted" -> "Go
  to closet"), so a decision whose upload has not yet returned its id would be
  abandoned on unmount and the photo left an un-filed draft.
- An upload's card key is a CLIENT uuid; a resumed draft's card key IS its item
  id. Both are uuids. Never infer which from the key's shape -- `Card.fromServer`
  says so explicitly. Getting this wrong PATCHes /api/items/<upload-key>, 404s,
  and silently loses the photo.
- `decide()` resolves its target inside the state updater, against the freshest
  decisions -- never a `current` captured at render time, or two quick taps both
  land on the same photo.
- The closet polls while `items.some(processing) || pendingUploads > 0`, and
  refetches whenever that count changes. Both halves matter: arriving from
  triage the first fetch often precedes the PATCHes, and the count reaching zero
  is simultaneously when the last item appears and when the poll switches off.

## Container gotchas

`docker-compose.yml` overrides the runtime uid (`DC_UID`/`DC_GID`) so files
written into the bind-mounted `./data` belong to the host user. Consequences:

- Anything the image needs to write at runtime must be writable by *any* uid.
  `/cache` (numba, matplotlib) is chmod'd `1777` **after** the build-time rembg
  import, because that import runs as root and creates root-owned subdirs.
  Without it, numba raises at import and rembg silently drops off the provider
  list — check `/api/health` for `providers`.
- `./data` must exist and be owned by the host user before compose starts, or
  Docker creates it as root. `make up` does this; a bare `docker compose up`
  does not.

`DATA_DIR` holds one non-`users/` tree that matters: `workflows/`, the
hand-exported ComfyUI graphs. Nothing in the database references them, so
`verify()` ignores them — but `backup.create()` includes them deliberately,
since re-exporting a graph by hand after a restore is miserable.

Docker here is the snap build, which cannot bind-mount paths outside `$HOME`.
Mount from inside the repo, not `/tmp` -- a mount it cannot satisfy attaches
an empty directory instead of failing.

`docker compose up -d --build` prints the container lines even when the image
build failed, leaving the previous image running. Check for `ERROR` in the
build output, not just the last line.
