"""Acceptance tests for the website-driven workflow:

    OPEN WEBSITE -> CREATE EVENT -> ADD CAMERAS (RTSP, name, role) -> DRAW LINES
    -> START EVENT -> TRACK -> COUNTS -> PEOPLE FOLDERS -> PHOTOS

Groups follow the specification: A events, B cameras, C entry/exit, D identity,
E People folders, F reliability. The browser part (G) is
tests/frontend/journey_check.js. Tests marked "db" need PostgreSQL:

    HEADCOUNTER_TEST_DATABASE_URL=postgresql://user:pw@localhost/testdb pytest tests/test_acceptance.py

Real RTSP cameras, Windows and AMD graphics are not available here; streams
are faked (or test videos are served locally by the browser check).
"""

from __future__ import annotations

import importlib
import json
import os
import threading
import time
import uuid

import numpy as np
import pytest
from conftest import near, unit

from headcounter.config import CameraConfig, Settings
from headcounter.events import LiveHub
from headcounter.identity import IdentityResolver, MemoryStore, format_person_id, parse_person_id
from headcounter.models import Detection
from headcounter.pipeline import DryRunStore, Processor
from headcounter.storage import EventStorage

URL = os.environ.get("HEADCOUNTER_TEST_DATABASE_URL")
db_only = pytest.mark.skipif(not URL, reason="HEADCOUNTER_TEST_DATABASE_URL not set")
SECRET = "Sup3rSecret!"
LINK = f"rtsp://admin:{SECRET}@192.168.1.64:554/Streaming/Channels/102"
# Every event belongs to a banquet now: the database fixture makes this one
# (no cameras unless a test adds them under BANQUET_CAMERAS).
TEST_BANQUET = "pytest-banquet"
BANQUET_CAMERAS = f"/api/banquets/{TEST_BANQUET}/cameras"


# =================================================================== fixtures
@pytest.fixture
def database():
    from headcounter.db import Database

    db = Database(URL)
    db.apply_schema()
    # Camera Setup is shared by all events: start these tests with an empty
    # one, so a new event has no cameras unless a test adds them.
    db.execute("DELETE FROM saved_cameras")
    db.execute("""INSERT INTO app_settings (key, value) VALUES ('camera_setup_seeded', '{}')
                  ON CONFLICT (key) DO NOTHING""")
    db.execute("""INSERT INTO banquets (slug, name) VALUES (%s, 'Pytest banquet')
                  ON CONFLICT (slug) DO UPDATE SET status = 'active', deleted_at = NULL""", (TEST_BANQUET,))
    yield db
    # Leave no running event behind for other tests.
    db.execute("UPDATE events SET status = 'stopped' WHERE status = 'running' AND slug LIKE 'acc-%%'")


@pytest.fixture
def web(monkeypatch, tmp_path, database):
    """The dashboard app against the test database, logged in."""
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "secret")
    monkeypatch.setenv("CAMERAS_FILE", str(tmp_path / "cameras.yaml"))
    monkeypatch.setenv("PHOTO_ROOT", str(tmp_path / "photos"))
    monkeypatch.setenv("EVENT_SLUG", "acc-unused")
    monkeypatch.setenv("HC_INTERNAL_URL", "http://127.0.0.1:9")  # no processor in these tests
    monkeypatch.delenv("EVENTS_ROOT", raising=False)
    import headcounter.api as api

    importlib.reload(api)
    from fastapi.testclient import TestClient

    c = TestClient(api.app)
    from conftest import login_dashboard

    login_dashboard(c)
    c.events_root = tmp_path / "events"
    return c


def new_event(c, name=None, host="Acceptance host", request_id=None):
    name = name or f"Acc {uuid.uuid4().hex[:6]}"
    r = c.post("/api/event-registry", json={"name": name, "host": host, "request_id": request_id, "banquet_id": TEST_BANQUET})
    assert r.status_code == 201, r.text
    return r.json()


def acc_slug_event(c):
    """An event whose slug starts with acc- so the fixture can clean up."""
    return new_event(c, name=f"acc {uuid.uuid4().hex[:6]}")


def entry_cam(name="Main entrance", link=LINK):
    return {"name": name, "source": link, "role": "entry", "line": [[0.1, 0.6], [0.9, 0.6]], "in_side": "right"}


def no_secret(*responses):
    for r in responses:
        assert SECRET not in r.text, f"camera password leaked by {r.request.url}"


# ==================================================================== A. events
@db_only
def test_a01_create_event_gives_permanent_id_db_row_and_folder(web):
    ev = new_event(web, name="Sharma Wedding", host="Sharma family")
    assert ev["name"] == "Sharma Wedding" and ev["host"] == "Sharma family"
    assert ev["event_id"].startswith("sharma-wedding-") and len(ev["event_id"]) == len("sharma-wedding-") + 4
    assert ev["status"] == "setup" and ev["guests"] == 0 and ev["cameras"] == 0
    assert (web.events_root / ev["slug"] / "People").is_dir()


@db_only
def test_a02_name_and_host_are_validated(web):
    for body in ({"name": "", "host": "x"}, {"name": "x", "host": "  "}, {"name": "x" * 121, "host": "y"}, {}):
        r = web.post("/api/event-registry", json=body)
        assert r.status_code == 400 and r.json()["detail"]


@db_only
def test_a03_double_click_or_retry_never_makes_two_events(web):
    rid = uuid.uuid4().hex
    first = new_event(web, name="Retry test", request_id=rid)
    again = new_event(web, name="Retry test", request_id=rid)
    assert first["slug"] == again["slug"]
    names = [e for e in web.get("/api/event-registry").json()["events"] if e["slug"] == first["slug"]]
    assert len(names) == 1


@db_only
def test_a04_simultaneous_create_requests_make_one_event(database, tmp_path):
    from headcounter import event_registry as reg
    from headcounter.db import Database

    rid = uuid.uuid4().hex
    out, errors = [], []

    def go():
        try:
            out.append(reg.create_event(Database(URL), "Race", "Host", rid, tmp_path)["slug"])
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(set(out)) == 1
    n = database.execute("SELECT count(*) FROM events WHERE request_id = %s", (rid,), fetch="one")[0]
    assert n == 1


@db_only
def test_a05_events_survive_a_restart_and_can_be_reopened(web, monkeypatch):
    ev = new_event(web)
    import headcounter.api as api

    importlib.reload(api)  # dashboard restarted: fresh process state, same database
    from fastapi.testclient import TestClient

    c2 = TestClient(api.app)
    from conftest import login_dashboard

    login_dashboard(c2)
    assert ev["slug"] in [e["slug"] for e in c2.get("/api/event-registry").json()["events"]]
    assert c2.get(f"/api/event-registry/{ev['slug']}").json()["host"] == ev["host"]
    assert c2.get("/api/event-registry/no-such-event-0000").status_code == 404
    assert c2.put(f"/api/event-registry/{ev['slug']}", json={"host": "New host"}).json()["host"] == "New host"


@db_only
def test_a06_events_with_their_own_cameras_run_at_the_same_time(web):
    """Several events run at once (one per banquet). Starting one never stops
    another, unless they need the same camera (see test_a06b)."""
    a, b = acc_slug_event(web), acc_slug_event(web)
    web.post(f"/api/cameras?event={a['slug']}", json=entry_cam(link=LINK))
    web.post(f"/api/cameras?event={b['slug']}", json=entry_cam(link=LINK.replace("/102", "/202")))
    assert web.post(f"/api/event-registry/{a['slug']}/start").json()["status"] == "running"
    assert web.post(f"/api/event-registry/{b['slug']}/start").json()["status"] == "running"
    assert web.get(f"/api/event-registry/{a['slug']}").json()["status"] == "running"
    listed = web.get("/api/event-registry").json()
    assert {a["slug"], b["slug"]} <= set(listed["running_events"])
    assert web.post(f"/api/event-registry/{b['slug']}/stop").json()["status"] == "stopped"
    assert web.get(f"/api/event-registry/{a['slug']}").json()["status"] == "running"  # ending b leaves a alone
    assert web.post(f"/api/event-registry/{a['slug']}/stop").json()["status"] == "stopped"
    assert web.post("/api/event-registry/nope-0000/start").status_code == 404


@db_only
def test_a06b_two_live_events_can_never_share_a_camera(web):
    a, b = acc_slug_event(web), acc_slug_event(web)
    web.post(f"/api/cameras?event={a['slug']}", json=entry_cam(link=LINK))
    # The same camera, typed with another user name: still the same stream.
    web.post(f"/api/cameras?event={b['slug']}", json=entry_cam(link=LINK.replace("admin:", "viewer:")))
    assert web.post(f"/api/event-registry/{a['slug']}/start").json()["status"] == "running"
    r = web.post(f"/api/event-registry/{b['slug']}/start")
    assert r.status_code == 409 and a["name"] in r.json()["detail"]["message"]
    assert r.json()["detail"]["conflicts"][0]["slug"] == a["slug"]
    no_secret(r)
    assert web.get(f"/api/event-registry/{b['slug']}").json()["status"] == "setup"
    assert web.get(f"/api/event-registry/{a['slug']}").json()["status"] == "running"
    # The host confirms ending the other event: the old one-at-a-time behaviour.
    r = web.post(f"/api/event-registry/{b['slug']}/start", json={"end_conflicting": True})
    assert r.json()["status"] == "running"
    assert web.get(f"/api/event-registry/{a['slug']}").json()["status"] == "stopped"
    web.post(f"/api/event-registry/{b['slug']}/stop")


# =================================================================== B. cameras
@db_only
def test_b07_add_camera_from_the_website_password_never_returned(web):
    ev = new_event(web)
    r = web.post(f"/api/cameras?event={ev['slug']}", json=entry_cam())
    assert r.status_code == 201
    cam = r.json()
    assert cam["source"] == "rtsp://admin:****@192.168.1.64:554/Streaming/Channels/102"
    assert cam["role"] == "entry" and cam["line"] == [[0.1, 0.6], [0.9, 0.6]]
    lst = web.get(f"/api/cameras?event={ev['slug']}")
    settings = web.get("/api/settings")
    events = web.get("/api/event-registry")
    no_secret(r, lst, settings, events)
    assert [c["name"] for c in lst.json()["cameras"]] == ["Main entrance"]


@db_only
def test_b08_bad_camera_links_are_rejected_with_clear_errors(web):
    ev = new_event(web)
    for bad in ["", "192.168.1.64", "rtsp://", "ftp://cam/x", "rtsp://host:70000/x", "rtsp://host/a b"]:
        r = web.post(f"/api/cameras?event={ev['slug']}", json=entry_cam(link=bad))
        assert r.status_code == 400 and r.json()["detail"], bad


@db_only
def test_b09_role_must_be_entry_exit_or_monitoring_and_lines_are_checked(web):
    ev = new_event(web)
    base = f"/api/cameras?event={ev['slug']}"
    assert web.post(base, json={**entry_cam(), "role": "sideways"}).status_code == 400
    assert web.post(base, json={**entry_cam(), "line": [[0.5, 0.5], [0.51, 0.5]]}).status_code == 400  # too short
    assert web.post(base, json={**entry_cam(), "line": [[0.1, 0.5], [1.4, 0.5]]}).status_code == 400   # off picture
    assert web.post(base, json={**entry_cam(), "in_side": "up"}).status_code == 400
    mon = web.post(base, json={"name": "Hall", "source": LINK, "role": "monitoring", "line": [[0, 0.5], [1, 0.5]]}).json()
    assert mon["role"] == "monitoring" and mon["line"] is None  # monitoring never has a counting line
    ex = web.post(base, json={"name": "Exit", "source": LINK, "role": "exit"}).json()
    assert ex["role"] == "exit" and ex["line"]  # a default line to adjust


@db_only
def test_b10_edit_keeps_the_saved_password_when_the_mask_is_sent_back(web, database):
    from headcounter.camera_manager import DbCameraManager

    ev = new_event(web)
    cam = web.post(f"/api/cameras?event={ev['slug']}", json=entry_cam()).json()
    r = web.put(f"/api/cameras/{cam['id']}?event={ev['slug']}",
                json={**cam, "name": "Front door", "role": "exit", "line": [[0.2, 0.3], [0.8, 0.35]], "in_side": "left"})
    assert r.status_code == 200, r.text
    no_secret(r)
    stored = DbCameraManager(database, ev["slug"]).get(cam["id"])
    assert stored.source == LINK and stored.name == "Front door" and stored.role == "exit"
    assert stored.line == [[0.2, 0.3], [0.8, 0.35]] and stored.in_side == "left"


@db_only
def test_b11_delete_camera(web):
    ev = new_event(web)
    cam = web.post(f"/api/cameras?event={ev['slug']}", json=entry_cam()).json()
    assert web.delete(f"/api/cameras/{cam['id']}?event={ev['slug']}").status_code in (200, 204)
    assert web.get(f"/api/cameras?event={ev['slug']}").json()["cameras"] == []
    assert web.delete(f"/api/cameras/{cam['id']}?event={ev['slug']}").status_code == 404


@db_only
def test_b12_enable_and_disable(web):
    ev = new_event(web)
    cam = web.post(f"/api/cameras?event={ev['slug']}", json=entry_cam()).json()
    web.put(f"/api/cameras/{cam['id']}?event={ev['slug']}", json={"enabled": False})
    got = web.get(f"/api/cameras?event={ev['slug']}").json()["cameras"][0]
    assert got["enabled"] is False and got["status"] == "DISABLED"


@db_only
def test_b13_cameras_are_kept_in_the_database_after_restart(web, database):
    from headcounter.camera_manager import DbCameraManager
    from headcounter.db import Database

    ev = new_event(web)
    web.post(f"/api/cameras?event={ev['slug']}", json=entry_cam())
    web.post(f"/api/cameras?event={ev['slug']}", json={"name": "Buffet", "source": LINK, "role": "monitoring",
                                                       "zones": {"buffet": [[0, 0], [1, 0], [1, 1]]}})
    cams = DbCameraManager(Database(URL), ev["slug"]).load()  # new connection = after a restart
    assert [(c.name, c.role) for c in cams] == [("Main entrance", "entry"), ("Buffet", "monitoring")]
    assert cams[1].zones == {"buffet": [[0, 0], [1, 0], [1, 1]]}


@db_only
def test_b14_camera_names_are_unique_per_event_and_events_are_separate(web):
    a, b = new_event(web), new_event(web)
    assert web.post(f"/api/cameras?event={a['slug']}", json=entry_cam()).status_code == 201
    r = web.post(f"/api/cameras?event={a['slug']}", json=entry_cam(name="main ENTRANCE"))
    assert r.status_code == 400 and "already" in r.json()["detail"]
    assert web.post(f"/api/cameras?event={b['slug']}", json=entry_cam()).status_code == 201
    assert len(web.get(f"/api/cameras?event={a['slug']}").json()["cameras"]) == 1
    assert web.get("/api/cameras?event=no-such-event-0000").status_code == 404


@db_only
def test_b15_every_camera_change_tells_the_processor(web, database):
    from headcounter.event_registry import cameras_version

    ev = new_event(web)
    v0 = cameras_version(database, ev["slug"])
    cam = web.post(f"/api/cameras?event={ev['slug']}", json=entry_cam()).json()
    v1 = cameras_version(database, ev["slug"])
    web.put(f"/api/cameras/{cam['id']}?event={ev['slug']}", json={"enabled": False})
    v2 = cameras_version(database, ev["slug"])
    web.delete(f"/api/cameras/{cam['id']}?event={ev['slug']}")
    assert v0 < v1 < v2 < cameras_version(database, ev["slug"])


@db_only
def test_b16_never_connected_until_the_stream_is_verified(web):
    ev = acc_slug_event(web)
    web.post(f"/api/cameras?event={ev['slug']}", json=entry_cam())
    # Event not running: cameras are not connected at all.
    assert web.get(f"/api/cameras?event={ev['slug']}").json()["cameras"][0]["status"] == "EVENT STOPPED"
    assert web.get(f"/api/cameras/main-entrance/stream?event={ev['slug']}").status_code == 409
    # Running, but no processor has verified the stream: not ONLINE.
    web.post(f"/api/event-registry/{ev['slug']}/start")
    status = web.get(f"/api/cameras?event={ev['slug']}").json()["cameras"][0]["status"]
    assert status != "ONLINE"
    # Connection test against an unreachable camera fails clearly and hides the password.
    r = web.post(f"/api/cameras/test?event={ev['slug']}",
                 json={"source": f"rtsp://admin:{SECRET}@127.0.0.1:9/none"})
    assert r.json()["ok"] is False and r.json()["error"]
    no_secret(r)


# ================================================================ C. entry/exit
ENTRY = CameraConfig(id="entry", source="a.mp4", role="entry", line=[[0, 0.5], [1, 0.5]], in_side="right")
EXIT = CameraConfig(id="exit", source="b.mp4", role="exit", line=[[0, 0.5], [1, 0.5]], in_side="right")
HALL = CameraConfig(id="hall", source="c.mp4", role="monitoring",
                    zones={"buffet": [[0.5, 0], [1, 0], [1, 1], [0.5, 1]]})


class Look:
    """Body re-ID stand-in: the drawn person's shade decides who it is."""

    kind = "test"

    def __init__(self, looks=None):
        self.n = 0
        self.looks = looks or {}

    def __call__(self, crop):
        self.n += 1
        shade = int(np.median(crop[crop.shape[0] // 2:, :, 0]))
        return near(self.looks.get(shade, unit(shade)), 0.2, self.n)


def frame_with(people, h=720, w=1280):
    img = np.random.default_rng(0).integers(0, 30, (h, w, 3), dtype=np.uint8)
    for (x1, y1, x2, y2), shade in people:
        img[y1:y2, x1:x2] = shade
        img[y1:y2:4, x1:x2] = shade // 2
        img[y1 + (y2 - y1) // 2: y2, x1:x2:5] = shade
    return img


def processor(tmp_path, cams=(ENTRY, EXIT, HALL), store=None, hub=None, look=None):
    s = Settings()
    s.event_slug = "acc"
    s.photo_root = str(tmp_path / "photos")
    s.min_track_frames, s.min_track_seconds, s.min_track_samples = 6, 0.5, 3
    s.checkpoint_seconds = 0
    s.crossing_confirm_frames = 2
    s.reid_match_threshold, s.reid_new_threshold = 0.78, 0.62
    # The stand-in re-ID reads the exact drawn shade, so colour correction is
    # tested on its own (test_colour.py and the colour tests below).
    s.colour_correction = False
    store = store or DryRunStore()
    p = Processor(s, list(cams), store, tracker=None, outfit_embedder=look or Look(), hub=hub or LiveHub(),
                  storage=EventStorage(tmp_path / "events", "acc"))
    return p, store


def walk(p, cam, t0, tid=1, shade=200, x=500, down=True):
    """Walk down (outside -> inside) or up (inside -> outside) across y = 360."""
    tops = list(range(0, 420, 30))
    if not down:
        tops = tops[::-1]
    t = t0
    for top in tops:
        box = (x, top, x + 150, top + 300)
        p.process(cam, frame_with([(box, shade)]), [Detection(tid, box, 0.9)], now=t)
        t += 0.2
    return t


def stand(p, cam, t0, tid, box, shade=200, frames=10):
    t = t0
    for _ in range(frames):
        p.process(cam, frame_with([(box, shade)]), [Detection(tid, box, 0.9)], now=t)
        t += 0.2
    return t


def done(p, t):
    p.maybe_checkpoint(t + 60, force=True)


def types(p):
    return [e["type"] for e in p.events.hub.events]


def test_c17_entry_camera_counts_in_and_ignores_out(tmp_path):
    p, store = processor(tmp_path)
    t = walk(p, "entry", 0.0)
    done(p, t)
    assert (p.snapshot()["total_in"], p.snapshot()["total_out"]) == (1, 0)
    t = walk(p, "entry", 100.0, tid=2, down=False)
    done(p, t)
    assert (p.snapshot()["total_in"], p.snapshot()["total_out"]) == (1, 0)
    assert "crossing_ignored" in types(p)
    assert [c["direction"] for c in store.crossings if c["status"] == "confirmed"] == ["in"]


def test_c18_exit_camera_counts_out_and_ignores_in(tmp_path):
    p, store = processor(tmp_path)
    t = walk(p, "entry", 0.0)                      # comes in by the entrance
    t = walk(p, "exit", t + 60, tid=5, down=False)  # leaves by the exit door
    done(p, t)
    snap = p.snapshot()
    assert (snap["total_in"], snap["total_out"], snap["inside"], snap["unique_guests"]) == (1, 1, 0, 1)
    t = walk(p, "exit", t + 120, tid=6, down=True)  # walks back in through the exit
    done(p, t)
    assert p.snapshot()["total_in"] == 1 and p.snapshot()["total_out"] == 1


def test_c19_monitoring_camera_never_counts_entries_or_exits(tmp_path):
    p, store = processor(tmp_path)
    t = walk(p, "entry", 0.0)                 # a guest walks in
    t = walk(p, "hall", t + 5, tid=7)          # and walks across the hall, both ways
    t = walk(p, "hall", t + 1, tid=8, down=False)
    done(p, t)
    snap = p.snapshot()
    assert (snap["total_in"], snap["total_out"]) == (1, 0)
    assert snap["unique_guests"] == 1 and snap["inside"] == 1
    assert [(c["camera"], c["direction"]) for c in store.crossings] == [("entry", "in")]


def test_c19b_someone_only_seen_on_a_monitoring_camera_is_not_a_guest(tmp_path):
    """Only an ENTRY crossing creates a guest: a person seen only in the
    hall (staff, or a guest whose entry was missed) goes to review."""
    p, store = processor(tmp_path)
    t = walk(p, "hall", 0.0)
    done(p, t)
    snap = p.snapshot()
    assert snap["unique_guests"] == 0 and snap["inside"] == 0 and snap["pending_review"] == 1
    assert not store.crossings and not store.persons


def test_c20_appearing_already_inside_is_not_an_entry(tmp_path):
    p, store = processor(tmp_path)
    t = stand(p, "entry", 0.0, 1, (500, 300, 650, 650), frames=20)  # feet below the line from the start
    done(p, t)
    assert p.snapshot()["total_in"] == 0 and not store.crossings


def test_c21_standing_on_the_line_gives_no_repeats(tmp_path):
    p, store = processor(tmp_path)
    t = 0.0
    for i in range(60):  # feet bob around the line (y = 360 +- 15 px)
        top = 45 + (15 if i % 2 else -15) + (i % 3)
        box = (500, top, 650, top + 315)
        p.process("entry", frame_with([(box, 200)]), [Detection(1, box, 0.9)], now=t)
        t += 0.2
    done(p, t)
    assert p.snapshot()["total_in"] == 0 and not store.crossings


def test_c22_inside_side_is_configurable(tmp_path):
    flipped = CameraConfig(id="entry", source="a.mp4", role="entry", line=[[0, 0.5], [1, 0.5]], in_side="left")
    p, _ = processor(tmp_path, cams=(flipped,))
    t = walk(p, "entry", 0.0, down=True)   # down is now OUTSIDE: wrong way for an entry
    t = walk(p, "entry", t + 60, tid=2, down=False)  # up is inside now: entry
    done(p, t)
    assert p.snapshot()["total_in"] == 1


def test_c23_the_ledger_never_records_the_same_crossing_twice(tmp_path):
    p, store = processor(tmp_path)
    t = walk(p, "entry", 0.0)
    done(p, t)
    done(p, t + 5)  # checkpoint again (e.g. a retry): no second row
    keys = [c["key"] for c in store.crossings if c.get("key")]
    assert len(keys) == len(set(keys)) == 1
    assert not store.add_crossing("entry", "GUEST_001", "in", 1.0, "confirmed", None, dedupe_key=keys[0])


def test_c24_same_person_crossing_again_right_away_is_one_entry(tmp_path):
    p, _ = processor(tmp_path)
    t = walk(p, "entry", 0.0, tid=1)
    t = walk(p, "entry", t + 1, tid=2)  # new track number, same person, 3 s later
    done(p, t)
    assert p.snapshot()["total_in"] == 1 and p.snapshot()["unique_guests"] == 1


# ================================================================== D. identity
def mix(a, b, s):
    b = b - (b @ a) * a
    b /= np.linalg.norm(b)
    v = s * a + np.sqrt(1 - s * s) * b
    return v / np.linalg.norm(v)


def track(r, cam, tid, t0, look, frames=12, noise=0.0):
    pid = None
    for i in range(frames):
        pid = r.observe(cam, tid, t0 + i * 0.2, appearance=near(look, noise, tid * 100 + i), visible={tid})
    return pid


def test_d25_guest_ids_look_like_guest_001_and_parse_from_what_people_type():
    assert format_person_id(1) == "GUEST_001" and format_person_id(1234) == "GUEST_1234"
    for typed in ("GUEST_012", "guest 12", "Guest_12", "012", "000012", "12"):
        assert parse_person_id(typed) == "GUEST_012", typed
    assert parse_person_id("bob") is None


def test_d26_entry_hall_buffet_is_one_guest(tmp_path):
    p, _ = processor(tmp_path)
    t = walk(p, "entry", 0.0, tid=1)
    t = stand(p, "hall", t + 20, 7, (200, 200, 350, 600))      # in the hall
    t = stand(p, "hall", t + 30, 8, (900, 200, 1050, 600))     # at the buffet zone
    done(p, t)
    snap = p.snapshot()
    assert snap["unique_guests"] == 1 and snap["total_in"] == 1
    assert sorted(d.name for d in p.storage.people_dir.iterdir()) == ["GUEST_001"]


def test_d27_walking_to_the_next_camera_soon_after_helps_a_borderline_match():
    _, r = None, IdentityResolver(MemoryStore(), min_track_frames=6, min_track_seconds=0.5, min_samples=3)
    alice = unit(11)
    assert track(r, "entry", 1, 0.0, alice) == "GUEST_001"
    r.end_stale_tracks(10.0)
    # Hall camera, 20 s later: lighting makes her look a bit different (0.76).
    pid = track(r, "hall", 2, 20.0, mix(alice, unit(12), 0.76))
    assert pid == "GUEST_001"
    assert r.pop_decision("hall", 2)["method"] == "appearance+transition"


def test_d28_same_borderline_look_after_a_long_gap_is_not_merged():
    r = IdentityResolver(MemoryStore(), min_track_frames=6, min_track_seconds=0.5, min_samples=3)
    alice = unit(11)
    track(r, "entry", 1, 0.0, alice)
    r.end_stale_tracks(10.0)
    pid = track(r, "hall", 2, 2000.0, mix(alice, unit(12), 0.76))
    assert pid is None and r.unique_count == 1  # uncertain: review queue, not counted


def test_d29_similar_clothing_is_not_merged():
    r = IdentityResolver(MemoryStore(), min_track_frames=6, min_track_seconds=0.5, min_samples=3)
    suit = unit(21)
    track(r, "entry", 1, 0.0, suit)
    r.end_stale_tracks(10.0)
    other = track(r, "hall", 2, 20.0, mix(suit, unit(22), 0.70))  # also a dark suit, different person
    assert other != "GUEST_001"
    assert r.pop_decision("hall", 2)["result"] in ("uncertain", "new")


def test_d30_returning_hours_later_keeps_the_id():
    r = IdentityResolver(MemoryStore(), min_track_frames=6, min_track_seconds=0.5, min_samples=3)
    bob = unit(31)
    a = track(r, "entry", 1, 0.0, bob, noise=0.2)
    r.end_stale_tracks(100.0)
    b = track(r, "entry", 50, 3 * 3600.0, bob, noise=0.2)
    assert a == b == "GUEST_001" and r.unique_count == 1


def test_d31_uncertain_look_alike_is_unresolved_and_never_counted(tmp_path):
    base = unit(200)
    look = Look({120: mix(base, unit(7), 0.70)})  # a different guest dressed very similarly
    p, store = processor(tmp_path, look=look)
    t = walk(p, "entry", 0.0, shade=200)
    t = walk(p, "exit", t + 60, tid=2, shade=200, down=False)  # GUEST_001 leaves, so could come back in
    done(p, t)
    t = walk(p, "entry", t + 100, tid=5, shade=120)
    done(p, t)
    snap = p.snapshot()
    assert (snap["unique_guests"], snap["total_in"]) == (1, 1)
    assert snap["pending_review"] == 1 and snap["unresolved_crossings"] == 1
    assert snap["unresolved_observations"] == 2
    assert [c["status"] for c in store.crossings] == ["confirmed", "confirmed", "unresolved"]


@db_only
def test_d32_guest_numbers_are_unique_under_concurrency(database):
    from headcounter.db import Database, PostgresStore

    slug = f"acc-ids-{uuid.uuid4().hex[:6]}"
    PostgresStore(database, slug, "ids")
    got, errors = [], []

    def go():
        try:
            s = PostgresStore(Database(URL), slug, "ids")
            got.extend(s.create_person("cam", 0.0) for _ in range(5))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(got) == len(set(got)) == 30
    assert sorted(got) == [format_person_id(i) for i in range(1, 31)]


@db_only
def test_d33_ledger_dedupe_is_enforced_by_the_database(database):
    from headcounter.db import PostgresStore

    s = PostgresStore(database, f"acc-led-{uuid.uuid4().hex[:6]}", "ledger")
    pid = s.create_person("entry", 0.0)
    assert s.add_crossing("entry", pid, "in", 10.0, dedupe_key="k1") is True
    assert s.add_crossing("entry", pid, "in", 10.0, dedupe_key="k1") is False
    n = database.execute("SELECT count(*) FROM crossings WHERE event_id = %s", (s.event_id,), fetch="one")[0]
    assert n == 1


@db_only
def test_d34_restart_never_regenerates_ids(database, tmp_path):
    from headcounter.db import Database, PostgresStore

    slug = f"acc-rs-{uuid.uuid4().hex[:6]}"
    store = PostgresStore(database, slug, "restart")
    store.embedding_model = "test"
    p, _ = processor(tmp_path, store=store)
    t = walk(p, "entry", 0.0)
    done(p, t)
    store2 = PostgresStore(Database(URL), slug, "restart")  # power cut
    store2.embedding_model = "test"
    p2, _ = processor(tmp_path, store=store2)
    assert p2.snapshot()["unique_guests"] == 1
    t = stand(p2, "hall", 500.0, 3, (200, 200, 350, 600))
    done(p2, t)
    assert p2.snapshot()["unique_guests"] == 1
    assert store2.create_person("x", 0.0) == "GUEST_002"


def test_d35_two_people_side_by_side_are_two_guests(tmp_path):
    p, _ = processor(tmp_path)
    t = 0.0
    for top in range(0, 420, 30):
        a, b = (300, top, 450, top + 300), (800, top, 950, top + 300)
        p.process("entry", frame_with([(a, 200), (b, 120)]), [Detection(1, a, 0.9), Detection(2, b, 0.9)], now=t)
        t += 0.2
    done(p, t)
    assert (p.snapshot()["unique_guests"], p.snapshot()["total_in"]) == (2, 2)


def test_d36_brief_false_detection_creates_no_guest(tmp_path):
    p, _ = processor(tmp_path)
    for i, top in enumerate((150, 200)):
        box = (500, top, 650, top + 300)
        p.process("entry", frame_with([(box, 200)]), [Detection(9, box, 0.4)], now=i * 0.2)
    done(p, 1.0)
    assert p.snapshot()["unique_guests"] == 0


# ============================================================== E. People folders
def test_e37_to_e43_people_folder_layout_and_metadata(tmp_path):
    p, _ = processor(tmp_path)
    t = walk(p, "entry", 0.0)
    t = stand(p, "hall", t + 20, 7, (200, 200, 350, 600))
    done(p, t)
    folder = p.storage.people_dir / "GUEST_001"
    assert p.storage.people_dir == tmp_path / "events" / "acc" / "People"
    files = sorted(str(f.relative_to(folder)) for f in folder.rglob("*") if f.is_file())
    assert files == ["metadata.json", "photos/G-0001_ENTRY_01.jpg", "photos/G-0001_HALL_01.jpg"]
    assert not list(folder.rglob("*.tmp"))  # atomic writes leave no temp files
    meta = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
    assert meta["person_id"] == "GUEST_001" and meta["event_id"] == "acc"
    assert meta["first_detected"] <= meta["last_detected"]
    assert set(meta["cameras"]) == {"entry", "hall"}
    assert meta["status"] == "inside" and meta["confirmed_entries"] == 1
    assert [a["direction"] for a in meta["attendance"]] == ["entry"]
    for ph in meta["photos"]:
        assert ph["file"].startswith("photos/G-0001_") and ph["camera"] in ("entry", "hall")
        assert ph["saved"] and ph["quality"] is not None and ph["width"] and ph["height"]


def test_e44_folder_names_are_safe():
    s = EventStorage("/tmp/x", "acc")
    assert s.file_path("GUEST_001", "../../etc/passwd") is None
    with pytest.raises(ValueError):
        s.person_dir("../GUEST_001")


@db_only
def test_e45_people_api_search_detail_and_files(web, database):
    from headcounter.db import PostgresStore

    ev = new_event(web)
    store = PostgresStore(database, ev["slug"], ev["name"])
    disk = EventStorage(web.events_root, ev["slug"])
    for _ in range(12):
        pid = store.create_person("entry", time.time())
        disk.ensure_person(pid)
        path = disk.photo_path(pid, "entry")
        path.write_bytes(b"\xff\xd8" + pid.encode())
        store.upsert_photo(pid, "entry", str(path), 0.7, 100, 200)
    store.add_crossing("entry", "GUEST_012", "in", time.time(), dedupe_key="e45")
    base = f"?event={ev['slug']}"
    found = web.get(f"/api/people{base}&q=guest 12").json()
    assert [x["person_id"] for x in found["people"]] == ["GUEST_012"] and found["total"] == 12
    desc = web.get(f"/api/people{base}&sort=id&order=desc").json()["people"]
    assert desc[0]["person_id"] == "GUEST_012"
    d = web.get(f"/api/people/GUEST_012{base}").json()
    assert d["photos"][0]["camera"] == "entry" and d["photos"][0]["score"] == pytest.approx(0.7)
    assert [a["direction"] for a in d["attendance"]] == ["in"]
    assert any(f["path"] == "photos/GUEST_012_entry.jpg" for f in d["files"])
    photo = next(f for f in d["files"] if f["path"].startswith("photos/"))
    assert web.get(photo["url"]).content.startswith(b"\xff\xd8")


# ================================================================ F. reliability
def test_f46_three_cameras_at_once_keep_their_own_people(tmp_path):
    cams = [CameraConfig(id=f"cam{i}", source=f"{i}.mp4", role="monitoring") for i in range(4)]
    p, _ = processor(tmp_path, cams=cams)
    t = 0.0
    for _ in range(12):
        for i, shade in enumerate((60, 120, 180, 240)):
            box = (300, 200, 450, 600)
            p.process(f"cam{i}", frame_with([(box, shade)]), [Detection(1, box, 0.9)], now=t)
        t += 0.2
    done(p, t)
    assert p.snapshot()["unique_guests"] == 4
    assert all(p.camera_stats(f"cam{i}")["total_detections"] == 12 for i in range(4))


def test_f47_slow_processing_keeps_only_the_newest_frame():
    from headcounter.ingest import CameraStream

    class Cap:
        def __init__(self):
            self.n = 0

        def isOpened(self):
            return True

        def read(self):
            self.n += 1
            return True, np.full((72, 128, 3), self.n % 255, np.uint8)

        def get(self, _):
            return 0

        def release(self):
            pass

    cap = Cap()
    s = CameraStream(CameraConfig(id="c", source="rtsp://h/x"), opener=lambda src: cap, sleep=lambda d: time.sleep(0))
    s.start()
    time.sleep(0.3)  # thousands of frames arrive, nobody takes them
    s.stop()
    assert cap.n > 100
    first = s.latest()
    assert first is not None and s.latest() is None  # only one frame was ever held


def test_f48_camera_that_keeps_failing_backs_off_and_recovers():
    from headcounter.ingest import CameraStream

    sleeps, calls = [], {"n": 0}

    class Good:
        def isOpened(self):
            return True

        def read(self):
            return True, np.zeros((72, 128, 3), np.uint8)

        def get(self, _):
            return 0

        def release(self):
            pass

    def opener(src):
        calls["n"] += 1
        if calls["n"] <= 4:
            raise ConnectionError("camera unreachable")
        return Good()

    s = CameraStream(CameraConfig(id="c", source=f"rtsp://admin:{SECRET}@h/x"), opener=opener,
                     sleep=lambda d: sleeps.append(d), max_backoff=8)
    s.start()
    deadline = time.time() + 3
    while s.state != "online" and time.time() < deadline:
        time.sleep(0.01)
    s.stop()
    assert sleeps[:4] == [1.0, 2.0, 4.0, 8.0] and s.reconnects == 4
    assert SECRET not in s.last_error


def test_f49_repeated_live_updates_do_not_repeat_activity_or_change_counts():
    from headcounter.cameras_api import ProcessorLink

    link = ProcessorLink(Settings())
    batch = {"version": 3, "events": [{"type": "entry_confirmed", "v": 2}, {"type": "guest_new", "v": 3}],
             "summary": {"unique_guests": 5, "total_in": 4}}
    first = link._apply(batch)
    second = link._apply(batch)  # the same answer delivered again
    assert len(link.events) == 2 and second["events"] == [] and len(first["events"]) == 2
    assert link.summary == {"unique_guests": 5, "total_in": 4}


@db_only
def test_f50_failed_camera_write_leaves_nothing_behind(web, database, monkeypatch):
    from headcounter.camera_manager import DbCameraManager
    from headcounter.event_registry import cameras_version

    ev = new_event(web)
    m = DbCameraManager(database, ev["slug"])
    v0 = cameras_version(database, ev["slug"])
    real_cursor = database._conn.cursor

    class Boom:
        def __init__(self, cur):
            self.cur = cur

        def __enter__(self):
            self.cur.__enter__()
            return self

        def __exit__(self, *a):
            return self.cur.__exit__(*a)

        def __getattr__(self, name):
            return getattr(self.cur, name)

        def execute(self, sql, params=None):
            if sql.strip().startswith("UPDATE events SET cameras_version"):
                raise RuntimeError("power cut half way")
            return self.cur.execute(sql, params)

    monkeypatch.setattr(database._conn, "cursor", lambda *a, **k: Boom(real_cursor(*a, **k)))
    with pytest.raises(RuntimeError):
        m.add(entry_cam())
    monkeypatch.undo()
    assert m.load() == [] and cameras_version(database, ev["slug"]) == v0


@db_only
def test_f51_start_event_is_all_or_nothing(web, database, monkeypatch):
    from headcounter import event_registry as reg

    a, b = acc_slug_event(web), acc_slug_event(web)
    # b needs a's camera, so starting b (confirmed by the host) ends a first.
    web.post(f"/api/cameras?event={a['slug']}", json=entry_cam())
    web.post(f"/api/cameras?event={b['slug']}", json=entry_cam())
    reg.start_event(database, a["slug"])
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
            if "SET status = 'running'" in sql:
                raise RuntimeError("failure after stopping the old event")
            return self.cur.execute(sql, params)

    monkeypatch.setattr(database._conn, "cursor", lambda *x, **k: Boom(real_cursor(*x, **k)))
    with pytest.raises(RuntimeError):
        reg.start_event(database, b["slug"], end_conflicting=True)
    monkeypatch.undo()
    assert reg.is_running(database, a["slug"]) and not reg.is_running(database, b["slug"])  # a was not left stopped


def test_f52_camera_reconnect_with_new_track_numbers_counts_nobody_again(tmp_path):
    p, _ = processor(tmp_path)
    t = walk(p, "entry", 0.0)
    t = stand(p, "hall", t + 5, 3, (200, 200, 350, 600))
    # Hall camera drops and comes back: ByteTrack restarts numbering.
    t = stand(p, "hall", t + 4, 1, (200, 200, 350, 600))
    done(p, t)
    assert p.snapshot()["unique_guests"] == 1 and p.snapshot()["total_in"] == 1


def test_f53_live_hub_memory_is_bounded():
    hub = LiveHub(max_events=50)
    for i in range(10_000):
        hub.publish_event({"type": "track_created", "camera_id": "c", "track_id": i})
    assert len(hub.events) == 50
    assert hub.updates(0, timeout=0)["events"][-1]["track_id"] == 9_999
