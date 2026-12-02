"""Event scheduling: automatic start and end, restarts, missed schedules,
manual controls, and no duplicate starts.

The planner tests need nothing; the database tests need
HEADCOUNTER_TEST_DATABASE_URL (see test_acceptance.py).
"""

from __future__ import annotations

import socket
import threading
import time
import uuid
from datetime import datetime, timedelta

import pytest

from headcounter import event_registry as reg
from headcounter.event_schedule import (START_TIMEOUT, EventScheduler, EventState, clean_event_type, clean_schedule,
                                        plan, venue_tz)
from test_acceptance import TEST_BANQUET, URL, database, db_only, web  # noqa: F401  (fixtures)

KOLKATA = venue_tz("Asia/Kolkata")


def st(id=1, status="setup", phase="scheduled", starts=100.0, ends=200.0, **kw):
    base = dict(id=id, slug=f"e{id}", status=status, phase=phase, starts_at=starts, ends_at=ends, auto_end=True,
                run_started_at=None, ended_at=None, phase_changed_at=None, last_checkpoint=None)
    base.update(kw)
    return EventState(**base)


# ================================================================ the planner (no database)
def test_nothing_happens_before_the_start_time():
    assert plan([st()], now=99) == []


def test_event_starts_at_its_start_time():
    assert plan([st()], now=100) == [("start", 1, "scheduled start time reached")]


def test_running_event_ends_at_its_end_time():
    e = st(status="running", phase="live", run_started_at=100, last_checkpoint=150)
    assert plan([e], now=199) == []
    assert plan([e], now=200)[0][:2] == ("end", 1)


def test_starting_becomes_live_once_the_processor_checks_in():
    e = st(status="running", phase="starting", run_started_at=100)
    assert plan([e], now=103) == []
    e.last_checkpoint = 104
    assert plan([e], now=105)[0][:2] == ("live", 1)


def test_starting_without_a_processor_becomes_error_then_recovers():
    e = st(status="running", phase="starting", run_started_at=100, ends=10_000)
    assert plan([e], now=100 + START_TIMEOUT + 1)[0][:2] == ("error", 1)
    e.phase, e.last_checkpoint = "error", 100 + START_TIMEOUT + 5
    assert plan([e], now=100 + START_TIMEOUT + 6)[0][:2] == ("live", 1)


def test_ending_completes_after_the_final_checkpoint_or_grace():
    e = st(status="stopped", phase="ending", ended_at=200, phase_changed_at=200, last_checkpoint=199)
    assert plan([e], now=201) == []
    e.last_checkpoint = 201
    assert plan([e], now=202)[0][:2] == ("completed", 1)
    e2 = st(status="stopped", phase="ending", ended_at=200, phase_changed_at=200)  # processor was off
    assert plan([e2], now=260)[0][:2] == ("completed", 1)


def test_whole_window_passed_while_off_is_missed_not_started_late():
    assert plan([st()], now=250) == [("missed", 1, "the scheduled time passed while the computer was off; not started late")]


def test_start_time_passed_while_off_but_still_in_window_starts_now():
    assert plan([st()], now=150)[0][:2] == ("start", 1)


def test_due_events_start_independently_of_each_other_and_of_running_ones():
    """Several events run at once (one per banquet). Whether a due event's
    cameras are free is checked when the start is applied (start_or_wait,
    tested against the database below), never by stopping a running event."""
    a, b = st(1, starts=100), st(2, starts=110)
    acts = plan([a, b], now=120)
    assert [x[:2] for x in acts] == [("start", 1), ("start", 2)]
    manual = st(3, status="running", phase="live", ends=None, run_started_at=50, last_checkpoint=119)
    acts = plan([manual, a], now=120)
    assert [x[:2] for x in acts] == [("start", 1)] and all(x[1] != 3 for x in acts)


def test_end_of_one_event_frees_the_cameras_for_the_next_in_the_same_pass():
    a = st(1, status="running", phase="live", starts=0, ends=100, run_started_at=0, last_checkpoint=99)
    b = st(2, starts=100, ends=200)
    assert [x[:2] for x in plan([a, b], now=100)] == [("end", 1), ("start", 2)]


def test_manual_start_after_end_time_is_left_to_the_host():
    e = st(status="running", phase="live", auto_end=False, run_started_at=300, last_checkpoint=301)
    assert plan([e], now=400) == []


# ================================================================ validation (no database)
def test_schedule_validation():
    ok = {"start_date": "2026-12-05", "start_time": "18:00", "end_date": "2026-12-05", "end_time": "23:30"}
    s, e = clean_schedule(ok, KOLKATA)
    assert s.utcoffset() == timedelta(hours=5, minutes=30) and (e - s) == timedelta(hours=5, minutes=30)
    over_midnight = dict(ok, end_date="2026-12-06", end_time="01:00")
    assert clean_schedule(over_midnight, KOLKATA)[1] > s
    for bad, msg in ((dict(ok, end_time="18:00"), "later than the start"), (dict(ok, end_time="17:00"), "later than the start"),
                     (dict(ok, start_date=""), "Start date"), (dict(ok, end_time="25:00"), "End time"),
                     (dict(ok, end_date="2027-01-30"), "at most")):
        with pytest.raises(ValueError, match=msg):
            clean_schedule(bad, KOLKATA)


def test_event_types_are_the_fixed_list_plus_other():
    assert clean_event_type("wedding", None) == ("Wedding", None)
    assert clean_event_type("Baby Shoot", "ignored") == ("Baby Shoot", None)
    assert clean_event_type("Other", "  Naming   ceremony ") == ("Other", "Naming ceremony")
    for kind, other in (("Other", ""), ("Party", None), ("", None)):
        with pytest.raises(ValueError):
            clean_event_type(kind, other)


def test_default_time_zone_works_without_tzdata(monkeypatch):
    import zoneinfo

    def boom(name):
        raise zoneinfo.ZoneInfoNotFoundError(name)

    monkeypatch.setattr(zoneinfo, "ZoneInfo", boom)
    tz = venue_tz("Asia/Kolkata")
    assert datetime(2026, 12, 5, 18, 0, tzinfo=tz).utcoffset() == timedelta(hours=5, minutes=30)


# ================================================================ with the database
def local(dt: datetime) -> tuple[str, str]:
    d = dt.astimezone(KOLKATA)
    return d.date().isoformat(), d.strftime("%H:%M")


def schedule_body(start: datetime, end: datetime, **kw) -> dict:
    sd, stt = local(start)
    ed, et = local(end)
    body = {"name": f"acc sched {uuid.uuid4().hex[:6]}", "host": "Host", "event_type": "Wedding",
            "start_date": sd, "start_time": stt, "end_date": ed, "end_time": et, "banquet_id": TEST_BANQUET}
    body.update(kw)
    return body


@pytest.fixture
def clean_schedules(database):
    """Scheduled test events must not collide with each other (overlaps are refused)."""
    database.execute("UPDATE events SET status = 'stopped' WHERE status = 'running'")
    database.execute("""UPDATE events SET phase = 'completed' WHERE phase IN ('scheduled', 'starting', 'live', 'error', 'ending')""")
    yield database
    database.execute("UPDATE events SET status = 'stopped' WHERE status = 'running' AND slug LIKE 'acc-%%'")
    database.execute("UPDATE events SET phase = 'completed' WHERE slug LIKE 'acc-%%' AND phase IN ('scheduled', 'starting', 'live', 'error')")


def make(web, start, end, **kw):
    r = web.post("/api/event-registry", json=schedule_body(start, end, **kw))
    assert r.status_code == 201, r.text
    return r.json()


def phase_of(db, slug):
    return db.execute("SELECT status, phase FROM events WHERE slug = %s", (slug,), fetch="one")


def shift(db, slug, start_s: float, end_s: float):
    """Move an event's window relative to the database clock (no sleeping)."""
    db.execute("""UPDATE events SET starts_at = now() + make_interval(secs => %s), ends_at = now() + make_interval(secs => %s)
                  WHERE slug = %s""", (start_s, end_s, slug))


def checkpoint(db, slug):
    db.execute("""INSERT INTO counts (event_id, inside, total_in, total_out, unique_guests)
                  SELECT id, 0, 0, 0, 0 FROM events WHERE slug = %s""", (slug,))


def sched(tmp_path):
    from headcounter.db import Database

    return EventScheduler(URL, 1.0, tmp_path, db=Database(URL))


@db_only
def test_create_scheduled_event_with_type(web, clean_schedules):
    now = datetime.now(KOLKATA)
    ev = make(web, now + timedelta(days=3), now + timedelta(days=3, hours=5), event_type="Other", event_type_other="Mehendi")
    assert ev["phase"] == "scheduled" and ev["status"] == "setup"
    assert ev["event_type"] == "Other" and ev["event_type_label"] == "Mehendi" and ev["timezone"] == "Asia/Kolkata"
    assert ev["starts_local"]["date"] == local(now + timedelta(days=3))[0]
    assert ev["event_date"] == ev["starts_local"]["date"]
    row = clean_schedules.execute("SELECT event_type, event_type_other FROM events WHERE slug = %s", (ev["slug"],), fetch="one")
    assert row == ("Other", "Mehendi")


@db_only
def test_create_rejects_bad_details_and_keeps_existing_events(web, clean_schedules):
    before = {e["slug"] for e in web.get("/api/event-registry").json()["events"]}
    now = datetime.now(KOLKATA)
    good = schedule_body(now + timedelta(days=2), now + timedelta(days=2, hours=4))
    for change in ({"name": ""}, {"end_time": good["start_time"], "end_date": good["start_date"]},
                   {"event_type": "Gala"}, {"event_type": "Other", "event_type_other": ""},
                   {"start_date": "", "start_time": ""}):
        r = web.post("/api/event-registry", json={**good, **change})
        assert r.status_code == 400 and r.json()["detail"], change
    past = schedule_body(now - timedelta(days=2), now - timedelta(days=2) + timedelta(hours=3))
    assert "already passed" in web.post("/api/event-registry", json=past).json()["detail"]
    after = {e["slug"] for e in web.get("/api/event-registry").json()["events"]}
    assert after == before  # nothing half-created, nothing lost


@db_only
def test_overlapping_schedules_are_refused(web, clean_schedules):
    now = datetime.now(KOLKATA)
    a = make(web, now + timedelta(days=5), now + timedelta(days=5, hours=4))
    r = web.post("/api/event-registry", json=schedule_body(now + timedelta(days=5, hours=3), now + timedelta(days=5, hours=6)))
    assert r.status_code == 400 and a["name"] in r.json()["detail"]
    make(web, now + timedelta(days=5, hours=4), now + timedelta(days=5, hours=6))  # back to back is fine


@db_only
def test_event_starts_and_ends_automatically(web, clean_schedules, tmp_path):
    db = clean_schedules
    now = datetime.now(KOLKATA)
    ev = make(web, now + timedelta(hours=1), now + timedelta(hours=2))
    s = sched(tmp_path)
    assert s.tick() == [] and phase_of(db, ev["slug"]) == ("setup", "scheduled")
    shift(db, ev["slug"], -1, 3600)
    assert [a[0] for a in s.tick()] == ["start"]
    assert phase_of(db, ev["slug"]) == ("running", "starting") and reg.running_event(db) == ev["slug"]
    checkpoint(db, ev["slug"])  # the processor picked the event up
    assert [a[0] for a in s.tick()] == ["live"]
    assert web.get(f"/api/event-registry/{ev['slug']}").json()["phase"] == "live"
    shift(db, ev["slug"], -3600, -1)
    assert [a[0] for a in s.tick()] == ["end"]
    assert phase_of(db, ev["slug"]) == ("stopped", "ending") and reg.running_event(db) is None
    checkpoint(db, ev["slug"])  # the processor's final checkpoint on closing
    assert [a[0] for a in s.tick()] == ["completed"]
    log = web.get(f"/api/event-registry/{ev['slug']}/schedule-log").json()["log"]
    assert [x["action"] for x in reversed(log)] == ["scheduled", "start", "live", "end", "completed"]
    assert all(x["actor"] in ("scheduler", "host") for x in log)


@db_only
def test_restart_recovers_without_starting_twice(web, clean_schedules, tmp_path):
    db = clean_schedules
    now = datetime.now(KOLKATA)
    ev = make(web, now + timedelta(hours=1), now + timedelta(hours=3))
    shift(db, ev["slug"], -5, 3600)
    first = sched(tmp_path)
    assert [a[0] for a in first.tick()] == ["start"]
    first.stop()
    # The dashboard restarts (new scheduler, new database connection).
    second = sched(tmp_path)
    for _ in range(3):
        assert second.tick() == []
    assert phase_of(db, ev["slug"]) == ("running", "starting")
    starts = db.execute("""SELECT count(*) FROM event_schedule_log l JOIN events e ON e.id = l.event_id
                           WHERE e.slug = %s AND l.action = 'start'""", (ev["slug"],), fetch="one")[0]
    assert starts == 1


@db_only
def test_concurrent_schedulers_start_the_event_once(web, clean_schedules, tmp_path):
    db = clean_schedules
    now = datetime.now(KOLKATA)
    ev = make(web, now + timedelta(hours=1), now + timedelta(hours=3))
    shift(db, ev["slug"], -5, 3600)
    results, errors = [], []

    def go():
        try:
            results.extend(sched(tmp_path).tick())
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and [a[0] for a in results] == ["start"]
    assert db.execute("SELECT count(*) FROM events WHERE status = 'running'", fetch="one")[0] == 1


@db_only
def test_missed_schedule_is_marked_not_started(web, clean_schedules, tmp_path):
    db = clean_schedules
    now = datetime.now(KOLKATA)
    ev = make(web, now + timedelta(hours=1), now + timedelta(hours=2))
    shift(db, ev["slug"], -7200, -3600)  # the PC was off for the whole window
    acts = sched(tmp_path).tick()
    assert [a[0] for a in acts] == ["missed"]
    assert phase_of(db, ev["slug"]) == ("stopped", "missed") and reg.running_event(db) is None
    # The host can still start it by hand; it is then left for the host to end.
    assert web.post(f"/api/event-registry/{ev['slug']}/start").json()["phase"] == "starting"
    assert sched(tmp_path).tick() == []
    assert phase_of(db, ev["slug"])[0] == "running"
    assert db.execute("SELECT auto_end FROM events WHERE slug = %s", (ev["slug"],), fetch="one")[0] is False


@db_only
def test_manual_start_and_end_do_not_conflict_with_the_schedule(web, clean_schedules, tmp_path):
    db = clean_schedules
    now = datetime.now(KOLKATA)
    ev = make(web, now + timedelta(hours=1), now + timedelta(hours=2))
    s = sched(tmp_path)
    # Started early by hand: the scheduler does not start it again ...
    assert web.post(f"/api/event-registry/{ev['slug']}/start").json()["status"] == "running"
    assert web.post(f"/api/event-registry/{ev['slug']}/start").json()["status"] == "running"  # a double click
    shift(db, ev["slug"], -1, 3600)
    assert [a[0] for a in s.tick()] in ([], ["error"]) and phase_of(db, ev["slug"])[0] == "running"
    # ... ended early by hand: the scheduler does not restart it.
    web.post(f"/api/event-registry/{ev['slug']}/stop")
    for _ in range(2):
        assert all(a[0] != "start" for a in s.tick())
    assert reg.running_event(db) is None
    starts = db.execute("""SELECT count(*) FROM event_schedule_log l JOIN events e ON e.id = l.event_id
                           WHERE e.slug = %s AND l.action = 'start'""", (ev["slug"],), fetch="one")[0]
    assert starts == 1


CAM = {"name": "Door", "source": "rtsp://admin:pw@192.168.1.64:554/Streaming/Channels/101", "role": "entry",
       "line": [[0.1, 0.6], [0.9, 0.6]], "in_side": "right"}


@db_only
def test_scheduler_never_stops_a_running_event_that_uses_the_same_camera(web, clean_schedules, tmp_path):
    db = clean_schedules
    now = datetime.now(KOLKATA)
    manual = web.post("/api/event-registry", json={"name": "acc manual", "host": "h", "banquet_id": TEST_BANQUET}).json()
    web.post(f"/api/cameras?event={manual['slug']}", json=CAM)
    web.post(f"/api/event-registry/{manual['slug']}/start")
    ev = make(web, now + timedelta(hours=1), now + timedelta(hours=2))
    web.post(f"/api/cameras?event={ev['slug']}", json=CAM)  # the same physical camera
    shift(db, ev["slug"], -1, 3600)
    s = sched(tmp_path)
    acts = s.tick()
    manual_id = db.execute("SELECT id FROM events WHERE slug = %s", (manual["slug"],), fetch="one")[0]
    assert ("waiting", ) == tuple(a[0] for a in acts if a[1] != manual_id)
    assert reg.running_events(db) == [manual["slug"]]
    note = web.get(f"/api/event-registry/{ev['slug']}").json()["phase_note"]
    assert "waiting" in note and "acc manual" in note
    assert all(a[1] == manual_id for a in s.tick())  # the note is written once, not every tick
    # The manual event ends: the scheduled one starts on the next pass.
    web.post(f"/api/event-registry/{manual['slug']}/stop")
    assert ("start", ) == tuple(a[0] for a in s.tick() if a[1] != manual_id)
    assert reg.running_events(db) == [ev["slug"]]


@db_only
def test_scheduler_starts_an_event_while_another_banquet_is_live(web, clean_schedules, tmp_path):
    db = clean_schedules
    now = datetime.now(KOLKATA)
    manual = web.post("/api/event-registry", json={"name": "acc manual", "host": "h", "banquet_id": TEST_BANQUET}).json()
    web.post(f"/api/cameras?event={manual['slug']}", json=CAM)
    web.post(f"/api/event-registry/{manual['slug']}/start")
    ev = make(web, now + timedelta(hours=1), now + timedelta(hours=2))
    web.post(f"/api/cameras?event={ev['slug']}", json={**CAM, "source": CAM["source"].replace("101", "201")})
    shift(db, ev["slug"], -1, 3600)
    acts = sched(tmp_path).tick()
    assert ("start", ev["slug"]) in {(a[0], s) for a in acts for s in [db.execute(
        "SELECT slug FROM events WHERE id = %s", (a[1],), fetch="one")[0]]}
    assert set(reg.running_events(db)) == {manual["slug"], ev["slug"]}


@db_only
def test_reschedule_a_scheduled_event_and_only_the_end_of_a_live_one(web, clean_schedules, tmp_path):
    db = clean_schedules
    now = datetime.now(KOLKATA)
    ev = make(web, now + timedelta(days=1), now + timedelta(days=1, hours=2))
    body = schedule_body(now + timedelta(days=2), now + timedelta(days=2, hours=3))
    r = web.put(f"/api/event-registry/{ev['slug']}", json={k: body[k] for k in ("start_date", "start_time", "end_date", "end_time")})
    assert r.status_code == 200 and r.json()["starts_local"]["date"] == body["start_date"]
    web.post(f"/api/event-registry/{ev['slug']}/start")
    cur = web.get(f"/api/event-registry/{ev['slug']}").json()
    later = schedule_body(now + timedelta(days=4), now + timedelta(days=4, hours=1))
    r = web.put(f"/api/event-registry/{ev['slug']}", json={"start_date": later["start_date"], "start_time": later["start_time"],
                                                           "end_date": later["end_date"], "end_time": later["end_time"]})
    assert r.status_code == 400 and "only its end time" in r.json()["detail"]
    end = datetime.fromtimestamp(cur["starts_at"], KOLKATA) + timedelta(hours=6)
    r = web.put(f"/api/event-registry/{ev['slug']}", json={**dict(zip(("start_date", "start_time"), (cur["starts_local"]["date"], cur["starts_local"]["time"]))),
                                                           "end_date": local(end)[0], "end_time": local(end)[1]})
    assert r.status_code == 200, r.text


@db_only
def test_scheduler_works_without_internet(web, clean_schedules, tmp_path, monkeypatch):
    """Only the local PostgreSQL is used: block every other network connection."""
    db = clean_schedules
    now = datetime.now(KOLKATA)
    ev = make(web, now + timedelta(hours=1), now + timedelta(hours=2))
    shift(db, ev["slug"], -1, 3600)
    s = sched(tmp_path)
    s.db.execute("SELECT 1")  # the local database connection exists before the network goes
    real = socket.socket.connect

    def offline(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise OSError("network is unreachable (test)")
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", offline)
    assert [a[0] for a in s.tick()] == ["start"]


@db_only
def test_scheduler_thread_starts_and_stops_cleanly(clean_schedules, tmp_path):
    s = sched(tmp_path)
    s.interval = 0.2
    s.start()
    s.start()  # a second start is ignored (one thread)
    deadline = time.time() + 5
    while s.last_tick is None and time.time() < deadline:
        time.sleep(0.05)
    assert s.last_tick is not None and s.last_error == ""
    s.stop()
    assert not s._thread.is_alive()
