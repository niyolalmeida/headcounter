"""Camera ingest: one background thread per camera.

* Live RTSP streams reconnect automatically with exponential backoff, so a
  camera that drops (or a PoE switch that reboots after a power cut) comes
  back on its own.
* Video files are replayed at their recorded frame rate, which is how the
  whole system is tested without live cameras.
* Only the newest frame is kept. If processing falls behind, old frames are
  dropped instead of building up lag.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable

import numpy as np

from .config import CameraConfig

log = logging.getLogger(__name__)


@dataclass
class Frame:
    camera_id: str
    image: np.ndarray
    timestamp: float  # wall-clock seconds (time.time())
    index: int


def _default_opener(source: str):
    import cv2

    if source.lower().startswith("rtsp"):
        # TCP is far more reliable than UDP over busy venue networks.
        import os

        os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
        return cv2.VideoCapture(source, cv2.CAP_FFMPEG)
    return cv2.VideoCapture(source)


class CameraStream:
    def __init__(
        self,
        cam: CameraConfig,
        opener: Callable = _default_opener,
        max_backoff: float = 30.0,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.cam = cam
        self._opener = opener
        self._max_backoff = max_backoff
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._latest: Frame | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.finished = threading.Event()  # set when a file replay reaches the end
        self.connected = False
        self.reconnects = 0
        self._index = 0
        # Health, read by CameraHealthService.
        self.state = "connecting"   # connecting | online | offline | finished | stopped
        self.last_frame_at = 0.0
        self.last_error = ""
        self.frame_size: tuple[int, int] | None = None  # (width, height)
        self._fps_window: list[float] = []

    @property
    def input_fps(self) -> float:
        """Frames per second arriving from the camera (last ~2 seconds)."""
        now = self._clock()
        w = [t for t in self._fps_window if now - t <= 2.0]
        return round(len(w) / 2.0, 1) if w else 0.0

    # -- public API ---------------------------------------------------------
    def start(self) -> "CameraStream":
        self._thread = threading.Thread(target=self._run, name=f"cam-{self.cam.id}", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self.state = "stopped"
        if self._thread:
            self._thread.join(timeout=5)

    def latest(self) -> Frame | None:
        """Return the newest unseen frame, or None."""
        with self._lock:
            frame, self._latest = self._latest, None
        return frame

    # -- internals ----------------------------------------------------------
    def _publish(self, image: np.ndarray) -> None:
        self._index += 1
        now = self._clock()
        self.last_frame_at = now
        self.state = "online"
        self.frame_size = (image.shape[1], image.shape[0])
        self._fps_window.append(now)
        if len(self._fps_window) > 120:
            self._fps_window = [t for t in self._fps_window if now - t <= 2.0]
        with self._lock:
            self._latest = Frame(self.cam.id, image, now, self._index)

    def _run(self) -> None:
        import os

        if self.cam.is_file and not os.path.exists(self.cam.source):
            log.error("camera %s: video file not found: %s (skipping it)", self.cam.id, self.cam.source)
            self.last_error = "video file not found"
            self.state = "offline"
            self.finished.set()
            return
        backoff = 1.0
        while not self._stop.is_set():
            cap = None
            self.state = "connecting"
            try:
                cap = self._opener(self.cam.source)
                if cap is None or not cap.isOpened():
                    raise ConnectionError("could not open source")
                self.connected = True
                backoff = 1.0
                log.info("camera %s connected", self.cam.id)
                ended = self._read_loop(cap)
                if ended and self.cam.is_file and not self.cam.loop:
                    log.info("camera %s: replay finished", self.cam.id)
                    self.state = "finished"
                    self.finished.set()
                    return
            except Exception as exc:  # noqa: BLE001 - keep the camera thread alive
                from .camera_manager import redact

                self.last_error = redact(str(exc))
                log.warning("camera %s error: %s (retry in %.0fs)", self.cam.id, self.last_error, backoff)
            finally:
                self.connected = False
                if self.state != "finished" and not self._stop.is_set():
                    self.state = "offline"
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:  # noqa: BLE001
                        pass
            if self._stop.is_set():
                return
            if self.cam.is_file and self.cam.loop:
                continue
            self.reconnects += 1
            self._sleep(backoff)
            backoff = min(backoff * 2, self._max_backoff)

    def _read_loop(self, cap) -> bool:
        """Read frames until the stream ends (returns True) or fails (raises)."""
        import cv2

        fps = cap.get(cv2.CAP_PROP_FPS) if self.cam.is_file else 0
        frame_period = 1.0 / fps if fps and fps > 0 else 0.0
        next_due = self._clock()
        failures = 0
        while not self._stop.is_set():
            ok, image = cap.read()
            if not ok or image is None:
                if self.cam.is_file:
                    return True
                failures += 1
                if failures >= 25:
                    raise ConnectionError("stream stopped delivering frames")
                self._sleep(0.04)
                continue
            failures = 0
            if self.cam.is_file and not self.cam.realtime:
                # Offline mode: wait until the previous frame was taken.
                while self._latest is not None and not self._stop.is_set():
                    self._sleep(0.002)
                self._publish(image)
                continue
            self._publish(image)
            if frame_period:
                # Replay files in real time so counts behave like live cameras.
                next_due += frame_period
                delay = next_due - self._clock()
                if delay > 0:
                    self._sleep(delay)
                else:
                    next_due = self._clock()
        return False
