"""The cross-camera re-ID test mode (headcounter.reid_test), run on small
recorded clips with a stand-in detector and matcher: a clean walk passes,
a different person on one camera makes it fail at that step."""

import json

import cv2
import numpy as np
from conftest import near, unit

from headcounter.config import Settings
from headcounter.models import Detection
from headcounter.pipeline import DryRunStore
from headcounter.reid_test import ReidTest, Step, evaluate, order_cameras, text_report, video_cameras, write_report
from headcounter.storage import EventStorage

W, H, FPS = 640, 360, 10


class BoxFinder:
    """Stand-in for YOLO + ByteTrack: the person is the bright block."""

    kind = "test"

    def detect_batch(self, camera_ids, images):
        out = []
        for img in images:
            ys, xs = np.where(img[..., 1] > 90)
            out.append([Detection(1, (float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())), 0.9)]
                       if len(xs) > 500 else [])
        return out


class ShadeLook:
    kind = "test"

    def __init__(self):
        self.n = 0

    def __call__(self, crop):
        self.n += 1
        shade = int(np.median(crop[crop.shape[0] // 2:, :, 1])) // 20 * 20
        return near(unit(shade), 0.05, self.n)


def clip(path, shade, path_fn, n=40):
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    rng = np.random.default_rng(0)
    for i in range(n + 10):
        img = rng.integers(0, 40, (H, W, 3), dtype=np.uint8)
        if 5 <= i < n + 5:
            x, foot, h = path_fn(i - 5)
            x1, y1 = int(x), int(foot - h)
            img[y1:int(foot), x1:x1 + int(h * 0.4)] = (60, shade, 60)
            img[y1:int(foot):4, x1:x1 + int(h * 0.4)] = (30, shade // 2, 30)  # texture: sharp enough to use
        vw.write(img)
    vw.release()
    return str(path)


def make_clips(tmp_path, hall_shade=200):
    return [
        f"entry={clip(tmp_path / 'entry.mp4', 200, lambda i: (300, 120 + i * 6, 110))}",   # down across y=0.55
        f"hall={clip(tmp_path / 'hall.mp4', hall_shade, lambda i: (100 + i * 8, 300, 150))}",
        f"buffet={clip(tmp_path / 'buffet.mp4', 200, lambda i: (500 - i * 6, 320, 140))}",
        f"exit={clip(tmp_path / 'exit.mp4', 200, lambda i: (300, 350 - i * 6, 150 - i))}",  # up across y=0.55
    ]


def run(tmp_path, specs):
    s = Settings()
    s.event_slug = "reid-test-x"
    s.photo_root = str(tmp_path / "photos")
    s.min_track_frames, s.min_track_seconds, s.min_track_samples = 4, 0.4, 2
    s.crossing_confirm_frames, s.detection_fps = 2, 10
    s.photo_min_height_px = 80  # small test clips
    s.colour_correction = False  # the stand-in matcher reads the exact shade
    s.reid_match_threshold, s.reid_new_threshold = 0.78, 0.62
    pairs = video_cameras(specs, {})
    steps = [Step(c) for c, _ in pairs]
    storage = EventStorage(tmp_path / "events", s.event_slug)
    t = ReidTest(s, steps, DryRunStore(), storage, BoxFinder(), ShadeLook(), s.event_slug, "recorded clips")
    t.run_videos([p for _, p in pairs], gap=15)
    r = evaluate(t)
    r["when"] = "now"
    return t, r


def test_same_person_on_four_cameras_passes_and_writes_a_report(tmp_path):
    t, r = run(tmp_path, make_clips(tmp_path))
    assert r["passed"], text_report(r)
    assert r["guest"] == "GUEST_001"
    assert [s["role"] for s in r["steps"]] == ["entry", "monitoring", "monitoring", "exit"]
    assert r["counts"]["unique_guests"] == 1 and r["counts"]["total_in"] == 1 and r["counts"]["total_out"] == 1
    photos = sorted(p.name for p in (t.storage.person_dir("GUEST_001") / "photos").iterdir())
    assert {n.split("_")[1].lower() for n in photos} == {"entry", "hall", "buffet", "exit"}
    write_report(r, tmp_path / "report")
    assert "PASS" in (tmp_path / "report" / "report.txt").read_text()
    assert json.loads((tmp_path / "report" / "report.json").read_text())["passed"] is True
    assert "<img" in (tmp_path / "report" / "report.html").read_text()


def test_a_different_person_on_the_hall_camera_fails_at_that_step(tmp_path):
    _, r = run(tmp_path, make_clips(tmp_path, hall_shade=120))
    assert not r["passed"]
    by_cam = {s["camera_id"]: s for s in r["steps"]}
    assert by_cam["entry"]["ok"] and not by_cam["hall"]["ok"]
    # Only an ENTRY crossing creates a guest: the stranger in the hall is not
    # a second guest, it is an unmatched observation sent to review.
    assert next(c for c in r["overall"] if c["check"].startswith("exactly one guest"))["ok"]
    assert not next(c for c in r["overall"] if c["check"].startswith("nothing sent to review"))["ok"]


def test_walking_order_is_entry_monitoring_exit_or_as_given():
    from headcounter.config import CameraConfig

    cams = [CameraConfig(id="x", source="a", name="Exit", role="exit"),
            CameraConfig(id="h", source="b", name="Hall", role="monitoring"),
            CameraConfig(id="b", source="c", name="Buffet", role="monitoring"),
            CameraConfig(id="e", source="d", name="Entrance", role="entry"),
            CameraConfig(id="off", source="e", name="Parking", role="monitoring", enabled=False)]
    assert [c.name for c in order_cameras(cams, None)] == ["Entrance", "Hall", "Buffet", "Exit"]
    assert [c.name for c in order_cameras(cams, ["entrance", "Buffet", "hall", "EXIT"])] == ["Entrance", "Buffet", "Hall", "Exit"]
