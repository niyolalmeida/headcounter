"""One permanent guest ID per person per event, shared by every camera.

Reproduces the bug reported from the venue:

  1. Person A walks in through ENTRY            -> GUEST_001
  2. A walks to the BUFFET                      -> was GUEST_002 (wrong)
  3. Person B walks in through ENTRY            -> was GUEST_001 (wrong)
  4. Person C walks in through ENTRY            -> was GUEST_001 (wrong)

and then walks the full scenario: four cameras (ENTRY, HALL, BUFFET, EXIT),
a camera worker restart, a processor restart, two people walking in side by
side, and the same guest on two cameras at the same moment.

The appearance vectors are deterministic stand-ins (see `LOOKS`): they show
that the decision rules and the ID bookkeeping are right. They do NOT prove
how well OSNet tells real people apart on real CCTV; that is what the
on-site test in the pull request is for.

Runs in memory, and against PostgreSQL too when HEADCOUNTER_TEST_DATABASE_URL
is set (the "restart" then reloads everything from the database).
"""

import os
import threading
import uuid

import numpy as np
import pytest
from conftest import near, unit

from headcounter.config import CameraConfig, Settings
from headcounter.events import LiveHub
from headcounter.identity import format_person_id
from headcounter.models import Detection
from headcounter.pipeline import DryRunStore, Processor
from headcounter.storage import EventStorage

URL = os.environ.get("HEADCOUNTER_TEST_DATABASE_URL")

ENTRY = CameraConfig(id="entry", name="Entry", source="a.mp4", role="entry", line=[[0, 0.5], [1, 0.5]], in_side="right")
HALL = CameraConfig(id="hall", name="Hall", source="b.mp4", role="monitoring")
BUFFET = CameraConfig(id="buffet", name="Buffet", source="c.mp4", role="monitoring")
EXIT = CameraConfig(id="exit", name="Exit", source="d.mp4", role="exit", line=[[0, 0.5], [1, 0.5]], in_side="right")
CAMS = [ENTRY, HALL, BUFFET, EXIT]


def mix(a, b, s):
    """A unit vector with cosine similarity `s` to `a`."""
    b = b - (b @ a) * a
    b /= np.linalg.norm(b)
    v = s * a + np.sqrt(1 - s * s) * b
    return v / np.linalg.norm(v)


A = unit(1)
# Shade drawn on the frame -> what the re-ID model "sees". B and C wear
# outfits like A's (similar dark suits): close to A, but not the same person.
LOOKS = {
    200: A,                       # A at the door
    201: mix(A, unit(4), 0.86),   # A in the hall (other angle and light)
    202: mix(A, unit(5), 0.77),   # A at the buffet: clearly A, yet below "same guest"
    203: mix(A, unit(6), 0.50),   # A at the buffet seen so badly nobody could say (the reported case)
    120: mix(A, unit(2), 0.77),   # B: looks a lot like A
    60: mix(A, unit(3), 0.77),    # C: also looks a lot like A
    30: unit(10),                 # D
    90: unit(11),                 # E
}
SHADE = {"A": 200, "A_hall": 201, "A_buffet": 202, "A_buffet_bad": 203, "B": 120, "C": 60, "D": 30, "E": 90}


class Look:
    kind = "test"

    def __init__(self):
        self.n = 0

    def __call__(self, crop):
        self.n += 1
        shade = int(np.median(crop[crop.shape[0] // 2:, :, 0]))
        return near(LOOKS.get(shade, unit(shade)), 0.2, self.n)


def frame_with(people, h=720, w=1280):
    img = np.random.default_rng(0).integers(0, 30, (h, w, 3), dtype=np.uint8)
    for (x1, y1, x2, y2), shade in people:
        img[y1:y2, x1:x2] = shade
        img[y1:y2:4, x1:x2] = shade // 2
        img[y1 + (y2 - y1) // 2: y2, x1:x2:5] = shade
    return img


def settings(tmp_path, slug):
    s = Settings()
    s.event_slug = slug
    s.photo_root = str(tmp_path / "photos")
    s.min_track_frames, s.min_track_seconds, s.min_track_samples = 6, 0.5, 3
    s.checkpoint_seconds = 0
    s.crossing_confirm_frames = 2
    # The shipped OSNet defaults are 0.70 / 0.55; these stand-in vectors use
    # the same shape of band, unchanged by this fix.
    s.reid_match_threshold, s.reid_new_threshold = 0.78, 0.62
    s.colour_correction = False
    return s


class Venue:
    """The processor (one per event, shared by all four cameras) and its store."""

    def __init__(self, tmp_path, store_factory, slug):
        self.tmp_path, self.factory, self.slug = tmp_path, store_factory, slug
        self.disk = EventStorage(tmp_path / "events", slug)
        self.store = store_factory()
        self.p = self._processor()

    def _processor(self):
        return Processor(settings(self.tmp_path, self.slug), CAMS, self.store, tracker=None, outfit_embedder=Look(),
                         hub=LiveHub(), storage=self.disk)

    def restart_backend(self):
        """Stop the processor (final checkpoint) and start a new one from what was stored."""
        self.p.maybe_checkpoint(10_000, force=True)
        self.p.photo_capture.stop()
        self.store = self.factory(reopen=True)
        self.p = self._processor()

    # -- movement --------------------------------------------------------------
    def walk(self, cam, t0, people, down=True):
        """people: [(track_id, who, x)]. Walk across y = 360 px together."""
        tops = list(range(0, 420, 30))
        if not down:
            tops = tops[::-1]
        t = t0
        for top in tops:
            boxes = [((x, top, x + 150, top + 300), SHADE[who], tid) for tid, who, x in people]
            self.p.process(cam, frame_with([(b, s) for b, s, _ in boxes]), [Detection(tid, b, 0.9) for b, _, tid in boxes],
                           now=t)
            t += 0.2
        return t

    def stand(self, cam, t0, people, frames=12):
        t = t0
        for _ in range(frames):
            boxes = [((x, 200, x + 150, 600), SHADE[who], tid) for tid, who, x in people]
            self.p.process(cam, frame_with([(b, s) for b, s, _ in boxes]), [Detection(tid, b, 0.9) for b, _, tid in boxes],
                           now=t)
            t += 0.2
        return t

    def settle(self, t):
        """Time passes: tracks end, a checkpoint runs."""
        self.p.maybe_checkpoint(t + 10)
        return t + 10

    def who(self, cam, tid):
        tr = self.p.resolver.track(cam, tid)
        return tr.person_id if tr else None

    def guests(self):
        return sorted(self.p.resolver.persons())


def memory_store():
    store = DryRunStore()

    def factory(reopen=False):
        return store  # the same object = what was "saved" survives the restart
    return factory


def postgres_store():
    from headcounter.db import Database, PostgresStore

    slug = f"idflow-{uuid.uuid4().hex[:8]}"

    def factory(reopen=False):
        s = PostgresStore(Database(URL), slug, "ID flow")  # a fresh connection, as after a restart
        s.embedding_model = "test"
        return s
    return factory, slug


@pytest.fixture(params=["memory", "postgres"])
def venue(request, tmp_path):
    if request.param == "memory":
        return Venue(tmp_path, memory_store(), "idflow")
    if not URL:
        pytest.skip("HEADCOUNTER_TEST_DATABASE_URL not set")
    from headcounter.db import Database

    Database(URL).apply_schema()
    factory, slug = postgres_store()
    return Venue(tmp_path, factory, slug)


# ---------------------------------------------------------------------------
def test_the_reported_sequence_gives_three_guests_and_no_buffet_duplicate(venue):
    v = venue
    t = v.walk("entry", 0.0, [(1, "A", 500)])
    assert v.who("entry", 1) == "GUEST_001"
    t = v.settle(t)

    # A at the buffet, seen too poorly to tell: NOT a new guest (only an
    # ENTRY crossing creates one); unmatched, sent to review, not counted.
    t = v.stand("buffet", t + 20, [(1, "A_buffet_bad", 300)])
    assert v.who("buffet", 1) is None
    assert v.p.cams["buffet"].tracks[1].match == "unmatched"
    t = v.settle(t)
    assert v.guests() == ["GUEST_001"]
    assert v.p.snapshot()["pending_review"] == 1

    # B walks in. A is inside, so B can't be A: GUEST_002, not GUEST_001.
    t = v.walk("entry", t + 20, [(2, "B", 500)])
    assert v.who("entry", 2) == "GUEST_002"
    t = v.settle(t)
    # C walks in, looking like A and B: GUEST_003.
    t = v.walk("entry", t + 20, [(3, "C", 500)])
    assert v.who("entry", 3) == "GUEST_003"
    t = v.settle(t)

    snap = v.p.snapshot()
    assert v.guests() == ["GUEST_001", "GUEST_002", "GUEST_003"]
    assert (snap["unique_guests"], snap["total_in"], snap["inside"]) == (3, 3, 3)


def test_full_four_camera_scenario_with_restarts_and_simultaneous_entries(venue):
    v = venue
    # 3-4. A crosses ENTRY: GUEST_001.
    t = v.walk("entry", 0.0, [(12, "A", 500)])
    assert v.who("entry", 12) == "GUEST_001"
    t = v.settle(t)
    # 5-7. A at the BUFFET (another camera, other track number 5): still GUEST_001.
    t = v.stand("buffet", t + 20, [(5, "A_buffet", 300)])
    assert v.who("buffet", 5) == "GUEST_001"
    assert v.guests() == ["GUEST_001"]
    t = v.settle(t)
    # 8-9. A in the HALL (track 28): GUEST_001 again.
    t = v.stand("hall", t + 20, [(28, "A_hall", 300)])
    assert v.who("hall", 28) == "GUEST_001"
    t = v.settle(t)
    # 10-13. B and C walk in: GUEST_002 and GUEST_003.
    t = v.walk("entry", t + 20, [(13, "B", 500)])
    assert v.who("entry", 13) == "GUEST_002"
    t = v.settle(t)
    t = v.walk("entry", t + 20, [(14, "C", 500)])
    assert v.who("entry", 14) == "GUEST_003"
    t = v.settle(t)
    # 14-15. B at the BUFFET: GUEST_002 reused.
    t = v.stand("buffet", t + 20, [(6, "B", 300)])
    assert v.who("buffet", 6) == "GUEST_002"
    t = v.settle(t)
    before = v.guests()
    assert before == ["GUEST_001", "GUEST_002", "GUEST_003"]

    # 16-17. The HALL camera worker restarts; its tracker numbers start again at 1.
    v.p.remove_camera("hall")
    v.p.add_camera(HALL)
    t = v.stand("hall", t + 5, [(1, "A_hall", 300)])
    assert v.who("hall", 1) == "GUEST_001"
    assert v.guests() == before
    t = v.settle(t)

    # 18-19. The processor restarts: same guests, same numbers, A still recognised.
    v.restart_backend()
    assert v.guests() == before
    assert v.p.snapshot()["unique_guests"] == 3
    t = v.stand("buffet", t + 20, [(1, "A_buffet", 300)])
    assert v.who("buffet", 1) == "GUEST_001"
    t = v.settle(t)

    # 20-21. Two different people walk in side by side: two new numbers.
    t = v.walk("entry", t + 20, [(31, "D", 200), (32, "E", 800)])
    assert {v.who("entry", 31), v.who("entry", 32)} == {"GUEST_004", "GUEST_005"}
    t = v.settle(t)

    # The same known guest on two cameras in the same moment: no duplicate.
    t = v.stand("hall", t + 20, [(40, "A_hall", 300)])
    t2 = t
    for i in range(12):
        now = t + 5 + i * 0.2
        box = (300, 200, 450, 600)
        v.p.process("hall", frame_with([(box, SHADE["B"])]), [Detection(41, box, 0.9)], now=now)
        v.p.process("buffet", frame_with([(box, SHADE["B"])]), [Detection(42, box, 0.9)], now=now)
        t2 = now
    assert v.who("hall", 41) == v.who("buffet", 42) == "GUEST_002"
    v.p.maybe_checkpoint(t2 + 60, force=True)

    snap = v.p.snapshot()
    assert v.guests() == [format_person_id(i) for i in range(1, 6)]
    assert (snap["unique_guests"], snap["total_in"]) == (5, 5)

    # Photos follow the guest ID: A's folder has ENTRY, BUFFET and HALL photos,
    # and nobody got a second folder for another camera.
    v.p.photo_capture.drain()
    people = v.disk.people_dir
    assert sorted(d.name for d in people.iterdir()) == [format_person_id(i) for i in range(1, 6)]
    a_zones = {f.name.split("_")[1] for f in (people / "GUEST_001" / "photos").iterdir()}
    assert {"ENTRY", "BUFFET", "HALL"} <= a_zones
    b_zones = {f.name.split("_")[1] for f in (people / "GUEST_002" / "photos").iterdir()}
    assert {"ENTRY", "BUFFET"} <= b_zones
    c_zones = {f.name.split("_")[1] for f in (people / "GUEST_003" / "photos").iterdir()}
    assert c_zones == {"ENTRY"}


def test_guest_leaves_and_comes_back_keeps_their_id(venue):
    v = venue
    t = v.walk("entry", 0.0, [(1, "A", 500)])
    t = v.settle(t)
    t = v.walk("exit", t + 30, [(2, "A", 500)], down=False)
    assert v.who("exit", 2) == "GUEST_001"
    t = v.settle(t)
    t = v.walk("entry", t + 120, [(3, "A", 500)])
    assert v.who("entry", 3) == "GUEST_001"
    snap = v.p.snapshot()
    assert (snap["unique_guests"], snap["total_in"], snap["total_out"]) == (1, 2, 1)


def test_people_standing_at_the_entry_door_are_not_guests_until_they_walk_in(venue):
    v = venue
    t = v.stand("entry", 0.0, [(1, "D", 300)], frames=30)
    assert v.who("entry", 1) is None and v.guests() == []
    v.walk("entry", t, [(1, "D", 300)])
    assert v.who("entry", 1) == "GUEST_001"


def test_guest_numbers_are_never_reused_or_shared_under_concurrency(venue):
    """Many cameras asking for a new number at the same moment get different
    numbers, and numbers are never handed out twice."""
    store = venue.store
    got = []
    lock = threading.Lock()

    def go():
        for _ in range(5):
            pid = store.create_person("entry", 0.0)
            with lock:
                got.append(pid)

    threads = [threading.Thread(target=go) for _ in range(6)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert len(got) == len(set(got)) == 30
    assert sorted(got, key=lambda p: int(p.split("_")[1])) == [format_person_id(i) for i in range(1, 31)]


def test_new_track_number_just_after_the_entry_line_still_makes_one_guest_with_one_entry(venue):
    """ByteTrack gives the person a new number right after they cross the
    line, before the first track had enough views to decide."""
    v = venue
    t = 0.0
    tops = list(range(0, 420, 30))
    for i, top in enumerate(tops):
        tid = 1 if top <= 120 else 2   # crosses the line (y = 360 px) as track 1, then becomes track 2
        box = (500, top, 650, min(top + 300, 719))
        v.p.process("entry", frame_with([(box, SHADE["D"])]), [Detection(tid, box, 0.9)], now=t)
        t += 0.2
    for _ in range(8):
        box = (500, 419, 650, 719)
        v.p.process("entry", frame_with([(box, SHADE["D"])]), [Detection(2, box, 0.9)], now=t)
        t += 0.2
    v.p.maybe_checkpoint(t + 60, force=True)
    snap = v.p.snapshot()
    assert v.guests() == ["GUEST_001"]
    assert (snap["unique_guests"], snap["total_in"], snap["unresolved_crossings"]) == (1, 1, 0)
