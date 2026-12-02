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


-- ---------------------------------------------------------------------------
-- Events, website camera setup and GUEST_001 IDs (safe to run again).
-- ---------------------------------------------------------------------------

-- Events are created on the website (name + host). Several events can run at
-- the same time (one per banquet hall): the camera processor follows every
-- running event (see "Banquets" at the end).
ALTER TABLE events ADD COLUMN IF NOT EXISTS host TEXT NOT NULL DEFAULT '';
ALTER TABLE events ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'stopped';
ALTER TABLE events ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now();
-- The website sends a random request id with "Create event": a double click
-- or a network retry returns the same event instead of making a second one.
ALTER TABLE events ADD COLUMN IF NOT EXISTS request_id TEXT;
-- Bumped on every camera change, so the processor reloads its cameras.
ALTER TABLE events ADD COLUMN IF NOT EXISTS cameras_version INTEGER NOT NULL DEFAULT 0;
DO $$ BEGIN
  ALTER TABLE events ADD CONSTRAINT events_status_check CHECK (status IN ('setup', 'running', 'stopped'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
CREATE UNIQUE INDEX IF NOT EXISTS events_request_id_key ON events (request_id) WHERE request_id IS NOT NULL;

-- Cameras are stored per event, with their link (passwords stay on this
-- computer and are never returned to the browser), role and entry line.
ALTER TABLE cameras ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT '';
ALTER TABLE cameras ADD COLUMN IF NOT EXISTS location TEXT NOT NULL DEFAULT '';
ALTER TABLE cameras ADD COLUMN IF NOT EXISTS line JSONB;
ALTER TABLE cameras ADD COLUMN IF NOT EXISTS in_side TEXT NOT NULL DEFAULT 'right';
ALTER TABLE cameras ADD COLUMN IF NOT EXISTS zones JSONB NOT NULL DEFAULT '{}';
ALTER TABLE cameras ADD COLUMN IF NOT EXISTS enabled BOOLEAN NOT NULL DEFAULT true;
ALTER TABLE cameras ADD COLUMN IF NOT EXISTS detection BOOLEAN NOT NULL DEFAULT true;
ALTER TABLE cameras ADD COLUMN IF NOT EXISTS detection_fps REAL;
ALTER TABLE cameras ADD COLUMN IF NOT EXISTS loop BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE cameras ADD COLUMN IF NOT EXISTS realtime BOOLEAN NOT NULL DEFAULT true;
ALTER TABLE cameras ADD COLUMN IF NOT EXISTS position INTEGER NOT NULL DEFAULT 0;
ALTER TABLE cameras ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now();
-- Roles: entry, exit or monitoring (exactly one). Old gate -> entry,
-- roaming -> monitoring.
ALTER TABLE cameras DROP CONSTRAINT IF EXISTS cameras_role_check;
UPDATE cameras SET role = 'entry' WHERE role = 'gate';
UPDATE cameras SET role = 'monitoring' WHERE role = 'roaming';
DO $$ BEGIN
  ALTER TABLE cameras ADD CONSTRAINT cameras_role_check2 CHECK (role IN ('entry', 'exit', 'monitoring'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- Guest IDs 000001 become GUEST_001 (photos, sightings and embeddings follow
-- through ON UPDATE CASCADE; the People folders are renamed on start).
UPDATE crossings SET person_id = 'GUEST_' || lpad(ltrim(person_id, '0'), 3, '0') WHERE person_id ~ '^[0-9]{6}$';
UPDATE detection_events SET person_id = 'GUEST_' || lpad(ltrim(person_id, '0'), 3, '0') WHERE person_id ~ '^[0-9]{6}$';
UPDATE camera_tracks SET person_id = 'GUEST_' || lpad(ltrim(person_id, '0'), 3, '0') WHERE person_id ~ '^[0-9]{6}$';
UPDATE identity_matches SET candidate_person = 'GUEST_' || lpad(ltrim(candidate_person, '0'), 3, '0') WHERE candidate_person ~ '^[0-9]{6}$';
UPDATE identity_matches SET resolved_person = 'GUEST_' || lpad(ltrim(resolved_person, '0'), 3, '0') WHERE resolved_person ~ '^[0-9]{6}$';
UPDATE persons SET merged_into = 'GUEST_' || lpad(ltrim(merged_into, '0'), 3, '0') WHERE merged_into ~ '^[0-9]{6}$';
UPDATE persons SET id = 'GUEST_' || lpad(ltrim(id, '0'), 3, '0') WHERE id ~ '^[0-9]{6}$';

-- Attendance ledger: one row per real crossing. The key makes processing the
-- same crossing twice (a retry, a restart mid-write) a no-op.
ALTER TABLE crossings ADD COLUMN IF NOT EXISTS dedupe_key TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS crossings_dedupe_key ON crossings (event_id, dedupe_key) WHERE dedupe_key IS NOT NULL;

-- Identity states shown on the website: confirmed guests, unresolved
-- observations (review queue) and rejected ones ("not a person").
ALTER TABLE identity_matches ADD COLUMN IF NOT EXISTS observation_key TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS identity_matches_observation_key ON identity_matches (event_id, observation_key) WHERE observation_key IS NOT NULL;

-- Several snapshots per guest per camera (GUEST_001_hall.jpg, GUEST_001_hall_2.jpg ...).
-- Existing photos become snapshot 1; nothing is deleted.
ALTER TABLE photos ADD COLUMN IF NOT EXISTS slot INTEGER NOT NULL DEFAULT 1;
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_index i
        JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
        WHERE i.indrelid = 'photos'::regclass AND i.indisprimary AND a.attname = 'slot'
    ) THEN
        ALTER TABLE photos DROP CONSTRAINT IF EXISTS photos_pkey;
        ALTER TABLE photos ADD PRIMARY KEY (event_id, person_id, camera_id, slot);
    END IF;
END $$;


-- ---------------------------------------------------------------------------
-- Permanent Camera Setup, event details and event-scoped People profiles
-- (safe to run again; only adds tables, columns and indexes).
-- ---------------------------------------------------------------------------

-- The venue's physical cameras, configured once. Creating an event copies the
-- enabled ones into that event's own `cameras` rows (the event's snapshot), so
-- editing or removing a camera here never changes an existing or running event.
CREATE TABLE IF NOT EXISTS saved_cameras (
    id             TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    location       TEXT NOT NULL DEFAULT '',          -- zone name, e.g. HALL
    role           TEXT NOT NULL DEFAULT 'monitoring' CHECK (role IN ('entry', 'exit', 'monitoring')),
    source         TEXT NOT NULL,                     -- RTSP link (password never leaves the server)
    line           JSONB,
    in_side        TEXT NOT NULL DEFAULT 'right',
    zones          JSONB NOT NULL DEFAULT '{}',
    enabled        BOOLEAN NOT NULL DEFAULT true,
    detection      BOOLEAN NOT NULL DEFAULT true,
    detection_fps  REAL,
    position       INTEGER NOT NULL DEFAULT 0,
    last_test_ok   BOOLEAN,
    last_test_at   TIMESTAMPTZ,
    last_test_error TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Small key/value store for one-off app state (e.g. the one-time import of an
-- event's cameras into Camera Setup).
CREATE TABLE IF NOT EXISTS app_settings (
    key    TEXT PRIMARY KEY,
    value  JSONB NOT NULL
);

-- Which permanent camera an event camera was copied from (NULL: added to the
-- event directly, or created before Camera Setup existed).
ALTER TABLE cameras ADD COLUMN IF NOT EXISTS library_id TEXT;
ALTER TABLE cameras ADD COLUMN IF NOT EXISTS copied_at TIMESTAMPTZ;

-- Event details shown on the website.
ALTER TABLE events ADD COLUMN IF NOT EXISTS event_date DATE;
ALTER TABLE events ADD COLUMN IF NOT EXISTS consent_notice TEXT NOT NULL DEFAULT '';
-- Photo retention for this event in days (NULL: RETENTION_DAYS from .env).
ALTER TABLE events ADD COLUMN IF NOT EXISTS retention_days INTEGER;

-- Photos: which zone they were taken in and when (several per guest per zone:
-- G-0001_ENTRY_01.jpg, G-0001_ENTRY_02.jpg ...).
ALTER TABLE photos ADD COLUMN IF NOT EXISTS zone TEXT;
ALTER TABLE photos ADD COLUMN IF NOT EXISTS captured_at TIMESTAMPTZ;
UPDATE photos SET captured_at = updated_at WHERE captured_at IS NULL;

-- A guest profile deleted on request: photos and appearance vectors are gone,
-- but the anonymous row stays so the event's entry/exit totals don't change.
ALTER TABLE persons ADD COLUMN IF NOT EXISTS profile_deleted_at TIMESTAMPTZ;


-- ---------------------------------------------------------------------------
-- Event types, schedules (automatic start and end), cover photos and staged
-- event deletion (safe to run again; only adds columns, tables and indexes).
-- ---------------------------------------------------------------------------

-- What kind of event this is (Wedding, Engagement ... Other + free text).
ALTER TABLE events ADD COLUMN IF NOT EXISTS event_type TEXT;
ALTER TABLE events ADD COLUMN IF NOT EXISTS event_type_other TEXT;
-- Scheduled start and end (absolute instants) and the venue time zone they
-- were entered in. NULL for events created before scheduling existed.
ALTER TABLE events ADD COLUMN IF NOT EXISTS starts_at TIMESTAMPTZ;
ALTER TABLE events ADD COLUMN IF NOT EXISTS ends_at TIMESTAMPTZ;
ALTER TABLE events ADD COLUMN IF NOT EXISTS timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata';
-- false: the host started the event by hand after its end time, so the
-- scheduler leaves the end to the host.
ALTER TABLE events ADD COLUMN IF NOT EXISTS auto_end BOOLEAN NOT NULL DEFAULT true;
-- Lifecycle shown on the website. `status` (setup/running/stopped) is still
-- what the camera processor follows; `phase` adds the steps around it:
-- draft (no schedule), scheduled, starting, live, ending, completed,
-- missed (the PC was off for the whole scheduled window), error.
ALTER TABLE events ADD COLUMN IF NOT EXISTS phase TEXT;
ALTER TABLE events ADD COLUMN IF NOT EXISTS phase_changed_at TIMESTAMPTZ;
ALTER TABLE events ADD COLUMN IF NOT EXISTS phase_note TEXT NOT NULL DEFAULT '';
-- When the current (or last) run began: "live" once the processor has
-- written a count checkpoint after this.
ALTER TABLE events ADD COLUMN IF NOT EXISTS run_started_at TIMESTAMPTZ;
UPDATE events SET phase = CASE status WHEN 'running' THEN 'live' WHEN 'stopped' THEN 'completed' ELSE 'draft' END,
                  phase_changed_at = now()
 WHERE phase IS NULL;
DO $$ BEGIN
  ALTER TABLE events ADD CONSTRAINT events_phase_check
    CHECK (phase IN ('draft', 'scheduled', 'starting', 'live', 'ending', 'completed', 'missed', 'error'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN
  ALTER TABLE events ADD CONSTRAINT events_schedule_order CHECK (ends_at IS NULL OR starts_at IS NULL OR ends_at > starts_at);
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
CREATE INDEX IF NOT EXISTS events_schedule_idx ON events (phase, starts_at);
-- Cover photo: file name inside <EVENTS_ROOT>/<event>/Cover/ (never a path
-- from the browser), how it is framed on the event card (0-100 %), and a
-- version for cache busting.
ALTER TABLE events ADD COLUMN IF NOT EXISTS cover_file TEXT;
ALTER TABLE events ADD COLUMN IF NOT EXISTS cover_pos_x REAL NOT NULL DEFAULT 50;
ALTER TABLE events ADD COLUMN IF NOT EXISTS cover_pos_y REAL NOT NULL DEFAULT 50;
ALTER TABLE events ADD COLUMN IF NOT EXISTS cover_version INTEGER NOT NULL DEFAULT 0;
-- Set while an event is being deleted: hidden from the website, never started.
ALTER TABLE events ADD COLUMN IF NOT EXISTS deleting_at TIMESTAMPTZ;

-- Every automatic or manual start/end (and missed/error), for the Activity
-- page and for troubleshooting. Deleted with its event.
CREATE TABLE IF NOT EXISTS event_schedule_log (
    id          BIGSERIAL PRIMARY KEY,
    event_id    INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor       TEXT NOT NULL,             -- scheduler / host
    action      TEXT NOT NULL,             -- start, end, live, completed, missed, error, waiting
    from_phase  TEXT,
    to_phase    TEXT,
    note        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS event_schedule_log_event_idx ON event_schedule_log (event_id, at DESC);

-- Deletion record (kept after the event is gone, no personal data): lets a
-- deletion whose files could not be removed (a locked file on Windows) be
-- finished later, and shows what happened.
CREATE TABLE IF NOT EXISTS event_deletions (
    id           BIGSERIAL PRIMARY KEY,
    slug         TEXT NOT NULL,
    name         TEXT NOT NULL,
    requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    state        TEXT NOT NULL,            -- started, files_pending, done, failed
    pending_path TEXT,                     -- folder still to remove (inside EVENTS_ROOT)
    error        TEXT NOT NULL DEFAULT '',
    finished_at  TIMESTAMPTZ
);


-- ---------------------------------------------------------------------------
-- Banquets and simultaneous events (safe to run again; only adds a table,
-- columns and indexes, and drops the old "one running event" index).
-- ---------------------------------------------------------------------------

-- A banquet hall of the venue with its own permanently assigned cameras.
-- slug is the permanent Banquet ID. A banquet used by any event is never
-- removed: "delete" marks it deleted (hidden) so old events keep its name.
CREATE TABLE IF NOT EXISTS banquets (
    id          SERIAL PRIMARY KEY,
    slug        TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive', 'deleted')),
    request_id  TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at  TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS banquets_name_key ON banquets (lower(name)) WHERE status <> 'deleted';
CREATE UNIQUE INDEX IF NOT EXISTS banquets_request_id_key ON banquets (request_id) WHERE request_id IS NOT NULL;

-- Each permanent camera belongs to one banquet. NULL = a camera from the old
-- venue-wide Camera Setup that hasn't been moved into a banquet yet (never
-- guessed: the host moves it on the Banquet Setup page).
ALTER TABLE saved_cameras ADD COLUMN IF NOT EXISTS banquet_id INTEGER REFERENCES banquets(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS saved_cameras_banquet_idx ON saved_cameras (banquet_id, position);

-- The banquet an event takes place in. NULL for events created before
-- banquets existed (shown as "No banquet"; their cameras are unchanged).
ALTER TABLE events ADD COLUMN IF NOT EXISTS banquet_id INTEGER REFERENCES banquets(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS events_banquet_idx ON events (banquet_id);

-- Several events may run at once now. Two events can never use the same
-- physical camera at the same time: that is checked when an event starts
-- (event_registry.camera_conflicts), not by an index.
DROP INDEX IF EXISTS events_one_running;
CREATE INDEX IF NOT EXISTS events_running_idx ON events (status) WHERE status = 'running';

-- ---------------------------------------------------------------------------
-- Dashboard logins. Passwords are bcrypt hashes, never the password itself.
-- A session row stores the hash of the cookie value, so a database copy
-- does not hand out a usable cookie. Safe to run again.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id            SERIAL PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'user',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
DO $$ BEGIN
  ALTER TABLE users ADD CONSTRAINT users_role_check CHECK (role IN ('admin', 'user'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

CREATE TABLE IF NOT EXISTS sessions (
    id          TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_expires_idx ON sessions (expires_at);
