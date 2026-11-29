-- Headcounter database schema (plain PostgreSQL 14+, no extensions needed,
-- so it installs the same way on Windows and Linux). Safe to run more than once.

-- One row per wedding / function.
CREATE TABLE IF NOT EXISTS events (
    id              SERIAL PRIMARY KEY,
    slug            TEXT NOT NULL UNIQUE,
    name            TEXT NOT NULL,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at        TIMESTAMPTZ,
    -- Last person number handed out (P-0001 ...). Updated in the same
    -- transaction that creates the person, so it survives power cuts.
    next_person_seq INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS cameras (
    event_id  INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    id        TEXT NOT NULL,
    name      TEXT NOT NULL DEFAULT '',
    role      TEXT NOT NULL CHECK (role IN ('gate', 'roaming')),
    PRIMARY KEY (event_id, id)
);

-- One row per unique guest. No names or contact details are stored.
CREATE TABLE IF NOT EXISTS persons (
    event_id      INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    id            TEXT NOT NULL,                 -- e.g. P-0001
    first_seen    TIMESTAMPTZ NOT NULL,
    last_seen     TIMESTAMPTZ NOT NULL,
    first_camera  TEXT NOT NULL,
    merged_into   TEXT,                          -- set when found to be a duplicate
    PRIMARY KEY (event_id, id)
);
CREATE INDEX IF NOT EXISTS persons_last_seen_idx ON persons (last_seen);

-- Face (ArcFace) and outfit (OSNet) vectors used to recognise returning guests.
CREATE TABLE IF NOT EXISTS embeddings (
    id          BIGSERIAL PRIMARY KEY,
    event_id    INTEGER NOT NULL,
    person_id   TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('face', 'outfit')),
    embedding   REAL[] NOT NULL,                -- 512 numbers; matching runs in memory
    camera_id   TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (event_id, person_id) REFERENCES persons(event_id, id) ON DELETE CASCADE ON UPDATE CASCADE
);
CREATE INDEX IF NOT EXISTS embeddings_person_idx ON embeddings (event_id, person_id);

-- Where and when each guest was seen (throttled: one row per person/camera/zone
-- every SIGHTING_INTERVAL_SECONDS). zone is e.g. 'buffet'.
CREATE TABLE IF NOT EXISTS sightings (
    id          BIGSERIAL PRIMARY KEY,
    event_id    INTEGER NOT NULL,
    person_id   TEXT NOT NULL,
    camera_id   TEXT NOT NULL,
    zone        TEXT,
    seen_at     TIMESTAMPTZ NOT NULL,
    FOREIGN KEY (event_id, person_id) REFERENCES persons(event_id, id) ON DELETE CASCADE ON UPDATE CASCADE
);
CREATE INDEX IF NOT EXISTS sightings_event_time_idx ON sightings (event_id, seen_at);
CREATE INDEX IF NOT EXISTS sightings_zone_idx ON sightings (event_id, zone) WHERE zone IS NOT NULL;

-- Best photo of each guest from each camera (one file per camera).
CREATE TABLE IF NOT EXISTS photos (
    event_id    INTEGER NOT NULL,
    person_id   TEXT NOT NULL,
    camera_id   TEXT NOT NULL,
    path        TEXT NOT NULL,
    score       REAL NOT NULL,
    width       INTEGER NOT NULL DEFAULT 0,
    height      INTEGER NOT NULL DEFAULT 0,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (event_id, person_id, camera_id),
    FOREIGN KEY (event_id, person_id) REFERENCES persons(event_id, id) ON DELETE CASCADE ON UPDATE CASCADE
);

-- Every in/out crossing of a gate line.
CREATE TABLE IF NOT EXISTS crossings (
    id          BIGSERIAL PRIMARY KEY,
    event_id    INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    camera_id   TEXT NOT NULL,
    person_id   TEXT,
    direction   TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    at          TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS crossings_event_idx ON crossings (event_id, at);

-- Count snapshots every CHECKPOINT_SECONDS: a time series for charts, and
-- the restore point after a crash or power cut.
CREATE TABLE IF NOT EXISTS counts (
    id             BIGSERIAL PRIMARY KEY,
    event_id       INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    inside         INTEGER NOT NULL,
    total_in       INTEGER NOT NULL,
    total_out      INTEGER NOT NULL,
    unique_guests  INTEGER NOT NULL,
    detail         JSONB              -- camera status etc. for the dashboard
);
ALTER TABLE counts ADD COLUMN IF NOT EXISTS detail JSONB;
CREATE INDEX IF NOT EXISTS counts_event_time_idx ON counts (event_id, at DESC);

-- Activity feed history (Detection Logs page): camera connections, new
-- tracks, guest matches, zone entries. track_id is the camera-local
-- tracker number; person_id is the guest ID, only when re-ID decided one.
CREATE TABLE IF NOT EXISTS detection_events (
    id          BIGSERIAL PRIMARY KEY,
    event_id    INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    at          TIMESTAMPTZ NOT NULL,
    camera_id   TEXT NOT NULL,
    type        TEXT NOT NULL,
    track_id    INTEGER,
    person_id   TEXT,
    confidence  REAL,
    message     TEXT NOT NULL,
    extra       JSONB
);
CREATE INDEX IF NOT EXISTS detection_events_event_time_idx ON detection_events (event_id, at DESC);
CREATE INDEX IF NOT EXISTS detection_events_at_idx ON detection_events (at);
