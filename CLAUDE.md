# CLAUDE.md

Guidance for working in this repository.

## Commands

```bash
make install     # create ./.venv at the REPO ROOT (not backend/) and sync deps
make test        # pytest against that venv; uses a fake bg provider, no model needed
make lint / fmt  # ruff
make up / down   # docker compose (creates ./data as the host user first)
```

The virtualenv lives at `./.venv`, one level above the Python project in
`backend/`. `UV_PROJECT_ENVIRONMENT=../.venv` in the Makefile does that; `uv`
would otherwise create `backend/.venv`.

Frontend typecheck (local node is too old, so use the build image):

```bash
docker run --rm -v "$(pwd)/frontend:/app" -w /app node:20-alpine npx tsc -b
```

`make e2e` runs Playwright against a running container (`make up` first).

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

Three rules the code depends on. Breaking any of them fails quietly, months
later, rather than at the point of the mistake.

1. **Stored paths are relative to `DATA_DIR`.** `storage.py` is the only module
   permitted to join against the root. This is what makes the data tree
   copyable to another host, which is a stated product requirement. A test
   asserts no stored path starts with `/`.
2. **Ids that become path segments are server-generated UUID4.** The client's
   `upload_key` is client-supplied and must only ever be a bound query
   parameter, never a filesystem component.
3. **`name_source='user'` is permanent.** Background removal finishes *after*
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

Layout constants live in `imaging/compose.py` and are served at
`/api/layout-rules` along with the category list. The SPA drives its tabs,
triage buttons and previews from that endpoint, so client and server geometry
cannot drift. Previews are rendered server-side only, for the same reason.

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

Docker here is the snap build, which cannot bind-mount paths outside `$HOME`.
Mount from inside the repo, not `/tmp` -- a mount it cannot satisfy attaches
an empty directory instead of failing.

`docker compose up -d --build` prints the container lines even when the image
build failed, leaving the previous image running. Check for `ERROR` in the
build output, not just the last line.
