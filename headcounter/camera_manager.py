"""CameraManager: the list of cameras, stored in config/cameras.yaml.

The dashboard adds, edits and removes cameras here; the processor watches
the file and connects to new cameras or drops removed ones without a
restart.

Camera links often contain a username and password
(rtsp://user:password@192.168.1.10/...). They stay in this file on the
server. Everything sent to the browser goes through `public_view()`, which
replaces the password with ****.
"""

from __future__ import annotations

import os
import re
import tempfile
import threading
from dataclasses import asdict, fields
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import yaml

from .config import CameraConfig, load_cameras, normalize_role, validate_camera

MASK = "****"
HEADER = """\
# Cameras for Headcounter. Edit from the dashboard (Cameras > Add camera) or
# by hand. This file holds camera passwords: it stays on this computer and is
# never added to git.
"""


def mask_source(source: str) -> str:
    """rtsp://user:secret@host/x -> rtsp://user:****@host/x (files unchanged)."""
    try:
        parts = urlsplit(source)
    except ValueError:
        return MASK
    if not parts.scheme or "@" not in parts.netloc:
        return source
    userinfo, host = parts.netloc.rsplit("@", 1)
    user = userinfo.split(":", 1)[0]
    return urlunsplit((parts.scheme, f"{user}:{MASK}@{host}", parts.path, parts.query, parts.fragment))


def redact(text: str) -> str:
    """Remove any user:password@ from free text (log lines, error messages)."""
    return re.sub(r"(\w+://[^:/@\s]+):[^@\s]+@", r"\1:" + MASK + "@", text)


def merge_source(new: str, old: str) -> str:
    """Keep the stored password when the form sends back the masked link."""
    if MASK not in new:
        return new
    old_parts, new_parts = urlsplit(old), urlsplit(new)
    if "@" not in old_parts.netloc:
        raise ValueError("enter the full camera link including the password")
    old_userinfo = old_parts.netloc.rsplit("@", 1)[0]
    old_pw = old_userinfo.split(":", 1)[1] if ":" in old_userinfo else ""
    userinfo, host = new_parts.netloc.rsplit("@", 1)
    user = userinfo.split(":", 1)[0]
    return urlunsplit((new_parts.scheme, f"{user}:{old_pw}@{host}", new_parts.path, new_parts.query, new_parts.fragment))


def source_key(source: str) -> str:
    """The physical stream a link points to, without user name or password:
    rtsp://admin:x@192.168.1.64/stream1 and rtsp://viewer:y@192.168.1.64:554/stream1
    are the same camera. Used to stop two banquets (or two live events)
    claiming the same camera. Video files compare by their full path."""
    s = (source or "").strip()
    try:
        parts = urlsplit(s)
    except ValueError:
        return s
    scheme = parts.scheme.lower()
    if scheme in ("rtsp", "rtsps", "http", "https") and parts.hostname:
        default = {"rtsp": 554, "rtsps": 322, "http": 80, "https": 443}[scheme]
        try:
            port = parts.port or default
        except ValueError:
            port = default
        group = "rtsp" if scheme.startswith("rtsp") else "http"
        path = parts.path.rstrip("/") or "/"
        return f"{group}://{parts.hostname.lower()}:{port}{path}" + (f"?{parts.query}" if parts.query else "")
    return os.path.normcase(os.path.abspath(s)) if s else ""


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s or "camera"


class CameraManager:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    # -- reading ---------------------------------------------------------------
    def load(self) -> list[CameraConfig]:
        return load_cameras(self.path)

    def get(self, cam_id: str) -> CameraConfig | None:
        return next((c for c in self.load() if c.id == cam_id), None)

    def mtime(self) -> float:
        try:
            return self.path.stat().st_mtime
        except FileNotFoundError:
            return 0.0

    @staticmethod
    def public_view(cam: CameraConfig) -> dict:
        d = asdict(cam)
        d["source"] = mask_source(cam.source)
        d["is_file"] = cam.is_file
        return d

    # -- writing ---------------------------------------------------------------
    def _save(self, cams: list[CameraConfig]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        defaults = {f.name: f.default for f in fields(CameraConfig) if f.default is not f.default_factory}  # type: ignore[comparison-overlap]
        out = []
        for c in cams:
            d = asdict(c)
            # Keep the file short: leave out settings that are at their default.
            d = {k: v for k, v in d.items() if k in ("id", "source") or v != defaults.get(k) and v not in ({}, None)}
            out.append(d)
        text = HEADER + "\n" + yaml.safe_dump({"cameras": out}, sort_keys=False, allow_unicode=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".cameras.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)

    def add(self, data: dict) -> CameraConfig:
        with self._lock:
            cams = self.load()
            data = dict(data)
            if not data.get("id"):
                base = slugify(data.get("name") or "camera")
                cam_id, n = base, 2
                while any(c.id == cam_id for c in cams):
                    cam_id, n = f"{base}-{n}", n + 1
                data["id"] = cam_id
            if any(c.id == data["id"] for c in cams):
                raise ValueError(f"a camera with id '{data['id']}' already exists")
            if MASK in (data.get("source") or ""):
                raise ValueError("enter the full camera link including the password")
            cam = self._build(data)
            cams.append(cam)
            self._save(cams)
            return cam

    def update(self, cam_id: str, data: dict) -> CameraConfig:
        with self._lock:
            cams = self.load()
            for i, old in enumerate(cams):
                if old.id == cam_id:
                    merged = asdict(old)
                    merged.update({k: v for k, v in data.items() if k != "id"})
                    if "source" in data:
                        merged["source"] = merge_source(data["source"], old.source)
                    cams[i] = self._build(merged)
                    self._save(cams)
                    return cams[i]
            raise KeyError(cam_id)

    def remove(self, cam_id: str) -> None:
        with self._lock:
            cams = self.load()
            left = [c for c in cams if c.id != cam_id]
            if len(left) == len(cams):
                raise KeyError(cam_id)
            self._save(left)

    @staticmethod
    def _build(data: dict) -> CameraConfig:
        known = {f.name for f in fields(CameraConfig)}
        cam = CameraConfig(**{k: v for k, v in data.items() if k in known})
        cam.source = (cam.source or "").strip()
        cam.role = normalize_role(cam.role)
        if cam.role in ("entry", "exit") and not cam.line:
            cam.line = [[0.0, 0.6], [1.0, 0.6]]
        if cam.role == "monitoring":
            cam.line = None  # monitoring cameras never count entries or exits
        if cam.detection_fps in ("", 0):
            cam.detection_fps = None
        validate_camera(cam)
        return cam


def validate_source(source: str) -> str:
    """A camera link must look like rtsp://[user:password@]host[:port]/path
    (rtsps, http and https MJPEG links work too). A local video file is
    accepted for testing with recorded footage."""
    s = (source or "").strip()
    if not s:
        raise ValueError("enter the camera's RTSP link, e.g. rtsp://user:password@192.168.1.64:554/stream1")
    if any(ch.isspace() for ch in s):
        raise ValueError("the camera link can't contain spaces")
    try:
        parts = urlsplit(s)
        port = parts.port
    except ValueError:
        raise ValueError("that camera link isn't valid (check the port number)")
    if parts.scheme.lower() in ("rtsp", "rtsps", "http", "https"):
        if not parts.hostname:
            raise ValueError("the camera link needs an address, e.g. rtsp://192.168.1.64:554/stream1")
        if port is not None and not (0 < port < 65536):
            raise ValueError("the port number must be between 1 and 65535")
        return s
    if parts.scheme and len(parts.scheme) > 1:  # e.g. ftp://, not a Windows drive letter
        raise ValueError("the camera link must start with rtsp:// (or rtsps://, http://, https://)")
    if Path(s).is_file():
        return s  # recorded video, for testing
    raise ValueError("the camera link must start with rtsp://, e.g. rtsp://user:password@192.168.1.64:554/stream1")


class DbCameraManager:
    """Cameras of one event, stored in PostgreSQL (table `cameras`). Same
    interface as CameraManager. Every change bumps events.cameras_version so
    the processor reloads the cameras within a couple of seconds."""

    COLS = ("id", "name", "role", "source", "location", "line", "in_side", "zones", "enabled", "detection",
            "detection_fps", "loop", "realtime")

    def __init__(self, db, event_slug: str):
        self.db = db
        self.event_slug = event_slug
        self._lock = threading.Lock()

    def _event_id(self) -> int:
        row = self.db.execute("SELECT id FROM events WHERE slug = %s", (self.event_slug,), fetch="one")
        if not row:
            raise KeyError(self.event_slug)
        return row[0]

    @staticmethod
    def _cam(r) -> CameraConfig:
        d = dict(zip(DbCameraManager.COLS, r))
        d["zones"] = d["zones"] or {}
        d["detection_fps"] = float(d["detection_fps"]) if d["detection_fps"] is not None else None
        return CameraConfig(**d)

    # -- reading ---------------------------------------------------------------
    def load(self) -> list[CameraConfig]:
        try:
            eid = self._event_id()
        except KeyError:
            return []
        rows = self.db.execute(
            f"SELECT {', '.join(self.COLS)} FROM cameras WHERE event_id = %s ORDER BY position, created_at, id", (eid,), fetch="all")
        return [self._cam(r) for r in rows]

    def get(self, cam_id: str) -> CameraConfig | None:
        return next((c for c in self.load() if c.id == cam_id), None)

    def version(self) -> int:
        row = self.db.execute("SELECT cameras_version FROM events WHERE slug = %s", (self.event_slug,), fetch="one")
        return int(row[0]) if row else -1

    public_view = staticmethod(CameraManager.public_view)

    # -- writing ---------------------------------------------------------------
    def _values(self, cam: CameraConfig) -> list:
        import json

        return [cam.name, cam.role, cam.source, cam.location, json.dumps(cam.line) if cam.line else None, cam.in_side,
                json.dumps(cam.zones or {}), cam.enabled, cam.detection, cam.detection_fps, cam.loop, cam.realtime]

    def insert(self, cam: CameraConfig) -> CameraConfig:
        eid = self._event_id()
        with self.db._lock:
            with self.db.transaction():
                with self.db._conn.cursor() as cur:
                    cur.execute(
                        """INSERT INTO cameras (event_id, id, name, role, source, location, line, in_side, zones, enabled,
                                                detection, detection_fps, loop, realtime, position)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                   (SELECT coalesce(max(position), 0) + 1 FROM cameras WHERE event_id = %s))""",
                        [eid, cam.id, *self._values(cam), eid],
                    )
                    cur.execute("UPDATE events SET cameras_version = cameras_version + 1 WHERE id = %s", (eid,))
        return cam

    def add(self, data: dict) -> CameraConfig:
        with self._lock:
            cams = self.load()
            data = dict(data)
            name = " ".join(str(data.get("name") or "").split())
            if not name:
                raise ValueError("enter a camera name, e.g. ENTRY, EXIT, HALL or BUFFET")
            if any((c.name or c.id).lower() == name.lower() for c in cams):
                raise ValueError(f"this event already has a camera called '{name}'")
            data["name"] = name
            if MASK in (data.get("source") or ""):
                raise ValueError("enter the full camera link including the password")
            data["source"] = validate_source(data.get("source", ""))
            base = slugify(name)
            cam_id, n = base, 2
            while any(c.id == cam_id for c in cams):
                cam_id, n = f"{base}-{n}", n + 1
            data["id"] = cam_id
            return self.insert(self._build(data))

    def update(self, cam_id: str, data: dict) -> CameraConfig:
        with self._lock:
            cams = self.load()
            old = next((c for c in cams if c.id == cam_id), None)
            if old is None:
                raise KeyError(cam_id)
            merged = asdict(old)
            merged.update({k: v for k, v in data.items() if k != "id"})
            if "name" in data:
                name = " ".join(str(data.get("name") or "").split())
                if not name:
                    raise ValueError("enter a camera name")
                if any(c.id != cam_id and (c.name or c.id).lower() == name.lower() for c in cams):
                    raise ValueError(f"this event already has a camera called '{name}'")
                merged["name"] = name
            if "source" in data:
                merged["source"] = validate_source(merge_source(data["source"], old.source))
            cam = self._build(merged)
            eid = self._event_id()
            with self.db._lock:
                with self.db.transaction():
                    with self.db._conn.cursor() as cur:
                        cur.execute(
                            """UPDATE cameras SET name = %s, role = %s, source = %s, location = %s, line = %s, in_side = %s,
                                   zones = %s, enabled = %s, detection = %s, detection_fps = %s, loop = %s, realtime = %s
                               WHERE event_id = %s AND id = %s""",
                            [*self._values(cam), eid, cam_id],
                        )
                        cur.execute("UPDATE events SET cameras_version = cameras_version + 1 WHERE id = %s", (eid,))
            return cam

    def remove(self, cam_id: str) -> None:
        with self._lock:
            eid = self._event_id()
            with self.db._lock:
                with self.db.transaction():
                    with self.db._conn.cursor() as cur:
                        cur.execute("DELETE FROM cameras WHERE event_id = %s AND id = %s RETURNING id", (eid, cam_id))
                        if cur.fetchone() is None:
                            raise KeyError(cam_id)
                        cur.execute("UPDATE events SET cameras_version = cameras_version + 1 WHERE id = %s", (eid,))

    _build = staticmethod(CameraManager._build)
