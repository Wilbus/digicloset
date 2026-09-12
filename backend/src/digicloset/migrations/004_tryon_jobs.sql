-- Generative try-on runs as a job, not a request.
--
-- Every provider is a network call of ten seconds to a minute -- too long for a
-- phone to hold a request open, and long enough that a backgrounded browser
-- would lose it. So: queue, poll, and cache the result against the outfit.
--
-- Keyed by signature rather than an id of its own. The signature is derived
-- from everything the picture is made of, which makes duplicate suppression a
-- primary key conflict instead of a lock, and makes a cache hit a file that is
-- simply already there.
CREATE TABLE tryon_jobs (
    signature       TEXT PRIMARY KEY,
    user_id         TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    outfit_id       TEXT NOT NULL REFERENCES outfits(id) ON DELETE CASCADE,
    person_photo_id TEXT NOT NULL,
    strategy        TEXT NOT NULL CHECK (strategy IN ('sheet','layered')),
    seed            INTEGER NOT NULL,

    -- The chain as it stood when this was requested (or the forced provider),
    -- so adding an API key correctly invalidates everything cached before it.
    requested       TEXT NOT NULL,
    -- The registry key that actually produced the picture.
    provider        TEXT,
    prompt          TEXT,

    status          TEXT NOT NULL CHECK (status IN ('queued','running','done','failed')),
    -- Relative to DATA_DIR, like every other stored path.
    result_path     TEXT,
    -- Categories the winning provider could not wear.
    skipped_json    TEXT,
    error           TEXT,
    attempts        INTEGER NOT NULL DEFAULT 0,

    created_at      TEXT NOT NULL,
    started_at      TEXT,
    finished_at     TEXT
);
CREATE INDEX idx_tryon_jobs_outfit ON tryon_jobs(outfit_id, created_at);
