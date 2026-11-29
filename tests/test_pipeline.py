"""End-to-end test of the processing loop with fake AI models."""

import numpy as np
from conftest import near, unit

from headcounter.config import CameraConfig, Settings
from headcounter.models import Detection, Face
from headcounter.pipeline import DryRunStore, Processor


class FakeFace:
    """Bright crops (the drawn person) have a face; the dark background doesn't."""

    def __init__(self, faces):
        self.faces = faces

    def __call__(self, crop):
        return self.faces.get(200) if crop.mean() > 100 else None


def frame_with(people, h=720, w=1280):
    img = np.random.default_rng(0).integers(0, 30, (h, w, 3), dtype=np.uint8)
    for (x1, y1, x2, y2), shade in people:
        img[y1:y2, x1:x2] = shade
        # A little texture so photos have sharpness.
        img[y1:y2:4, x1:x2] = shade // 2
    return img


def test_guest_walks_in_is_counted_once_and_photographed(tmp_path):
    s = Settings()
    s.event_slug = "test"
    s.photo_root = str(tmp_path)
    s.min_track_frames = 1
    s.checkpoint_seconds = 0
    gate = CameraConfig(id="entrance", source="x.mp4", role="gate", line=[[0, 0.5], [1, 0.5]], in_side="right")
    hall = CameraConfig(id="hall", source="y.mp4", role="roaming", zones={"buffet": [[0, 0], [1, 0], [1, 1], [0, 1]]})
    alice = unit(1)
    faces = {200: Face(alice, 0.9, (0, 0, 10, 10))}
    store = DryRunStore()
    p = Processor(s, [gate, hall], store, tracker=None, face_embedder=FakeFace(faces),
                  outfit_embedder=lambda c: unit(500))

    # Alice walks down through the entrance line (y=360px).
    for t, top in enumerate(range(0, 400, 40)):
        box = (500, top, 650, top + 300)
        img = frame_with([((500, top, 650, top + 300), 200)])
        p.process("entrance", img, [Detection(1, box, 0.9)], now=float(t))
    assert p.total_in == 1
    # She's seen again in the hall by a different track.
    faces[200] = Face(near(alice, 0.2, 3), 0.95, (0, 0, 10, 10))
    img = frame_with([((300, 200, 450, 600), 200)])
    p.process("hall", img, [Detection(77, (300, 200, 450, 600), 0.9)], now=100.0)

    snap = p.snapshot()
    assert snap["unique_guests"] == 1
    assert snap["inside"] == 1
    photos = sorted(f.name for f in (tmp_path / "test" / "P-0001").iterdir())
    assert photos == ["entrance.jpg", "hall.jpg"]
