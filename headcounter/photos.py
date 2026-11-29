"""Keeps the single best photo of each person from each camera.

Layout on disk:  <PHOTO_ROOT>/<event>/<person_id>/<camera_id>.jpg

* One folder per person, holding only that person's photos.
* One photo per camera. A newer crop replaces it only if it scores higher
  (sharper, bigger, more frontal face) by PHOTO_REPLACE_MARGIN.
* A crop is skipped when another person's box overlaps it noticeably, so a
  photo never shows two guests.
* Files are written to a temp file and atomically renamed, so a power cut
  can never leave a half-written JPEG behind.
"""

from __future__ import annotations

import os
import shutil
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


def quality_score(img: np.ndarray, face_frontal: float | None) -> float:
    """0..~1. Sharpness and size matter; a clear frontal face matters most."""
    h = img.shape[0]
    sharp = min(1.0, sharpness(img) / 300.0)
    size = min(1.0, h / 480.0)
    face = 0.0 if face_frontal is None else max(0.0, min(1.0, face_frontal))
    return round(0.30 * sharp + 0.20 * size + 0.50 * face, 4)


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
        root: str | Path,
        event_slug: str,
        min_height_px: int = 160,
        replace_margin: float = 0.05,
        max_overlap: float = 0.15,
    ):
        self.root = Path(root)
        self.event_slug = event_slug
        self.min_height_px = min_height_px
        self.replace_margin = replace_margin
        self.max_overlap = max_overlap
        self._scores: dict[tuple[str, str], float] = {}
        self._lock = threading.Lock()

    def path_for(self, person_id: str, camera_id: str) -> Path:
        return self.root / self.event_slug / person_id / f"{camera_id}.jpg"

    def load_scores(self, rows) -> None:
        """Restore best scores after a restart: rows of (person, camera, score)."""
        for person_id, camera_id, score in rows:
            self._scores[(person_id, camera_id)] = float(score)

    def consider(
        self,
        person_id: str,
        camera_id: str,
        image: np.ndarray,
        box: Box,
        other_boxes: list[Box],
        face_frontal: float | None = None,
    ) -> PhotoResult | None:
        """Save this crop if it's the best so far. Returns what was saved."""
        if box[3] - box[1] < self.min_height_px:
            return None
        if any(overlap_fraction(box, o) > self.max_overlap for o in other_boxes):
            return None
        img = crop(image, box)
        if img.size == 0:
            return None
        score = quality_score(img, face_frontal)
        key = (person_id, camera_id)
        with self._lock:
            if score < self._scores.get(key, -1.0) + self.replace_margin:
                return None
            self._scores[key] = score
        path = self.path_for(person_id, camera_id)
        write_jpeg_atomic(path, img)
        return PhotoResult(person_id, camera_id, str(path), score, img.shape[1], img.shape[0])

    def merge(self, source: str, target: str) -> list[PhotoResult]:
        """Move the better photos of `source` into `target`'s folder after an ID merge."""
        moved: list[PhotoResult] = []
        src_dir = self.root / self.event_slug / source
        if not src_dir.exists():
            return moved
        with self._lock:
            for f in sorted(src_dir.glob("*.jpg")):
                cam = f.stem
                s_score = self._scores.pop((source, cam), 0.0)
                t_score = self._scores.get((target, cam), -1.0)
                dest = self.path_for(target, cam)
                if s_score > t_score:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(f, dest)
                    self._scores[(target, cam)] = s_score
                    moved.append(PhotoResult(target, cam, str(dest), s_score, 0, 0))
            shutil.rmtree(src_dir, ignore_errors=True)
        return moved


def write_jpeg_atomic(path: Path, img: np.ndarray, quality: int = 92) -> None:
    import cv2

    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise IOError("JPEG encode failed")
    tmp = path.with_suffix(".jpg.tmp")
    with open(tmp, "wb") as fh:
        fh.write(buf.tobytes())
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
