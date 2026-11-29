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

import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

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
