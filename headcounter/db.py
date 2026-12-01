"""PostgreSQL access. Every write is committed immediately (autocommit), so
nothing already recorded is lost when the power goes. If the database
connection drops, calls wait and reconnect instead of crashing."""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

SCHEMA_FILE = Path(__file__).resolve().parent.parent / "db" / "init" / "001_schema.sql"


def ts(t: float) -> datetime:
    return datetime.fromtimestamp(t, tz=timezone.utc)


class Database:
    def __init__(self, url: str, retries: int = 30):
        self.url = url
        self.retries = retries
        self._conn = None
        self._lock = threading.RLock()

    def _connect(self):
        import psycopg

        return psycopg.connect(self.url, autocommit=True)

    def execute(self, sql: str, params: Any = None, fetch: str | None = None):
        import psycopg

        delay = 1.0
        for attempt in range(self.retries):
            try:
                with self._lock:
                    if self._conn is None or self._conn.closed:
                        self._conn = self._connect()
                    with self._conn.cursor() as cur:
                        cur.execute(sql, params)
                        if fetch == "one":
                            return cur.fetchone()
                        if fetch == "all":
                            return cur.fetchall()
                        return None
            except psycopg.errors.ForeignKeyViolation as exc:
                # A write about a guest who was just deleted or merged on the
                # People page: drop it instead of stopping the camera processor.
                log.warning("skipped a write for a removed guest: %s", str(exc).splitlines()[0])
                return None
            except psycopg.OperationalError as exc:
                log.warning("database unavailable (%s); retrying in %.0fs", exc, delay)
                with self._lock:
                    self._conn = None
                time.sleep(delay)
                delay = min(delay * 2, 15)
        raise RuntimeError("database unavailable after retries")

    def transaction(self):
        """Context manager for multi-statement atomic writes."""
        with self._lock:
            if self._conn is None or self._conn.closed:
                self._conn = self._connect()
            return self._conn.transaction()

    def apply_schema(self) -> None:
        import psycopg

        with psycopg.connect(self.url, autocommit=True) as conn:
            conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))


class PostgresStore:
    """Implements identity.IdentityStore plus photo/sighting/count storage."""

    def __init__(self, db: Database, event_slug: str, event_name: str):
        self.db = db
        # An event made on the website keeps its own name and host.
        row = db.execute(
            """INSERT INTO events (slug, name) VALUES (%s, %s)
               ON CONFLICT (slug) DO UPDATE SET slug = events.slug
               RETURNING id, name, host""",
            (event_slug, event_name),
            fetch="one",
        )
        self.event_id, self.event_name, self.event_host = row

    # -- cameras ---------------------------------------------------------------
    def upsert_camera(self, cam_id: str, name: str, role: str, source: str = "") -> None:
        """Make sure the camera has a row (replay runs from a YAML file). A
        camera set up on the website already has one and keeps its settings."""
        self.db.execute(
            """INSERT INTO cameras (event_id, id, name, role, source) VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (event_id, id) DO NOTHING""",
            (self.event_id, cam_id, name, role, source),
        )

    # -- IdentityStore ---------------------------------------------------------
    def create_person(self, camera_id: str, seen_at: float) -> str:
        return create_person(self.db, self.event_id, camera_id, seen_at)

    # Which matcher made the vectors ("osnet" or "color"); vectors from the
    # other one aren't comparable, so they are left out when loading.
    embedding_model: str | None = None

    def add_embedding(self, person_id: str, kind: str, vector: np.ndarray, camera_id: str) -> None:
        self.db.execute(
            "INSERT INTO embeddings (event_id, person_id, kind, embedding, camera_id, model) VALUES (%s, %s, %s, %s, %s, %s)",
            (self.event_id, person_id, kind, [float(x) for x in np.asarray(vector, np.float32).ravel()], camera_id,
             self.embedding_model),
        )

    def merge_persons(self, source: str, target: str) -> None:
        merge_persons(self.db, self.event_id, source, target)

    def load_embeddings(self):
        rows = self.db.execute(
            "SELECT person_id, kind, embedding, camera_id FROM embeddings WHERE event_id = %s AND (model IS NULL OR model = %s OR %s::text IS NULL) ORDER BY id",
            (self.event_id, self.embedding_model, self.embedding_model),
            fetch="all",
        )
        return [(p, k, np.asarray(v, np.float32), c) for p, k, v, c in rows]

    def load_persons(self):
        rows = self.db.execute(
            "SELECT id FROM persons WHERE event_id = %s AND merged_into IS NULL ORDER BY seq",
            (self.event_id,),
            fetch="all",
        )
        return [r[0] for r in rows]

    def load_person_states(self):
        """(person_id, status, entries, exits) for every confirmed person."""
        return self.db.execute(
            "SELECT id, status, entries, exits FROM persons WHERE event_id = %s AND merged_into IS NULL",
            (self.event_id,),
            fetch="all",
        )

    def identity_changes(self, since_embedding_id: int):
        """What the People page changed since the last call: new vectors (from
        reviews), merges, and the set of persons that still exist."""
        new = self.db.execute(
            """SELECT id, person_id, embedding, camera_id FROM embeddings WHERE event_id = %s AND id > %s AND kind = 'outfit'
               AND (model IS NULL OR model = %s OR %s::text IS NULL) ORDER BY id""",
            (self.event_id, since_embedding_id, self.embedding_model, self.embedding_model),
            fetch="all",
        )
        last = max([since_embedding_id] + [r[0] for r in new])
        return (last, [(p, np.asarray(v, np.float32), c) for _, p, v, c in new], list(self.load_merges()),
                set(self.load_persons()))

    def deleted_profiles(self) -> set[str]:
        """Guests whose profile (photos, appearance data) was deleted on the
        website. They still count; no new photos are taken of them."""
        rows = self.db.execute(
            "SELECT id FROM persons WHERE event_id = %s AND profile_deleted_at IS NOT NULL", (self.event_id,), fetch="all")
        return {r[0] for r in rows or []}

    def max_embedding_id(self) -> int:
        row = self.db.execute("SELECT coalesce(max(id), 0) FROM embeddings WHERE event_id = %s", (self.event_id,), fetch="one")
        return int(row[0])

    def update_person_state(self, person_id: str, status: str, entries: int, exits: int) -> None:
        self.db.execute(
            "UPDATE persons SET status = %s, entries = %s, exits = %s WHERE event_id = %s AND id = %s",
            (status, entries, exits, self.event_id, person_id),
        )

    def save_track(self, camera_id: str, session: str, track_id: int, person_id: str | None, status: str,
                   similarity: float | None, first_seen: float, last_seen: float, frames: int) -> int:
        row = self.db.execute(
            """INSERT INTO camera_tracks (event_id, camera_id, session, track_id, person_id, status, similarity, first_seen, last_seen, frames)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (event_id, camera_id, session, track_id) DO UPDATE
               SET person_id = COALESCE(camera_tracks.person_id, EXCLUDED.person_id),
                   status = CASE WHEN camera_tracks.person_id IS NULL THEN EXCLUDED.status ELSE camera_tracks.status END,
                   similarity = COALESCE(EXCLUDED.similarity, camera_tracks.similarity),
                   last_seen = GREATEST(camera_tracks.last_seen, EXCLUDED.last_seen),
                   frames = GREATEST(camera_tracks.frames, EXCLUDED.frames)
               RETURNING id""",
            (self.event_id, camera_id, session, track_id, person_id, status, similarity, ts(first_seen), ts(last_seen), frames),
            fetch="one",
        )
        return int(row[0])

    def add_identity_match(self, track_ref: int | None, camera_id: str, track_id: int, decision: str, method: str | None,
                           candidate: str | None, similarity: float | None, second: float | None, status: str,
                           resolved_person: str | None = None, embedding=None) -> int:
        row = self.db.execute(
            """INSERT INTO identity_matches (event_id, track_ref, camera_id, track_id, decision, method, candidate_person,
                                             similarity, second_similarity, status, resolved_person, embedding)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (self.event_id, track_ref, camera_id, track_id, decision, method, candidate, similarity, second, status,
             resolved_person, None if embedding is None else [float(x) for x in np.asarray(embedding, np.float32).ravel()]),
            fetch="one",
        )
        return int(row[0])

    def set_review_photo(self, match_id: int, path: str) -> None:
        self.db.execute("UPDATE identity_matches SET photo_path = %s WHERE id = %s", (path, match_id))

    def pending_reviews(self) -> int:
        row = self.db.execute(
            "SELECT count(*) FROM identity_matches WHERE event_id = %s AND status = 'pending'", (self.event_id,), fetch="one"
        )
        return int(row[0])

    def unresolved_crossings(self) -> int:
        row = self.db.execute(
            "SELECT count(*) FROM crossings WHERE event_id = %s AND status = 'unresolved'", (self.event_id,), fetch="one"
        )
        return int(row[0])

    def person_details(self, person_ids) -> dict[str, dict]:
        return person_details(self.db, self.event_id, list(person_ids))

    def load_merges(self):
        return self.db.execute(
            "SELECT id, merged_into FROM persons WHERE event_id = %s AND merged_into IS NOT NULL",
            (self.event_id,),
            fetch="all",
        )

    # -- activity ----------------------------------------------------------------
    def touch_persons(self, last_seen: dict[str, float]) -> None:
        for pid, t in last_seen.items():
            self.db.execute(
                "UPDATE persons SET last_seen = GREATEST(last_seen, %s) WHERE event_id = %s AND id = %s",
                (ts(t), self.event_id, pid),
            )

    def add_sighting(self, person_id: str, camera_id: str, zone: str | None, at: float) -> None:
        self.db.execute(
            "INSERT INTO sightings (event_id, person_id, camera_id, zone, seen_at) VALUES (%s, %s, %s, %s, %s)",
            (self.event_id, person_id, camera_id, zone, ts(at)),
        )

    def add_crossing(self, camera_id: str, person_id: str | None, direction: str, at: float,
                     status: str = "confirmed", track_ref: int | None = None, dedupe_key: str | None = None) -> bool:
        """Add one row to the attendance ledger. Returns False if this exact
        crossing (same dedupe_key) is already there."""
        row = self.db.execute(
            """INSERT INTO crossings (event_id, camera_id, person_id, direction, at, status, track_ref, dedupe_key)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (event_id, dedupe_key) WHERE dedupe_key IS NOT NULL DO NOTHING RETURNING id""",
            (self.event_id, camera_id, person_id, direction, ts(at), status, track_ref, dedupe_key),
            fetch="one",
        )
        return row is not None

    def upsert_photo(self, person_id: str, camera_id: str, path: str, score: float, width: int, height: int,
                     slot: int = 1, zone: str | None = None, captured_at: float | None = None) -> None:
        self.db.execute(
            """INSERT INTO photos (event_id, person_id, camera_id, slot, path, score, width, height, zone, captured_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, now()))
               ON CONFLICT (event_id, person_id, camera_id, slot) DO UPDATE
               SET path = EXCLUDED.path, score = EXCLUDED.score, width = EXCLUDED.width,
                   height = EXCLUDED.height, zone = COALESCE(EXCLUDED.zone, photos.zone),
                   captured_at = EXCLUDED.captured_at, updated_at = now()""",
            (self.event_id, person_id, camera_id, slot, path, score, width, height, zone,
             ts(captured_at) if captured_at is not None else None),
        )

    def photo_rows(self):
        """(person, camera, slot, path) of every photo of this event."""
        return self.db.execute(
            "SELECT person_id, camera_id, slot, path FROM photos WHERE event_id = %s", (self.event_id,), fetch="all"
        ) or []

    def photo_scores(self):
        return self.db.execute(
            "SELECT person_id, camera_id, slot, score FROM photos WHERE event_id = %s", (self.event_id,), fetch="all"
        )

    def add_detection_event(self, ev: dict) -> None:
        import json

        self.db.execute(
            """INSERT INTO detection_events (event_id, at, camera_id, type, track_id, person_id, confidence, message, extra)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (
                self.event_id, ts(ev["at"]), ev["camera_id"], ev["type"], ev.get("track_id"),
                ev.get("person_id"), ev.get("confidence"), ev["message"], json.dumps(ev.get("extra") or {}),
            ),
        )

    # -- counts / checkpoints -------------------------------------------------------
    def save_counts(self, inside: int, total_in: int, total_out: int, unique_guests: int, detail: dict | None = None) -> None:
        import json

        self.db.execute(
            """INSERT INTO counts (event_id, inside, total_in, total_out, unique_guests, detail)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (self.event_id, inside, total_in, total_out, unique_guests, json.dumps(detail) if detail else None),
        )

    def last_counts(self) -> tuple[int, int] | None:
        """(entries, exits): confirmed crossings, rebuilt after a restart."""
        row = self.db.execute(
            """SELECT
                 (SELECT count(*) FROM crossings WHERE event_id = %s AND direction = 'in' AND status = 'confirmed'),
                 (SELECT count(*) FROM crossings WHERE event_id = %s AND direction = 'out' AND status = 'confirmed')""",
            (self.event_id, self.event_id),
            fetch="one",
        )
        return (int(row[0]), int(row[1])) if row else None


# -- shared by the processor and the dashboard (People page) -------------------------
def create_person(db: Database, event_id: int, camera_id: str, seen_at: float) -> str:
    """Next person number, in one transaction: the counter row is locked, so
    two cameras (or the dashboard) can never get the same number."""
    from .identity import format_person_id

    with db._lock:
        with db.transaction():
            with db._conn.cursor() as cur:
                cur.execute(
                    # Never below a number already used (e.g. data restored from a backup).
                    """UPDATE events SET next_person_seq = GREATEST(next_person_seq,
                           (SELECT coalesce(max(seq), 0) FROM persons WHERE event_id = %s)) + 1
                       WHERE id = %s RETURNING next_person_seq""",
                    (event_id, event_id),
                )
                seq = cur.fetchone()[0]
                pid = format_person_id(seq)
                cur.execute(
                    """INSERT INTO persons (event_id, id, seq, first_seen, last_seen, first_camera)
                       VALUES (%s, %s, %s, %s, %s, %s)""",
                    (event_id, pid, seq, ts(seen_at), ts(seen_at), camera_id),
                )
    return pid


def merge_persons(db: Database, event_id: int, source: str, target: str) -> None:
    e = event_id
    with db._lock:
        with db.transaction():
            with db._conn.cursor() as cur:
                cur.execute("UPDATE persons SET merged_into = %s WHERE event_id = %s AND id = %s", (target, e, source))
                cur.execute("UPDATE persons SET merged_into = %s WHERE event_id = %s AND merged_into = %s", (target, e, source))
                cur.execute("UPDATE embeddings SET person_id = %s WHERE event_id = %s AND person_id = %s", (target, e, source))
                cur.execute("UPDATE sightings SET person_id = %s WHERE event_id = %s AND person_id = %s", (target, e, source))
                cur.execute("UPDATE crossings SET person_id = %s WHERE event_id = %s AND person_id = %s", (target, e, source))
                cur.execute("UPDATE camera_tracks SET person_id = %s WHERE event_id = %s AND person_id = %s", (target, e, source))
                cur.execute("DELETE FROM photos WHERE event_id = %s AND person_id = %s", (e, source))
                cur.execute(
                    """UPDATE persons t SET first_seen = LEAST(t.first_seen, s.first_seen),
                                            last_seen = GREATEST(t.last_seen, s.last_seen),
                                            entries = t.entries + s.entries, exits = t.exits + s.exits,
                                            status = CASE WHEN t.status = 'unknown' THEN s.status ELSE t.status END
                       FROM persons s WHERE t.event_id = %s AND t.id = %s AND s.event_id = %s AND s.id = %s""",
                    (e, target, e, source),
                )


def person_details(db: Database, event_id: int, person_ids: list[str] | None = None) -> dict[str, dict]:
    """Everything shown in a person's folder, from the database."""
    where, params = "p.event_id = %s AND p.merged_into IS NULL AND p.profile_deleted_at IS NULL", [event_id]
    if person_ids is not None:
        if not person_ids:
            return {}
        where += " AND p.id = ANY(%s)"
        params.append(person_ids)
    rows = db.execute(
        f"""SELECT p.id, p.seq, extract(epoch from p.first_seen), extract(epoch from p.last_seen), p.first_camera,
                   p.status, p.entries, p.exits,
                   COALESCE((SELECT json_agg(json_build_object('camera', ph.camera_id, 'path', ph.path, 'score', ph.score,
                                                             'width', ph.width, 'height', ph.height,
                                                             'updated_at', extract(epoch from ph.updated_at))
                                             ORDER BY ph.score DESC)
                             FROM photos ph WHERE ph.event_id = p.event_id AND ph.person_id = p.id), '[]'),
                   COALESCE((SELECT array_agg(DISTINCT c) FROM (
                       SELECT camera_id AS c FROM sightings s WHERE s.event_id = p.event_id AND s.person_id = p.id
                       UNION SELECT camera_id FROM camera_tracks t WHERE t.event_id = p.event_id AND t.person_id = p.id
                       UNION SELECT p.first_camera) x), ARRAY[]::text[]),
                   COALESCE((SELECT json_agg(json_build_object('camera', c.camera_id, 'direction', c.direction,
                                                             'at', extract(epoch from c.at)) ORDER BY c.at)
                             FROM crossings c WHERE c.event_id = p.event_id AND c.person_id = p.id
                               AND c.status = 'confirmed'), '[]')
            FROM persons p WHERE {where}""",
        params,
        fetch="all",
    )
    out = {}
    for r in rows:
        out[r[0]] = {
            "person_id": r[0], "number": r[1], "first_seen": float(r[2]), "last_seen": float(r[3]),
            "first_camera": r[4], "status": r[5], "entries": r[6], "exits": r[7],
            "photos": r[8], "cameras": sorted(r[9] or []), "attendance": r[10],
        }
    return out
