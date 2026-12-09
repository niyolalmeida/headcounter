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


def _env_opt_float(name: str) -> float | None:
    v = os.environ.get(name, "").strip()
    return float(v) if v else None


def _env_int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


# Written into a new .env by the setup scripts (.env.example). Used only to
# create the first admin while the users table is empty.
DEFAULT_DASHBOARD_USER = "admin"
DEFAULT_DASHBOARD_PASSWORD = "admin"


@dataclass
class CameraConfig:
    id: str
    source: str
    name: str = ""
    role: str = "monitoring"  # "entry", "exit" or "monitoring" (exactly one)
    line: list[list[float]] | None = None
    in_side: str = "right"
    zones: dict[str, list[list[float]]] = field(default_factory=dict)
    loop: bool = False
    # Files only: True replays at recorded speed (frames may be skipped if the
    # machine is slow, like live cameras). False processes every frame.
    realtime: bool = True
    location: str = ""            # e.g. "Main gate", "Buffet hall"
    enabled: bool = True          # False: don't connect to this camera at all
    detection: bool = True        # False: show live video only, no AI
    detection_fps: float | None = None  # AI frames per second (None: DETECTION_FPS)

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
    # Folder for downloaded model files (inside the app folder).
    models_dir: str = field(default_factory=lambda: _env("MODELS_DIR", "models"))

    # Unique-person matching on body appearance (no face recognition).
    # Similarity >= REID_MATCH_THRESHOLD: same guest. Below REID_NEW_THRESHOLD:
    # new guest. In between: uncertain, not counted until reviewed. Empty =
    # the right default for the matcher in use (OSNet or colour fallback).
    reid_match_threshold: float | None = field(default_factory=lambda: _env_opt_float("REID_MATCH_THRESHOLD"))
    reid_new_threshold: float | None = field(default_factory=lambda: _env_opt_float("REID_NEW_THRESHOLD"))
    # Evidence needed before a camera track can become a confirmed person.
    min_track_frames: int = field(default_factory=lambda: _env_int("MIN_TRACK_FRAMES", 10))
    min_track_seconds: float = field(default_factory=lambda: _env_float("MIN_TRACK_SECONDS", 1.0))
    min_track_samples: int = field(default_factory=lambda: _env_int("MIN_TRACK_SAMPLES", 3))
    # The same person crossing the entry line the same way again within this
    # many seconds is one entry, not two.
    crossing_debounce_seconds: float = field(default_factory=lambda: _env_float("CROSSING_DEBOUNCE_SECONDS", 20))
    crossing_confirm_frames: int = field(default_factory=lambda: _env_int("CROSSING_CONFIRM_FRAMES", 3))
    # A guest who left one camera may be recognised on the next camera with a
    # slightly lower similarity within this many seconds (camera-transition evidence).
    transition_seconds: float = field(default_factory=lambda: _env_float("TRANSITION_SECONDS", 180.0))
    # Correct each camera's colour cast and brightness before comparing people.
    colour_correction: bool = field(default_factory=lambda: _env("COLOUR_CORRECTION", "on").lower() not in ("0", "off", "false", "no"))
    # Smallest person (pixels tall) used for matching; 0 = automatic (18% of the frame height, 48-96 px).
    reid_min_height_px: int = field(default_factory=lambda: _env_int("REID_MIN_HEIGHT_PX", 0))

    # Older photo folder. People folders go in an "events" folder next to it
    # (or EVENTS_ROOT): <events>/<event>/People/GUEST_001/...
    photo_root: str = field(default_factory=lambda: _env("PHOTO_ROOT", "data/photos"))
    photo_min_height_px: int = field(default_factory=lambda: _env_int("PHOTO_MIN_HEIGHT_PX", 160))
    photo_replace_margin: float = field(default_factory=lambda: _env_float("PHOTO_REPLACE_MARGIN", 0.05))
    # Snapshots kept per guest per camera (the best, taken at different moments).
    photos_per_camera: int = field(default_factory=lambda: max(1, _env_int("PHOTOS_PER_CAMERA", 3)))
    photo_min_gap_seconds: float = field(default_factory=lambda: _env_float("PHOTO_MIN_GAP_SECONDS", 2.0))

    retention_days: int = field(default_factory=lambda: _env_int("RETENTION_DAYS", 21))
    checkpoint_seconds: float = field(default_factory=lambda: _env_float("CHECKPOINT_SECONDS", 5))
    sighting_interval_seconds: float = field(default_factory=lambda: _env_float("SIGHTING_INTERVAL_SECONDS", 10))
    # How many frames per second each camera sends through the AI. Lower it on
    # slower graphics cards or with many cameras.
    detection_fps: float = field(default_factory=lambda: _env_float("DETECTION_FPS", 8))
    # Live video sent to the dashboard (only while someone is watching).
    stream_fps: float = field(default_factory=lambda: _env_float("STREAM_FPS", 10))
    stream_max_width: int = field(default_factory=lambda: _env_int("STREAM_MAX_WIDTH", 960))
    # Private link between the processor and the dashboard (this PC only).
    processor_bind: str = field(default_factory=lambda: _env("PROCESSOR_BIND", "127.0.0.1"))
    processor_port: int = field(default_factory=lambda: _env_int("PROCESSOR_PORT", 8001))
    processor_url: str = field(default_factory=lambda: _env("PROCESSOR_URL", ""))

    # The venue's time zone: event start/end times are entered and shown in it,
    # and the Events page groups events by its calendar days.
    venue_timezone: str = field(default_factory=lambda: _env("VENUE_TIMEZONE", "Asia/Kolkata"))
    # How often the dashboard's scheduler checks for events due to start or end.
    scheduler_interval_seconds: float = field(default_factory=lambda: _env_float("SCHEDULER_INTERVAL_SECONDS", 5))
    # Largest event cover photo accepted (MB).
    cover_max_mb: float = field(default_factory=lambda: _env_float("COVER_MAX_MB", 15))

    # First admin, created once when the users table is empty. Sign-in after
    # that uses the users table. The password is still part of the private
    # link between the dashboard and the camera processor.
    dashboard_user: str = field(default_factory=lambda: _env("DASHBOARD_USER", DEFAULT_DASHBOARD_USER))
    dashboard_password: str = field(default_factory=lambda: _env("DASHBOARD_PASSWORD", DEFAULT_DASHBOARD_PASSWORD))

    fotoowl_export_dir: str = field(default_factory=lambda: _env("FOTOOWL_EXPORT_DIR", "data/exports/fotoowl"))
    fotoowl_webhook_url: str = field(default_factory=lambda: _env("FOTOOWL_WEBHOOK_URL", ""))
    fotoowl_webhook_secret: str = field(default_factory=lambda: _env("FOTOOWL_WEBHOOK_SECRET", ""))
    fotoowl_api_key: str = field(default_factory=lambda: _env("FOTOOWL_API_KEY", ""))

    @property
    def internal_url(self) -> str:
        return self.processor_url or f"http://127.0.0.1:{self.processor_port}"

    @property
    def internal_token(self) -> str:
        """Shared secret for the processor <-> dashboard link, derived from
        settings both programs already read, so no extra setup is needed."""
        import hashlib

        explicit = os.environ.get("INTERNAL_TOKEN")
        if explicit:
            return explicit
        raw = f"headcounter|{self.database_url}|{self.dashboard_password}"
        return hashlib.sha256(raw.encode()).hexdigest()


ROLES = ("entry", "exit", "monitoring")
LEGACY_ROLES = {"gate": "entry", "roaming": "monitoring"}


def normalize_role(role) -> str:
    r = str(role or "monitoring").strip().lower()
    return LEGACY_ROLES.get(r, r)


def validate_camera(cam: CameraConfig) -> None:
    cam.role = normalize_role(cam.role)
    if cam.role not in ROLES:
        raise ValueError(f"camera {cam.id or cam.name}: role must be ENTRY, EXIT or MONITORING")
    if cam.in_side not in ("left", "right"):
        raise ValueError(f"camera {cam.id}: in_side must be 'left' or 'right'")
    if not cam.id or not all(ch.isalnum() or ch in "-_" for ch in cam.id):
        raise ValueError("camera id may only contain letters, numbers, - and _")
    if not cam.source:
        raise ValueError(f"camera {cam.id}: source (RTSP link or video file) is required")
    if cam.detection_fps is not None and not (0.2 <= float(cam.detection_fps) <= 30):
        raise ValueError(f"camera {cam.id}: detection_fps must be between 0.2 and 30")
    for name, poly in (cam.zones or {}).items():
        if len(poly) < 3:
            raise ValueError(f"camera {cam.id}: zone '{name}' needs at least 3 points")
    if cam.line is not None:
        if len(cam.line) != 2 or any(len(p) != 2 for p in cam.line):
            raise ValueError(f"camera {cam.id}: line needs exactly 2 points")
        if any(not (0.0 <= float(v) <= 1.0) for p in cam.line for v in p):
            raise ValueError(f"camera {cam.id}: line points must be inside the picture")
        (ax, ay), (bx, by) = cam.line
        if abs(ax - bx) + abs(ay - by) < 0.02:
            raise ValueError(f"camera {cam.id}: the line's two ends are too close together")


def load_cameras(path: str | Path) -> list[CameraConfig]:
    p = Path(path)
    if not p.exists():
        return []
    data = yaml.safe_load(p.read_text(encoding="utf-8-sig")) or {}
    cams = []
    for raw in data.get("cameras") or []:
        known = {f for f in CameraConfig.__dataclass_fields__}
        cam = CameraConfig(**{k: v for k, v in raw.items() if k in known})
        validate_camera(cam)
        if cam.role in ("entry", "exit") and not cam.line:
            raise ValueError(f"camera {cam.id}: {cam.role} cameras need a 'line'")
        cams.append(cam)
    ids = [c.id for c in cams]
    if len(ids) != len(set(ids)):
        raise ValueError("camera ids must be unique")
    return cams
