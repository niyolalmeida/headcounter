"""Cross-camera re-identification helpers: per-camera colour correction,
venue layout (walking time between cameras), many views per camera,
clean-crop gate and several snapshots per guest."""

import numpy as np
from conftest import near, unit

from headcounter.colour import CameraColour, correction_for
from headcounter.config import CameraConfig
from headcounter.models import color_histogram_embedding
from headcounter.identity import Gallery, IdentityResolver, MemoryStore
from headcounter.models import Detection
from headcounter.photos import BestShotKeeper, cut_off
from headcounter.storage import EventStorage


# -- colour correction ------------------------------------------------------------
def scene(cast, rng):
    """A venue frame (B, G, R) seen through a camera with colour `cast`, with
    a guest in a white shirt and navy trousers standing in it."""
    room = rng.integers(60, 200, (360, 640, 3)).astype(np.float32)
    room[:, :, :] = room.mean(axis=2, keepdims=True)  # neutral grey-ish room
    room[100:300, 300:360] = (215, 215, 215)  # white shirt
    room[200:300, 300:360] = (90, 40, 30)      # navy trousers
    room[100:300, 300:360] += rng.normal(0, 12, (200, 60, 3))  # folds and shadows in the cloth
    img = np.clip(room * np.asarray(cast, np.float32), 0, 255).astype(np.uint8)
    return img, img[100:300, 300:360]


def test_colour_correction_makes_the_same_outfit_match_across_cameras():
    rng = np.random.default_rng(1)
    warm_frame, warm_crop = scene((0.65, 0.9, 1.15), rng)   # yellow hall lights
    blue_frame, blue_crop = scene((1.15, 1.0, 0.75), rng)   # daylight / blue white balance
    cc = CameraColour()
    cc.observe("hall", warm_frame)
    cc.observe("door", blue_frame)
    before = float(color_histogram_embedding(warm_crop) @ color_histogram_embedding(blue_crop))
    after = float(color_histogram_embedding(cc.correct("hall", warm_crop))
                  @ color_histogram_embedding(cc.correct("door", blue_crop)))
    assert after > before + 0.05
    assert after > 0.9


def test_colour_correction_lifts_a_dark_camera_without_blowing_out_white():
    dark = np.full((360, 640, 3), 40, np.uint8)
    cc = CameraColour()
    cc.observe("dark", dark)
    wb, gamma = cc.correction("dark")
    assert np.allclose(wb, 1.0) and gamma < 1.0
    cream, white = np.full((10, 10, 3), (200, 225, 235), np.uint8), np.full((10, 10, 3), 245, np.uint8)
    a, b = cc.correct("dark", cream), cc.correct("dark", white)
    assert int(a[0, 0, 0]) < int(b[0, 0, 0]) < 255  # still two different colours, nothing clipped
    assert int(cc.correct("dark", np.full((2, 2, 3), 40, np.uint8))[0, 0, 0]) > 80  # dark clothes lifted


def test_colour_correction_ignores_a_passing_red_dress_and_can_be_switched_off():
    grey = np.full((360, 640, 3), 118, np.uint8)
    cc = CameraColour()
    cc.observe("cam", grey)
    red = grey.copy()
    red[:, 200:440] = (30, 30, 220)
    for _ in range(14):  # between measurements: no effect at all
        cc.observe("cam", red)
    wb, _ = cc.correction("cam")
    assert np.allclose(wb, 1.0, atol=0.01)
    cc.observe("cam", red, force=True)  # one measurement moves it only a little
    wb, _ = cc.correction("cam")
    assert np.all(np.abs(wb - 1.0) < 0.1)
    off = CameraColour(enabled=False)
    off.observe("cam", red)
    crop = red[:10, :10]
    assert off.correct("cam", crop) is crop
    assert CameraColour().correct("never-seen", crop) is crop
    w, g = correction_for(np.array([118.0, 118.0, 118.0]))
    assert np.allclose(w, 1.0) and abs(g - 1.0) < 1e-6


# -- many views per camera --------------------------------------------------------------
def test_gallery_keeps_views_from_every_camera():
    g = Gallery(max_per_person=12, diversity=0.99, per_camera=4)
    base = unit(1)
    for i in range(20):  # the entrance sees her for a long time
        g.add("GUEST_001", near(base, 0.6, i), "entrance")
    assert g.cameras_of("GUEST_001") == {"entrance": 4}
    for i in range(20):
        g.add("GUEST_001", near(unit(2), 0.6, 100 + i), "hall")
    assert g.cameras_of("GUEST_001") == {"entrance": 4, "hall": 4}
    g.remove("GUEST_001")
    assert g.cameras_of("GUEST_001") == {} and len(g) == 0


def test_a_full_gallery_still_matches_a_third_camera_and_keeps_earlier_views():
    """Entrance and hall already hold their full share of views. A clear
    look from the buffet still finds that guest, and does not drop the
    earlier cameras' views."""
    g = Gallery(max_per_person=48, diversity=0.95, per_camera=8)
    base = unit(70)
    early = mix(base, unit(80), 0.88)
    assert g.add("GUEST_001", early, "entrance")
    for cam, seed0 in (("entrance", 0), ("hall", 20)):
        for i in range(12):
            g.add("GUEST_001", mix(base, unit(81 + seed0 + i), 0.88), cam)
    assert g.cameras_of("GUEST_001") == {"entrance": 8, "hall": 8}
    assert g.best_for(early, "GUEST_001") > 0.99
    pid, sim = g.best(near(base, 0.02, 1))
    assert pid == "GUEST_001" and sim >= 0.78
    assert g.add("GUEST_001", mix(base, unit(200), 0.86), "buffet")
    assert g.cameras_of("GUEST_001") == {"entrance": 8, "hall": 8, "buffet": 1}
    assert g.best(near(base, 0.02, 2))[0] == "GUEST_001"


def test_many_stored_views_do_not_stop_a_later_camera_matching():
    r = resolver()
    base = unit(71)
    first = track(r, "entrance", 1, 0.0, base, noise=0.02)
    r.end_stale_tracks(20.0)
    for i in range(10):
        look = mix(base, unit(100 + i), 0.86)
        assert track(r, "entrance", 10 + i, 40.0 + i * 30, look, noise=0.01, seed=i) == first
        r.end_stale_tracks(40.0 + i * 30 + 20)
    entrance_views = r.gallery.cameras_of(first)["entrance"]
    assert 1 < entrance_views <= 8
    # A different angle, still clearly this guest, and not a copy of a stored view.
    buffet_look = mix(base, unit(250), 0.86)
    assert track(r, "buffet", 99, 500.0, buffet_look, noise=0.01) == first
    assert r.gallery.cameras_of(first)["entrance"] == entrance_views
    assert r.gallery.cameras_of(first)["buffet"] == 1
    assert r.unique_count == 1


def test_views_are_saved_with_their_camera_and_restored():
    store = MemoryStore()
    r = IdentityResolver(store, min_track_frames=6, min_track_seconds=0.5, min_samples=3)
    for i in range(12):
        r.observe("entrance", 1, i * 0.2, appearance=near(unit(3), 0.3, i), visible={1})
    assert {row[3] for row in store.load_embeddings()} == {"entrance"}
    again = IdentityResolver(store)
    assert set(again.gallery.cameras_of("GUEST_001")) == {"entrance"}


# -- venue layout: walking time between cameras -----------------------------------------
def track(r, cam, tid, t0, look, frames=12, noise=0.02, seed=0):
    pid = None
    for i in range(frames):
        pid = r.observe(cam, tid, t0 + i * 0.2, appearance=near(look, noise, seed * 1000 + i), visible={tid})
    return pid


def mix(a, b, s):
    b = b - (b @ a) * a
    b /= np.linalg.norm(b)
    v = s * a + np.sqrt(1 - s * s) * b
    return v / np.linalg.norm(v)


def resolver():
    r = IdentityResolver(MemoryStore(), min_track_frames=6, min_track_seconds=0.5, min_samples=3)
    for cam, role in (("entrance", "entry"), ("door_out", "exit"), ("hall", "monitoring")):
        r.set_camera_role(cam, role)
    return r


def test_guest_walking_from_the_entrance_to_the_hall_is_found_among_recent_entries():
    r = resolver()
    alice = unit(31)
    assert track(r, "entrance", 1, 0.0, alice) == "GUEST_001"
    r.end_stale_tracks(10.0)
    assert r.transit_floor < 0.73
    assert track(r, "hall", 2, 30.0, mix(alice, unit(32), 0.73)) == "GUEST_001"
    assert r.pop_decision("hall", 2)["method"] == "appearance+transition"


def test_nobody_walks_from_the_exit_camera_into_the_hall():
    r = resolver()
    bob = unit(33)
    track(r, "entrance", 1, 0.0, bob)
    r.end_stale_tracks(10.0)
    track(r, "door_out", 2, 20.0, bob)  # leaves the venue
    r.end_stale_tracks(30.0)
    assert track(r, "hall", 3, 40.0, mix(bob, unit(34), 0.74)) is None  # uncertain: review, not counted
    assert r.pop_decision("hall", 3)["result"] == "uncertain"


def test_two_guests_in_transit_who_look_alike_is_uncertain():
    r = resolver()
    base = unit(35)
    side = unit(36) - (unit(36) @ base) * base
    side /= np.linalg.norm(side)
    s = 0.75  # each looks 0.75 like the hall guest, but the two are clearly different people
    a = s * base + np.sqrt(1 - s * s) * side
    b = s * base - np.sqrt(1 - s * s) * side
    track(r, "entrance", 1, 0.0, a)
    r.end_stale_tracks(10.0)
    track(r, "entrance", 2, 20.0, b, seed=1)
    r.end_stale_tracks(30.0)
    assert r.unique_count == 2
    assert track(r, "hall", 3, 40.0, base) is None
    assert r.pop_decision("hall", 3)["result"] == "uncertain"


def test_transit_floor_follows_the_thresholds():
    assert abs(IdentityResolver(MemoryStore()).transit_floor - 0.708) < 1e-9  # 0.78/0.62
    osnet = IdentityResolver(MemoryStore(), match_threshold=0.70, new_threshold=0.55)
    assert abs(osnet.transit_floor - 0.6325) < 1e-9


# -- clean crops ---------------------------------------------------------------------
def test_cut_off_people_are_not_clean_views():
    assert cut_off((0, 100, 100, 400), 1280, 720)         # left edge
    assert cut_off((500, 0, 600, 300), 1280, 720)         # top edge (head missing)
    assert cut_off((1200, 100, 1280, 400), 1280, 720)     # right edge
    assert not cut_off((500, 300, 600, 720), 1280, 720)   # legs out of view at the bottom: fine


def textured(h=720, w=1280, boxes=()):
    img = np.random.default_rng(0).integers(0, 30, (h, w, 3), dtype=np.uint8)
    for x1, y1, x2, y2 in boxes:
        img[y1:y2, x1:x2] = 200
        img[y1:y2:4, x1:x2] = 100
    return img


def make_processor(tmp_path, embedder):
    from headcounter.config import Settings
    from headcounter.pipeline import DryRunStore, Processor

    s = Settings()
    s.event_slug = "views"
    s.photo_root = str(tmp_path / "photos")
    s.min_track_frames, s.min_track_seconds, s.min_track_samples = 3, 0.2, 2
    s.checkpoint_seconds = 0
    cam = CameraConfig(id="hall", source="x.mp4", role="monitoring")
    return Processor(s, [cam], DryRunStore(), tracker=None, outfit_embedder=embedder,
                     storage=EventStorage(tmp_path / "events", "views"))


def test_only_clean_views_are_used_for_matching(tmp_path):
    seen = []
    p = make_processor(tmp_path, lambda c: seen.append(c.shape) or unit(5))
    cases = [
        [Detection(1, (500, 100, 650, 140), 0.9)],                                   # too small
        [Detection(2, (300, 100, 900, 400), 0.9)],                                   # wide blob of people
        [Detection(3, (500, 100, 650, 500), 0.3)],                                   # unsure detection
        [Detection(4, (0, 100, 150, 500), 0.9)],                                     # cut off at the edge
        [Detection(5, (500, 100, 650, 500), 0.9), Detection(6, (560, 120, 710, 520), 0.9)],  # overlapping
    ]
    for i, dets in enumerate(cases):
        p.process("hall", textured(boxes=[d.box for d in dets]), dets, now=float(i))
    assert seen == []
    flat = np.zeros((720, 1280, 3), np.uint8)  # a featureless smear (motion blur)
    p.process("hall", flat, [Detection(7, (500, 100, 650, 500), 0.9)], now=10.0)
    assert seen == []
    p.process("hall", textured(boxes=[(500, 100, 650, 500)]), [Detection(8, (500, 100, 650, 500), 0.9)], now=11.0)
    assert seen == [(400, 150, 3)]


# -- several snapshots per guest ----------------------------------------------------------
def test_several_snapshots_per_camera_spaced_out_and_best_kept(tmp_path):
    storage = EventStorage(tmp_path / "events", "snap")
    keeper = BestShotKeeper(storage, min_height_px=10, per_camera=3, min_gap_seconds=2.0)
    img = textured(h=100, w=60, boxes=[(5, 5, 55, 95)])
    storage.ensure_person("GUEST_001")
    saved = [keeper.save("GUEST_001", "hall", img, s, now=t) for t, s in
             [(0.0, 0.5), (0.5, 0.52), (1.0, 0.6), (3.0, 0.4), (5.5, 0.3), (8.0, 0.33), (10.0, 0.9)]]
    # 0.5 s later: same moment and not clearly better -> skipped. 1 s later and
    # clearly better -> replaces that moment's snapshot instead of adding one.
    # Then a new snapshot every 2 s or more; when all 3 are taken, only a
    # clearly better one replaces the weakest.
    assert [r.slot if r else None for r in saved] == [1, None, 1, 2, 3, None, 3]
    files = sorted(f.name for f in (storage.people_dir / "GUEST_001" / "photos").iterdir())
    assert files == ["GUEST_001_hall.jpg", "GUEST_001_hall_2.jpg", "GUEST_001_hall_3.jpg"]
    assert sorted(round(v, 2) for v in keeper._slots[("GUEST_001", "hall")].values()) == [0.4, 0.6, 0.9]


def photos_now(tmp_path):
    return sorted(f.name for f in (tmp_path / "events" / "views" / "People" / "GUEST_001" / "photos").iterdir())


def test_a_guest_staying_in_view_gets_several_snapshots(tmp_path):
    p = make_processor(tmp_path, lambda c: unit(5))
    for i in range(70):  # 14 s in the hall, drifting slowly
        x = 400 + i * 3
        box = (x, 100, x + 150, 500)
        p.process("hall", textured(boxes=[box]), [Detection(1, box, 0.9)], now=i * 0.2)
    p.photo_capture.drain()
    assert photos_now(tmp_path) == ["G-0001_HALL_01.jpg", "G-0001_HALL_02.jpg", "G-0001_HALL_03.jpg"]  # PHOTOS_PER_CAMERA = 3


def test_same_outfit_under_two_camera_colour_casts_is_one_guest(tmp_path):
    """End to end with the colour-histogram matcher: a warm-lit entrance and a
    blue-tinted hall camera see the same white shirt and navy trousers."""
    from headcounter.config import Settings
    from headcounter.pipeline import DryRunStore, Processor

    s = Settings()
    s.event_slug = "cast"
    s.photo_root = str(tmp_path / "photos")
    s.min_track_frames, s.min_track_seconds, s.min_track_samples = 6, 0.5, 3
    s.checkpoint_seconds = 0
    s.crossing_confirm_frames = 2
    s.reid_match_threshold, s.reid_new_threshold = None, None  # the colour matcher's own defaults
    entry = CameraConfig(id="entrance", source="a", role="entry", line=[[0, 0.5], [1, 0.5]], in_side="right")
    hall = CameraConfig(id="hall", source="b", role="monitoring")
    p = Processor(s, [entry, hall], DryRunStore(), tracker=None, outfit_embedder=color_histogram_embedding,
                  storage=EventStorage(tmp_path / "events", "cast"))

    def frame(cast, box, seed):
        rng = np.random.default_rng(seed)
        img = np.full((720, 1280, 3), 1.0, np.float32) * rng.integers(70, 190, (720, 1280, 1))
        x1, y1, x2, y2 = box
        mid = (y1 + y2) // 2
        img[y1:mid, x1:x2] = (215, 215, 215)
        img[mid:y2, x1:x2] = (90, 40, 30)
        img[y1:y2, x1:x2] += rng.normal(0, 12, (y2 - y1, x2 - x1, 3))
        return np.clip(img * np.asarray(cast, np.float32), 0, 255).astype(np.uint8)

    t = 0.0
    for i, top in enumerate([8, 20] + list(range(50, 420, 30))):  # walks in under warm light
        box = (500, top, 650, top + 300)
        p.process("entrance", frame((0.65, 0.9, 1.15), box, i), [Detection(1, box, 0.9)], now=t)
        t += 0.2
    p.maybe_checkpoint(t + 10, force=True)
    for i in range(15):  # 30 s later in the blue-tinted hall
        box = (300 + i * 4, 150, 450 + i * 4, 550)
        p.process("hall", frame((1.15, 1.0, 0.75), box, 100 + i), [Detection(7, box, 0.9)], now=40 + i * 0.2)
    assert p.resolver.track("hall", 7).person_id == "GUEST_001"
    p.maybe_checkpoint(100, force=True)
    snap = p.snapshot()
    assert (snap["unique_guests"], snap["total_in"]) == (1, 1)
