-- Headcounter database schema (plain PostgreSQL 14+, no extensions needed,
-- so it installs the same way on Windows and Linux). Safe to run more than once.

-- One row per wedding / function.
CREATE TABLE IF NOT EXISTS events (
    id              SERIAL PRIMARY KEY,
    slug            TEXT NOT NULL UNIQUE,
    name            TEXT NOT NULL,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at        TIMESTAMPTZ,
    -- Last person number handed out (000001 ...). Updated in the same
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

-- One row per confirmed unique guest. Anonymous: no names, contact details
-- or face data. id is the 6-digit folder number (000001), unique per event.
CREATE TABLE IF NOT EXISTS persons (
    event_id      INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    id            TEXT NOT NULL,                 -- e.g. 000001
    first_seen    TIMESTAMPTZ NOT NULL,
    last_seen     TIMESTAMPTZ NOT NULL,
    first_camera  TEXT NOT NULL,
    merged_into   TEXT,                          -- set when found to be a duplicate
    PRIMARY KEY (event_id, id)
);
CREATE INDEX IF NOT EXISTS persons_last_seen_idx ON persons (last_seen);

-- Body-appearance vectors (OSNet, or colour histograms) used to recognise
-- returning guests. kind is always 'outfit' now; old face vectors are deleted
-- below because face recognition is no longer used.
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


-- ---------------------------------------------------------------------------
-- Unique-person upgrade (safe to run on an existing database).
-- ---------------------------------------------------------------------------

-- Old person IDs P-0001 become 000001 (photos, sightings and embeddings
-- follow through ON UPDATE CASCADE).
UPDATE crossings SET person_id = lpad(substring(person_id from 3), 6, '0') WHERE person_id ~ '^P-[0-9]+$';
UPDATE detection_events SET person_id = lpad(substring(person_id from 3), 6, '0') WHERE person_id ~ '^P-[0-9]+$';
UPDATE persons SET merged_into = lpad(substring(merged_into from 3), 6, '0') WHERE merged_into ~ '^P-[0-9]+$';
UPDATE persons SET id = lpad(substring(id from 3), 6, '0') WHERE id ~ '^P-[0-9]+$';

-- No face recognition: remove stored face vectors.
DELETE FROM embeddings WHERE kind = 'face';

-- Which matcher made each vector (osnet / color): they can't be compared.
ALTER TABLE embeddings ADD COLUMN IF NOT EXISTS model TEXT;

ALTER TABLE persons ADD COLUMN IF NOT EXISTS seq INTEGER;
UPDATE persons SET seq = id::integer WHERE seq IS NULL AND id ~ '^[0-9]+$';
-- inside / exited / unknown, from confirmed entry and exit crossings.
ALTER TABLE persons ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'unknown';
ALTER TABLE persons ADD COLUMN IF NOT EXISTS entries INTEGER NOT NULL DEFAULT 0;
ALTER TABLE persons ADD COLUMN IF NOT EXISTS exits INTEGER NOT NULL DEFAULT 0;
DO $$ BEGIN
  ALTER TABLE persons ADD CONSTRAINT persons_status_check CHECK (status IN ('inside', 'exited', 'unknown'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
-- One number per person per event, never reused: duplicate protection.
CREATE UNIQUE INDEX IF NOT EXISTS persons_event_seq_key ON persons (event_id, seq);

-- One row per camera-local track (ByteTrack ID). session separates processor
-- runs, because track numbers start again after a restart. A track is linked
-- to at most one person: one track can never create two guests.
CREATE TABLE IF NOT EXISTS camera_tracks (
    id          BIGSERIAL PRIMARY KEY,
    event_id    INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    camera_id   TEXT NOT NULL,
    session     TEXT NOT NULL,
    track_id    INTEGER NOT NULL,
    person_id   TEXT,
    status      TEXT NOT NULL CHECK (status IN ('matched', 'new', 'uncertain', 'unconfirmed', 'dismissed')),
    similarity  REAL,
    first_seen  TIMESTAMPTZ NOT NULL,
    last_seen   TIMESTAMPTZ NOT NULL,
    frames      INTEGER NOT NULL DEFAULT 0,
    -- person_id is cleared by the app when a person is deleted or merged.
    UNIQUE (event_id, camera_id, session, track_id)
);
CREATE INDEX IF NOT EXISTS camera_tracks_person_idx ON camera_tracks (event_id, person_id);

-- Every identity decision for a track (audit trail), and the review queue:
-- status 'pending' = the system wasn't sure whether this is a known guest,
-- so it was NOT counted until someone reviews it.
CREATE TABLE IF NOT EXISTS identity_matches (
    id                BIGSERIAL PRIMARY KEY,
    event_id          INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    track_ref         BIGINT REFERENCES camera_tracks(id) ON DELETE SET NULL,
    camera_id         TEXT NOT NULL,
    track_id          INTEGER NOT NULL,
    decision          TEXT NOT NULL CHECK (decision IN ('matched', 'new', 'uncertain')),
    method            TEXT,
    candidate_person  TEXT,
    similarity        REAL,
    second_similarity REAL,
    status            TEXT NOT NULL CHECK (status IN ('auto', 'pending', 'accepted', 'new_person', 'dismissed')),
    resolved_person   TEXT,
    embedding         REAL[],
    photo_path        TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at       TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS identity_matches_pending_idx ON identity_matches (event_id, status) WHERE status = 'pending';

-- Crossings: only 'confirmed' ones count as entries/exits. 'ignored' = a
-- repeat within the debounce time; 'unresolved' = a track that crossed but
-- was never confirmed as a person.
ALTER TABLE crossings ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'confirmed';
ALTER TABLE crossings ADD COLUMN IF NOT EXISTS track_ref BIGINT REFERENCES camera_tracks(id) ON DELETE SET NULL;
DO $$ BEGIN
  ALTER TABLE crossings ADD CONSTRAINT crossings_status_check CHECK (status IN ('confirmed', 'ignored', 'unresolved'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
