"""Live data shared between the camera processor and the dashboard.

* LiveHub keeps, in memory, the latest detection boxes and JPEG frame per
  camera, camera health, and a rolling list of activity events. The
  processor's private web server (live_server.py) hands these to the
  dashboard, which forwards them to browsers over WebSocket (metadata) and
  MJPEG (video).
* DetectionEventService turns what the processor sees into activity events
  ("new track", "matched guest", "camera disconnected", ...), publishes them
  live and saves them to the database for the Detection Logs page.

Nothing here is simulated: every event comes from a real frame or a real
connection change.
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
import uuid
from collections import Counter, deque

log = logging.getLogger(__name__)

# Event types and the wording shown to people.
EVENT_TYPES = {
    "track_created": "New person detected (camera track started)",
    "track_updated": "Person track updated",
    "track_lost": "Person left the camera view",
    "guest_new": "New guest confirmed",
    "guest_matched": "Recognised an existing guest",
    "guest_merged": "Duplicate guest IDs merged",
    "match_uncertain": "Uncertain match (not counted)",
    "review_queued": "Sent for review (not counted)",
    "zone_entered": "Entered zone",
    "line_crossed": "Crossed the entry line",
    "entry_confirmed": "Entry confirmed",
    "exit_confirmed": "Exit confirmed",
    "crossing_ignored": "Repeat crossing ignored",
    "crossing_unresolved": "Crossing not counted",
    "camera_connecting": "Connecting to camera",
    "camera_connected": "Camera connected",
    "camera_reconnected": "Camera reconnected",
    "camera_disconnected": "Camera disconnected",
}


class LiveHub:
    def __init__(self, max_events: int = 300):
        self._cond = threading.Condition()
        self._seq = itertools.count(1)
        self.version = 0
        # Changes on every processor start, so the dashboard knows that
        # version numbers started again and takes a full snapshot.
        self.boot = uuid.uuid4().hex
        self.events: deque[dict] = deque(maxlen=max_events)
        self.detections: dict[str, dict] = {}   # camera -> latest metadata (with "v")
        self.cameras: dict[str, dict] = {}      # camera -> health/stats (with "v")
        self.removed: dict[str, int] = {}       # camera -> version it was removed at
        self.jpegs: dict[str, tuple[int, bytes]] = {}
        self.viewers: Counter = Counter()
        self.summary: dict = {}

    def _bump(self) -> int:
        self.version = next(self._seq)
        self._cond.notify_all()
        return self.version

    # -- writers (processor main loop) -----------------------------------------
    def publish_event(self, event: dict) -> dict:
        with self._cond:
            event = {**event, "v": self.version + 1}
            self.events.append(event)
            self._bump()
        return event

    def publish_detections(self, camera_id: str, meta: dict) -> None:
        with self._cond:
            self.detections[camera_id] = {**meta, "v": self.version + 1}
            self._bump()

    def set_camera(self, camera_id: str, info: dict) -> None:
        with self._cond:
            self.cameras[camera_id] = {**info, "v": self.version + 1}
            self.removed.pop(camera_id, None)
            self._bump()

    def set_summary(self, summary: dict) -> None:
        with self._cond:
            self.summary = {**summary, "v": self.version + 1}
            self._bump()

    def remove_camera(self, camera_id: str) -> None:
        with self._cond:
            self.cameras.pop(camera_id, None)
            self.detections.pop(camera_id, None)
            self.jpegs.pop(camera_id, None)
            self.removed[camera_id] = self.version + 1
            self._bump()

    def publish_jpeg(self, camera_id: str, data: bytes) -> None:
        with self._cond:
            self.jpegs[camera_id] = (self.version + 1, data)
            self._bump()

    def wants_video(self, camera_id: str) -> bool:
        return self.viewers[camera_id] > 0

    # -- readers (private web server threads) ----------------------------------------
    def updates(self, since: int, timeout: float = 10.0) -> dict:
        """Everything that changed after version `since` (waits up to `timeout`)."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while self.version <= since:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._cond.wait(left)
            return {
                "boot": self.boot,
                "version": self.version,
                "events": [e for e in self.events if e["v"] > since],
                "detections": {k: v for k, v in self.detections.items() if v["v"] > since},
                "cameras": {k: v for k, v in self.cameras.items() if v["v"] > since},
                "removed": [k for k, v in self.removed.items() if v > since],
                "summary": self.summary if self.summary.get("v", 0) > since else None,
            }

    def snapshot(self) -> dict:
        with self._cond:
            return {
                "boot": self.boot,
                "version": self.version,
                "events": list(self.events),
                "detections": dict(self.detections),
                "cameras": dict(self.cameras),
                "removed": [],
                "summary": self.summary or None,
            }

    def next_jpeg(self, camera_id: str, after: int, timeout: float = 5.0) -> tuple[int, bytes] | None:
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                item = self.jpegs.get(camera_id)
                if item and item[0] > after:
                    return item
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._cond.wait(left)


class DetectionEventService:
    def __init__(self, hub: LiveHub, store=None, camera_names: dict[str, str] | None = None, clock=time.time):
        self.hub = hub
        self.store = store
        self.names = camera_names if camera_names is not None else {}
        self.clock = clock

    def emit(
        self,
        type_: str,
        camera_id: str,
        *,
        track_id: int | None = None,
        person_id: str | None = None,
        confidence: float | None = None,
        detail: str = "",
        extra: dict | None = None,
        at: float | None = None,
    ) -> dict:
        message = EVENT_TYPES.get(type_, type_)
        if detail:
            message = f"{message}: {detail}"
        event = {
            "at": at if at is not None else self.clock(),
            "type": type_,
            "camera_id": camera_id,
            "camera_name": self.names.get(camera_id, camera_id),
            "track_id": track_id,
            "person_id": person_id,
            "confidence": None if confidence is None else round(float(confidence), 3),
            "message": message,
            "extra": extra or {},
        }
        self.hub.publish_event(event)
        if self.store is not None and hasattr(self.store, "add_detection_event"):
            try:
                self.store.add_detection_event(event)
            except Exception as exc:  # noqa: BLE001 - never let logging stop counting
                log.warning("could not save activity event: %s", exc)
        return event
