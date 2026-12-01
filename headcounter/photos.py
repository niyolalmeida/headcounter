"""Keeps the best photos of each person from each camera.

Layout on disk (see storage.py):
    <EVENTS_ROOT>/<event>/People/GUEST_001/photos/GUEST_001_<camera>.jpg
                                                 /GUEST_001_<camera>_2.jpg ...

* One folder per confirmed person, holding only that person's photos.
* Up to PHOTOS_PER_CAMERA snapshots per camera, taken at least
  PHOTO_MIN_GAP_SECONDS apart (different moments and poses). When all are
  taken, a new crop replaces the weakest one only if it scores higher
  (sharper, bigger, whole body in the picture) by PHOTO_REPLACE_MARGIN.
* Crops must show the whole person: not cut off at the left, right or top of
  the picture, not blurred, big enough.
* A crop is skipped when another person's box overlaps it noticeably, so a
  photo never shows two guests.
* Files are written to a temp file and atomically renamed, so a power cut
  can never leave a half-written JPEG behind.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

Box = tuple[float, float, float, float]  # x1, y1, x2, y2 in pixels


def sharpness(img: np.ndarray) -> float:
    import cv2

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def overlap_fraction(box: Box, other: Box) -> float:
    """Fraction of `box` covered by `other`."""
    x1, y1 = max(box[0], other[0]), max(box[1], other[1])
    x2, y2 = min(box[2], other[2]), min(box[3], other[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    area = max(1e-6, (box[2] - box[0]) * (box[3] - box[1]))
    return inter / area


def crop(image: np.ndarray, box: Box, pad: float = 0.04) -> np.ndarray:
    h, w = image.shape[:2]
    bw, bh = box[2] - box[0], box[3] - box[1]
    x1 = int(max(0, box[0] - bw * pad))
    y1 = int(max(0, box[1] - bh * pad))
    x2 = int(min(w, box[2] + bw * pad))
    y2 = int(min(h, box[3] + bh * pad))
    return image[y1:y2, x1:x2].copy()


def quality_score(img: np.ndarray, whole_body: bool = True) -> float:
    """0..~1: sharp, big, and the whole person inside the picture."""
    h = img.shape[0]
    sharp = min(1.0, sharpness(img) / 300.0)
    size = min(1.0, h / 480.0)
    return round(0.45 * sharp + 0.35 * size + (0.20 if whole_body else 0.0), 4)


def touches_edge(box: Box, width: int, height: int, margin: float = 0.01) -> bool:
    """True if the box is cut off by the edge of the picture."""
    mx, my = width * margin, height * margin
    return box[0] <= mx or box[1] <= my or box[2] >= width - mx or box[3] >= height - my


def cut_off(box: Box, width: int, height: int, margin: float = 0.01) -> bool:
    """True if the person is cut off at the left, right or top of the picture
    (half a head or an arm missing). The bottom edge is allowed: people seated
    at tables or close to the camera often have their legs out of view."""
    mx, my = width * margin, height * margin
    return box[0] <= mx or box[1] <= my or box[2] >= width - mx


MIN_SHARPNESS = 12.0  # Laplacian variance below this is a motion-blurred smear


@dataclass
class PhotoResult:
    person_id: str
    camera_id: str
    path: str
    score: float
    width: int
    height: int
    slot: int = 1


class BestShotKeeper:
    def __init__(
        self,
        storage,
        min_height_px: int = 160,
        replace_margin: float = 0.05,
        max_overlap: float = 0.15,
        per_camera: int = 1,
        min_gap_seconds: float = 2.0,
    ):
        self.storage = storage  # storage.EventStorage
        self.min_height_px = min_height_px
        self.replace_margin = replace_margin
        self.max_overlap = max_overlap
        self.per_camera = max(1, per_camera)
        self.min_gap_seconds = min_gap_seconds
        self._slots: dict[tuple[str, str], dict[int, float]] = {}   # (person, camera) -> {slot: score}
        self._last_saved: dict[tuple[str, str], float] = {}
        self._last_slot: dict[tuple[str, str], int] = {}
        self._lock = threading.Lock()

    @property
    def _scores(self) -> dict[tuple[str, str], float]:
        """Best score per (person, camera)."""
        return {k: max(v.values()) for k, v in self._slots.items() if v}

    def path_for(self, person_id: str, camera_id: str, slot: int = 1) -> Path:
        return self.storage.photo_path(person_id, camera_id, slot)

    def load_scores(self, rows) -> None:
        """Restore scores after a restart: rows of (person, camera, score) or
        (person, camera, slot, score)."""
        self._slots.clear()
        for row in rows:
            if len(row) == 4:
                person_id, camera_id, slot, score = row
            else:
                (person_id, camera_id, score), slot = row, 1
            self._slots.setdefault((person_id, camera_id), {})[int(slot)] = float(score)

    def candidate(self, image: np.ndarray, box: Box, other_boxes: list[Box]) -> tuple[np.ndarray, float] | None:
        """A usable crop of only this person and its score, or None."""
        if box[3] - box[1] < self.min_height_px:
            return None
        if any(overlap_fraction(box, o) > self.max_overlap for o in other_boxes):
            return None
        h, w = image.shape[:2]
        if cut_off(box, w, h):
            return None
        img = crop(image, box)
        if img.size == 0 or sharpness(img) < MIN_SHARPNESS:
            return None
        return img, quality_score(img, not touches_edge(box, w, h))

    def consider(self, person_id: str, camera_id: str, image: np.ndarray, box: Box, other_boxes: list[Box]) -> PhotoResult | None:
        """Save this crop if it's the best so far. Returns what was saved."""
        c = self.candidate(image, box, other_boxes)
        return self.save(person_id, camera_id, *c) if c else None

    def save(self, person_id: str, camera_id: str, img: np.ndarray, score: float,
             now: float | None = None) -> PhotoResult | None:
        """Keep this crop if there is a free snapshot slot (and the last one
        was taken a moment ago) or it clearly beats the weakest snapshot."""
        key = (person_id, camera_id)
        with self._lock:
            slots = self._slots.setdefault(key, {})
            best = max(slots.values(), default=-1.0)
            clearly_best = score >= best + self.replace_margin
            recent = now is not None and now - self._last_saved.get(key, -1e18) < self.min_gap_seconds
            if recent and not clearly_best:
                return None  # same moment, same pose: wait for a different shot
            if recent and self._last_slot.get(key) in slots:
                # A clearly better shot of the same moment replaces that
                # moment's snapshot, so the snapshots stay spread out in time.
                slot = self._last_slot[key]
            elif len(slots) < self.per_camera:
                slot = next(i for i in range(1, self.per_camera + 2) if i not in slots)
            else:
                slot = min(slots, key=slots.get)
                if score < slots[slot] + self.replace_margin:
                    return None
            slots[slot] = score
            if now is not None:
                self._last_saved[key] = now
                self._last_slot[key] = slot
        path = self.path_for(person_id, camera_id, slot)
        write_jpeg_atomic(path, img)
        return PhotoResult(person_id, camera_id, str(path), score, img.shape[1], img.shape[0], slot)

    def forget(self, person_id: str, camera_id: str | None = None) -> None:
        with self._lock:
            for key in [k for k in self._slots if k[0] == person_id and (camera_id is None or k[1] == camera_id)]:
                del self._slots[key]
                self._last_saved.pop(key, None)
                self._last_slot.pop(key, None)


def write_jpeg_atomic(path: Path, img: np.ndarray, quality: int = 92) -> None:
    import cv2

    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise IOError("JPEG encode failed")
    from .storage import write_bytes_atomic

    write_bytes_atomic(path, buf.tobytes())


# ---------------------------------------------------------------------------
# Several photos per guest per zone, captured off the tracking thread.
# ---------------------------------------------------------------------------

@dataclass
class _ZoneShots:
    saved: int = 0                 # photos already kept for this guest in this zone
    next_index: int = 1            # next number in the file name (_01, _02 ...)
    next_slot: int = 1             # next database slot for (guest, camera)
    last_saved_at: float | None = None
    pending: tuple | None = None   # (img, score, first_seen_at, zone) best crop of the current moment


class PhotoCapture:
    """Keeps about PHOTOS_PER_CAMERA photos of each confirmed guest in each
    camera zone (G-0001_ENTRY_01.jpg, _02, _03, G-0001_HALL_01.jpg ...).

    The camera loop only hands over the frame and the person's box
    (``offer_frame``, a non-blocking put on a bounded queue). A background
    thread does the rest: quality checks and cropping (the same rules as
    BestShotKeeper: whole person, alone, sharp, big enough), choosing the best
    crop of each moment, JPEG encoding, the atomic file write and the database
    row. If the queue is full the offer is dropped and counted, so photo work
    can never slow down tracking, and a failure here never stops the cameras.

    Moments: the best crop within PHOTO_MIN_GAP_SECONDS becomes one photo, and
    the next photo comes from a later moment, so the photos of one zone are
    different poses rather than near-identical frames. Saved photos are never
    replaced or overwritten.
    """

    def __init__(self, storage, store=None, keeper: BestShotKeeper | None = None, per_zone: int = 3,
                 min_gap_seconds: float = 2.0, queue_size: int = 64, on_saved=None, exporter=None,
                 start: bool = True):
        import queue

        self.storage = storage
        self.store = store
        self.keeper = keeper or BestShotKeeper(storage)
        self.per_zone = max(1, int(per_zone))
        self.min_gap = max(0.1, float(min_gap_seconds))
        self.on_saved = on_saved
        self.exporter = exporter
        self._q: queue.Queue = queue.Queue(maxsize=max(1, queue_size))
        self._shots: dict[tuple[str, str], _ZoneShots] = {}
        self._removed: set[str] = set()
        self._removed_lock = threading.Lock()
        self.dirty: deque[str] = deque()
        self.stats = {"offered": 0, "dropped": 0, "rejected": 0, "saved": 0, "errors": 0,
                      "busy_ms_total": 0.0, "jobs": 0, "max_job_ms": 0.0}
        self._stop = threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        self._thread = None
        if start:
            self._thread = threading.Thread(target=self._run, name="photo-capture", daemon=True)
            self._thread.start()

    # -- camera loop side (must stay cheap) ----------------------------------------
    def offer_frame(self, person_id: str, camera_id: str, zone: str, image: np.ndarray, box: Box,
                    others: list[Box], now: float) -> bool:
        return self._put(("frame", person_id, camera_id, zone, image, box, list(others), now))

    def offer_crop(self, person_id: str, camera_id: str, zone: str, img: np.ndarray, score: float, now: float) -> bool:
        return self._put(("crop", person_id, camera_id, zone, img, score, now))

    def _put(self, job) -> bool:
        import queue

        self.stats["offered"] += 1
        if self._removed and job[1] in self._removed:
            return False
        try:
            self._q.put_nowait(job)
            self._idle.clear()
            return True
        except queue.Full:
            self.stats["dropped"] += 1
            return False

    def forget(self, person_id: str) -> None:
        """A guest deleted or merged on the website: no more photos for them."""
        with self._removed_lock:
            self._removed.add(person_id)
        self._put(("forget", person_id))

    def load(self, rows) -> None:
        """Restore counts after a restart from (person, camera, slot, path) rows,
        so a guest never gets more than the usual number per zone and file
        numbers carry on instead of reusing a name."""
        import re

        for person_id, camera_id, slot, path in rows:
            s = self._shots.setdefault((person_id, camera_id), _ZoneShots())
            s.saved += 1
            s.next_slot = max(s.next_slot, int(slot) + 1)
            m = re.search(r"_([0-9]{2,})\.jpg$", str(path or ""))
            if m:
                s.next_index = max(s.next_index, int(m.group(1)) + 1)

    @property
    def queue_size(self) -> int:
        return self._q.qsize()

    def summary(self) -> dict:
        jobs = max(1, self.stats["jobs"])
        return {"queue": self.queue_size, "queue_max": self._q.maxsize, "offered": self.stats["offered"],
                "dropped": self.stats["dropped"], "saved": self.stats["saved"], "errors": self.stats["errors"],
                "avg_job_ms": round(self.stats["busy_ms_total"] / jobs, 2), "max_job_ms": round(self.stats["max_job_ms"], 2)}

    def drain(self, timeout: float = 10.0) -> bool:
        """Wait until every offered job is handled and the last moments are
        saved (used when an event stops, and by tests)."""
        import time as _t

        if self._thread is None:
            self._work_all()
            self._flush_all()
            return True
        try:
            self._q.put(("flush",), timeout=timeout)  # blocking: a full queue must not skip the final save
            self._idle.clear()
        except Exception:  # noqa: BLE001
            return False
        deadline = _t.monotonic() + timeout
        while _t.monotonic() < deadline:
            if self._q.unfinished_tasks == 0 and self._idle.is_set():
                return True
            _t.sleep(0.01)
        return False

    def stop(self, timeout: float = 5.0) -> None:
        self.drain(timeout)
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    # -- background thread -------------------------------------------------------------
    def _run(self) -> None:
        import queue
        import time as _t

        while not self._stop.is_set():
            try:
                job = self._q.get(timeout=0.5)
            except queue.Empty:
                self._flush_all()  # quiet camera: save the moments still open
                self._idle.set()
                continue
            t0 = _t.perf_counter()
            try:
                self._handle(job)
            except Exception as exc:  # noqa: BLE001 - a photo problem must never stop anything else
                self.stats["errors"] += 1
                log.warning("photo capture: %s", exc)
            finally:
                ms = (_t.perf_counter() - t0) * 1000
                self.stats["busy_ms_total"] += ms
                self.stats["jobs"] += 1
                self.stats["max_job_ms"] = max(self.stats["max_job_ms"], ms)
                self._q.task_done()
                if self._q.unfinished_tasks == 0:
                    self._idle.set()

    def _work_all(self) -> None:
        import queue

        while True:
            try:
                job = self._q.get_nowait()
            except queue.Empty:
                return
            try:
                self._handle(job)
            finally:
                self._q.task_done()

    def _handle(self, job) -> None:
        kind = job[0]
        if kind == "flush":
            self._flush_all()
            return
        if kind == "forget":
            pid = job[1]
            for key in [k for k in self._shots if k[0] == pid]:
                del self._shots[key]
            return
        if kind == "frame":
            _, pid, cam, zone, image, box, others, now = job
            cand = self.keeper.candidate(image, box, others)
            if cand is None:
                self.stats["rejected"] += 1
                return
            img, score = cand
        else:
            _, pid, cam, zone, img, score, now = job
        if pid in self._removed:
            return
        self._consider(pid, cam, zone, img, score, now)

    def _consider(self, pid: str, cam: str, zone: str, img: np.ndarray, score: float, now: float) -> None:
        s = self._shots.setdefault((pid, cam), _ZoneShots())
        if s.saved >= self.per_zone:
            return
        if s.pending is not None:
            p_img, p_score, p_start, p_zone = s.pending
            if now - p_start < self.min_gap:
                if score > p_score:
                    s.pending = (img, score, p_start, zone)
                return
            self._commit(pid, cam, s)  # that moment is over: keep its best crop
            if s.saved >= self.per_zone:
                return
        if s.last_saved_at is not None and now - s.last_saved_at < self.min_gap:
            return  # same moment as the last photo
        s.pending = (img, score, now, zone)

    def _flush_all(self) -> None:
        for (pid, cam), s in list(self._shots.items()):
            if s.pending is not None:
                try:
                    self._commit(pid, cam, s)
                except Exception as exc:  # noqa: BLE001
                    self.stats["errors"] += 1
                    log.warning("photo capture: %s", exc)

    def _commit(self, pid: str, cam: str, s: _ZoneShots) -> None:
        import cv2

        from .storage import write_bytes_new

        img, score, at, zone = s.pending
        s.pending = None
        if pid in self._removed:
            return
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not ok:
            raise IOError("JPEG encode failed")
        data = buf.tobytes()
        for _ in range(100):
            path = self.storage.zone_photo_path(pid, zone or cam, s.next_index)
            s.next_index += 1
            if write_bytes_new(path, data):
                break
        else:
            raise IOError(f"no free photo name for {pid} in {zone}")
        slot = s.next_slot
        s.next_slot += 1
        s.saved += 1
        s.last_saved_at = at
        if pid in self._removed:  # deleted while we were writing: leave nothing behind
            path.unlink(missing_ok=True)
            return
        res = PhotoResult(pid, cam, str(path), score, img.shape[1], img.shape[0], slot)
        if self.store is not None:
            try:
                self.store.upsert_photo(pid, cam, str(path), score, img.shape[1], img.shape[0], slot,
                                        zone=zone, captured_at=at)
            except TypeError:  # an older store without zone/time columns
                self.store.upsert_photo(pid, cam, str(path), score, img.shape[1], img.shape[0], slot)
        self.stats["saved"] += 1
        self.dirty.append(pid)
        if self.exporter is not None:
            try:
                self.exporter.on_photo(pid, cam, str(path), score)
            except Exception as exc:  # noqa: BLE001
                log.warning("photo export: %s", exc)
        if self.on_saved is not None:
            try:
                self.on_saved(res, zone, at)
            except Exception as exc:  # noqa: BLE001
                log.warning("photo event: %s", exc)
