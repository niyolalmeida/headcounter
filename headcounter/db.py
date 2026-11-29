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
            conn.execute(SCHEMA_FILE.read_text())


class PostgresStore:
    """Implements identity.IdentityStore plus photo/sighting/count storage."""

    def __init__(self, db: Database, event_slug: str, event_name: str):
        self.db = db
        row = db.execute(
            """INSERT INTO events (slug, name) VALUES (%s, %s)
               ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name
               RETURNING id""",
            (event_slug, event_name),
            fetch="one",
        )
        self.event_id = row[0]

    # -- cameras ---------------------------------------------------------------
    def upsert_camera(self, cam_id: str, name: str, role: str) -> None:
        self.db.execute(
            """INSERT INTO cameras (event_id, id, name, role) VALUES (%s, %s, %s, %s)
               ON CONFLICT (event_id, id) DO UPDATE SET name = EXCLUDED.name, role = EXCLUDED.role""",
            (self.event_id, cam_id, name, role),
        )

    # -- IdentityStore ---------------------------------------------------------
    def create_person(self, camera_id: str, seen_at: float) -> str:
        with self.db._lock:
            with self.db.transaction():
                with self.db._conn.cursor() as cur:
                    cur.execute(
                        "UPDATE events SET next_person_seq = next_person_seq + 1 WHERE id = %s RETURNING next_person_seq",
                        (self.event_id,),
                    )
                    seq = cur.fetchone()[0]
                    pid = f"P-{seq:04d}"
                    cur.execute(
                        """INSERT INTO persons (event_id, id, first_seen, last_seen, first_camera)
                           VALUES (%s, %s, %s, %s, %s)""",
                        (self.event_id, pid, ts(seen_at), ts(seen_at), camera_id),
                    )
        return pid

    def add_embedding(self, person_id: str, kind: str, vector: np.ndarray, camera_id: str) -> None:
        self.db.execute(
            "INSERT INTO embeddings (event_id, person_id, kind, embedding, camera_id) VALUES (%s, %s, %s, %s, %s)",
            (self.event_id, person_id, kind, [float(x) for x in np.asarray(vector, np.float32).ravel()], camera_id),
        )

    def merge_persons(self, source: str, target: str) -> None:
        e = self.event_id
        with self.db._lock:
            with self.db.transaction():
                with self.db._conn.cursor() as cur:
                    cur.execute("UPDATE persons SET merged_into = %s WHERE event_id = %s AND id = %s", (target, e, source))
                    cur.execute("UPDATE embeddings SET person_id = %s WHERE event_id = %s AND person_id = %s", (target, e, source))
                    cur.execute("UPDATE sightings SET person_id = %s WHERE event_id = %s AND person_id = %s", (target, e, source))
                    cur.execute("UPDATE crossings SET person_id = %s WHERE event_id = %s AND person_id = %s", (target, e, source))
                    cur.execute("DELETE FROM photos WHERE event_id = %s AND person_id = %s", (e, source))
                    cur.execute(
                        """UPDATE persons t SET first_seen = LEAST(t.first_seen, s.first_seen),
                                                last_seen = GREATEST(t.last_seen, s.last_seen)
                           FROM persons s WHERE t.event_id = %s AND t.id = %s AND s.event_id = %s AND s.id = %s""",
                        (e, target, e, source),
                    )

    def load_embeddings(self):
        rows = self.db.execute(
            "SELECT person_id, kind, embedding FROM embeddings WHERE event_id = %s ORDER BY id",
            (self.event_id,),
            fetch="all",
        )
        return [(p, k, np.asarray(v, np.float32)) for p, k, v in rows]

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

    def add_crossing(self, camera_id: str, person_id: str | None, direction: str, at: float) -> None:
        self.db.execute(
            "INSERT INTO crossings (event_id, camera_id, person_id, direction, at) VALUES (%s, %s, %s, %s, %s)",
            (self.event_id, camera_id, person_id, direction, ts(at)),
        )

    def upsert_photo(self, person_id: str, camera_id: str, path: str, score: float, width: int, height: int) -> None:
        self.db.execute(
            """INSERT INTO photos (event_id, person_id, camera_id, path, score, width, height)
               VALUES (%s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (event_id, person_id, camera_id) DO UPDATE
               SET path = EXCLUDED.path, score = EXCLUDED.score, width = EXCLUDED.width,
                   height = EXCLUDED.height, updated_at = now()""",
            (self.event_id, person_id, camera_id, path, score, width, height),
        )

    def photo_scores(self):
        return self.db.execute(
            "SELECT person_id, camera_id, score FROM photos WHERE event_id = %s", (self.event_id,), fetch="all"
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
        """(total_in, total_out) rebuilt from every recorded crossing, after a restart."""
        row = self.db.execute(
            """SELECT
                 (SELECT count(*) FROM crossings WHERE event_id = %s AND direction = 'in'),
                 (SELECT count(*) FROM crossings WHERE event_id = %s AND direction = 'out')""",
            (self.event_id, self.event_id),
            fetch="one",
        )
        return (int(row[0]), int(row[1])) if row else None
