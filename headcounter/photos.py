"""Keeps the single best photo of each person from each camera.

Layout on disk (see storage.py):
    <EVENTS_ROOT>/<event>/People/GUEST_001/photos/GUEST_001_<camera>.jpg

* One folder per confirmed person, holding only that person's photos.
* One photo per camera. A newer crop replaces it only if it scores higher
  (sharper, bigger, whole body in the picture) by PHOTO_REPLACE_MARGIN.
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


@dataclass
class PhotoResult:
    person_id: str
    camera_id: str
    path: str
    score: float
    width: int
    height: int


class BestShotKeeper:
    def __init__(
        self,
        storage,
        min_height_px: int = 160,
        replace_margin: float = 0.05,
        max_overlap: float = 0.15,
    ):
        self.storage = storage  # storage.EventStorage
        self.min_height_px = min_height_px
        self.replace_margin = replace_margin
        self.max_overlap = max_overlap
        self._scores: dict[tuple[str, str], float] = {}
        self._lock = threading.Lock()

    def path_for(self, person_id: str, camera_id: str) -> Path:
        return self.storage.photo_path(person_id, camera_id)

    def load_scores(self, rows) -> None:
        """Restore best scores after a restart: rows of (person, camera, score)."""
        for person_id, camera_id, score in rows:
            self._scores[(person_id, camera_id)] = float(score)

    def candidate(self, image: np.ndarray, box: Box, other_boxes: list[Box]) -> tuple[np.ndarray, float] | None:
        """A usable crop of only this person and its score, or None."""
        if box[3] - box[1] < self.min_height_px:
            return None
        if any(overlap_fraction(box, o) > self.max_overlap for o in other_boxes):
            return None
        img = crop(image, box)
        if img.size == 0:
            return None
        h, w = image.shape[:2]
        return img, quality_score(img, not touches_edge(box, w, h))

    def consider(self, person_id: str, camera_id: str, image: np.ndarray, box: Box, other_boxes: list[Box]) -> PhotoResult | None:
        """Save this crop if it's the best so far. Returns what was saved."""
        c = self.candidate(image, box, other_boxes)
        return self.save(person_id, camera_id, *c) if c else None

    def save(self, person_id: str, camera_id: str, img: np.ndarray, score: float) -> PhotoResult | None:
        key = (person_id, camera_id)
        with self._lock:
            if score < self._scores.get(key, -1.0) + self.replace_margin:
                return None
            self._scores[key] = score
        path = self.path_for(person_id, camera_id)
        write_jpeg_atomic(path, img)
        return PhotoResult(person_id, camera_id, str(path), score, img.shape[1], img.shape[0])

    def forget(self, person_id: str, camera_id: str | None = None) -> None:
        with self._lock:
            for key in [k for k in self._scores if k[0] == person_id and (camera_id is None or k[1] == camera_id)]:
                del self._scores[key]


def write_jpeg_atomic(path: Path, img: np.ndarray, quality: int = 92) -> None:
    import cv2

    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise IOError("JPEG encode failed")
    from .storage import write_bytes_atomic

    write_bytes_atomic(path, buf.tobytes())
