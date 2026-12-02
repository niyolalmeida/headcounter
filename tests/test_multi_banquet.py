"""Several banquets, several events running at the same time.

The required multi-banquet scenario (steps 1-25 of the brief) runs the real
camera processor loop (`pipeline.run`) against PostgreSQL, with mocked camera
streams, a mocked person tracker and the shade-based re-ID stand-in used by
the other acceptance tests. It proves the event isolation and the worker
management logic; it says nothing about real CCTV performance (decoding
RTSP, GPU speed), which only a test on the venue PC can show.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime, timedelta

import numpy as np
import pytest

from headcounter import event_registry as reg
from headcounter.config import CameraConfig, Settings
from headcounter.event_schedule import EventScheduler
from headcounter.ingest import Frame
from headcounter.models import Detection
from headcounter.pipeline import CameraWorkers, LoadMonitor, StreamClaims
from test_acceptance import SECRET, URL, Look, database, db_only, frame_with, no_secret, web  # noqa: F401
from test_scheduling import KOLKATA, schedule_body

LINE = [[0, 0.5], [1, 0.5]]
STEP = 0.05  # seconds between mocked frames


# ------------------------------------------------------------------ mocked cameras
class Studio:
    """Scripted frames per physical camera link. Each frame is released at
    its own wall-clock time, so the processor sees a normal live stream."""

    def __init__(self):
        self.queues: dict[str, deque] = {}
        self.dets: dict[int, list] = {}
        self.opened: list[str] = []
        self.stopped: list[str] = []
        self.lock = threading.Lock()

    def play(self, source: str, frames: list) -> None:
        with self.lock:
            q = self.queues.setdefault(source, deque())
            t = max(time.time(), q[-1][0] + STEP if q else 0.0)
            for image, dets in frames:
                q.append((t, image, dets))
                t += STEP

    def idle(self, sources) -> bool:
        with self.lock:
            return all(not self.queues.get(s) for s in sources)


class FakeStream:
    def __init__(self, studio: Studio, cam: CameraConfig):
        self.studio, self.cam = studio, cam
        self.state, self.last_frame_at, self.input_fps = "online", time.time(), 20.0
        self.frame_size, self.reconnects, self.last_error = (1280, 720), 0, ""
        self.connected = True
        self.finished = threading.Event()
        self._i = 0

    def start(self):
        self.studio.opened.append(self.cam.source)
        return self

    def stop(self):
        self.state = "stopped"
        self.studio.stopped.append(self.cam.source)

    def latest(self):
        self.last_frame_at = time.time()
        with self.studio.lock:
            q = self.studio.queues.get(self.cam.source)
            if not q or q[0][0] > time.time():
                return None
            at, image, dets = q.popleft()
            self.studio.dets[id(image)] = dets
        self._i += 1
        return Frame(self.cam.id, image, at, self._i)


class FakeTracker:
    """Returns the scripted boxes of each frame; records which tracker keys
    (event/camera) were used and which were forgotten."""

    def __init__(self, studio: Studio):
        self.studio = studio
        self.keys: set[str] = set()
        self.forgotten: list[str] = []

    def detect_batch(self, keys, images):
        self.keys.update(keys)
        with self.studio.lock:
            return [self.studio.dets.pop(id(im), []) for im in images]

    def forget(self, key):
        self.forgotten.append(key)


def walk_in(shade: int, tid: int, x: int = 500) -> list:
    """Outside -> inside across the ENTRY line (y = 360), like the other tests."""
    out = []
    for top in range(0, 420, 30):
        box = (x, top, x + 150, top + 300)
        out.append((frame_with([(box, shade)]), [Detection(tid, box, 0.9)]))
    return out


def stand(shade: int, tid: int, box=(200, 200, 350, 600), frames: int = 25) -> list:
    return [(frame_with([(box, shade)]), [Detection(tid, box, 0.9)]) for _ in range(frames)]


def until(cond, timeout: float = 25.0, what: str = "condition"):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = cond()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for {what}")


# ------------------------------------------------------------------ helpers
def banquet(web, name: str, cams: list[tuple]) -> dict:
    b = web.post("/api/banquets", json={"name": name})
    assert b.status_code == 201, b.text
    b = b.json()
    for cname, role, zone, link in cams:
        body = {"name": cname, "role": role, "location": zone, "source": link}
        if role in ("entry", "exit"):
            body.update(line=LINE, in_side="right")
        r = web.post(f"/api/banquets/{b['banquet_id']}/cameras", json=body)
        assert r.status_code == 201, r.text
    return b


def link(ip: str, ch: int) -> str:
    return f"rtsp://admin:{SECRET}@{ip}:554/Streaming/Channels/{ch}"


def event_cams(database, slug: str) -> dict[str, str]:
    rows = database.execute("""SELECT c.name, c.source FROM cameras c JOIN events e ON e.id = c.event_id
                               WHERE e.slug = %s ORDER BY c.position""", (slug,), fetch="all")
    return {r[0]: r[1] for r in rows}


def guests(database, slug: str) -> list[str]:
    rows = database.execute("""SELECT p.id FROM persons p JOIN events e ON e.id = p.event_id
                               WHERE e.slug = %s AND p.merged_into IS NULL ORDER BY p.seq""", (slug,), fetch="all")
    return [r[0] for r in rows]


def entries(database, slug: str) -> int:
    return database.execute("""SELECT count(*) FROM crossings x JOIN events e ON e.id = x.event_id
                               WHERE e.slug = %s AND x.status = 'confirmed' AND x.direction = 'in'""",
                            (slug,), fetch="one")[0]


@pytest.fixture
def clean_venue(database):
    """No banquet, event or schedule from other tests may interfere."""
    database.execute("UPDATE events SET status = 'stopped', phase = 'completed' WHERE status = 'running' OR phase IN "
                     "('scheduled', 'starting', 'live', 'ending', 'error')")
    database.execute("DELETE FROM saved_cameras")
    database.execute("""UPDATE banquets SET status = 'deleted', deleted_at = now(), request_id = NULL
                        WHERE slug <> 'pytest-banquet' AND status <> 'deleted'""")
    yield database
    database.execute("UPDATE events SET status = 'stopped' WHERE status = 'running'")


class Processor:
    """pipeline.run in a background thread, as `hc start` runs it."""

    def __init__(self, tmp_path, studio, tracker):
        self.settings = s = Settings()
        s.database_url, s.redis_url = URL, ""
        s.photo_root = str(tmp_path / "photos")  # events root = tmp_path/events, like the web fixture
        s.cameras_file = str(tmp_path / "no-cameras.yaml")
        s.min_track_frames, s.min_track_seconds, s.min_track_samples = 6, 0.5, 3
        s.checkpoint_seconds = 0.3
        s.crossing_confirm_frames = 2
        s.reid_match_threshold, s.reid_new_threshold = 0.78, 0.62
        s.colour_correction = False
        s.detection_fps = 200
        self.studio, self.tracker = studio, tracker
        self.sessions: dict = {}
        self.stop = threading.Event()
        self.thread = None

    def start(self):
        from headcounter.pipeline import run

        self.stop.clear()
        self.sessions = {}
        self.thread = threading.Thread(target=run, kwargs=dict(
            settings=self.settings, sessions_out=self.sessions, tracker=self.tracker, outfit=Look(),
            stream_factory=lambda cam: FakeStream(self.studio, cam), stop=self.stop), daemon=True)
        self.thread.start()
        return self

    def shutdown(self):
        self.stop.set()
        self.thread.join(30)
        assert not self.thread.is_alive()

    def wait_sessions(self, slugs: set[str]):
        return until(lambda: set(self.sessions) == slugs, what=f"processor sessions {slugs}")


# ------------------------------------------------------------------ the scenario
@db_only
def test_multi_banquet_scenario(web, clean_venue, tmp_path):
    database = clean_venue
    studio = Studio()
    tracker = FakeTracker(studio)
    # 1-4. Two banquets, each with its own ENTRY, HALL and BUFFET cameras.
    grand = banquet(web, "Grand Ballroom", [("ENTRY", "entry", "Entry", link("10.0.1.11", 101)),
                                            ("HALL", "monitoring", "Hall", link("10.0.1.12", 101)),
                                            ("BUFFET", "monitoring", "Buffet", link("10.0.1.13", 101))])
    royal = banquet(web, "Royal Banquet", [("ENTRY", "entry", "Entry", link("10.0.2.11", 101)),
                                           ("HALL", "monitoring", "Hall", link("10.0.2.12", 101)),
                                           ("BUFFET", "monitoring", "Buffet", link("10.0.2.13", 101))])
    listed = web.get("/api/banquets").json()["banquets"]
    assert {b["name"]: b["enabled_cameras"] for b in listed}.items() >= {"Grand Ballroom": 3, "Royal Banquet": 3}.items()
    no_secret(web.get("/api/banquets"), web.get(f"/api/banquets/{grand['banquet_id']}/cameras"))

    # 5-8. Each event receives only its own banquet's cameras.
    wedding = web.post("/api/event-registry", json={"name": "acc Wedding", "host": "Neil", "event_type": "Wedding",
                                                    "banquet_id": grand["banquet_id"]}).json()
    birthday = web.post("/api/event-registry", json={"name": "acc Birthday", "host": "Host", "event_type": "Birthday Party",
                                                     "banquet_id": royal["banquet_id"]}).json()
    assert wedding["banquet_name"] == "Grand Ballroom" and birthday["banquet_name"] == "Royal Banquet"
    w_cams, b_cams = event_cams(database, wedding["slug"]), event_cams(database, birthday["slug"])
    assert list(w_cams) == ["ENTRY", "HALL", "BUFFET"] and all("10.0.1." in s for s in w_cams.values())
    assert list(b_cams) == ["ENTRY", "HALL", "BUFFET"] and all("10.0.2." in s for s in b_cams.values())
    no_secret(web.get("/api/event-registry"), web.get(f"/api/cameras?event={wedding['slug']}"))

    # 9-10. Both start; the processor runs two independent sessions.
    proc = Processor(tmp_path, studio, tracker).start()
    try:
        assert web.post(f"/api/event-registry/{wedding['slug']}/start").json()["status"] == "running"
        assert web.post(f"/api/event-registry/{birthday['slug']}/start").json()["status"] == "running"
        proc.wait_sessions({wedding["slug"], birthday["slug"]})
        sw, sb = proc.sessions[wedding["slug"]], proc.sessions[birthday["slug"]]
        assert sw.proc is not sb.proc and sw.proc.resolver is not sb.proc.resolver and sw.hub is not sb.hub
        assert {c.source for c in sw.workers.configs.values()} == set(w_cams.values())
        assert {c.source for c in sb.workers.configs.values()} == set(b_cams.values())
        assert sorted(studio.opened) == sorted([*w_cams.values(), *b_cams.values()])  # one stream per camera

        # 11-13. Person A at the wedding, person B (looks the same!) at the birthday, then another wedding guest.
        studio.play(w_cams["ENTRY"], walk_in(200, tid=1))
        studio.play(b_cams["ENTRY"], walk_in(200, tid=1))
        until(lambda: guests(database, wedding["slug"]) == ["GUEST_001"], what="wedding GUEST_001")
        until(lambda: guests(database, birthday["slug"]) == ["GUEST_001"], what="birthday GUEST_001")
        studio.play(w_cams["HALL"], stand(200, tid=7))
        studio.play(b_cams["HALL"], stand(200, tid=7))
        studio.play(w_cams["ENTRY"], walk_in(90, tid=2, x=800))
        until(lambda: guests(database, wedding["slug"]) == ["GUEST_001", "GUEST_002"], what="wedding GUEST_002")
        until(lambda: studio.idle([*w_cams.values(), *b_cams.values()]), what="all frames processed")
        # Every frame went to the tracker under its own event's key.
        assert {k.split("/")[0] for k in tracker.keys} == {wedding["slug"], birthday["slug"]}

        # 14. Independent counts.
        until(lambda: entries(database, wedding["slug"]) == 2, what="wedding entries")
        assert guests(database, birthday["slug"]) == ["GUEST_001"] and entries(database, birthday["slug"]) == 1
        ov_w = web.get(f"/api/events/{wedding['slug']}/overview").json()
        ov_b = web.get(f"/api/events/{birthday['slug']}/overview").json()
        assert ov_w["unique_guests"] == 2 and ov_b["unique_guests"] == 1

        # 15-16. Photos in each event's own folder; neither sees the other's People.
        root = web.events_root
        until(lambda: list((root / wedding["slug"] / "People" / "GUEST_002").rglob("*.jpg")), what="wedding photos")
        until(lambda: list((root / birthday["slug"] / "People" / "GUEST_001").rglob("*.jpg")), what="birthday photos")
        assert not (root / birthday["slug"] / "People" / "GUEST_002").exists()
        pw = web.get(f"/api/events/{wedding['slug']}/people").json()["people"]
        pb = web.get(f"/api/events/{birthday['slug']}/people").json()["people"]
        assert [p["person_id"] for p in pw] == ["GUEST_001", "GUEST_002"] and [p["person_id"] for p in pb] == ["GUEST_001"]
        assert all(f"/api/events/{wedding['slug']}/" in p["photo"] for p in pw if p["photo"])
        assert all(f"/api/events/{birthday['slug']}/" in p["photo"] for p in pb if p["photo"])
        assert web.get(f"/api/events/{birthday['slug']}/people/GUEST_002").status_code == 404

        # 17-18. End the wedding: only its workers stop; the birthday keeps tracking.
        web.post(f"/api/event-registry/{wedding['slug']}/stop")
        proc.wait_sessions({birthday["slug"]})
        until(lambda: set(studio.stopped) == set(w_cams.values()), what="wedding streams closed")
        until(lambda: {k.split("/")[0] for k in tracker.forgotten} == {wedding["slug"]}, what="wedding tracker state dropped")
        studio.play(b_cams["ENTRY"], walk_in(150, tid=3, x=800))
        until(lambda: guests(database, birthday["slug"]) == ["GUEST_001", "GUEST_002"], what="birthday GUEST_002")
        assert guests(database, wedding["slug"]) == ["GUEST_001", "GUEST_002"]

        # 19-21. Restart the backend (processor and dashboard): records, identities and cameras come back.
        proc.shutdown()
        studio.opened.clear()
        import importlib

        import headcounter.api as api

        importlib.reload(api)
        proc = Processor(tmp_path, studio, tracker).start()
        proc.wait_sessions({birthday["slug"]})
        assert sorted(studio.opened) == sorted(b_cams.values())  # only the live event's cameras reconnect
        studio.play(b_cams["ENTRY"], walk_in(60, tid=1, x=300))  # new track numbers after a restart
        until(lambda: guests(database, birthday["slug"]) == ["GUEST_001", "GUEST_002", "GUEST_003"],
              what="birthday GUEST_003 after restart")
        assert guests(database, wedding["slug"]) == ["GUEST_001", "GUEST_002"]
        web.post(f"/api/event-registry/{birthday['slug']}/stop")
        proc.wait_sessions(set())

        # 22-23. Two scheduled events in different banquets start at the same moment.
        crystal = banquet(web, "Crystal Hall", [("ENTRY", "entry", "Entry", link("10.0.3.11", 101)),
                                                ("EXIT", "exit", "Exit", link("10.0.3.12", 101)),
                                                ("HALL", "monitoring", "Hall", link("10.0.3.13", 101))])
        now = datetime.now(KOLKATA)
        late = web.post("/api/event-registry", json=schedule_body(now + timedelta(hours=1), now + timedelta(hours=3),
                                                                  name="acc Reception", banquet_id=grand["banquet_id"])).json()
        corp = web.post("/api/event-registry", json=schedule_body(now + timedelta(hours=1), now + timedelta(hours=4),
                                                                  name="acc Corporate", banquet_id=crystal["banquet_id"]))
        assert corp.status_code == 201, corp.text  # overlapping times, different banquets: allowed
        corp = corp.json()
        for ev in (late, corp):
            database.execute("UPDATE events SET starts_at = now() - interval '1 second' WHERE slug = %s", (ev["slug"],))
        sched = EventScheduler(URL, events_root=tmp_path / "events")
        acts = sched.tick()
        assert sorted(a[0] for a in acts if a[0] in ("start", "waiting")) == ["start", "start"]
        assert set(reg.running_events(database)) == {late["slug"], corp["slug"]}
        proc.wait_sessions({late["slug"], corp["slug"]})
        c_cams = event_cams(database, corp["slug"])
        assert {c.source for c in proc.sessions[corp["slug"]].workers.configs.values()} == set(c_cams.values())
        assert all("10.0.3." in s for s in c_cams.values())

        # 24-25. One ends on schedule, the other keeps running and tracking.
        database.execute("UPDATE events SET ends_at = now() - interval '1 second' WHERE slug = %s", (late["slug"],))
        assert [a[0] for a in sched.tick() if a[0] in ("start", "end")] == ["end"]
        proc.wait_sessions({corp["slug"]})
        assert reg.running_events(database) == [corp["slug"]]
        studio.play(c_cams["ENTRY"], walk_in(200, tid=4))
        until(lambda: guests(database, corp["slug"]) == ["GUEST_001"], what="corporate GUEST_001")
        assert guests(database, late["slug"]) == []
        web.post(f"/api/event-registry/{corp['slug']}/stop")
        proc.wait_sessions(set())
    finally:
        if proc.thread and proc.thread.is_alive():
            proc.shutdown()


# ------------------------------------------------------------------ banquets
@db_only
def test_banquet_create_rename_and_camera_ownership(web, clean_venue):
    import uuid

    rid = uuid.uuid4().hex
    a = web.post("/api/banquets", json={"name": "  Grand   Ballroom ", "request_id": rid}).json()
    assert a["name"] == "Grand Ballroom" and a["banquet_id"].startswith("grand-ballroom-")
    assert web.post("/api/banquets", json={"name": "Grand Ballroom", "request_id": rid}).json()["banquet_id"] == a["banquet_id"]
    assert web.post("/api/banquets", json={"name": "grand ballroom"}).status_code == 400  # names are unique
    assert web.post("/api/banquets", json={"name": ""}).status_code == 400
    b = web.post("/api/banquets", json={"name": "Royal Banquet"}).json()
    cam = {"name": "ENTRY", "role": "entry", "location": "Entry", "source": link("10.0.9.1", 101), "line": LINE}
    assert web.post(f"/api/banquets/{a['banquet_id']}/cameras", json=cam).status_code == 201
    # The same physical camera can't be added to a second banquet (another user name doesn't make it another camera).
    r = web.post(f"/api/banquets/{b['banquet_id']}/cameras",
                 json={**cam, "source": cam["source"].replace("admin:", "viewer:")})
    assert r.status_code == 400 and "Grand Ballroom" in r.json()["detail"]
    no_secret(r)
    # Same camera name in another banquet is fine.
    assert web.post(f"/api/banquets/{b['banquet_id']}/cameras", json={**cam, "source": link("10.0.9.2", 101)}).status_code == 201
    a_cams = web.get(f"/api/banquets/{a['banquet_id']}/cameras").json()["cameras"]
    b_cams = web.get(f"/api/banquets/{b['banquet_id']}/cameras").json()["cameras"]
    assert len(a_cams) == len(b_cams) == 1 and a_cams[0]["id"] != b_cams[0]["id"]
    assert all("****" in c["source"] for c in a_cams + b_cams)
    # A camera of one banquet can't be edited or deleted through another.
    assert web.put(f"/api/banquets/{b['banquet_id']}/cameras/{a_cams[0]['id']}", json={"name": "x"}).status_code == 404
    assert web.delete(f"/api/banquets/{b['banquet_id']}/cameras/{a_cams[0]['id']}").status_code == 404
    # Rename, deactivate: inactive banquets can't take new events.
    assert web.put(f"/api/banquets/{a['banquet_id']}", json={"name": "Grand Hall"}).json()["name"] == "Grand Hall"
    web.put(f"/api/banquets/{b['banquet_id']}", json={"status": "inactive"})
    r = web.post("/api/event-registry", json={"name": "acc x", "host": "h", "banquet_id": b["banquet_id"]})
    assert r.status_code == 400
    assert web.post("/api/event-registry", json={"name": "acc x", "host": "h"}).status_code == 400  # banquet required


@db_only
def test_deleting_a_banquet_is_safe(web, clean_venue):
    db = clean_venue
    b = web.post("/api/banquets", json={"name": "Garden Banquet"}).json()
    web.post(f"/api/banquets/{b['banquet_id']}/cameras",
             json={"name": "HALL", "role": "monitoring", "location": "Hall", "source": link("10.0.8.1", 101)})
    now = datetime.now(KOLKATA)
    ev = web.post("/api/event-registry", json=schedule_body(now + timedelta(days=3), now + timedelta(days=3, hours=2),
                                                            name="acc Garden party", banquet_id=b["banquet_id"])).json()
    assert web.request("DELETE", f"/api/banquets/{b['banquet_id']}", json={"confirm": "wrong"}).status_code == 400
    r = web.request("DELETE", f"/api/banquets/{b['banquet_id']}", json={"confirm": "Garden Banquet"})
    assert r.status_code == 409 and "acc Garden party" in r.json()["detail"]["message"]
    assert r.json()["detail"]["events"][0]["slug"] == ev["slug"]
    # Once the event is over the banquet can go; the event and its camera snapshot stay.
    db.execute("UPDATE events SET phase = 'completed', status = 'stopped' WHERE slug = %s", (ev["slug"],))
    r = web.request("DELETE", f"/api/banquets/{b['banquet_id']}", json={"confirm": "garden banquet"})
    assert r.status_code == 200 and r.json()["past_events_kept"] == 1
    assert b["banquet_id"] not in {x["banquet_id"] for x in web.get("/api/banquets").json()["banquets"]}
    kept = web.get(f"/api/event-registry/{ev['slug']}").json()
    assert kept["banquet_name"] == "Garden Banquet" and kept["cameras"] == 1
    assert db.execute("SELECT count(*) FROM saved_cameras", fetch="one")[0] == 0
    # A banquet nobody used is removed completely.
    c = web.post("/api/banquets", json={"name": "Banquet 2"}).json()
    assert web.request("DELETE", f"/api/banquets/{c['banquet_id']}", json={"confirm": "Banquet 2"}).status_code == 200
    assert db.execute("SELECT count(*) FROM banquets WHERE slug = %s", (c["banquet_id"],), fetch="one")[0] == 0


@db_only
def test_old_camera_setup_and_old_events_are_kept_as_they_were(web, clean_venue):
    """Cameras from before banquets are 'not in a banquet' until the host moves
    them; events from before banquets keep their cameras and show no banquet."""
    db = clean_venue
    old = reg.create_event(db, "acc Old event", "h", None, web.events_root)  # no banquet (pre-upgrade event)
    assert old["banquet"] is None
    r = web.post("/api/camera-setup", json={"name": "Old Gate", "role": "monitoring", "source": link("10.0.7.1", 101)})
    assert r.status_code == 201
    lst = web.get("/api/banquets").json()
    assert [c["name"] for c in lst["unassigned_cameras"]] == ["Old Gate"]
    b = web.post("/api/banquets", json={"name": "Crystal Hall"}).json()
    moved = web.post(f"/api/banquets/{b['banquet_id']}/adopt", json={"ids": [r.json()["id"]]}).json()["moved"]
    assert moved == [r.json()["id"]]
    assert web.get("/api/banquets").json()["unassigned_cameras"] == []
    assert [c["name"] for c in web.get(f"/api/banquets/{b['banquet_id']}/cameras").json()["cameras"]] == ["Old Gate"]
    assert web.get(f"/api/event-registry/{old['slug']}").json()["banquet"] is None


@db_only
def test_same_banquet_events_cannot_overlap_but_other_banquets_can(web, clean_venue):
    a = web.post("/api/banquets", json={"name": "Grand Ballroom"}).json()
    b = web.post("/api/banquets", json={"name": "Royal Banquet"}).json()
    now = datetime.now(KOLKATA)
    s, e = now + timedelta(days=4), now + timedelta(days=4, hours=4)
    first = web.post("/api/event-registry", json=schedule_body(s, e, banquet_id=a["banquet_id"]))
    assert first.status_code == 201
    same = web.post("/api/event-registry", json=schedule_body(s + timedelta(hours=1), e, banquet_id=a["banquet_id"]))
    assert same.status_code == 400 and "same banquet" in same.json()["detail"]
    other = web.post("/api/event-registry", json=schedule_body(s + timedelta(hours=1), e, banquet_id=b["banquet_id"]))
    assert other.status_code == 201


# ------------------------------------------------------------------ worker management
class Stream:
    def __init__(self, cam):
        self.cam, self.stopped = cam, False

    def start(self):
        return self

    def stop(self):
        self.stopped = True


def test_one_physical_camera_is_never_opened_twice():
    claims = StreamClaims()
    cam = CameraConfig(id="entry", source="rtsp://admin:x@10.0.0.5:554/s1", role="entry", line=LINE)
    same = CameraConfig(id="door", source="rtsp://viewer:y@10.0.0.5/s1", role="entry", line=LINE)
    a = CameraWorkers(Stream, owner="wedding", claims=claims)
    b = CameraWorkers(Stream, owner="birthday", claims=claims)
    a.apply([cam])
    b.apply([same])
    assert list(a.streams) == ["entry"] and b.streams == {} and b.blocked == {"door": "wedding"}
    b.apply([same])  # applying again never opens a duplicate
    assert b.streams == {}
    first = a.streams["entry"]
    a.stop_all()  # the wedding ends: its stream closes and the camera is free
    assert first.stopped and claims.held() == {}
    b.retry_blocked()
    assert list(b.streams) == ["door"] and b.blocked == {}
    # The same event applying the same camera twice keeps one stream.
    stream = b.streams["door"]
    b.apply([same])
    assert b.streams["door"] is stream


def test_load_monitor_warns_only_when_the_pc_cannot_keep_up():
    m = LoadMonitor()
    t0 = m._start
    for _ in range(80):  # 8 fps over 10 s: on target
        m.analysed("a")
    assert not m.check(t0 + 10, {"a": 8.0}, 1, 1) and m.warning == ""
    for window in (1, 2):
        for _ in range(20):  # 2 fps: far too slow
            m.analysed("a")
        m.check(t0 + 10 + 10 * window, {"a": 8.0}, 2, 6)
    assert "can’t keep up" in m.warning and "2 live events" in m.warning
    for _ in range(80):
        m.analysed("a")
    assert m.check(t0 + 40, {"a": 8.0}, 1, 1) and m.warning == ""


def test_live_server_keeps_events_apart():
    from fastapi.testclient import TestClient

    from headcounter.live_server import HubRegistry, create_app

    hubs = HubRegistry()
    a, b = hubs.add("wedding"), hubs.add("birthday")
    a.set_camera("entry", {"status": "ONLINE", "name": "Grand ENTRY"})
    b.set_camera("entry", {"status": "OFFLINE", "name": "Royal ENTRY"})  # the same camera id in another event
    c = TestClient(create_app(hubs, "tok"))
    h = {"X-Internal-Token": "tok"}
    ra = c.get("/internal/updates?since=0&timeout=0&event=wedding", headers=h).json()
    rb = c.get("/internal/updates?since=0&timeout=0&event=birthday", headers=h).json()
    assert ra["cameras"]["entry"]["name"] == "Grand ENTRY" and rb["cameras"]["entry"]["name"] == "Royal ENTRY"
    idle = c.get("/internal/updates?since=0&timeout=0&event=other", headers=h).json()
    assert idle["running"] is False and idle["cameras"] == {}
    assert c.get("/internal/frame/entry?event=other", headers=h).status_code == 404
    assert sorted(c.get("/internal/sessions", headers=h).json()["events"]) == ["birthday", "wedding"]
    hubs.remove("wedding")
    assert c.get("/internal/updates?since=0&timeout=0&event=wedding", headers=h).json()["running"] is False


def test_physical_camera_key_ignores_credentials_but_not_channels():
    from headcounter.camera_manager import source_key

    assert source_key("rtsp://admin:a@10.0.0.5/ch1") == source_key("RTSP://user:b@10.0.0.5:554/ch1/")
    assert source_key("rtsp://admin:a@10.0.0.5/ch1") != source_key("rtsp://admin:a@10.0.0.5/ch2")  # NVR channels
    assert source_key("rtsp://10.0.0.5/ch1") != source_key("rtsp://10.0.0.6/ch1")
    assert np.all([source_key("rtsp://a@h:8554/x") == "rtsp://h:8554/x"])
