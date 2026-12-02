"""Permanent Camera Setup, event camera snapshots, event-scoped People
profiles and the background photo worker.

Follows the test lists of the "premium event management" upgrade:
camera configuration (1-9), event isolation (1-8), cross-camera photos
(1-10, two people, unmatched on monitoring cameras, restart) and photo-worker
behaviour (never blocks, never overwrites, bounded queue).

Database tests need HEADCOUNTER_TEST_DATABASE_URL (see test_acceptance.py).
"""

from __future__ import annotations

import io
import threading
import time
import zipfile

import numpy as np
import pytest

from headcounter.config import CameraConfig
from headcounter.models import Detection
from headcounter.photos import BestShotKeeper, PhotoCapture
from headcounter.pipeline import DryRunStore
from headcounter.storage import EventStorage, display_code, write_bytes_new
from test_acceptance import (  # noqa: F401  (fixtures and helpers, no tests)
    BANQUET_CAMERAS, LINK, SECRET, URL, Look, database, db_only, frame_with, new_event, no_secret, processor, stand,
    walk, web,
)

ENTRY = CameraConfig(id="entrance", name="Main Entrance", location="Entry", source="a.mp4", role="entry",
                     line=[[0, 0.5], [1, 0.5]], in_side="right")
HALL = CameraConfig(id="hall", name="Hall Camera", location="Hall", source="b.mp4", role="monitoring")
BUFFET = CameraConfig(id="buffet", name="Buffet Camera", location="Buffet", source="c.mp4", role="monitoring")
EXIT = CameraConfig(id="exit", name="Exit Camera", location="Exit", source="d.mp4", role="exit",
                    line=[[0, 0.5], [1, 0.5]], in_side="right")
VENUE = (ENTRY, HALL, BUFFET, EXIT)


def photo_names(storage, pid="GUEST_001"):
    d = storage.photos_dir(pid)
    return sorted(f.name for f in d.iterdir()) if d.is_dir() else []


def drained(p):
    p.photo_capture.drain()
    return p


# ======================================================= small pieces (no database)
def test_display_codes_and_safe_photo_names(tmp_path):
    assert display_code("GUEST_001") == "G-0001" and display_code("GUEST_1234") == "G-1234"
    s = EventStorage(tmp_path, "ev")
    assert s.zone_photo_path("GUEST_007", "Main hall/../x", 2).name == "G-0007_MAIN-HALL-X_02.jpg"
    assert s.zone_photo_path("GUEST_007", "", 1).name == "G-0007_CAMERA_01.jpg"


def test_photo_files_are_never_overwritten(tmp_path):
    p = tmp_path / "a.jpg"
    assert write_bytes_new(p, b"first") is True
    assert write_bytes_new(p, b"second") is False
    assert p.read_bytes() == b"first" and not list(tmp_path.glob(".*tmp"))


def test_two_or_three_photos_per_zone_from_different_moments(tmp_path):
    storage = EventStorage(tmp_path, "ev")
    cap = PhotoCapture(storage, DryRunStore(), BestShotKeeper(storage, min_height_px=10), per_zone=3,
                       min_gap_seconds=2.0, start=False)
    img = np.random.default_rng(1).integers(0, 255, (300, 120, 3), dtype=np.uint8)
    t = 0.0
    for i in range(60):  # 12 s in view, a candidate every 0.2 s
        cap.offer_crop("GUEST_001", "hall", "Hall", img, 0.5 + (i % 10) / 100, t)
        t += 0.2
    cap.drain()
    assert photo_names(storage) == ["G-0001_HALL_01.jpg", "G-0001_HALL_02.jpg", "G-0001_HALL_03.jpg"]
    times = sorted(v["captured_at"] for v in cap.store.photo_info.values())
    assert all(b - a >= 2.0 for a, b in zip(times, times[1:]))  # spread out, not one burst


def test_best_crop_of_each_moment_is_kept(tmp_path):
    storage = EventStorage(tmp_path, "ev")
    store = DryRunStore()
    cap = PhotoCapture(storage, store, BestShotKeeper(storage, min_height_px=10), per_zone=3, min_gap_seconds=2.0,
                       start=False)
    img = np.zeros((300, 120, 3), np.uint8)
    for t, score in ((0.0, 0.3), (0.5, 0.9), (1.0, 0.4)):  # one moment: the 0.9 crop wins
        cap.offer_crop("GUEST_001", "entrance", "Entry", img, score, t)
    cap.drain()
    assert [round(v["score"], 2) for v in store.photo_info.values()] == [0.9]


def test_restart_continues_numbering_and_respects_the_limit(tmp_path):
    storage = EventStorage(tmp_path, "ev")
    img = np.zeros((300, 120, 3), np.uint8)
    first = PhotoCapture(storage, DryRunStore(), per_zone=3, min_gap_seconds=1.0, start=False)
    for t in (0.0, 5.0):
        first.offer_crop("GUEST_001", "hall", "Hall", img, 0.5, t)
    first.drain()
    rows = [("GUEST_001", "hall", slot, path) for (pid, cam, slot), path in first.store.photos.items()]
    again = PhotoCapture(storage, DryRunStore(), per_zone=3, min_gap_seconds=1.0, start=False)
    again.load(rows)
    for t in (100.0, 105.0, 110.0):
        again.offer_crop("GUEST_001", "hall", "Hall", img, 0.5, t)
    again.drain()
    assert photo_names(storage) == ["G-0001_HALL_01.jpg", "G-0001_HALL_02.jpg", "G-0001_HALL_03.jpg"]


def test_full_queue_drops_offers_instead_of_blocking(tmp_path):
    storage = EventStorage(tmp_path, "ev")
    gate = threading.Event()

    class SlowStore(DryRunStore):
        def upsert_photo(self, *a, **k):
            gate.wait(5)
            super().upsert_photo(*a, **k)

    cap = PhotoCapture(storage, SlowStore(), per_zone=50, min_gap_seconds=0.1, queue_size=4)
    img = np.zeros((300, 120, 3), np.uint8)
    t0 = time.perf_counter()
    for i in range(200):
        cap.offer_crop(f"GUEST_{i + 1:03d}", "hall", "Hall", img, 0.5, float(i))
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.5  # the camera loop never waits for photo work
    assert cap.stats["dropped"] > 0
    gate.set()
    cap.stop()


def test_photo_errors_never_reach_the_camera_loop(tmp_path):
    storage = EventStorage(tmp_path, "ev")

    class BrokenStore(DryRunStore):
        def upsert_photo(self, *a, **k):
            raise RuntimeError("disk full")

    cap = PhotoCapture(storage, BrokenStore(), per_zone=3, min_gap_seconds=0.1)
    cap.offer_crop("GUEST_001", "hall", "Hall", np.zeros((300, 120, 3), np.uint8), 0.5, 0.0)
    assert cap.drain() and cap.stats["errors"] == 1
    cap.stop()


# ======================================================= the processor, end to end (no database)
def test_cross_camera_photos_belong_to_one_guest(tmp_path):
    """Cross-camera photo tests 1-10: ENTRY, then HALL, then BUFFET; one
    guest, one folder, photos from every zone, no second guest."""
    p, store = processor(tmp_path, cams=VENUE)
    t = walk(p, "entrance", 0.0)
    t = stand(p, "hall", t + 20, 7, (200, 200, 350, 600), frames=60)     # 12 s in the hall
    t = stand(p, "buffet", t + 20, 8, (600, 200, 750, 600), frames=60)   # 12 s at the buffet
    p.maybe_checkpoint(t + 60, force=True)
    snap = p.snapshot()
    assert (snap["unique_guests"], snap["total_in"]) == (1, 1)
    assert [d.name for d in p.storage.people_dir.iterdir()] == ["GUEST_001"]
    names = photo_names(p.storage)
    zones = {n.split("_")[1] for n in names}
    assert zones == {"ENTRY", "HALL", "BUFFET"}
    for zone in ("HALL", "BUFFET"):
        assert 2 <= sum(n.split("_")[1] == zone for n in names) <= 3
    assert all(n.startswith("G-0001_") for n in names)
    captured = [e for e in p.events.hub.events if e["type"] == "photo_captured"]
    assert len(captured) == len(names) and {e["person_id"] for e in captured} == {"GUEST_001"}


def test_two_different_people_keep_separate_photos(tmp_path):
    p, store = processor(tmp_path, cams=VENUE)
    t = walk(p, "entrance", 0.0, tid=1, shade=200)
    t = walk(p, "entrance", t + 30, tid=2, shade=90, x=700)
    p.maybe_checkpoint(t + 60, force=True)
    assert p.snapshot()["unique_guests"] == 2
    assert all(n.startswith("G-0001_") for n in photo_names(p.storage, "GUEST_001"))
    assert all(n.startswith("G-0002_") for n in photo_names(p.storage, "GUEST_002"))


def test_brief_unmatched_person_on_a_monitoring_camera_gets_no_profile(tmp_path):
    p, store = processor(tmp_path, cams=VENUE)
    for i in range(3):  # a flicker on the hall camera: never confirmed
        box = (300, 200, 450, 600)
        p.process("hall", frame_with([(box, 150)]), [Detection(40, box, 0.9)], now=i * 0.2)
    p.maybe_checkpoint(100, force=True)
    assert p.snapshot()["unique_guests"] == 0 and p.snapshot()["total_in"] == 0
    assert not p.storage.people_dir.exists() or not any(p.storage.people_dir.iterdir())


def test_photo_work_is_off_the_tracking_thread(tmp_path):
    """The camera loop does not encode or write photos itself."""
    p, store = processor(tmp_path, cams=VENUE)
    t = walk(p, "entrance", 0.0)
    main = threading.get_ident()
    writers = []
    real = store.upsert_photo

    def spy(*a, **k):
        writers.append(threading.get_ident())
        return real(*a, **k)

    store.upsert_photo = spy
    stand(p, "hall", t + 20, 7, (200, 200, 350, 600), frames=40)
    drained(p)
    assert writers and main not in writers


# ======================================================= Camera Setup (database)
def saved_cam(name, role="monitoring", zone="", enabled=True, link=None):
    # A physical camera (link) can be set up only once, so each gets its own stream.
    link = link or f"{LINK}/{name.lower().replace(' ', '-') or 'x'}"
    d = {"name": name, "location": zone, "source": link, "role": role, "enabled": enabled}
    if role in ("entry", "exit"):
        d["line"] = [[0.1, 0.6], [0.9, 0.6]]
    return d


@db_only
def test_camera_setup_is_reused_by_every_new_event(web):
    """Camera configuration tests 1-7 and 9."""
    made = [web.post(BANQUET_CAMERAS, json=saved_cam(n, r, z)) for n, r, z in (
        ("Main Entrance", "entry", "Entry"), ("Hall Camera", "monitoring", "Hall"),
        ("Buffet Camera", "monitoring", "Buffet"), ("Exit Camera", "exit", "Exit"))]
    assert all(r.status_code == 201 for r in made), [r.text for r in made]
    off = web.post(BANQUET_CAMERAS, json=saved_cam("Car Park", zone="Parking", enabled=False))
    assert off.status_code == 201
    listed = web.get(BANQUET_CAMERAS)
    no_secret(listed, *made)
    assert len(listed.json()["cameras"]) == 5
    a = new_event(web, name="acc Event A")
    b = new_event(web, name="acc Event B")
    for ev in (a, b):
        cams = web.get(f"/api/cameras?event={ev['slug']}").json()["cameras"]
        assert [c["name"] for c in cams] == ["Main Entrance", "Hall Camera", "Buffet Camera", "Exit Camera"]
        assert "Car Park" not in {c["name"] for c in cams}  # disabled: not started for new events
        assert all("****" in c["source"] for c in cams)  # links reused; never sent back in full
    assert a["cameras"] == 4 and b["cameras"] == 4


@db_only
def test_editing_or_removing_a_permanent_camera_leaves_events_alone(web):
    """Camera configuration test 8: existing event snapshots stay as they were."""
    web.post(BANQUET_CAMERAS, json=saved_cam("Hall Camera", zone="Hall"))
    ev = new_event(web, name="acc Snapshot")
    web.put(f"{BANQUET_CAMERAS}/hall-camera", json={"name": "Hall East", "location": "Ballroom"})
    cams = web.get(f"/api/cameras?event={ev['slug']}").json()["cameras"]
    assert [(c["name"], c["location"]) for c in cams] == [("Hall Camera", "Hall")]
    web.delete(f"{BANQUET_CAMERAS}/hall-camera")
    assert [c["name"] for c in web.get(f"/api/cameras?event={ev['slug']}").json()["cameras"]] == ["Hall Camera"]


@db_only
def test_event_can_override_a_camera_and_reset_it(web):
    web.post(BANQUET_CAMERAS, json=saved_cam("Hall Camera", zone="Hall"))
    ev = new_event(web, name="acc Override")
    r = web.put(f"/api/cameras/hall-camera?event={ev['slug']}", json={"location": "Dance floor"})
    assert r.status_code == 200
    assert web.get(BANQUET_CAMERAS).json()["cameras"][0]["location"] == "Hall"  # permanent setup unchanged
    assert web.post(f"/api/event-registry/{ev['slug']}/cameras/hall-camera/reset").status_code == 200
    assert web.get(f"/api/cameras?event={ev['slug']}").json()["cameras"][0]["location"] == "Hall"


@db_only
def test_camera_setup_rejects_bad_input_and_hides_passwords(web):
    assert web.post("/api/camera-setup", json=saved_cam("")).status_code == 400
    assert web.post("/api/camera-setup", json=saved_cam("X", link="ftp://nope")).status_code == 400
    web.post("/api/camera-setup", json=saved_cam("Gate"))
    assert web.post("/api/camera-setup", json=saved_cam("gate")).status_code == 400  # names are unique
    r = web.post("/api/camera-setup/test", json={"camera_id": "gate"})
    assert r.json()["ok"] is False
    no_secret(r, web.get("/api/camera-setup"))
    assert web.get("/api/camera-setup").json()["cameras"][0]["status"] == "TEST FAILED"


# ======================================================= event isolation (database)
def run_guests(web, database, slug, shades, tmp_path):
    """Real processor + PostgreSQL for one event: each shade walks in, then
    stands in the hall."""
    from headcounter.db import PostgresStore

    store = PostgresStore(database, slug, slug)
    store.embedding_model = "test"
    storage = EventStorage(web.events_root, slug)
    p, _ = processor(tmp_path / slug, cams=VENUE, store=store)
    p.storage = storage
    p.photo_capture.storage = storage
    t = 0.0
    for i, shade in enumerate(shades):
        t = walk(p, "entrance", t + 10, tid=10 + i, shade=shade, x=200 + 300 * i)
        t = stand(p, "hall", t + 10, 50 + i, (200 + 300 * i, 200, 350 + 300 * i, 600), shade=shade, frames=30)
        p.maybe_checkpoint(t + 30, force=True)
    p.photo_capture.stop()
    # The event's own camera rows, as Camera Setup would have copied them.
    for pos, c in enumerate(VENUE, start=1):
        database.execute(
            """INSERT INTO cameras (event_id, id, name, role, source, location, position)
               VALUES (%s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (event_id, id) DO UPDATE SET name = EXCLUDED.name, location = EXCLUDED.location""",
            (store.event_id, c.id, c.name, c.role, c.source, c.location, pos))
    return p


@db_only
def test_events_never_share_people_or_photos(web, database, tmp_path):
    """Event isolation tests 1-8."""
    a = new_event(web, name="acc Iso A")
    b = new_event(web, name="acc Iso B")
    run_guests(web, database, a["slug"], (200, 90), tmp_path)
    run_guests(web, database, b["slug"], (150,), tmp_path)
    pa = web.get(f"/api/events/{a['slug']}/people").json()
    pb = web.get(f"/api/events/{b['slug']}/people").json()
    assert [x["code"] for x in pa["people"]] == ["G-0001", "G-0002"]
    assert [x["code"] for x in pb["people"]] == ["G-0001"]  # codes restart per event
    assert all(f"/api/events/{a['slug']}/" in x["photo"] for x in pa["people"] if x["photo"])
    assert all(f"/api/events/{b['slug']}/" in x["photo"] for x in pb["people"] if x["photo"])
    # Event A's second guest does not exist in event B, so its photo is not reachable there.
    a_photo = pa["people"][1]["photo"].rsplit("/", 1)[1]
    assert web.get(f"/api/events/{b['slug']}/people/GUEST_002/photos/{a_photo}").status_code == 404
    assert web.get(f"/api/events/{a['slug']}/people/GUEST_002/photos/{a_photo}").status_code == 200
    assert web.get(f"/api/events/{b['slug']}/people/GUEST_002").status_code == 404
    # Same code in both events serves each event's own picture.
    one = pa["people"][0]["photo"].rsplit("/", 1)[1]
    img_a = web.get(f"/api/events/{a['slug']}/people/GUEST_001/photos/{one}").content
    img_b = web.get(f"/api/events/{b['slug']}/people/GUEST_001/photos/{one}").content
    assert img_a and img_b and img_a != img_b
    prof_a = web.get(f"/api/events/{a['slug']}/people/GUEST_001").json()
    prof_b = web.get(f"/api/events/{b['slug']}/people/GUEST_001").json()
    assert prof_a["event"] == a["slug"] and prof_b["event"] == b["slug"]
    assert {p["url"] for g in prof_a["zones"] for p in g["photos"]}.isdisjoint(
        {p["url"] for g in prof_b["zones"] for p in g["photos"]})
    # Downloads contain only that event's photos.
    zb = zipfile.ZipFile(io.BytesIO(web.get(f"/api/events/{b['slug']}/photos/download").content))
    assert zb.namelist() and all(n.startswith("People/G-0001/") for n in zb.namelist())
    za = zipfile.ZipFile(io.BytesIO(web.get(f"/api/events/{a['slug']}/photos/download").content))
    assert {n.split("/")[1] for n in za.namelist()} == {"G-0001", "G-0002"}
    assert set(zb.namelist()).isdisjoint(set(za.namelist())) or all(
        za.read(n) != zb.read(n) for n in set(zb.namelist()) & set(za.namelist()))


@db_only
def test_profile_groups_photos_by_zone_with_labels(web, database, tmp_path):
    ev = new_event(web, name="acc Profile")
    run_guests(web, database, ev["slug"], (200,), tmp_path)
    prof = web.get(f"/api/events/{ev['slug']}/people/GUEST_001").json()
    labels = [g["label"] for g in prof["zones"]]
    assert labels[0] == "GUEST ENTERED" and "GUEST ENTERED HALL" in labels
    assert prof["total_photos"] == sum(len(g["photos"]) for g in prof["zones"]) > 0
    assert prof["entry_at"] is not None and prof["timeline"]
    for g in prof["zones"]:
        assert all(p["file"].startswith("G-0001_") for p in g["photos"])
    one = web.get(f"/api/events/{ev['slug']}/people/GUEST_001/download")
    assert one.status_code == 200 and all(n.startswith("G-0001/") for n in zipfile.ZipFile(io.BytesIO(one.content)).namelist())
    # Search, zone filter and sorting stay inside the event.
    assert web.get(f"/api/events/{ev['slug']}/people?q=G-0001").json()["total"] == 1
    assert web.get(f"/api/events/{ev['slug']}/people?q=G-0099").json()["total"] == 0
    assert web.get(f"/api/events/{ev['slug']}/people?zone=Hall").json()["total"] == 1
    assert web.get(f"/api/events/{ev['slug']}/people?zone=Buffet").json()["total"] == 0
    ov = web.get(f"/api/events/{ev['slug']}/overview").json()
    assert ov["unique_guests"] == 1 and ov["entries"] == 1
    assert {z["zone"]: z["guests"] for z in ov["zones"]}.get("Hall") == 1


@db_only
def test_deleting_a_profile_keeps_totals_and_other_events(web, database, tmp_path):
    a = new_event(web, name="acc Del A")
    b = new_event(web, name="acc Del B")
    run_guests(web, database, a["slug"], (200,), tmp_path)
    run_guests(web, database, b["slug"], (200,), tmp_path)
    before = web.get(f"/api/events/{a['slug']}/overview").json()
    assert web.delete(f"/api/events/{a['slug']}/people/GUEST_001").status_code == 400  # needs confirmation
    r = web.request("DELETE", f"/api/events/{a['slug']}/people/GUEST_001", json={"confirm": "G-0001"})
    assert r.status_code == 200
    after = web.get(f"/api/events/{a['slug']}/overview").json()
    assert (after["unique_guests"], after["entries"], after["exits"]) == (before["unique_guests"], before["entries"], before["exits"])
    assert after["photos"] == 0 and after["profiles_deleted"] == 1
    assert not EventStorage(web.events_root, a["slug"]).person_dir("GUEST_001").exists()
    assert web.get(f"/api/events/{a['slug']}/people").json()["total"] == 0
    # Event B's G-0001 is a different guest and is untouched.
    assert web.get(f"/api/events/{b['slug']}/people").json()["total"] == 1
    assert EventStorage(web.events_root, b["slug"]).photos_dir("GUEST_001").is_dir()


@db_only
def test_photos_survive_a_restart(web, database, tmp_path):
    ev = new_event(web, name="acc Restart")
    p = run_guests(web, database, ev["slug"], (200,), tmp_path)
    before = sorted(f.name for f in p.storage.photos_dir("GUEST_001").iterdir())
    from headcounter.db import PostgresStore

    store = PostgresStore(database, ev["slug"], ev["slug"])
    store.embedding_model = "test"
    p2, _ = processor(tmp_path / "again", cams=VENUE, store=store)
    p2.storage = p2.photo_capture.storage = p.storage
    t = stand(p2, "hall", 1000.0, 99, (200, 200, 350, 600), shade=200, frames=40)
    p2.maybe_checkpoint(t + 60, force=True)
    p2.photo_capture.stop()
    after = sorted(f.name for f in p.storage.photos_dir("GUEST_001").iterdir())
    assert set(before) <= set(after)  # nothing lost or overwritten
    assert sum(n.split("_")[1] == "HALL" for n in after) <= 3
    assert p2.snapshot()["unique_guests"] == 1


@db_only
def test_event_details_and_export(web, database, tmp_path):
    ev = new_event(web, name="acc Details")
    r = web.put(f"/api/event-registry/{ev['slug']}", json={"event_date": "2026-12-05", "consent_notice": "CCTV in use.",
                                                           "retention_days": 14})
    assert r.status_code == 200, r.text
    got = r.json()
    assert (got["event_date"], got["consent_notice"], got["retention_days"]) == ("2026-12-05", "CCTV in use.", 14)
    assert web.put(f"/api/event-registry/{ev['slug']}", json={"retention_days": 0}).status_code == 400
    run_guests(web, database, ev["slug"], (200,), tmp_path)
    z = zipfile.ZipFile(io.BytesIO(web.get(f"/api/events/{ev['slug']}/export").content))
    names = z.namelist()
    assert {"people.csv", "crossings.csv", "cameras.csv", "README.txt"} <= set(names)
    assert any(n.startswith("People/G-0001/") for n in names)
    text = z.read("people.csv").decode("utf-8-sig")
    assert "G-0001" in text and str(web.events_root) not in text and SECRET not in text
