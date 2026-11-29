"""Settings, read from environment variables and the cameras YAML file."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml


def load_env_file(path: str | Path = ".env") -> None:
    """Read KEY=VALUE lines from .env into the environment.

    Lets every command run the same way on Windows and Linux without a
    shell `source` step. Variables already set in the environment win.
    """
    p = Path(path)
    if not p.is_file():
        return
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _env_float(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


def _env_int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


@dataclass
class CameraConfig:
    id: str
    source: str
    name: str = ""
    role: str = "roaming"  # "gate" or "roaming"
    line: list[list[float]] | None = None
    in_side: str = "right"
    zones: dict[str, list[list[float]]] = field(default_factory=dict)
    loop: bool = False
    # Files only: True replays at recorded speed (frames may be skipped if the
    # machine is slow, like live cameras). False processes every frame.
    realtime: bool = True

    @property
    def is_file(self) -> bool:
        return not self.source.lower().startswith(("rtsp://", "rtsps://", "http://", "https://"))


@dataclass
class Settings:
    event_slug: str = field(default_factory=lambda: _env("EVENT_SLUG", "test-event"))
    event_name: str = field(default_factory=lambda: _env("EVENT_NAME", "Test event"))
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", "postgresql://headcounter:headcounter@localhost:5432/headcounter"))
    redis_url: str = field(default_factory=lambda: _env("REDIS_URL", "redis://localhost:6379/0"))
    cameras_file: str = field(default_factory=lambda: _env("CAMERAS_FILE", "config/cameras.yaml"))

    device: str = field(default_factory=lambda: _env("DEVICE", "cpu"))
    yolo_model: str = field(default_factory=lambda: _env("YOLO_MODEL", "yolo11s.pt"))
    yolo_confidence: float = field(default_factory=lambda: _env_float("YOLO_CONFIDENCE", 0.45))
    osnet_weights: str = field(default_factory=lambda: _env("OSNET_WEIGHTS", ""))
    # Where InsightFace keeps its face models (inside the app folder, so the
    # background service and the setup user share one copy).
    models_dir: str = field(default_factory=lambda: _env("MODELS_DIR", "models"))

    face_match_threshold: float = field(default_factory=lambda: _env_float("FACE_MATCH_THRESHOLD", 0.42))
    outfit_match_threshold: float = field(default_factory=lambda: _env_float("OUTFIT_MATCH_THRESHOLD", 0.80))
    min_track_frames: int = field(default_factory=lambda: _env_int("MIN_TRACK_FRAMES", 8))

    photo_root: str = field(default_factory=lambda: _env("PHOTO_ROOT", "data/photos"))
    photo_min_height_px: int = field(default_factory=lambda: _env_int("PHOTO_MIN_HEIGHT_PX", 160))
    photo_replace_margin: float = field(default_factory=lambda: _env_float("PHOTO_REPLACE_MARGIN", 0.05))

    retention_days: int = field(default_factory=lambda: _env_int("RETENTION_DAYS", 21))
    checkpoint_seconds: float = field(default_factory=lambda: _env_float("CHECKPOINT_SECONDS", 5))
    sighting_interval_seconds: float = field(default_factory=lambda: _env_float("SIGHTING_INTERVAL_SECONDS", 10))

    dashboard_user: str = field(default_factory=lambda: _env("DASHBOARD_USER", "admin"))
    dashboard_password: str = field(default_factory=lambda: _env("DASHBOARD_PASSWORD", ""))

    fotoowl_export_dir: str = field(default_factory=lambda: _env("FOTOOWL_EXPORT_DIR", "data/exports/fotoowl"))
    fotoowl_webhook_url: str = field(default_factory=lambda: _env("FOTOOWL_WEBHOOK_URL", ""))
    fotoowl_webhook_secret: str = field(default_factory=lambda: _env("FOTOOWL_WEBHOOK_SECRET", ""))
    fotoowl_api_key: str = field(default_factory=lambda: _env("FOTOOWL_API_KEY", ""))


def load_cameras(path: str | Path) -> list[CameraConfig]:
    data = yaml.safe_load(Path(path).read_text()) or {}
    cams = []
    for raw in data.get("cameras", []):
        cam = CameraConfig(**raw)
        if cam.role not in ("gate", "roaming"):
            raise ValueError(f"camera {cam.id}: role must be 'gate' or 'roaming'")
        if cam.role == "gate" and not cam.line:
            raise ValueError(f"camera {cam.id}: gate cameras need a 'line'")
        if cam.in_side not in ("left", "right"):
            raise ValueError(f"camera {cam.id}: in_side must be 'left' or 'right'")
        cams.append(cam)
    ids = [c.id for c in cams]
    if len(ids) != len(set(ids)):
        raise ValueError("camera ids must be unique")
    return cams
