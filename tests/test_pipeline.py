"""End-to-end tests of the processing loop with fake AI models: frames in,
confirmed people, entries/exits, People folders and the review queue out."""

import json

import numpy as np
from conftest import near, unit

from headcounter.config import CameraConfig, Settings
from headcounter.models import Detection
from headcounter.pipeline import DryRunStore, Processor
from headcounter.storage import EventStorage


class FakeLook:
    """Body re-ID stand-in: the drawn person's shade decides who it is."""

    kind = "test"

    def __init__(self, looks=None):
        self.looks = looks or {}
        self.n = 0

    def __call__(self, crop):
        self.n += 1
        shade = int(np.median(crop[crop.shape[0] // 2:, :, 0]))
        base = self.looks.get(shade, unit(shade))
        return near(base, 0.2, self.n)


def frame_with(people, h=720, w=1280):
    img = np.random.default_rng(0).integers(0, 30, (h, w, 3), dtype=np.uint8)
    for (x1, y1, x2, y2), shade in people:
        img[y1:y2, x1:x2] = shade
        img[y1:y2:4, x1:x2] = shade // 2  # texture so photos are sharp
        img[y1 + (y2 - y1) // 2: y2, x1:x2:5] = shade  # keep the lower-half median at `shade`
    return img


def settings(tmp_path):
    s = Settings()
    s.event_slug = "test"
    s.photo_root = str(tmp_path / "photos")
    s.min_track_frames = 6
    s.min_track_seconds = 0.5
    s.min_track_samples = 3
    s.checkpoint_seconds = 0
    s.crossing_confirm_frames = 2
    s.reid_match_threshold, s.reid_new_threshold = 0.78, 0.62
    # The stand-in re-ID reads the exact drawn shade, so colour correction is
    # tested on its own (test_colour.py and the colour tests below).
    s.colour_correction = False
    return s


GATE = CameraConfig(id="entrance", source="x.mp4", role="entry", line=[[0, 0.5], [1, 0.5]], in_side="right")
HALL = CameraConfig(id="hall", source="y.mp4", role="monitoring", zones={"buffet": [[0, 0], [1, 0], [1, 1], [0, 1]]})


def make(tmp_path, store=None, look=None):
    s = settings(tmp_path)
    store = store or DryRunStore()
    storage = EventStorage(tmp_path / "events", s.event_slug)
    p = Processor(s, [GATE, HALL], store, tracker=None, outfit_embedder=look or FakeLook(), storage=storage)
    return p, store, storage


def walk_in(p, t0, track_ids=(1,), shade=200, x=500, jitter=False, cam="entrance"):
    """A person walks down through the entrance line (y = 360 px)."""
    t = t0
    tops = list(range(0, 420, 30))
    for i, top in enumerate(tops):
        tid = track_ids[0] if i < len(tops) // 2 or len(track_ids) == 1 else track_ids[1]
        bottom = top + 300
        if jitter and 5 <= i <= 8:
            bottom = top + (200 if i % 2 else 300)  # legs hidden: box jumps up and down
        box = (x, top, x + 150, bottom)
        p.process(cam, frame_with([(box, shade)]), [Detection(tid, box, 0.9)], now=t)
        t += 0.2
    return t


def finish(p, t):
    p.maybe_checkpoint(t + 60, force=True)


def test_one_person_walking_through_is_one_guest_one_entry_one_folder(tmp_path):
    p, store, storage = make(tmp_path)
    # Jittery box AND ByteTrack switching the number mid-walk: the old
    # version could count this as several entries.
    t = walk_in(p, 0.0, track_ids=(1, 2), jitter=True)
    finish(p, t)
    snap = p.snapshot()
    assert (snap["unique_guests"], snap["total_in"], snap["inside"]) == (1, 1, 1)
    folders = sorted(d.name for d in storage.people_dir.iterdir())
    assert folders == ["GUEST_001"]
    files = sorted(str(f.relative_to(storage.people_dir / "GUEST_001")) for f in (storage.people_dir / "GUEST_001").rglob("*") if f.is_file())
    # A 3-second walk getting closer and clearer: each better shot replaces the
    # one from a moment ago, so one snapshot (more come when a guest stays longer).
    assert files == ["metadata.json", "photos/G-0001_ENTRANCE_01.jpg"]
    meta = json.loads((storage.people_dir / "GUEST_001" / "metadata.json").read_text())
    assert meta["person_id"] == "GUEST_001" and meta["status"] == "inside" and meta["confirmed_entries"] == 1
    assert [c["status"] for c in store.crossings if c["direction"] == "in"].count("confirmed") == 1


def test_person_standing_in_view_for_30_seconds_is_one_guest(tmp_path):
    p, store, storage = make(tmp_path)
    t = walk_in(p, 0.0, shade=180)
    p.maybe_checkpoint(t + 30, force=True)
    box = (300, 200, 450, 600)
    for i in range(150):
        p.process("hall", frame_with([(box, 180)]), [Detection(5, box, 0.9)], now=100 + i * 0.2)
    finish(p, 130.0)
    assert p.snapshot()["unique_guests"] == 1
    assert [d.name for d in storage.people_dir.iterdir()] == ["GUEST_001"]
    assert p.snapshot()["total_in"] == 1  # standing in the hall is not another entry
    assert p.snapshot()["inside"] == 1


def test_same_person_on_another_camera_and_returning_keeps_the_id(tmp_path):
    p, store, storage = make(tmp_path)
    t = walk_in(p, 0.0)
    p.maybe_checkpoint(t + 30, force=True)
    box = (300, 200, 450, 600)
    for i in range(10):
        p.process("hall", frame_with([(box, 200)]), [Detection(77, box, 0.9)], now=100 + i * 0.2)
    p.maybe_checkpoint(200, force=True)
    walk_in(p, 300.0, track_ids=(9,))  # comes in again later with a new track number
    finish(p, 320)
    snap = p.snapshot()
    assert snap["unique_guests"] == 1
    assert snap["total_in"] == 2  # two physical entries, one guest
    assert sorted(f.name for f in (storage.people_dir / "GUEST_001").rglob("*") if f.is_file()) == [
        "G-0001_ENTRANCE_01.jpg", "G-0001_ENTRANCE_02.jpg", "G-0001_HALL_01.jpg", "metadata.json"]  # one snapshot per walk-in


def test_two_people_walking_in_together_are_two_guests(tmp_path):
    p, store, storage = make(tmp_path)
    t = 0.0
    for top in range(0, 420, 30):
        a, b = (300, top, 450, top + 300), (800, top, 950, top + 300)
        p.process("entrance", frame_with([(a, 200), (b, 120)]), [Detection(1, a, 0.9), Detection(2, b, 0.88)], now=t)
        t += 0.2
    finish(p, t)
    snap = p.snapshot()
    assert (snap["unique_guests"], snap["total_in"]) == (2, 2)
    assert sorted(d.name for d in storage.people_dir.iterdir()) == ["GUEST_001", "GUEST_002"]


def test_brief_false_detection_crossing_the_line_is_not_counted(tmp_path):
    p, store, storage = make(tmp_path)
    for i, top in enumerate([150, 200, 250]):  # 3 frames only
        box = (500, top, 650, top + 300)
        p.process("entrance", frame_with([(box, 200)]), [Detection(4, box, 0.5)], now=i * 0.2)
    finish(p, 1.0)
    snap = p.snapshot()
    assert (snap["unique_guests"], snap["total_in"]) == (0, 0)
    assert not storage.people_dir.exists() or not any(storage.people_dir.iterdir())


def test_unconfirmed_track_crossing_is_recorded_as_unresolved(tmp_path):
    p, store, storage = make(tmp_path)
    # Crosses the line clearly but is always overlapped by someone else, so
    # no clean appearance sample: never confirmed as a person.
    t = 0.0
    for top in range(0, 420, 30):
        a = (500, top, 650, top + 300)
        b = (560, top, 710, top + 300)  # big overlap, but not a duplicate box (IoU < 0.7)
        p.process("entrance", frame_with([(a, 200)]), [Detection(1, a, 0.9), Detection(2, b, 0.4)], now=t)
        t += 0.2
    finish(p, t)
    assert p.snapshot()["total_in"] == 0
    assert {c["status"] for c in store.crossings} == {"unresolved"}


def test_uncertain_match_goes_to_review_and_is_not_counted(tmp_path):
    base = unit(1)
    other = unit(2) - (unit(2) @ base) * base
    other /= np.linalg.norm(other)
    lookalike = 0.70 * base + np.sqrt(1 - 0.49) * other
    look = FakeLook({200: base, 120: lookalike})
    look.noise = 0.0
    p, store, storage = make(tmp_path, look=look)
    t = walk_in(p, 0.0, shade=200)
    p.maybe_checkpoint(t + 30, force=True)
    # Different person who looks a lot like GUEST_001: not sure.
    walk_in(p, 100.0, track_ids=(5,), shade=120)
    finish(p, 200)
    snap = p.snapshot()
    assert snap["unique_guests"] == 1 and snap["pending_review"] == 1
    review = [m for m in store.matches if m["status"] == "pending"]
    assert review and review[0]["candidate"] == "GUEST_001"
    assert (storage.review_dir / f"review_{store.matches.index(review[0]) + 1}.jpg").exists()
    assert [c["status"] for c in store.crossings if c["at"] >= 100] == ["unresolved"]


def test_restart_keeps_ids_counts_and_folders(tmp_path):
    p, store, storage = make(tmp_path)
    t = walk_in(p, 0.0)
    finish(p, t)
    # Power cut: new processor, same database (store) and disk.
    p2, _, _ = make(tmp_path, store=store)
    snap = p2.snapshot()
    assert (snap["unique_guests"], snap["total_in"], snap["inside"]) == (1, 1, 1)
    box = (300, 200, 450, 600)
    for i in range(10):
        p2.process("hall", frame_with([(box, 200)]), [Detection(1, box, 0.9)], now=500 + i * 0.2)
    finish(p2, 600)
    assert p2.snapshot()["unique_guests"] == 1
    assert [d.name for d in storage.people_dir.iterdir()] == ["GUEST_001"]


def test_two_cameras_see_the_same_new_person_at_once(tmp_path):
    p, store, storage = make(tmp_path)
    b = (300, 200, 450, 600)
    t = 0.0
    for top in range(0, 420, 30):  # walks in at the entrance while the hall camera also sees them
        a = (500, top, 650, top + 300)
        p.process("entrance", frame_with([(a, 200)]), [Detection(1, a, 0.9)], now=t)
        p.process("hall", frame_with([(b, 200)]), [Detection(3, b, 0.9)], now=t)
        t += 0.2
    for i in range(10):
        p.process("hall", frame_with([(b, 200)]), [Detection(3, b, 0.9)], now=t + i * 0.2)
    finish(p, 10)
    assert p.snapshot()["unique_guests"] == 1
    assert [d.name for d in storage.people_dir.iterdir()] == ["GUEST_001"]


def test_duplicate_box_on_one_person_is_one_detection(tmp_path):
    p, store, storage = make(tmp_path)
    t = walk_in(p, 0.0)
    box, dup = (500, 100, 650, 400), (505, 102, 652, 405)
    for i in range(12):
        p.process("hall", frame_with([(box, 200)]), [Detection(1, box, 0.9), Detection(2, dup, 0.6)], now=t + 5 + i * 0.2)
    finish(p, t + 10)
    assert p.snapshot()["unique_guests"] == 1
    assert p.camera_stats("hall")["total_detections"] == 12


def test_same_uncertain_look_again_is_one_review_item(tmp_path):
    base = unit(1)
    other = unit(2) - (unit(2) @ base) * base
    other /= np.linalg.norm(other)
    look = FakeLook({200: base, 120: 0.70 * base + np.sqrt(1 - 0.49) * other})
    p, store, storage = make(tmp_path, look=look)
    t = walk_in(p, 0.0, shade=200)
    p.maybe_checkpoint(t + 30, force=True)
    box = (300, 200, 450, 600)
    for start, tid in ((100, 5), (120, 6)):  # standing in the hall, new track number later
        for i in range(10):
            p.process("hall", frame_with([(box, 120)]), [Detection(tid, box, 0.9)], now=start + i * 0.2)
        p.maybe_checkpoint(start + 15, force=True)
    assert [m["status"] for m in store.matches if m["status"] == "pending"] == ["pending"]
    assert p.snapshot()["unique_guests"] == 1
