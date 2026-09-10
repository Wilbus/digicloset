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

**Flat lay** stacks the slots head to toe on white. **On me** composites the
garments onto a photo of you.

The on-body path is deterministic compositing, not a generative model: you mark
a handful of body points once per photo (top of head, shoulders, waist, hips,
ankles) and garments are fitted to them. It needs no GPU and works immediately.
Fit multipliers are calibrated for flat-laid garment photos — a tee with its
sleeves spread is about twice your shoulder width — and each item has a
size/position nudge for when a particular garment sits wrong.

A generative try-on (IDM-VTON on a ComfyUI box, say) can be added as a
`TryOnProvider` alongside the built-in one; the interface is in
[`imaging/tryon.py`](backend/src/digicloset/imaging/tryon.py).

---

## Migrating to another host

This is a first-class feature, not an afterthought. Every piece of mutable
state — photos, database, backups — lives under `./data`, and every path stored
in the database is relative to it, so the tree is location-independent.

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
make install     # create ./.venv (repo root, not backend/) and sync deps
make test        # pytest, no ML model needed -- a fake provider stands in
make e2e         # Playwright browser tests against a running container
make lint        # ruff
make up / down   # docker compose
make run         # run the API locally against ./data
```

`make e2e` deliberately runs phone-shaped and in a non-secure context, because
that is the real deployment: served over plain HTTP on a LAN address, where
some web APIs available on `localhost` simply do not exist.

Inside the container:

```bash
docker compose exec app digicloset backup [--out DIR]
docker compose exec app digicloset restore ARCHIVE [--force]
docker compose exec app digicloset verify
docker compose exec app digicloset create-user EMAIL
docker compose exec app digicloset housekeeping
```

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
    compose.py     flat-lay layout (also served at /api/layout-rules)
    tryon.py       anchor-based on-body compositing
frontend/src/      React + Vite, mobile-first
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
- Body anchors are placed by hand. Pose estimation would prefill them, at the
  cost of a large dependency, for a job that takes about fifteen seconds once
  per photo.
- Uploads are unlimited by default (`MAX_UPLOAD_MB=0`) so originals stay
  pristine. If you put a reverse proxy in front, raise its body-size limit too,
  or it will reject phone photos before they reach the app.
