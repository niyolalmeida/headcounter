"""Event cover photos, permanent cameras for scheduled events, and complete
event deletion (two events: deleting one never touches the other).

Database tests need HEADCOUNTER_TEST_DATABASE_URL (see test_acceptance.py).
"""

from __future__ import annotations

import importlib
from datetime import datetime, timedelta

import cv2
import numpy as np
import pytest

from headcounter import event_cover
from headcounter import event_registry as reg
from test_acceptance import BANQUET_CAMERAS, TEST_BANQUET, URL, database, db_only, no_secret, web  # noqa: F401  (fixtures)
from test_event_workspace import run_guests, saved_cam
from test_scheduling import KOLKATA, clean_schedules, schedule_body  # noqa: F401


def image(fmt=".jpg", w=1200, h=800, seed=0) -> bytes:
    img = np.random.default_rng(seed).integers(0, 255, (h, w, 3), dtype=np.uint8)
    img[:, : w // 2] = (40, 90, 160)
    ok, buf = cv2.imencode(fmt, img)
    assert ok
    return buf.tobytes()


# ================================================================ cover validation (no database)
@pytest.mark.parametrize("fmt", [".jpg", ".png", ".webp"])
def test_jpg_png_and_webp_are_accepted_and_reencoded(fmt):
    full, card, w, h = event_cover.prepare(image(fmt), 15_000_000)
    assert (w, h) == (1200, 800)
    assert full[:3] == b"\xff\xd8\xff" and card[:3] == b"\xff\xd8\xff"  # always a fresh JPEG
    assert cv2.imdecode(np.frombuffer(card, np.uint8), cv2.IMREAD_COLOR).shape[1] == 960


def test_real_file_type_is_checked_not_the_name():
    for data in (b"<?php echo 1; ?>", b"GIF89a" + b"\0" * 100, b"\xff\xd8\xff" + b"not really a jpeg" * 50,
                 b"%PDF-1.7 " + b"x" * 500, b""):
        with pytest.raises(event_cover.CoverError):
            event_cover.prepare(data, 15_000_000)


def test_oversized_and_tiny_photos_are_refused():
    with pytest.raises(event_cover.CoverError, match="too large"):
        event_cover.prepare(image(), 1000)
    with pytest.raises(event_cover.CoverError, match="too small"):
        event_cover.prepare(image(w=120, h=90), 15_000_000)


def test_metadata_and_trailing_data_are_dropped():
    data = image() + b"PK\x03\x04hidden zip appended"
    full, *_ = event_cover.prepare(data, 15_000_000)
    assert b"hidden zip" not in full


# ================================================================ cover photos (database)
@db_only
def test_create_event_then_upload_replace_and_remove_cover(web):
    ev = web.post("/api/event-registry", json={"name": "acc cover", "host": "h", "banquet_id": TEST_BANQUET}).json()
    assert ev["cover"] is None
    r = web.put(f"/api/events/{ev['slug']}/cover?x=30&y=70", content=image(".png"), headers={"Content-Type": "image/png"})
    assert r.status_code == 200, r.text
    first = r.json()["cover"]
    assert first and (first["x"], first["y"]) == (30, 70)
    folder = web.events_root / ev["slug"] / "Cover"
    assert sorted(p.name for p in folder.iterdir()) == ["cover-1-card.jpg", "cover-1.jpg"]
    assert not any((web.events_root / ev["slug"] / "People").rglob("*.jpg"))  # never mixed with guest photos
    got = web.get(first["card_url"])
    assert got.status_code == 200 and got.headers["content-type"] == "image/jpeg"
    # Replace: the old files go, the URL changes (no stale cache).
    second = web.put(f"/api/events/{ev['slug']}/cover", content=image(seed=3), headers={"Content-Type": "image/jpeg"}).json()["cover"]
    assert second["url"] != first["url"]
    assert sorted(p.name for p in folder.iterdir()) == ["cover-2-card.jpg", "cover-2.jpg"]
    # Reposition only.
    assert web.patch(f"/api/events/{ev['slug']}/cover", json={"x": 10, "y": 90}).json()["cover"]["y"] == 90
    # Remove.
    assert web.delete(f"/api/events/{ev['slug']}/cover").json()["cover"] is None
    assert list(folder.iterdir()) == []
    assert web.get(f"/api/events/{ev['slug']}/cover").status_code == 404


@db_only
def test_cover_uploads_are_validated(web, monkeypatch, tmp_path):
    ev = web.post("/api/event-registry", json={"name": "acc cover bad", "host": "h", "banquet_id": TEST_BANQUET}).json()
    url = f"/api/events/{ev['slug']}/cover"
    r = web.put(url, content=b"MZ\x90\x00 an exe renamed to photo.jpg", headers={"Content-Type": "image/jpeg"})
    assert r.status_code == 400 and "JPG, PNG or WEBP" in r.json()["detail"]
    assert web.put("/api/events/no-such-event-x/cover", content=image()).status_code == 404
    assert web.put("/api/events/..%2F..%2Fetc/cover", content=image()).status_code == 404
    assert web.get(f"/api/event-registry/{ev['slug']}").json()["cover"] is None
    # Size limit from COVER_MAX_MB.
    monkeypatch.setenv("COVER_MAX_MB", "0.01")
    import headcounter.api as api

    importlib.reload(api)
    from fastapi.testclient import TestClient

    small = TestClient(api.app)
    from conftest import login_dashboard

    login_dashboard(small)
    r = small.put(url, content=image(), headers={"Content-Type": "image/jpeg"})
    assert r.status_code == 413 and "too large" in r.json()["detail"]


@db_only
def test_create_scheduled_event_with_cover_in_one_flow(web, clean_schedules):
    """What the wizard does: create (step 1 details), then upload (step 2)."""
    now = datetime.now(KOLKATA)
    ev = web.post("/api/event-registry", json=schedule_body(now + timedelta(days=9), now + timedelta(days=9, hours=3))).json()
    assert ev["phase"] == "scheduled"
    done = web.put(f"/api/events/{ev['slug']}/cover", content=image(".webp"), headers={"Content-Type": "image/webp"}).json()
    listed = next(e for e in web.get("/api/event-registry").json()["events"] if e["slug"] == ev["slug"])
    assert listed["cover"] == done["cover"] and listed["phase"] == "scheduled"


# ================================================================ permanent cameras
@db_only
def test_scheduled_events_get_enabled_cameras_and_keep_their_snapshot(web, clean_schedules):
    for n, role, zone in (("Main Entrance", "entry", "Entry"), ("Main Hall", "monitoring", "Hall"),
                          ("Buffet", "monitoring", "Buffet"), ("Exit", "exit", "Exit")):
        assert web.post(BANQUET_CAMERAS, json=saved_cam(n, role, zone)).status_code == 201
    web.post(BANQUET_CAMERAS, json=saved_cam("Car Park", zone="Parking", enabled=False))
    now = datetime.now(KOLKATA)
    a = web.post("/api/event-registry", json=schedule_body(now + timedelta(days=20), now + timedelta(days=20, hours=2))).json()
    b = web.post("/api/event-registry", json=schedule_body(now + timedelta(days=21), now + timedelta(days=21, hours=2))).json()
    assert a["cameras"] == b["cameras"] == 4  # configured once, reused
    # Change and delete permanent cameras afterwards.
    hall = next(c for c in web.get(BANQUET_CAMERAS).json()["cameras"] if c["name"] == "Main Hall")
    web.put(f"{BANQUET_CAMERAS}/{hall['id']}", json={"name": "Hall (new)"})
    buffet = next(c for c in web.get(BANQUET_CAMERAS).json()["cameras"] if c["name"] == "Buffet")
    assert web.delete(f"{BANQUET_CAMERAS}/{buffet['id']}").status_code in (200, 204)
    for ev in (a, b):
        cams = web.get(f"/api/cameras?event={ev['slug']}")
        no_secret(cams)
        assert [c["name"] for c in cams.json()["cameras"]] == ["Main Entrance", "Main Hall", "Buffet", "Exit"]
    c = web.post("/api/event-registry", json=schedule_body(now + timedelta(days=22), now + timedelta(days=22, hours=2))).json()
    assert [x["name"] for x in web.get(f"/api/cameras?event={c['slug']}").json()["cameras"]] == ["Main Entrance", "Hall (new)", "Exit"]


# ================================================================ deleting events
def counts_for(db, eid):
    out = {}
    for t in reg.EVENT_TABLES:
        out[t] = db.execute(f"SELECT count(*) FROM {t} WHERE event_id = %s", (eid,), fetch="one")[0]
    return out


def eid_of(db, slug):
    row = db.execute("SELECT id FROM events WHERE slug = %s", (slug,), fetch="one")
    return row[0] if row else None


@pytest.fixture
def two_events(web, database, tmp_path):
    web.post(BANQUET_CAMERAS, json=saved_cam("Main Entrance", "entry", "Entry"))
    a = web.post("/api/event-registry", json={"name": "acc Delete A", "host": "h", "banquet_id": TEST_BANQUET}).json()
    b = web.post("/api/event-registry", json={"name": "acc Delete B", "host": "h", "banquet_id": TEST_BANQUET}).json()
    run_guests(web, database, a["slug"], (200, 90), tmp_path)
    run_guests(web, database, b["slug"], (150,), tmp_path)
    for ev in (a, b):
        web.put(f"/api/events/{ev['slug']}/cover", content=image(), headers={"Content-Type": "image/jpeg"})
    return a, b


@db_only
def test_delete_completed_event_removes_everything_it_owns(web, database, two_events, tmp_path):
    a, b = two_events
    ea, eb = eid_of(database, a["slug"]), eid_of(database, b["slug"])
    before_b = counts_for(database, eb)
    assert counts_for(database, ea)["persons"] == 2 and before_b["persons"] == 1 and counts_for(database, ea)["photos"] > 0
    b_files = sorted(p.relative_to(web.events_root) for p in (web.events_root / b["slug"]).rglob("*") if p.is_file())
    setup = lambda: [{k: v for k, v in c.items() if k != "events"} for c in web.get(BANQUET_CAMERAS).json()["cameras"]]  # noqa: E731
    setup_before = setup()
    assert web.request("DELETE", f"/api/event-registry/{a['slug']}", json={"confirm": "wrong name"}).status_code == 400
    assert eid_of(database, a["slug"]) == ea  # nothing removed without the right name
    r = web.request("DELETE", f"/api/event-registry/{a['slug']}", json={"confirm": "ACC delete a"})
    assert r.status_code == 200 and r.json() == {"deleted": a["slug"], "files_pending": False}
    # Event A: no rows, no folder (People, cover, Review), not listed, no cover URL.
    assert eid_of(database, a["slug"]) is None and all(v == 0 for v in counts_for(database, ea).values())
    assert not (web.events_root / a["slug"]).exists()
    assert not list((web.events_root / ".deleting").iterdir())  # no orphaned files left behind
    assert a["slug"] not in {e["slug"] for e in web.get("/api/event-registry").json()["events"]}
    assert web.get(f"/api/events/{a['slug']}/cover").status_code == 404
    assert web.get(f"/api/events/{a['slug']}/people").status_code == 404
    # Event B and Camera Setup untouched.
    assert counts_for(database, eb) == before_b
    assert sorted(p.relative_to(web.events_root) for p in (web.events_root / b["slug"]).rglob("*") if p.is_file()) == b_files
    assert web.get(f"/api/events/{b['slug']}/cover?size=card").status_code == 200
    assert setup() == setup_before and setup_before
    done = database.execute("SELECT state FROM event_deletions WHERE slug = %s", (a["slug"],), fetch="one")
    assert done == ("done",)


@db_only
def test_delete_scheduled_event(web, clean_schedules):
    now = datetime.now(KOLKATA)
    ev = web.post("/api/event-registry", json=schedule_body(now + timedelta(days=30), now + timedelta(days=30, hours=2))).json()
    r = web.request("DELETE", f"/api/event-registry/{ev['slug']}", json={"confirm": ev["name"]})
    assert r.status_code == 200
    assert eid_of(clean_schedules, ev["slug"]) is None


@db_only
def test_delete_live_event_stops_it_first_and_waits_for_the_processor(web, database, two_events):
    a, b = two_events
    web.post(f"/api/event-registry/{a['slug']}/start")
    ea = eid_of(database, a["slug"])
    database.execute("INSERT INTO counts (event_id, inside, total_in, total_out, unique_guests) VALUES (%s, 0, 0, 0, 0)", (ea,))
    waited = []

    def fake_sleep(s):  # the processor writes its final checkpoint while we wait
        waited.append(s)
        database.execute("INSERT INTO counts (event_id, inside, total_in, total_out, unique_guests) VALUES (%s, 0, 0, 0, 0)", (ea,))

    out = reg.delete_event(database, a["slug"], web.events_root, confirm=a["name"], sleep=fake_sleep)
    assert out["deleted"] == a["slug"] and waited
    assert reg.running_event(database) is None and eid_of(database, a["slug"]) is None
    assert eid_of(database, b["slug"]) is not None


@db_only
def test_deleting_event_cannot_be_started_or_scheduled(web, database):
    ev = web.post("/api/event-registry", json={"name": "acc mid delete", "host": "h", "banquet_id": TEST_BANQUET}).json()
    database.execute("UPDATE events SET deleting_at = now() WHERE slug = %s", (ev["slug"],))
    assert web.post(f"/api/event-registry/{ev['slug']}/start").status_code == 404
    assert ev["slug"] not in {e["slug"] for e in web.get("/api/event-registry").json()["events"]}
    database.execute("UPDATE events SET deleting_at = NULL WHERE slug = %s", (ev["slug"],))


@db_only
def test_failed_database_delete_puts_everything_back(web, database, two_events, monkeypatch):
    a, _ = two_events
    folder = web.events_root / a["slug"]
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    real_cursor = database._conn.cursor

    class Boom:
        def __init__(self, cur):
            self.cur = cur

        def __enter__(self):
            self.cur.__enter__()
            return self

        def __exit__(self, *x):
            return self.cur.__exit__(*x)

        def __getattr__(self, name):
            return getattr(self.cur, name)

        def execute(self, sql, params=None):
            if sql.startswith("DELETE FROM events WHERE id"):
                raise RuntimeError("disk full")
            return self.cur.execute(sql, params)

    monkeypatch.setattr(database._conn, "cursor", lambda *x, **k: Boom(real_cursor(*x, **k)))
    with pytest.raises(RuntimeError):
        reg.delete_event(database, a["slug"], web.events_root, confirm=a["name"])
    monkeypatch.undo()
    assert sorted(p for p in folder.rglob("*") if p.is_file()) == files
    assert counts_for(database, eid_of(database, a["slug"]))["persons"] == 2
    assert a["slug"] in {e["slug"] for e in web.get("/api/event-registry").json()["events"]}
    assert database.execute("SELECT state FROM event_deletions WHERE slug = %s ORDER BY id DESC", (a["slug"],), fetch="one") == ("failed",)


@db_only
def test_locked_files_are_finished_later(web, database, two_events, monkeypatch):
    import shutil

    a, b = two_events
    real = shutil.rmtree
    monkeypatch.setattr(shutil, "rmtree", lambda *x, **k: None)  # a file locked by another program
    out = reg.delete_event(database, a["slug"], web.events_root, confirm=a["name"])
    assert out["files_pending"] is True and eid_of(database, a["slug"]) is None
    monkeypatch.setattr(shutil, "rmtree", real)
    assert reg.finish_pending_deletions(database, web.events_root) >= 1
    assert not list((web.events_root / ".deleting").iterdir())
    assert (web.events_root / b["slug"] / "People").is_dir()
