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

from .config import CameraConfig, load_cameras, validate_camera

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
        if cam.role == "gate" and not cam.line:
            cam.line = [[0.0, 0.6], [1.0, 0.6]]
        if cam.role != "gate":
            cam.line = cam.line or None
        if cam.detection_fps in ("", 0):
            cam.detection_fps = None
        validate_camera(cam)
        return cam
