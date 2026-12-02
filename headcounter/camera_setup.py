"""Permanent Camera Setup: the venue's physical cameras, configured once.

The host adds each CCTV camera here one time (name, zone, RTSP link, role,
counting line). Creating an event copies every *enabled* camera into that
event's own rows in the `cameras` table. Those rows are the event's camera
snapshot: the processor only ever reads them, so

* editing or removing a camera here never changes an event that already
  exists, and never touches a running event;
* each event keeps a record of exactly which cameras it used;
* an event can override one of its cameras (a different line, a different
  zone name) without changing the permanent setup.

Every permanent camera belongs to one banquet (``banquet_id``); creating an
event copies the enabled cameras of the event's banquet only. Cameras made
before banquets existed have ``banquet_id = NULL`` ("not in a banquet yet")
until the host moves them into one; events created without a banquet (old
clients, scripts) still copy those. A camera link (the physical stream, see
`source_key`) can belong to one banquet only.

Camera links (with passwords) stay in PostgreSQL on this computer and are
never returned to the browser: every response uses `public_view`, which masks
the password as ****.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import asdict

from .camera_manager import MASK, CameraManager, merge_source, slugify, source_key, validate_source
from .config import CameraConfig

log = logging.getLogger(__name__)

COLS = ("id", "name", "role", "source", "location", "line", "in_side", "zones", "enabled", "detection", "detection_fps")
SEED_KEY = "camera_setup_seeded"


def _cam(r) -> CameraConfig:
    d = dict(zip(COLS, r))
    d["zones"] = d["zones"] or {}
    d["detection_fps"] = float(d["detection_fps"]) if d["detection_fps"] is not None else None
    return CameraConfig(**d)


_WRITE_LOCK = threading.Lock()  # one camera write at a time (ids and links are checked across banquets)


class SavedCameraManager:
    """Add, edit, remove and test the permanent cameras of one banquet
    (table saved_cameras). banquet_id=None works on the cameras that are not
    in a banquet yet (the old venue-wide Camera Setup)."""

    def __init__(self, db, banquet_id: int | None = None):
        self.db = db
        self.banquet_id = banquet_id
        self._lock = _WRITE_LOCK

    def _scope(self) -> tuple[str, list]:
        if self.banquet_id is None:
            return "banquet_id IS NULL", []
        return "banquet_id = %s", [self.banquet_id]

    # -- reading ---------------------------------------------------------------------
    def load(self) -> list[CameraConfig]:
        where, params = self._scope()
        rows = self.db.execute(f"SELECT {', '.join(COLS)} FROM saved_cameras WHERE {where} ORDER BY position, created_at, id",
                               params, fetch="all")
        return [_cam(r) for r in rows or []]

    def get(self, cam_id: str) -> CameraConfig | None:
        where, params = self._scope()
        r = self.db.execute(f"SELECT {', '.join(COLS)} FROM saved_cameras WHERE id = %s AND {where}",
                            [cam_id, *params], fetch="one")
        return _cam(r) if r else None

    def test_results(self) -> dict[str, dict]:
        where, params = self._scope()
        rows = self.db.execute(
            f"SELECT id, last_test_ok, extract(epoch from last_test_at), last_test_error FROM saved_cameras WHERE {where}",
            params, fetch="all")
        return {r[0]: {"ok": r[1], "at": float(r[2]) if r[2] is not None else None, "error": r[3] or ""} for r in rows or []}

    def check_link_free(self, source: str, cam_id: str | None = None) -> None:
        """A physical camera belongs to one banquet only (and appears once)."""
        key = source_key(source)
        rows = self.db.execute(
            """SELECT s.id, s.name, s.source, b.name FROM saved_cameras s LEFT JOIN banquets b ON b.id = s.banquet_id
               WHERE s.id IS DISTINCT FROM %s""", (cam_id,), fetch="all") or []
        for other_id, other_name, other_source, banquet in rows:
            if source_key(other_source) == key:
                where = f"banquet “{banquet}”" if banquet else "the cameras not in a banquet yet"
                raise ValueError(f"this camera link is already used by “{other_name or other_id}” in {where}. "
                                 "A camera can belong to one banquet only.")

    def _new_id(self, name: str) -> str:
        taken = {r[0] for r in self.db.execute("SELECT id FROM saved_cameras", fetch="all") or []}
        base = slugify(name)
        cam_id, n = base, 2
        while cam_id in taken:
            cam_id, n = f"{base}-{n}", n + 1
        return cam_id

    def usage(self) -> dict[str, list[dict]]:
        """Which events use each permanent camera (by their copied rows)."""
        rows = self.db.execute(
            """SELECT c.library_id, e.slug, e.name, e.status FROM cameras c JOIN events e ON e.id = c.event_id
               WHERE c.library_id IS NOT NULL ORDER BY e.created_at DESC""", fetch="all")
        out: dict[str, list[dict]] = {}
        for lib, slug, name, status in rows or []:
            out.setdefault(lib, []).append({"slug": slug, "name": name, "status": status})
        return out

    # -- writing ---------------------------------------------------------------------
    @staticmethod
    def _values(cam: CameraConfig) -> list:
        return [cam.name, cam.role, cam.source, cam.location, json.dumps(cam.line) if cam.line else None, cam.in_side,
                json.dumps(cam.zones or {}), cam.enabled, cam.detection, cam.detection_fps]

    def _clean_name(self, name, cams, cam_id=None) -> str:
        name = " ".join(str(name or "").split())
        if not name:
            raise ValueError("enter a camera name, e.g. Main Entrance, Hall or Buffet")
        if len(name) > 60:
            raise ValueError("the camera name is too long (at most 60 characters)")
        if any(c.id != cam_id and (c.name or c.id).lower() == name.lower() for c in cams):
            raise ValueError(f"there is already a camera called '{name}'")
        return name

    def add(self, data: dict) -> CameraConfig:
        with self._lock:
            cams = self.load()
            data = dict(data)
            data["name"] = self._clean_name(data.get("name"), cams)
            data["location"] = " ".join(str(data.get("location") or "").split())[:60]
            if MASK in (data.get("source") or ""):
                raise ValueError("enter the full camera link including the password")
            data["source"] = validate_source(data.get("source", ""))
            self.check_link_free(data["source"])
            data["id"] = self._new_id(data["name"])
            data.pop("loop", None)
            data.pop("realtime", None)
            cam = CameraManager._build(data)
            where, params = self._scope()
            self.db.execute(
                f"""INSERT INTO saved_cameras ({', '.join(COLS)}, banquet_id, position)
                    VALUES (%s, {', '.join(['%s'] * (len(COLS) - 1))}, %s,
                            (SELECT coalesce(max(position), 0) + 1 FROM saved_cameras WHERE {where}))""",
                [cam.id, *self._values(cam), self.banquet_id, *params])
            log.info("camera setup: added %s (%s) to %s", cam.id, cam.role,
                     f"banquet {self.banquet_id}" if self.banquet_id else "no banquet")
            return cam

    def update(self, cam_id: str, data: dict) -> CameraConfig:
        with self._lock:
            cams = self.load()
            old = next((c for c in cams if c.id == cam_id), None)
            if old is None:
                raise KeyError(cam_id)
            merged = asdict(old)
            merged.update({k: v for k, v in data.items() if k in COLS and k != "id"})
            if "name" in data:
                merged["name"] = self._clean_name(data.get("name"), cams, cam_id)
            if "location" in data:
                merged["location"] = " ".join(str(data.get("location") or "").split())[:60]
            if "source" in data:
                merged["source"] = validate_source(merge_source(data["source"], old.source))
                self.check_link_free(merged["source"], cam_id)
            cam = CameraManager._build(merged)
            where, params = self._scope()
            self.db.execute(
                f"""UPDATE saved_cameras SET name = %s, role = %s, source = %s, location = %s, line = %s, in_side = %s,
                       zones = %s, enabled = %s, detection = %s, detection_fps = %s, updated_at = now()
                   WHERE id = %s AND {where}""",
                [*self._values(cam), cam_id, *params])
            log.info("camera setup: updated %s (existing events keep their own copy)", cam_id)
            return cam

    def remove(self, cam_id: str) -> None:
        with self._lock:
            where, params = self._scope()
            row = self.db.execute(f"DELETE FROM saved_cameras WHERE id = %s AND {where} RETURNING id",
                                  [cam_id, *params], fetch="one")
            if row is None:
                raise KeyError(cam_id)
            log.info("camera setup: removed %s (events that used it keep their own copy)", cam_id)

    def record_test(self, cam_id: str, ok: bool, error: str = "") -> None:
        self.db.execute(
            "UPDATE saved_cameras SET last_test_ok = %s, last_test_at = now(), last_test_error = %s WHERE id = %s",
            (bool(ok), (error or "")[:300], cam_id))

    def reorder(self, ids: list[str]) -> None:
        where, params = self._scope()
        with self.db._lock:
            with self.db.transaction():
                with self.db._conn.cursor() as cur:
                    for pos, cam_id in enumerate(ids, start=1):
                        cur.execute(f"UPDATE saved_cameras SET position = %s WHERE id = %s AND {where}",
                                    [pos, cam_id, *params])

    def move_to(self, cam_ids: list[str], banquet_id: int) -> list[str]:
        """Move cameras of this scope into a banquet (used for the cameras of
        the old Camera Setup). Their names must be free in the banquet."""
        with self._lock:
            target = SavedCameraManager(self.db, banquet_id).load()
            names = {(c.name or c.id).lower() for c in target}
            moved = []
            for cam in self.load():
                if cam.id not in cam_ids:
                    continue
                if (cam.name or cam.id).lower() in names:
                    raise ValueError(f"the banquet already has a camera called “{cam.name}”; rename one first")
                where, params = self._scope()
                self.db.execute(
                    f"""UPDATE saved_cameras SET banquet_id = %s, updated_at = now(),
                           position = (SELECT coalesce(max(position), 0) + 1 FROM saved_cameras WHERE banquet_id = %s)
                        WHERE id = %s AND {where}""", [banquet_id, banquet_id, cam.id, *params])
                names.add((cam.name or cam.id).lower())
                moved.append(cam.id)
            return moved


def seed_from_latest_event(db) -> int:
    """One time only: if Camera Setup is empty, start it with the cameras of
    the most recent event that has any, so cameras already set up on an
    earlier event don't have to be typed in again. Events are not changed."""
    done = db.execute("SELECT 1 FROM app_settings WHERE key = %s", (SEED_KEY,), fetch="one")
    if done:
        return 0
    have = db.execute("SELECT count(*) FROM saved_cameras", fetch="one")[0]
    have += db.execute("SELECT count(*) FROM banquets", fetch="one")[0]  # banquets hold the cameras now
    n = 0
    if not have:
        ev = db.execute(
            """SELECT e.id, e.slug FROM events e WHERE EXISTS (SELECT 1 FROM cameras c WHERE c.event_id = e.id)
               ORDER BY e.created_at DESC, e.id DESC LIMIT 1""", fetch="one")
        if ev:
            rows = db.execute(
                f"""SELECT {', '.join(COLS)} FROM cameras WHERE event_id = %s AND source <> ''
                    ORDER BY position, created_at, id""", (ev[0],), fetch="all")
            for pos, r in enumerate(rows or [], start=1):
                cam = _cam(r)
                db.execute(
                    f"""INSERT INTO saved_cameras ({', '.join(COLS)}, position)
                        VALUES (%s, {', '.join(['%s'] * (len(COLS) - 1))}, %s) ON CONFLICT (id) DO NOTHING""",
                    [cam.id, *SavedCameraManager._values(cam), pos])
                db.execute("UPDATE cameras SET library_id = %s WHERE event_id = %s AND id = %s AND library_id IS NULL",
                           (cam.id, ev[0], cam.id))
                n += 1
            if n:
                log.info("camera setup: started with the %d cameras of event %s", n, ev[1])
    db.execute("INSERT INTO app_settings (key, value) VALUES (%s, %s) ON CONFLICT (key) DO NOTHING",
               (SEED_KEY, json.dumps({"imported": n})))
    return n


def copy_into_event(db, event_id: int, only: list[str] | None = None, cur=None) -> list[str]:
    """Copy enabled permanent cameras of the event's banquet into the event as
    its own camera rows (the event's snapshot). An event without a banquet
    gets the cameras that are not in a banquet (the old Camera Setup).
    Cameras the event already has (same id) are skipped, so nothing an event
    changed is overwritten. Returns the ids copied."""
    def run(c):
        params: list = [event_id]
        where = "s.enabled AND s.banquet_id IS NOT DISTINCT FROM (SELECT banquet_id FROM events WHERE id = %s)"
        if only is not None:
            where += " AND s.id = ANY(%s)"
            params.append(list(only))
        c.execute(
            f"""INSERT INTO cameras (event_id, id, name, role, source, location, line, in_side, zones, enabled, detection,
                                     detection_fps, position, library_id, copied_at)
                SELECT %s, s.id, s.name, s.role, s.source, s.location, s.line, s.in_side, s.zones, true, s.detection,
                       s.detection_fps,
                       (SELECT coalesce(max(position), 0) FROM cameras WHERE event_id = %s) + s.position, s.id, now()
                FROM saved_cameras s WHERE {where}
                ON CONFLICT (event_id, id) DO NOTHING RETURNING id""",
            [event_id, event_id, *params])
        ids = [r[0] for r in c.fetchall()]
        if ids:
            c.execute("UPDATE events SET cameras_version = cameras_version + 1 WHERE id = %s", (event_id,))
        return ids

    if cur is not None:
        return run(cur)
    with db._lock:
        with db.transaction():
            with db._conn.cursor() as c:
                return run(c)


def reset_event_camera(db, event_id: int, cam_id: str) -> bool:
    """Make one of an event's cameras match Camera Setup again (undo the
    event's own changes). Not allowed while the event is running."""
    with db._lock:
        with db.transaction():
            with db._conn.cursor() as c:
                c.execute("SELECT library_id FROM cameras WHERE event_id = %s AND id = %s", (event_id, cam_id))
                row = c.fetchone()
                if not row or not row[0]:
                    return False
                c.execute(
                    """UPDATE cameras c SET name = s.name, role = s.role, source = s.source, location = s.location,
                           line = s.line, in_side = s.in_side, zones = s.zones, detection = s.detection,
                           detection_fps = s.detection_fps, copied_at = now()
                       FROM saved_cameras s WHERE s.id = c.library_id AND c.event_id = %s AND c.id = %s
                       RETURNING c.id""", (event_id, cam_id))
                ok = c.fetchone() is not None
                if ok:
                    c.execute("UPDATE events SET cameras_version = cameras_version + 1 WHERE id = %s", (event_id,))
                return ok
