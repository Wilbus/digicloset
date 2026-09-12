# DigiCloset

A self-hosted digital wardrobe. Photograph a garment from your phone, and it
comes back cut out on a blank white background, filed into a slot — tops,
bottoms, shoes, hats — the way armour slots work in a game. Combine slots to
preview an outfit, either as a flat lay or composited onto a photo of yourself.

Everything runs in one Docker container, and the entire application state lives
in a single directory you can copy to another host.

---

## Quick start

```bash
cp .env.example .env
# Set a real secret; the app refuses to start with the placeholder.
sed -i "s/^SESSION_SECRET=.*/SESSION_SECRET=$(openssl rand -hex 32)/" .env
# Match the container's uid to yours so ./data stays yours to back up.
printf 'DC_UID=%s\nDC_GID=%s\n' "$(id -u)" "$(id -g)" >> .env

make up          # or: mkdir -p data && docker compose up -d
```

Open `http://localhost:8000`, register, and start photographing clothes.

**From your phone**, use the machine's LAN address (`http://192.168.x.x:8000`).
That is the intended client — leave `COOKIE_SECURE=false` unless you have put
the app behind TLS, or the session cookie will never come back and login will
appear to silently fail.

That is everything a deployment needs. To work *on* the app — a reloading API,
the SPA dev server, and the three test suites — see [Development](#development)
and [Tests](#tests).

### Changing the port

If 8000 is already taken on your machine, set `DIGICLOSET_PORT` in `.env`:

```bash
sed -i 's/^DIGICLOSET_PORT=.*/DIGICLOSET_PORT=8420/' .env
docker compose up -d      # no rebuild needed
```

Only the published host port moves. The container still listens on 8000
internally, so the image is unchanged and `make up`, `make run` and `make e2e`
all pick the new port up from `.env` automatically.

The variable is namespaced rather than a bare `PORT` on purpose: Compose lets
the shell environment override `.env`, and a `PORT` exported by some other tool
in your shell would silently move the app out from under you.

---

## How uploading works

Uploading and sorting deliberately happen at the same time. A 20-photo album
selection at full size is around 100 MB; making you wait for that before you can
file anything would be miserable.

1. You pick photos. Transfer starts immediately, and each photo's background is
   removed as soon as its bytes land — none of that needs to know what the
   garment is.
2. Meanwhile you sort. One tap per photo picks its slot and moves to the next.
   A name is optional: leave it and the server names the item from its own
   dominant colour once the cutout exists — "Navy Top", "Brown Shoes". Type one
   and yours is kept, permanently.
3. By the time you finish tapping, the earlier photos are already cut out.

Nothing is final. Names and slots are editable from the closet at any time, one
at a time or several at once. Photos you never sorted stay as drafts and are
picked up again by the "finish sorting" banner; unclaimed ones are swept after
`DRAFT_TTL_HOURS`.

### Formats

iPhones shoot HEIC and Safari does not reliably convert it, so HEIC is decoded
server-side and EXIF rotation is applied — without that, garments come out
sideways. **The original upload is archived byte-for-byte in its own format**, so
a better background-removal method can be re-run against a true original later
without re-photographing anything.

---

## Background removal

Providers are tried in the order given by `BG_PROVIDER_PRIORITY`, falling
through to the next if one fails.

| Provider | Enabled | Needs |
|---|---|---|
| `bria` | **default** | nothing — baked into the image. Best edges; ~9s/photo, ~9GB RAM |
| `u2net` | default | nothing — baked in. ~0.2s/photo, <1GB RAM, but loses low-contrast edges |
| `opencv` | default | nothing — GrabCut fallback, cruder |
| `openai` | when `OPENAI_API_KEY` is set | an API key, costs per image |
| `comfyui` | when `COMFYUI_URL` + `COMFYUI_WORKFLOW_PATH` are set | your own ComfyUI instance |

A default container therefore needs no API keys and no network at runtime.

To re-cut an item with a different method — the archived original is used, so
nothing is re-uploaded:

```
POST /api/items/{id}/reprocess?method=comfyui
```

Changing the default only affects new uploads. To bring an existing closet
forward, use **Re-cut all** in the closet, or:

```bash
docker compose exec app digicloset recut [--method bria] [--email you@example.com]
```

`u2net` segments at 320x320: a 1500px photo is squashed to 320px before the mask
is computed, so low-contrast edges — a grey garment on a grey carpet — lose
their waistband or hem. `bria` is the default because it keeps them. It costs
~9s and ~9GB of RAM per photo, which is why `WORKER_THREADS` defaults to 1; put
`u2net` first in `BG_PROVIDER_PRIORITY` on a small host.

For ComfyUI, point `COMFYUI_WORKFLOW_PATH` at a workflow JSON containing the
token `__DIGICLOSET_INPUT__` where the input image filename belongs.

---

## Previewing outfits

The builder stacks the slots head to toe on white, and each item has a
size/position nudge for when a particular garment sits wrong. Previews are
rendered server-side so the layout the client shows and the layout the server
saves cannot drift apart.

Trying an outfit on a photo of yourself is a generative try-on — see below.

---

## Trying outfits on

Upload a photo of yourself under **Me**; that is the whole setup. Open a saved
outfit and press **On me**, and the app generates you wearing it. The result is
cached against the outfit, so the wait happens once and reopening is instant; it
re-renders only when the outfit's contents actually change, not when you rename
it or nudge a garment.

Earlier versions asked you to tap ten body points onto every photo so a
compositor could scale flat cutouts into them. That is gone. A generative model
does its own human parsing, and where the body is — the one thing the anchors
were really telling us — is now measured automatically at upload by the
background-removal model that is already in the image.

### Providers

Every tier is a network call, so **out of the box none is configured** and the
feature says so rather than half-working: `On me` is disabled, `/api/health`
reports `tryon_providers: []`, and the startup log carries an error naming the
keys that would enable it.

| key | what it is | what leaves your network |
|---|---|---|
| `fashn` | fashn.ai's try-on API | your photo and garments, to a third party |
| `fashn-local` | [FASHN VTON 1.5](https://github.com/Wilbus/fashn-vton-1.5-server) on a GPU box of your own | nothing — it stays on your LAN |
| `chatgpt` | OpenAI image editing, reusing `OPENAI_API_KEY` | the same, to OpenAI |
| `comfyui:<name>` | one entry per workflow on your own ComfyUI box | photo and garments to that host |

`TRYON_PROVIDER_PRIORITY` orders them and the first available one that succeeds
wins, exactly like `BG_PROVIDER_PRIORITY`.

**`fashn` defaults to `tryon-max`** because it is the only FASHN model that
covers this closet's whole category set — `tryon-v1.6` does tops, bottoms and
one-pieces, so a hat or a pair of shoes has nowhere to go. If you switch models,
the chain knows what the model can wear and skips the rest rather than producing
nonsense.

**`fashn-local` is the same model family as `fashn`, self-hosted**, which is why
it sits directly after it: the hosted tier still wins when its key is set, and
this catches the fall instead of OpenAI. It is the only tier that sends your
photograph nowhere. Two things follow from its API taking exactly one garment per
call:

- It wears **tops and bottoms only** — its categories are tops, bottoms and
  one-pieces, so a hat or a pair of shoes is reported as skipped rather than
  failing the outfit, the same way `tryon-v1.6` is handled.
- An outfit costs **one pass per garment** even under `TRYON_STRATEGY=sheet`,
  because a whole-outfit sheet has no single category to be sent as. Reckon on
  ~40s a pass at 30 timesteps on an RTX 3090.

It also defaults to `FASHN_LOCAL_SEGMENTATION_FREE=false`, unlike the server
itself. Left on, whatever you are wearing in the photo is never masked out, and a
garment that covers less than the one it replaces — shorts over trousers — comes
back with the trouser legs still showing. A closet cannot know in advance which
case a swap is, so it masks.

> That server has no authentication of any kind. Anything that can reach it can
> use it, and it will be receiving photographs of you.

**`chatgpt` sends `input_fidelity=high`**, which exists to hold faces and logos
through an edit — the thing that otherwise goes wrong.

### ComfyUI workflows

ComfyUI has no "run workflow X" call: `/prompt` wants the whole graph in the
request. The workflows it stores are in *UI* format, which `/prompt` rejects
(`Node ID '#N' has no class_type`), and there is no converter in core ComfyUI.
So the graphs live here instead:

1. Export from ComfyUI with **Save (API Format)**, not the plain Save.
2. Drop the file in `data/workflows/tryon/`. Its filename becomes the provider
   key: `idm-vton.json` → `comfyui:idm-vton`.
3. Wire `__DIGICLOSET_PERSON__` and `__DIGICLOSET_GARMENT__` into its two image
   loader nodes. `__DIGICLOSET_PROMPT__` and `__DIGICLOSET_SEED__` are optional.
4. Set `COMFYUI_URL`.

Each file is its own entry in the chain, so several can be ordered and fall
through to one another, and `?provider=comfyui:catvton` forces one. The default
priority ends in `comfyui:*`, which expands to every workflow found, so adding
one needs no config change.

A workflow that is missing the two required tokens — which is what a UI-format
export looks like — is reported unavailable **at startup, by name**, rather than
failing with a 400 on every render.

> ComfyUI ships with no authentication of any kind. Anything that can reach that
> host can queue work on it and read its outputs, and it will be receiving
> photographs of you.

### Two ways to wear it

`TRYON_STRATEGY=sheet` (the default) composes the whole outfit onto one flat-lay
sheet and does a single pass, so your face is re-rendered once.
`TRYON_STRATEGY=layered` runs one pass per garment, innermost first — better
per-garment detail, but every pass re-renders you and it costs four times as
much. Both results are cached separately, so you can generate one of each and
compare on your own photos.

Same seed plus same outfit gives the same picture, which is what makes that
comparison meaningful. **Try again** increments the seed and keeps both.

### The background is not the model's business

A try-on changes the clothes and nothing else, and that is enforced here rather
than asked of the model — no provider's mask parameter is trustworthy for it
(OpenAI documents theirs as followed loosely, and a ComfyUI graph does whatever
it was wired to do). Two layers:

- Only a crop around your body is ever sent, and it is pasted back into the
  original frame, so every pixel outside it is the original photograph's.
- Inside the crop the result is composited through your own silhouette, dilated
  a little so a coat may legitimately be wider than the tee it replaced.

If you tick **Remove the background** when uploading a photo, the person is put
on plain white instead, and the try-on keeps that.

The trade-off worth knowing: a garment dramatically wider than your silhouette
can clip at the dilation boundary (`TRYON_MASK_DILATE`), and a provider that
moves your pose would ghost, since the silhouette describes where you were.

### What cannot be promised

Whether it looks like *your* shirt is not something software can score, and no
metric worth the code would tell you. What the app does instead is make results
**reproducible and comparable**: provider, strategy, seed and prompt are recorded
with every render, so a good one can be reproduced and two settings can be put
side by side. Then you look.

---

## Migrating to another host

This is a first-class feature, not an afterthought. Every piece of mutable
state — photos, database, backups, ComfyUI workflows — lives under `./data`, and
every path stored in the database is relative to it, so the tree is
location-independent.

Schema upgrades happen on boot: the app applies any migration newer than the
database's recorded version, in order, before serving. Data is preserved in
place, and re-running is a no-op. It is forward-only, though — an older image
will not start against an upgraded database — so **take a backup before
upgrading**, with `digicloset backup` or the archive method below.

**The simple way**, when you can stop the app:

```bash
docker compose down
rsync -a data/ newhost:/srv/digicloset/data/
# on the new host: copy .env too, then
docker compose up -d
```

**The archive way**, which also works while the app is running:

```bash
docker compose exec app digicloset backup --out /data/backups
# -> data/backups/digicloset-<timestamp>.tar.gz

# on the new host, into an empty ./data:
cp digicloset-<timestamp>.tar.gz data/
docker compose run --rm app digicloset restore /data/digicloset-<timestamp>.tar.gz
docker compose run --rm app digicloset verify
docker compose up -d
```

The archive contains a consistent database snapshot (`VACUUM INTO`, because a
plain copy of a live WAL database can be torn and the tear is invisible until
you restore it), the photo tree, and a manifest with a SHA-256 for every file.
`restore` refuses to overwrite a non-empty closet without `--force`, and refuses
an archive written by a newer schema than the running build.

`verify` checks that every file the database references exists and reports files
on disk that no row points at.

If you have no shell on the box, set `ADMIN_TOKEN` and use
`POST /api/admin/backup` then `GET /api/admin/backup/{name}` with an
`X-Admin-Token` header. Those endpoints return 404 while the token is unset.

> `data/` is gitignored — it holds your photographs and your database. Move a
> closet with the steps above, never through git.

---

## Commands

```bash
make install       # create ./.venv (repo root, not backend/) and sync deps
make test          # pytest -- no ML model needed, a fake provider stands in
make test-frontend # vitest, in the node:20 image
make e2e           # Playwright, against a running container
make lint / fmt    # ruff
make build         # docker compose build
make up / down     # docker compose
make run           # the API locally against ./data
make dev-frontend  # vite dev server on :5173
```

Inside the container:

```bash
docker compose exec app digicloset backup [--out DIR]
docker compose exec app digicloset restore ARCHIVE [--force]
docker compose exec app digicloset verify
docker compose exec app digicloset create-user EMAIL
docker compose exec app digicloset housekeeping
```

---

## Development

### The Python side

```bash
make install     # -> ./.venv at the REPO ROOT, not backend/
make run         # uvicorn --reload against ./data, on DIGICLOSET_PORT
```

The virtualenv deliberately lives one level above the Python project:
`UV_PROJECT_ENVIRONMENT=../.venv` in the Makefile puts it at `./.venv`, where
`uv` would otherwise create `backend/.venv`. Run `uv` by hand from `backend/`
without that variable and you will silently get a second, stray environment.

`make install` syncs the `dev` and `cv` extras but not `ml`: `rembg` and
`onnxruntime` are heavy, and the test suite substitutes a fake
background-removal provider anyway, so neither the packages nor the model
weights are needed to work on the app. Only the Docker image installs
`--extra ml`, and only it bakes the weights.

### The frontend

**Node must be 18+; Vite 6 refuses anything older.** On a host whose system
node predates that, every frontend command has to go through the build image —
which is what these targets already do, so they work either way:

```bash
make dev-frontend   # vite on :5173, /api proxied to the running container
make test-frontend  # vitest
docker run --rm -v "$(pwd)/frontend:/app" -w /app node:20-alpine npx tsc -b
```

`make dev-frontend` mounts the whole repo rather than just `frontend/`, because
`vite.config.ts` reads the repo-root `.env` one level up to learn which port to
proxy `/api` to. Start the API first (`make up`, or `make run`), then the dev
server: hot reload for the SPA, real API behind it, and the session cookie
behaves the same as in production because both are same-origin through the
proxy.

### Building

```bash
make build          # docker compose build
```

Two stages. The first builds the SPA with `npm ci && npm run build`; the second
is the Python runtime, and copies `dist/` into `src/digicloset/static/` so
FastAPI serves the app and `/api` from one origin.

The image is ~2.1GB, most of it model weights baked in at build time so the
container needs no network at runtime and a cold start is not a download. Two
things about that bake are load-bearing and easy to undo by accident:

- `/models` is **read-only at runtime** (compose overrides the uid), so a model
  that is not baked can never fetch itself later. Adding one means editing the
  Dockerfile, not the config.
- Weights are written mode 600 by pooch during a root build, so the Dockerfile
  re-opens them with `chmod -R a+rX`. Without it the runtime uid cannot read
  them and every cutout fails with an opaque onnxruntime "system error number
  13". `/cache` gets the same treatment, after the rembg import, or numba
  raises at import and rembg drops off the provider list — check
  `/api/health` for `providers` when cutouts stop working.

> `docker compose up -d --build` prints the container lines even when the image
> build failed, leaving the previous image running. Grep the output for
> `ERROR`, not just the last line.

---

## Tests

Three layers, cheapest first. Nothing here needs a model or an API key.

```bash
make test           # pytest        ~180 tests, ~25s
make test-frontend  # vitest         ~70 tests, ~2s
make e2e            # Playwright       3 specs, ~9s (needs `make up` first)
```

**`make test` — the API.** Runs against `./.venv` with a fake
background-removal provider swapped in after startup, so the whole pipeline is
exercised end to end without a 977MB download or seconds of inference per test.
Each test gets its own `tmp_path` data directory. A test asserts that no stored
path begins with `/`, which is what keeps the data tree copyable between hosts.

**`make test-frontend` — the client's own logic.** Runs in the `node:20` image
because the frontend toolchain will not run on an older system node. No server,
no browser: it covers the upload queue's retry and idempotency, the triage
decision path, and the closet and outfit edit forms — the code that has
historically broken, and that a browser test can only reach by paying for a
real upload and cutout first.

**`make e2e` — the real thing in a real browser.** Phone-shaped (iPhone 13,
WebKit) and deliberately in a **non-secure context**, because that is the
actual deployment: plain HTTP on a LAN address, where a handful of web APIs
that exist on `localhost` are simply `undefined`. The suite deletes
`Crypto.prototype.randomUUID` to reproduce it — that bug made "choose photos"
do nothing at all, with no error.

It runs `workers: 1` on purpose. Every spec's cutouts queue behind the same
single server worker, so parallel browsers buy no speed and only make
interactions flaky.

### Choosing a model for the browser suite

`make e2e` recreates the app container with a chosen provider first:

```bash
make e2e                            # u2net   -- the default, ~9s
make e2e E2E_BG_PROVIDER=bria       # bria    -- the production path, ~60s
make e2e E2E_TIMEOUT_MS=600000      # raise the ceiling for a slow host
```

The specs assert flow, not cutout quality, and u2net's ~0.2s a photo against
bria's ~10s is the difference between a suite that can grow and one that
cannot. Run it against `bria` before trusting a change to the imaging pipeline.

Two consequences. The container is left running whichever provider the last run
chose, so `docker compose up -d` afterwards to put your `.env` one back. And
waits that depend on a cutout read `E2E_TIMEOUT_MS` (default five minutes)
rather than a figure computed from the current number of specs — that
arithmetic goes stale the moment a spec is added.

---

## Layout

```
backend/src/digicloset/
  main.py          app factory; serves /api and the built SPA on one origin
  db.py            SQLite (WAL) + plain SQL migrations
  storage.py       the only module that joins paths against DATA_DIR
  auth.py          argon2 + server-side sessions
  backup.py        backup / restore / verify
  imaging/
    bg_removal.py  provider contract + fallback chain
    ingest.py      HEIC, EXIF, thumbnails, dominant colour
    pipeline.py    the per-item processing job
    person.py      segmenting a photo of the wearer (body box + mask)
    compose.py     flat-lay layout (also served at /api/layout-rules)
    tryon.py       try-on provider contract + fallback chain
  tryon_service.py signature, strategies, and the background composite
backend/tests/     pytest; conftest.py holds the fake provider and fixtures
frontend/src/      React + Vite, mobile-first
  **/__tests__/    vitest, colocated with what they cover
e2e/               Playwright: its own package.json, not part of frontend/
```

Two conventions worth knowing before changing anything:

- **Stored paths are relative to `DATA_DIR`, always.** That single rule is what
  makes the data tree copyable between hosts. `storage.py` is the only place
  allowed to join against the root.
- **Ids are server-generated UUID4 and double as directory names.** A
  client-supplied string must never become a path segment; the client's
  `upload_key` is only ever a bound query parameter.

---

## Notes and limits

- SQLite, deliberately: a second database service would break the
  "copy one directory" migration story, and a personal wardrobe does not need
  more.
- No service worker. The app is installable to the home screen and runs
  fullscreen, but does not work offline.
- Virtual try-on needs an API key or a ComfyUI box; there is no local model, so
  a default install has the feature switched off and says so.
- A try-on is rendered at `MAX_IMAGE_DIM` (2048 by default), not at your photo's
  full resolution. Every provider downscales anyway, and the cap bounds memory.
- Uploads are unlimited by default (`MAX_UPLOAD_MB=0`) so originals stay
  pristine. If you put a reverse proxy in front, raise its body-size limit too,
  or it will reject phone photos before they reach the app.
