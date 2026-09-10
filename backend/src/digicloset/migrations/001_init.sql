-- Initial DigiCloset schema.
--
-- All ids are server-generated UUID4 text (see storage.new_id) and double as
-- on-disk directory names. All *_path columns hold paths RELATIVE to DATA_DIR
-- so the whole tree can be copied to another host.

CREATE TABLE users (
    id            TEXT PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE sessions (
    id         TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    user_agent TEXT
);
CREATE INDEX idx_sessions_user    ON sessions(user_id);
CREATE INDEX idx_sessions_expires ON sessions(expires_at);

CREATE TABLE items (
    id           TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,

    -- Client-generated, for upload retry idempotency. Only ever used as a bound
    -- query parameter -- never as a path segment.
    upload_key   TEXT,

    -- A draft is a file that has landed before the user has chosen a slot.
    -- Nothing may leave draft without both a category and a name.
    status       TEXT NOT NULL DEFAULT 'draft'
                 CHECK (status IN ('draft','processing','ready','failed')),
    category     TEXT CHECK (category IN ('top','bottom','shoes','hat')),
    name         TEXT,
    name_source  TEXT NOT NULL DEFAULT 'auto'
                 CHECK (name_source IN ('auto','user')),

    brand        TEXT,
    color        TEXT,
    dominant_hex TEXT,
    notes        TEXT,

    original_path TEXT,
    cutout_path   TEXT,
    white_path    TEXT,
    thumb_path    TEXT,

    bg_method        TEXT,
    error            TEXT,
    content_bbox_json TEXT,
    width            INTEGER,
    height           INTEGER,

    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,

    -- Nothing may leave draft without both a slot and a name.
    CHECK (status = 'draft' OR (category IS NOT NULL AND name IS NOT NULL))
);
CREATE UNIQUE INDEX idx_items_upload_key ON items(user_id, upload_key)
    WHERE upload_key IS NOT NULL;
CREATE INDEX idx_items_user_category ON items(user_id, category);
CREATE INDEX idx_items_user_status   ON items(user_id, status);
CREATE INDEX idx_items_created       ON items(user_id, created_at);

CREATE TABLE person_photos (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    image_path  TEXT NOT NULL,
    -- Anchor points normalised 0..1 against the photo, so re-encoding or
    -- resizing the image never invalidates them.
    anchors_json TEXT,
    is_default  INTEGER NOT NULL DEFAULT 0,
    width       INTEGER,
    height      INTEGER,
    created_at  TEXT NOT NULL
);
CREATE INDEX idx_persons_user ON person_photos(user_id);

CREATE TABLE outfits (
    id              TEXT PRIMARY KEY,
    user_id         TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name            TEXT NOT NULL,
    person_photo_id TEXT REFERENCES person_photos(id) ON DELETE SET NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX idx_outfits_user ON outfits(user_id);

CREATE TABLE outfit_items (
    outfit_id TEXT NOT NULL REFERENCES outfits(id) ON DELETE CASCADE,
    item_id   TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    z_index   INTEGER,
    -- NULL transform means "use the automatic layout for this category".
    x         REAL,
    y         REAL,
    scale     REAL,
    rotation  REAL,
    PRIMARY KEY (outfit_id, item_id)
);
