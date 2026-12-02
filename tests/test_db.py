"""Database tests. Run against a throwaway PostgreSQL database:

    HEADCOUNTER_TEST_DATABASE_URL=postgresql://user:pw@localhost/testdb pytest tests/test_db.py
"""

import importlib
import os
import threading
import uuid

import pytest
from conftest import near, unit

URL = os.environ.get("HEADCOUNTER_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="HEADCOUNTER_TEST_DATABASE_URL not set")


@pytest.fixture
def store():
    from headcounter.db import Database, PostgresStore

    db = Database(URL)
    db.apply_schema()
    s = PostgresStore(db, f"test-{uuid.uuid4().hex[:8]}", "Test")
    s.embedding_model = "osnet"
    return s


def store_slug(store):
    return store.db.execute("SELECT slug FROM events WHERE id = %s", (store.event_id,), fetch="one")[0]


def resolver(store):
    from headcounter.identity import IdentityResolver

    return IdentityResolver(store, min_track_frames=3, min_track_seconds=0.2, min_samples=2)


def walk(r, cam, tid, t0, look, seed=0, visible=None):
    pid = None
    for i in range(6):
        pid = r.observe(cam, tid, t0 + i * 0.2, appearance=near(look, 0.2, seed * 100 + i), visible=visible or {tid})
    return pid


def test_person_ids_survive_restart(store):
    from headcounter.db import Database, PostgresStore

    r = resolver(store)
    a = walk(r, "entrance", 1, 1000.0, unit(1))
    b = walk(r, "entrance", 2, 1000.0, unit(3), visible={1, 2})
    assert (a, b) == ("GUEST_001", "GUEST_002")
    store.add_crossing("entrance", a, "in", 1000.0)
    store.add_crossing("entrance", b, "in", 1001.0)
    store.add_crossing("entrance", b, "out", 1002.0)
    store.add_crossing("entrance", None, "in", 1003.0, status="unresolved")
    store.add_crossing("entrance", b, "in", 1004.0, status="ignored")

    # "Power cut": new connection, new store, new resolver.
    store2 = PostgresStore(Database(URL), store_slug(store), "Test")
    store2.embedding_model = "osnet"
    r2 = resolver(store2)
    assert r2.unique_count == 2
    assert walk(r2, "hall", 9, 2000.0, unit(1), seed=3) == "GUEST_001"
    assert walk(r2, "hall", 10, 2000.0, unit(99), seed=4, visible={9, 10}) == "GUEST_003"
    assert store2.last_counts() == (2, 1)  # unresolved and ignored crossings are not counted


def test_numbering_is_safe_with_many_writers(store):
    from headcounter.db import Database, create_person

    ids, errors = [], []

    def worker():
        try:
            db = Database(URL)
            for _ in range(10):
                ids.append(create_person(db, store.event_id, "cam", 0.0))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert sorted(ids) == [f"GUEST_{n:03d}" for n in range(1, 51)]


def test_embeddings_of_another_matcher_are_not_loaded(store):
    pid = store.create_person("cam", 0.0)
    store.add_embedding(pid, "outfit", unit(1), "cam")
    store.embedding_model = "color"
    store.add_embedding(pid, "outfit", unit(2, 768), "cam")
    assert [r[2].size for r in store.load_embeddings()] == [768]
    store.embedding_model = "osnet"
    assert [r[2].size for r in store.load_embeddings()] == [512]


def test_merge_moves_everything_to_the_kept_person(store):
    first = store.create_person("entrance", 0.0)
    second = store.create_person("hall", 10.0)
    store.update_person_state(first, "inside", 1, 0)
    store.update_person_state(second, "exited", 1, 1)
    store.upsert_photo(second, "hall", "/x/hall.jpg", 0.5, 10, 20)
    store.add_sighting(second, "hall", "buffet", 10.0)
    ref = store.save_track("hall", "s1", 5, second, "new", 0.9, 10.0, 12.0, 30)
    store.merge_persons(second, first)
    q = lambda sql: store.db.execute(sql, (store.event_id,), fetch="all")  # noqa: E731
    assert q("SELECT person_id FROM sightings WHERE event_id = %s") == [(first,)]
    assert q("SELECT id, merged_into FROM persons WHERE event_id = %s AND merged_into IS NOT NULL") == [(second, first)]
    assert q("SELECT person_id FROM camera_tracks WHERE event_id = %s") == [(first,)]
    assert q("SELECT entries, exits FROM persons WHERE event_id = %s AND merged_into IS NULL") == [(2, 1)]
    assert store.load_persons() == [first]
    # The same track saved again keeps its row (and its person).
    assert store.save_track("hall", "s1", 5, None, "unconfirmed", None, 10.0, 14.0, 40) == ref
    store.upsert_photo(first, "hall", "/x/hall.jpg", 0.6, 10, 20)
    store.upsert_photo(first, "hall", "/x/hall.jpg", 0.7, 10, 20)
    assert (first, "hall", 1, pytest.approx(0.7)) in store.photo_scores()


def test_identity_changes_report_people_page_edits(store):
    a = store.create_person("cam", 0.0)
    b = store.create_person("cam", 0.0)
    store.add_embedding(a, "outfit", unit(1), "cam")
    since = store.max_embedding_id()
    store.add_embedding(b, "outfit", unit(2), "cam")
    store.merge_persons(b, a)
    last, new, merges, active = store.identity_changes(since)
    assert last > since and [r[0] for r in new] == [a]  # b's vector moved to a
    assert merges == [(b, a)] and active == {a}


def test_retention_purges_old_guests(store, tmp_path):
    from headcounter.retention import purge_database
    from headcounter.storage import EventStorage

    old = store.create_person("entrance", 0.0)  # 1970: older than any retention
    folder = EventStorage(tmp_path, store_slug(store)).ensure_person(old)
    (folder / f"person_{old}_entrance.jpg").write_bytes(b"x")
    store.add_embedding(old, "outfit", unit(1), "entrance")
    n = purge_database(store.db, tmp_path, 21)
    assert n >= 1
    assert not folder.exists()
    left = store.db.execute("SELECT count(*) FROM embeddings WHERE event_id = %s", (store.event_id,), fetch="one")
    assert left == (0,)


def test_old_ids_and_photo_folders_are_upgraded(store, tmp_path):
    from headcounter.storage import migrate_legacy_photos

    db, eid = store.db, store.event_id
    db.execute("INSERT INTO persons (event_id, id, first_seen, last_seen, first_camera) VALUES (%s, 'P-0007', now(), now(), 'gate')", (eid,))
    db.execute("INSERT INTO embeddings (event_id, person_id, kind, embedding, camera_id) VALUES (%s, 'P-0007', 'face', %s, 'gate')",
               (eid, [0.1] * 4))
    old = tmp_path / "photos" / store_slug(store) / "P-0007" / "gate.jpg"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"\xff\xd8old")
    store.upsert_photo("P-0007", "gate", str(old), 0.5, 10, 20)
    db.apply_schema()  # the upgrade runs again on start
    assert db.execute("SELECT id FROM persons WHERE event_id = %s", (eid,), fetch="all") == [("GUEST_007",)]
    assert db.execute("SELECT count(*) FROM embeddings WHERE event_id = %s", (eid,), fetch="one") == (0,)  # face data gone
    events = tmp_path / "events"
    assert migrate_legacy_photos(db, events) >= 1  # (the shared test database may hold other events' rows)
    new = events / store_slug(store) / "People" / "GUEST_007" / "photos" / "GUEST_007_gate.jpg"
    assert new.read_bytes() == b"\xff\xd8old" and not old.exists()
    assert db.execute("SELECT path FROM photos WHERE event_id = %s", (eid,), fetch="one") == (str(new),)
    assert migrate_legacy_photos(db, events) == 0  # safe to repeat


def test_several_photos_per_camera_survive_a_restart(store):
    pid = store.create_person("gate", 0.0)
    for slot, score in ((1, 0.4), (2, 0.9), (3, 0.6)):
        store.upsert_photo(pid, "gate", f"/x/{pid}_gate_{slot}.jpg", score, 10, 20, slot)
    store.upsert_photo(pid, "gate", f"/x/{pid}_gate_3.jpg", 0.7, 10, 20, 3)  # slot 3 replaced, not added
    store.db.apply_schema()  # the upgrade runs again on every start
    store.db.apply_schema()
    rows = sorted(r for r in store.photo_scores() if r[0] == pid)
    assert rows == [(pid, "gate", 1, 0.4), (pid, "gate", 2, 0.9), (pid, "gate", 3, pytest.approx(0.7))]
    pk = store.db.execute(
        """SELECT array_agg(a.attname ORDER BY a.attname) FROM pg_index i
           JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
           WHERE i.indrelid = 'photos'::regclass AND i.indisprimary""", fetch="one")[0]
    assert sorted(pk) == ["camera_id", "event_id", "person_id", "slot"]


def test_000001_folders_become_guest_001(store, tmp_path):
    """Data from the previous version (IDs 000001, files person_000001_cam.jpg)."""
    from headcounter.storage import migrate_legacy_photos

    db, eid, slug = store.db, store.event_id, store_slug(store)
    db.execute("INSERT INTO persons (event_id, id, seq, first_seen, last_seen, first_camera, entries) "
               "VALUES (%s, '000003', 3, now(), now(), 'gate', 1)", (eid,))
    store.add_crossing("gate", "000003", "in", 5.0)
    events = tmp_path / "events"
    old_dir = events / slug / "People" / "000003"
    old_dir.mkdir(parents=True)
    (old_dir / "person_000003_gate.jpg").write_bytes(b"\xff\xd8v4")
    (old_dir / "metadata.json").write_text('{"person_id": "000003"}')
    store.upsert_photo("000003", "gate", str(old_dir / "person_000003_gate.jpg"), 0.5, 10, 20)
    db.apply_schema()
    assert db.execute("SELECT id, seq, entries FROM persons WHERE event_id = %s", (eid,), fetch="all") == [("GUEST_003", 3, 1)]
    assert db.execute("SELECT person_id FROM crossings WHERE event_id = %s", (eid,), fetch="all") == [("GUEST_003",)]
    migrate_legacy_photos(db, events)
    new_dir = events / slug / "People" / "GUEST_003"
    assert (new_dir / "photos" / "GUEST_003_gate.jpg").read_bytes() == b"\xff\xd8v4"
    assert not old_dir.exists()
    import json

    meta = json.loads((new_dir / "metadata.json").read_text())
    assert meta["person_id"] == "GUEST_003" and meta["confirmed_entries"] == 1
    assert store.create_person("gate", 0.0) == "GUEST_004"  # numbering continues


# -- dashboard: People page and review queue -------------------------------------------
@pytest.fixture
def people(monkeypatch, tmp_path, store):
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "secret")
    monkeypatch.setenv("CAMERAS_FILE", str(tmp_path / "cameras.yaml"))
    monkeypatch.setenv("PHOTO_ROOT", str(tmp_path / "photos"))
    monkeypatch.setenv("EVENT_SLUG", store_slug(store))
    monkeypatch.delenv("EVENTS_ROOT", raising=False)
    import headcounter.api as api

    importlib.reload(api)
    from fastapi.testclient import TestClient

    from headcounter.storage import EventStorage

    c = TestClient(api.app)
    from conftest import login_dashboard

    login_dashboard(c)
    return c, EventStorage(tmp_path / "events", store_slug(store))


def add_person(store, disk, cam="gate", score=0.5):
    pid = store.create_person(cam, 0.0)
    path = disk.photo_path(pid, cam)
    disk.ensure_person(pid)
    path.write_bytes(b"\xff\xd8" + pid.encode())
    store.upsert_photo(pid, cam, str(path), score, 10, 20)
    return pid


def test_people_folders_list_open_search_sort(people, store):
    c, disk = people
    a, b, d = (add_person(store, disk) for _ in range(3))
    r = c.get("/api/people").json()
    assert r["total"] == 3 and [p["person_id"] for p in r["people"]] == [a, b, d]
    assert r["folder"].endswith("People")
    assert [p["person_id"] for p in c.get("/api/people?sort=id&order=desc").json()["people"]] == [d, b, a]
    assert [p["person_id"] for p in c.get("/api/people?q=2").json()["people"]] == [b]
    person = c.get(f"/api/people/{a}").json()
    assert person["person_id"] == a and person["photos"][0]["file"] == f"{a}_gate.jpg"
    img = c.get(person["photos"][0]["url"])
    assert img.status_code == 200 and img.content == b"\xff\xd8" + a.encode()
    assert c.get("/api/people/P-0001").status_code == 404


def test_delete_person_removes_row_and_folder(people, store):
    c, disk = people
    a = add_person(store, disk)
    store.add_crossing("gate", a, "in", 5.0)
    assert c.delete(f"/api/people/{a}").json()["ok"]
    assert not disk.person_dir(a).exists()
    assert c.get("/api/people").json()["total"] == 0
    assert store.last_counts() == (0, 0)  # the entry is no longer a confirmed guest's
    # Numbers are never reused.
    assert store.create_person("gate", 0.0) == "GUEST_002"


def test_merge_keeps_lower_number_and_best_photo(people, store):
    c, disk = people
    a = add_person(store, disk, cam="gate", score=0.3)
    b = add_person(store, disk, cam="gate", score=0.9)
    r = c.post(f"/api/people/{b}/merge", json={"into": a}).json()
    assert (r["kept"], r["removed"]) == (a, b)
    assert not disk.person_dir(b).exists()
    # Both snapshots are kept (several views per camera); the better one comes first.
    photos = c.get(f"/api/people/{a}").json()["photos"]
    assert [p["file"] for p in photos] == [f"{a}_gate_2.jpg", f"{a}_gate.jpg"]
    assert c.get(photos[0]["url"]).content == b"\xff\xd8" + b.encode()
    assert c.get("/api/people").json()["total"] == 1


def test_merge_with_one_photo_per_camera_keeps_only_the_best(people, store, monkeypatch):
    monkeypatch.setenv("PHOTOS_PER_CAMERA", "1")
    import headcounter.api as api

    importlib.reload(api)
    from fastapi.testclient import TestClient

    c = TestClient(api.app)
    from conftest import login_dashboard

    login_dashboard(c)
    _, disk = people
    a = add_person(store, disk, cam="gate", score=0.3)
    b = add_person(store, disk, cam="gate", score=0.9)
    assert c.post(f"/api/people/{b}/merge", json={"into": a}).json()["kept"] == a
    assert disk.photo_path(a, "gate").read_bytes() == b"\xff\xd8" + b.encode()  # the better shot
    assert [r[:3] for r in store.photo_scores()] == [(a, "gate", 1)]


def test_review_same_new_and_dismiss(people, store):
    c, disk = people
    a = add_person(store, disk)

    def queue(track):
        ref = store.save_track("hall", "s", track, None, "uncertain", 0.7, 10.0, 12.0, 20)
        store.add_crossing("hall", None, "in", 11.0, status="unresolved", track_ref=ref)
        mid = store.add_identity_match(ref, "hall", track, "uncertain", "appearance", a, 0.7, 0.4, "pending",
                                       embedding=unit(5))
        photo = disk.review_path(mid)
        photo.parent.mkdir(parents=True, exist_ok=True)
        photo.write_bytes(b"\xff\xd8review")
        store.set_review_photo(mid, str(photo))
        return mid

    m1, m2, m3 = queue(1), queue(2), queue(3)
    items = c.get("/api/review").json()["items"]
    assert [i["id"] for i in items] == [m1, m2, m3] and items[0]["candidate"] == a
    assert c.get(items[0]["photo"]).content == b"\xff\xd8review"
    assert c.get("/api/people").json()["pending_review"] == 3

    assert c.post(f"/api/review/{m1}", json={"action": "same"}).json()["ok"]
    assert store.last_counts() == (1, 0)  # the waiting entry now counts, for guest a
    assert c.post(f"/api/review/{m2}", json={"action": "new"}).json()["ok"]
    assert c.post(f"/api/review/{m3}", json={"action": "dismiss"}).json()["ok"]
    people_now = c.get("/api/people").json()
    assert people_now["total"] == 2 and people_now["pending_review"] == 0
    new = people_now["people"][1]["person_id"]
    assert disk.photo_path(new, "hall").exists()  # review photo moved into the new folder
    assert not disk.review_path(m3).exists()
    assert c.post(f"/api/review/{m1}", json={"action": "same"}).status_code == 404  # decided once
    assert store.last_counts() == (2, 0)
    vecs = store.db.execute("SELECT person_id, model FROM embeddings WHERE event_id = %s ORDER BY id", (store.event_id,), fetch="all")
    assert [p for p, _ in vecs] == [a, new]


def test_detection_events_saved_and_listed(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from headcounter.db import Database, PostgresStore
    from headcounter.events import DetectionEventService, LiveHub

    slug = f"test-{uuid.uuid4().hex[:8]}"
    db = Database(URL)
    db.apply_schema()
    store = PostgresStore(db, slug, "Test")
    svc = DetectionEventService(LiveHub(), store, {"gate": "Main gate"})
    svc.emit("track_created", "gate", track_id=3, confidence=0.91, at=1000.0)
    svc.emit("guest_matched", "gate", track_id=3, person_id="GUEST_001", confidence=0.71,
             extra={"method": "appearance"}, at=1001.0)

    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "secret")
    monkeypatch.setenv("CAMERAS_FILE", str(tmp_path / "cameras.yaml"))
    import headcounter.api as api

    importlib.reload(api)
    c = TestClient(api.app)
    from conftest import login_dashboard

    login_dashboard(c)
    rows = c.get(f"/api/events?event={slug}").json()["events"]
    assert [r["type"] for r in rows] == ["guest_matched", "track_created"]  # newest first
    assert rows[0]["person_id"] == "GUEST_001" and rows[0]["confidence"] == pytest.approx(0.71)
    only = c.get(f"/api/events?event={slug}&type=track_created").json()["events"]
    assert len(only) == 1


def test_processor_end_to_end_with_postgres(store, tmp_path):
    """The real processor with the real database: one walk-through, a restart,
    the same guest again on another camera."""
    from test_pipeline import GATE, HALL, FakeLook, frame_with, settings, walk_in

    from headcounter.db import Database, PostgresStore
    from headcounter.models import Detection
    from headcounter.pipeline import Processor
    from headcounter.storage import EventStorage

    s = settings(tmp_path)
    s.event_slug = store_slug(store)
    disk = EventStorage(tmp_path / "events", s.event_slug)
    store.embedding_model = "test"
    p = Processor(s, [GATE, HALL], store, tracker=None, outfit_embedder=FakeLook(), storage=disk)
    t = walk_in(p, 0.0, track_ids=(1, 2), jitter=True)
    p.maybe_checkpoint(t + 60, force=True)
    assert (p.snapshot()["unique_guests"], p.snapshot()["total_in"]) == (1, 1)

    store2 = PostgresStore(Database(URL), s.event_slug, "Test")
    store2.embedding_model = "test"
    p2 = Processor(s, [GATE, HALL], store2, tracker=None, outfit_embedder=FakeLook(), storage=disk)
    assert (p2.snapshot()["unique_guests"], p2.snapshot()["total_in"], p2.snapshot()["inside"]) == (1, 1, 1)
    box = (300, 200, 450, 600)
    for i in range(10):
        p2.process("hall", frame_with([(box, 200)]), [Detection(1, box, 0.9)], now=500 + i * 0.2)
    p2.maybe_checkpoint(600, force=True)
    assert p2.snapshot()["unique_guests"] == 1
    assert sorted(f.name for f in disk.person_dir("GUEST_001").rglob("*") if f.is_file()) == [
        "G-0001_ENTRANCE_01.jpg", "G-0001_HALL_01.jpg", "metadata.json"]
    rows = store.db.execute("SELECT status FROM camera_tracks WHERE event_id = %s ORDER BY id", (store.event_id,), fetch="all")
    assert {r[0] for r in rows} <= {"new", "matched"}
    assert len(store.load_embeddings()) >= 1
