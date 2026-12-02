"""Events (weddings/functions) created on the website.

Each event has a permanent Event ID (e.g. ``sharma-wedding-3f9a``), a name
and a host, the banquet it takes place in, its own cameras (a snapshot of
the banquet's cameras) and its own People folders. Several events can run at
the same time, one per set of cameras: the camera processor runs one
independent session for every running event. Two running events can never
use the same physical camera (`camera_conflicts`).
"""

from __future__ import annotations

import logging
import re
import secrets
from pathlib import Path

from .storage import EventStorage

log = logging.getLogger(__name__)

MAX_TEXT = 120


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return s or "event"


def _clean(value, what: str) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        raise ValueError(f"{what} is required")
    if len(text) > MAX_TEXT:
        raise ValueError(f"{what} is too long (at most {MAX_TEXT} characters)")
    return text


def _local(epoch, tz) -> dict | None:
    if epoch is None:
        return None
    from datetime import datetime

    d = datetime.fromtimestamp(float(epoch), tz)
    return {"date": d.date().isoformat(), "time": d.strftime("%H:%M")}


def display_phase(status: str, phase: str | None, starts_at) -> str:
    """The lifecycle word shown on the website (see event_schedule)."""
    if phase:
        return phase
    return {"running": "live", "stopped": "completed"}.get(status, "scheduled" if starts_at else "draft")


def _row(r) -> dict:
    from .event_schedule import venue_tz

    tz_name = r[19] or "Asia/Kolkata"
    tz = venue_tz(tz_name)
    starts_at = float(r[17]) if r[17] is not None else None
    ends_at = float(r[18]) if r[18] is not None else None
    has_cover = bool(r[22])
    slug = r[0]
    return {
        "event_id": slug, "slug": slug, "name": r[1], "host": r[2], "status": r[3],
        "created_at": r[4].timestamp() if r[4] else None,
        "guests": int(r[5] or 0), "cameras": int(r[6] or 0),
        "event_date": r[7].isoformat() if r[7] else None,
        "entries": int(r[8] or 0), "exits": int(r[9] or 0),
        "consent_notice": r[10] or "", "retention_days": r[11],
        "started_at": r[12].timestamp() if r[12] else None,
        "ended_at": r[13].timestamp() if r[13] else None,
        "enabled_cameras": int(r[14] or 0),
        "event_type": r[15] or None, "event_type_other": r[16] or None,
        "event_type_label": (r[16] if r[15] == "Other" and r[16] else r[15]) or None,
        "starts_at": starts_at, "ends_at": ends_at, "timezone": tz_name,
        "starts_local": _local(starts_at, tz), "ends_local": _local(ends_at, tz),
        "phase": display_phase(r[3], r[20], starts_at), "phase_note": r[21] or "",
        "cover": {"url": f"/api/events/{slug}/cover?v={int(r[25] or 0)}", "card_url": f"/api/events/{slug}/cover?size=card&v={int(r[25] or 0)}",
                  "x": float(r[23]), "y": float(r[24])} if has_cover else None,
        "auto_end": bool(r[26]),
        "run_started_at": float(r[27]) if r[27] is not None else None,
        "last_checkpoint": float(r[28]) if r[28] is not None else None,
        "banquet": {"banquet_id": r[29], "name": r[30], "deleted": r[31] == "deleted"} if r[29] else None,
        "banquet_id": r[29], "banquet_name": r[30],
        **_live_status(r[32]),
    }


def _live_status(detail) -> dict:
    """Camera connections and load warning of a running event, from the
    processor's latest checkpoint (each live event has its own)."""
    if not detail:
        return {"live_cameras": None, "resource_warning": None}
    cams = (detail.get("cameras") or {}).values()
    return {"live_cameras": {"online": sum(1 for c in cams if c.get("connected")), "total": len(cams)},
            "resource_warning": detail.get("resource_warning") or None}


SELECT = """SELECT e.slug, e.name, e.host, e.status, e.created_at,
                   (SELECT count(*) FROM persons p WHERE p.event_id = e.id AND p.merged_into IS NULL),
                   (SELECT count(*) FROM cameras c WHERE c.event_id = e.id),
                   e.event_date,
                   (SELECT count(*) FROM crossings x WHERE x.event_id = e.id AND x.status = 'confirmed' AND x.direction = 'in'),
                   (SELECT count(*) FROM crossings x WHERE x.event_id = e.id AND x.status = 'confirmed' AND x.direction = 'out'),
                   e.consent_notice, e.retention_days, e.started_at, e.ended_at,
                   (SELECT count(*) FROM cameras c WHERE c.event_id = e.id AND c.enabled),
                   e.event_type, e.event_type_other, extract(epoch from e.starts_at), extract(epoch from e.ends_at),
                   e.timezone, e.phase, e.phase_note, e.cover_file, e.cover_pos_x, e.cover_pos_y, e.cover_version,
                   e.auto_end, extract(epoch from e.run_started_at),
                   (SELECT extract(epoch from max(k.at)) FROM counts k WHERE k.event_id = e.id),
                   b.slug, b.name, b.status,
                   CASE WHEN e.status = 'running' THEN
                     (SELECT k.detail FROM counts k WHERE k.event_id = e.id ORDER BY k.at DESC LIMIT 1) END
            FROM events e LEFT JOIN banquets b ON b.id = e.banquet_id"""
VISIBLE = " e.deleting_at IS NULL"


def _date(value):
    """'2026-12-05' -> date, '' -> None; anything else is an error."""
    from datetime import date

    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise ValueError("Event date must be a date, e.g. 2026-12-05")


def _schedule_from(data: dict | None, tz_name: str):
    """(starts_at, ends_at) from start_date/start_time/end_date/end_time, or
    None when the request has no schedule (older clients, scripts)."""
    from .event_schedule import clean_schedule, venue_tz

    if not data or not any(data.get(k) for k in ("start_date", "start_time", "end_date", "end_time")):
        return None
    return clean_schedule(data, venue_tz(tz_name))


def check_overlap(db, starts, ends, exclude_slug: str | None = None, banquet_id: int | None = None) -> None:
    """One banquet, one set of cameras: two events in the same banquet can't
    be scheduled at the same time. Events in different banquets can overlap
    freely (they run simultaneously). Events without a banquet (created
    before banquets existed) are checked against each other, as before."""
    row = db.execute(
        """SELECT name, extract(epoch from starts_at), extract(epoch from ends_at), timezone FROM events
           WHERE deleting_at IS NULL AND starts_at IS NOT NULL AND ends_at IS NOT NULL
             AND (status = 'running' OR phase IN ('scheduled', 'starting', 'live', 'error'))
             AND starts_at < %s AND ends_at > %s AND slug IS DISTINCT FROM %s
             AND banquet_id IS NOT DISTINCT FROM %s
           ORDER BY starts_at LIMIT 1""", (ends, starts, exclude_slug, banquet_id), fetch="one")
    if row:
        from datetime import datetime

        from .event_schedule import venue_tz

        tz = venue_tz(row[3])
        a, b = datetime.fromtimestamp(float(row[1]), tz), datetime.fromtimestamp(float(row[2]), tz)
        raise ValueError(f"This overlaps “{row[0]}” ({a:%d %b %Y, %H:%M} to {b:%d %b %Y, %H:%M}) in the same banquet. "
                         "Events in one banquet share its cameras, so they can’t run at the same time. "
                         "Events in different banquets can.")


def create_event(db, name, host, request_id: str | None, events_root: str | Path, event_date=None,
                 use_saved_cameras: bool = True, event_type=None, event_type_other=None, schedule: dict | None = None,
                 timezone_name: str | None = None, banquet: str | None = None, require_banquet: bool = False) -> dict:
    """Create an event, or return the one this request already created (a
    double click or a retried request never makes two events). The enabled
    cameras of the chosen banquet (its Banquet ID in `banquet`) are copied
    into the new event in the same transaction, so the host never types the
    camera links again. Without a banquet (scripts, older clients) the
    cameras that are not in a banquet are copied, as before banquets.

    With a schedule (start/end date and time in the venue time zone) the
    event is created as *scheduled* and starts and ends by itself."""
    import time as _time

    from .camera_setup import copy_into_event, seed_from_latest_event
    from .event_schedule import clean_event_type, valid_tz_name

    try:
        seed_from_latest_event(db)  # cameras from an earlier event become the permanent setup, once
    except Exception as exc:  # noqa: BLE001 - never block creating an event
        log.warning("camera setup not prepared: %s", exc)
    name, host = _clean(name, "Event name"), _clean(host, "Event host")
    from .banquets import banquet_db_id

    banquet_id = None
    if banquet not in (None, ""):
        banquet_id = banquet_db_id(db, banquet, active_only=True)
        if banquet_id is None:
            raise ValueError("Choose an active banquet from the list (open Banquet Setup to add one)")
    elif require_banquet:
        raise ValueError("Choose the banquet where the event takes place")
    tz_name = valid_tz_name(timezone_name)
    kind, kind_other = clean_event_type(event_type, event_type_other) if event_type not in (None, "") else (None, None)
    window = _schedule_from(schedule, tz_name)
    day = _date(event_date)
    if window:
        if window[1].timestamp() <= _time.time():
            raise ValueError("The end time has already passed. Choose an end date and time in the future.")
        day = window[0].date()
    request_id = (str(request_id).strip()[:80] or None) if request_id else None
    if request_id:
        existing = db.execute(SELECT + " WHERE e.request_id = %s", (request_id,), fetch="one")
        if existing:
            return _row(existing)
    if window:
        check_overlap(db, window[0], window[1], banquet_id=banquet_id)
    phase = "scheduled" if window else "draft"
    for _ in range(5):
        slug = f"{_slug(name)}-{secrets.token_hex(2)}"
        with db._lock:
            with db.transaction():
                with db._conn.cursor() as cur:
                    cur.execute(
                        """INSERT INTO events (slug, name, host, status, request_id, event_date, event_type, event_type_other,
                                               starts_at, ends_at, timezone, phase, phase_changed_at, banquet_id)
                           VALUES (%s, %s, %s, 'setup', %s, %s, %s, %s, %s, %s, %s, %s, now(), %s)
                           ON CONFLICT DO NOTHING RETURNING id""",
                        (slug, name, host, request_id, day, kind, kind_other,
                         window[0] if window else None, window[1] if window else None, tz_name, phase, banquet_id),
                    )
                    row = cur.fetchone()
                    if row and use_saved_cameras:
                        copied = copy_into_event(db, row[0], cur=cur)
                        if copied:
                            log.info("event %s uses %d cameras from %s: %s", slug, len(copied),
                                     f"banquet {banquet}" if banquet_id else "Camera Setup", ", ".join(copied))
                    if row and window:
                        from .event_schedule import log_transition

                        log_transition(cur, row[0], "host", "scheduled", None, "scheduled",
                                       f"{window[0].isoformat()} to {window[1].isoformat()}")
        if row:
            break
        if request_id:  # another request with the same id won the race
            existing = db.execute(SELECT + " WHERE e.request_id = %s", (request_id,), fetch="one")
            if existing:
                return _row(existing)
    else:
        raise RuntimeError("could not create a unique event ID")
    EventStorage(events_root, slug).people_dir.mkdir(parents=True, exist_ok=True)
    log.info("event %s created (%s, host %s%s)", slug, name, host,
             f", scheduled {window[0].isoformat()} to {window[1].isoformat()}" if window else "")
    return get_event(db, slug)


def get_event(db, slug: str) -> dict | None:
    r = db.execute(SELECT + " WHERE e.slug = %s AND" + VISIBLE, (slug,), fetch="one")
    return _row(r) if r else None


def list_events(db) -> list[dict]:
    rows = db.execute(SELECT + " WHERE" + VISIBLE + """ ORDER BY (e.status = 'running') DESC,
                      coalesce(e.starts_at, e.created_at) DESC, e.id DESC""", fetch="all")
    return [_row(r) for r in rows]


def update_event(db, slug: str, name=None, host=None, **extra) -> dict | None:
    """Change an event's details. Only the keys given are changed:
    name, host, event_date, consent_notice, retention_days, event_type
    (+ event_type_other) and the schedule (start_date, start_time,
    end_date, end_time). Counts, guests and photos are never touched."""
    import time as _time

    from .event_schedule import clean_event_type, log_transition

    ev = get_event(db, slug)
    if ev is None:
        return None
    day = _date(extra["event_date"]) if "event_date" in extra else (ev["event_date"] and _date(ev["event_date"]))
    notice = ev["consent_notice"]
    if "consent_notice" in extra:
        notice = str(extra["consent_notice"] or "").strip()
        if len(notice) > 2000:
            raise ValueError("The consent notice is too long (at most 2000 characters)")
    keep = ev["retention_days"]
    if "retention_days" in extra:
        v = extra["retention_days"]
        if v in (None, ""):
            keep = None
        else:
            try:
                keep = int(v)
            except (TypeError, ValueError):
                raise ValueError("Photo retention must be a number of days")
            if not 1 <= keep <= 365:
                raise ValueError("Photo retention must be between 1 and 365 days")
    kind, kind_other = ev["event_type"], ev["event_type_other"]
    if "event_type" in extra:
        kind, kind_other = clean_event_type(extra.get("event_type"), extra.get("event_type_other"))
    window = _schedule_from(extra, ev["timezone"])
    new_phase = None
    if window:
        now = _time.time()
        phase = ev["phase"]
        if phase in ("live", "starting", "error") or ev["status"] == "running":
            if ev["starts_at"] is not None and abs(window[0].timestamp() - ev["starts_at"]) > 59:
                raise ValueError("This event has already started, so only its end time can change.")
            if window[1].timestamp() <= now:
                raise ValueError("The new end time has already passed. Use End event to finish it now.")
        elif phase in ("draft", "scheduled", "missed"):
            if window[1].timestamp() <= now:
                raise ValueError("The end time has already passed. Choose an end date and time in the future.")
            new_phase = "scheduled"
        if phase not in ("completed", "ending"):
            check_overlap(db, window[0], window[1], exclude_slug=slug,
                          banquet_id=db.execute("SELECT banquet_id FROM events WHERE slug = %s", (slug,), fetch="one")[0])
        day = window[0].date()
    with db._lock:
        with db.transaction():
            with db._conn.cursor() as cur:
                cur.execute("""UPDATE events SET name = %s, host = %s, event_date = %s, consent_notice = %s, retention_days = %s,
                                      event_type = %s, event_type_other = %s
                               WHERE slug = %s RETURNING id""",
                            (_clean(name if name is not None else ev["name"], "Event name"),
                             _clean(host if host is not None else ev["host"], "Event host"), day, notice, keep,
                             kind, kind_other, slug))
                eid = cur.fetchone()[0]
                if window:
                    cur.execute("""UPDATE events SET starts_at = %s, ends_at = %s, auto_end = true,
                                          phase = coalesce(%s::text, phase), phase_note = CASE WHEN %s::text IS NULL THEN phase_note ELSE '' END,
                                          phase_changed_at = CASE WHEN %s::text IS NULL THEN phase_changed_at ELSE now() END,
                                          status = CASE WHEN %s::text = 'scheduled' AND status = 'stopped' THEN 'setup' ELSE status END
                                   WHERE id = %s""", (window[0], window[1], new_phase, new_phase, new_phase, new_phase, eid))
                    log_transition(cur, eid, "host", "rescheduled", ev["phase"], new_phase or ev["phase"],
                                   f"{window[0].isoformat()} to {window[1].isoformat()}")
    return get_event(db, slug)


class CameraConflict(Exception):
    """Starting the event would make two running events use one camera."""

    def __init__(self, message: str, conflicts: list[dict]):
        super().__init__(message)
        self.conflicts = conflicts


def camera_conflicts(cur, event_id: int) -> list[dict]:
    """The running events (other than this one) that use one of this event's
    enabled cameras: the same permanent camera, or the same camera link
    (user name and password ignored). Run inside the starting transaction."""
    from .camera_manager import source_key

    cur.execute("SELECT id, name, source, library_id FROM cameras WHERE event_id = %s AND enabled", (event_id,))
    mine = cur.fetchall()
    if not mine:
        return []
    cur.execute("""SELECT e.id, e.slug, e.name, c.name, c.source, c.library_id FROM cameras c JOIN events e ON e.id = c.event_id
                   WHERE e.status = 'running' AND e.id <> %s AND c.enabled AND e.deleting_at IS NULL
                   ORDER BY e.id""", (event_id,))
    others = cur.fetchall()
    keys = {}
    for cid, cname, source, lib in mine:
        if source:
            keys[("src", source_key(source))] = cname or cid
        if lib:
            keys[("lib", lib)] = cname or cid
    out: dict[str, dict] = {}
    for _oid, oslug, oname, ocname, osource, olib in others:
        hit = (osource and keys.get(("src", source_key(osource)))) or (olib and keys.get(("lib", olib)))
        if hit:
            item = out.setdefault(oslug, {"slug": oslug, "name": oname, "cameras": []})
            if hit not in item["cameras"]:
                item["cameras"].append(hit)
    return list(out.values())


def conflict_message(conflicts: list[dict]) -> str:
    parts = [f"“{c['name']}” is live and uses {', '.join(c['cameras'])}" for c in conflicts]
    return ("This event can’t start yet: " + "; ".join(parts) +
            ". A camera can be used by one live event at a time. End that event first.")


def start_event(db, slug: str, actor: str = "host", end_conflicting: bool = False) -> dict | None:
    """Start this event. Other running events keep running (several events
    run at once, one per banquet), unless they use one of this event's
    cameras: then the start is refused with CameraConflict, or, with
    end_conflicting=True (the host confirmed), those events are ended first.
    Started by hand after its scheduled end, the event is left for the host
    to end (the scheduler would otherwise end it at once)."""
    from .event_schedule import log_transition

    ev = get_event(db, slug)
    if ev is None:
        return None
    if ev["status"] == "running":
        return ev  # already running: starting twice changes nothing
    with db._lock:
        with db.transaction():
            with db._conn.cursor() as cur:
                # Serialise starts, so two events claiming one camera at the
                # same moment can't both pass the check.
                cur.execute("SELECT pg_advisory_xact_lock(%s)", (START_LOCK_KEY,))
                cur.execute("SELECT id FROM events WHERE slug = %s", (slug,))
                eid = cur.fetchone()[0]
                conflicts = camera_conflicts(cur, eid)
                if conflicts and not end_conflicting:
                    raise CameraConflict(conflict_message(conflicts), conflicts)
                for c in conflicts:
                    cur.execute("""UPDATE events SET status = 'stopped', ended_at = now(), phase = 'ending', phase_changed_at = now()
                                   WHERE slug = %s AND status = 'running' RETURNING id""", (c["slug"],))
                    for (oid,) in cur.fetchall():
                        log_transition(cur, oid, actor, "end", "live", "ending",
                                       f"its cameras were needed by another event ({slug})")
                cur.execute("""UPDATE events SET status = 'running', ended_at = NULL, phase = 'starting', phase_note = '',
                                      phase_changed_at = now(), run_started_at = now(),
                                      auto_end = (ends_at IS NULL OR ends_at > now())
                               WHERE slug = %s AND deleting_at IS NULL RETURNING id""", (slug,))
                row = cur.fetchone()
                if row:
                    log_transition(cur, row[0], actor, "start", ev["phase"], "starting", "started by hand")
    log.info("event %s started", slug)
    return get_event(db, slug)


def stop_event(db, slug: str, actor: str = "host") -> dict | None:
    from .event_schedule import log_transition

    if get_event(db, slug) is None:
        return None
    with db._lock:
        with db.transaction():
            with db._conn.cursor() as cur:
                cur.execute("""UPDATE events SET status = 'stopped', ended_at = now(), phase = 'ending', phase_changed_at = now()
                               WHERE slug = %s AND status = 'running' RETURNING id""", (slug,))
                row = cur.fetchone()
                if row:
                    log_transition(cur, row[0], actor, "end", "live", "ending", "ended by hand")
    log.info("event %s stopped", slug)
    return get_event(db, slug)


START_LOCK_KEY = 7_391_022_402  # pg advisory lock held while an event starts (camera check + start)


def running_events(db) -> list[str]:
    """Every running event (several run at once, one per banquet)."""
    rows = db.execute("SELECT slug FROM events WHERE status = 'running' AND deleting_at IS NULL ORDER BY run_started_at, id",
                      fetch="all")
    return [r[0] for r in rows or []]


def is_running(db, slug: str | None) -> bool:
    if not slug:
        return False
    row = db.execute("SELECT 1 FROM events WHERE slug = %s AND status = 'running'", (slug,), fetch="one")
    return bool(row)


def running_event(db) -> str | None:
    """The first running event (kept for older callers and scripts; the
    processor and website use running_events)."""
    events = running_events(db)
    return events[0] if events else None


def cameras_version(db, slug: str) -> int:
    row = db.execute("SELECT cameras_version FROM events WHERE slug = %s", (slug,), fetch="one")
    return int(row[0]) if row else -1


def import_yaml_cameras(db, cameras_file: str | Path, slug: str, name: str) -> int:
    """One-time upgrade: cameras from the old config/cameras.yaml move into the
    database, under the event that was configured in .env, which becomes the
    running event if none is running. The file is renamed afterwards."""
    from .camera_manager import DbCameraManager
    from .config import load_cameras

    path = Path(cameras_file)
    if not path.is_file():
        return 0
    try:
        cams = load_cameras(path)
    except Exception as exc:  # noqa: BLE001
        log.error("old camera file %s not imported: %s", path, exc)
        return 0
    if not cams:
        return 0
    db.execute("INSERT INTO events (slug, name) VALUES (%s, %s) ON CONFLICT (slug) DO NOTHING", (slug, name))
    manager = DbCameraManager(db, slug)
    have = {c.id for c in manager.load()}
    n = 0
    for c in cams:
        if c.id not in have:
            manager.insert(c)
            n += 1
    if running_event(db) is None:
        start_event(db, slug)
    done = path.with_name(path.name + ".imported")
    try:
        path.replace(done)
    except OSError:
        pass
    log.info("moved %d cameras from %s into the database (event %s)", n, path, slug)
    return n


# --------------------------------------------------------------- deleting events
# Tables that hold one event's rows, children first (every one also cascades
# from events/persons, the explicit order just makes each step visible).
EVENT_TABLES = ("embeddings", "photos", "sightings", "identity_matches", "crossings", "camera_tracks",
                "detection_events", "counts", "event_schedule_log", "persons", "cameras")


def _inside(root: Path, path: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return path.resolve() != root.resolve()


def _wait_for_processor_release(db, eid: int, stopped_at: float, timeout: float, sleep) -> bool:
    """After an event stops, the processor closes its session within ~2 s:
    it writes a final checkpoint (pending photos drained) and stops the
    camera workers. Wait for that checkpoint if the processor was working on
    the event; return at once if it wasn't (processor off, event never ran)."""
    import time as _time

    row = db.execute("SELECT extract(epoch from max(at)) FROM counts WHERE event_id = %s", (eid,), fetch="one")
    last = float(row[0]) if row and row[0] is not None else None
    if last is None or last < stopped_at - 60:
        return True  # nothing has processed this event in the last minute
    deadline = _time.time() + timeout
    while _time.time() < deadline:
        row = db.execute("SELECT extract(epoch from max(at)) FROM counts WHERE event_id = %s", (eid,), fetch="one")
        if row and row[0] is not None and float(row[0]) >= stopped_at:
            sleep(1.5)  # let the photo thread and camera workers finish closing
            return True
        sleep(0.5)
    return False


def delete_event(db, slug: str, events_root: str | Path, confirm: str | None = None, export_dir: str | Path | None = None,
                 wait_timeout: float = 30.0, sleep=None) -> dict:
    """Permanently delete one event and everything it owns, in stages that
    can be recovered from:

    1. mark it as deleting (hidden, can't be started, scheduler skips it);
    2. stop it if it is running and wait for the camera processor to let go;
    3. move its folder (People, Review, Cover, metadata) aside;
    4. delete its database rows in one transaction (on failure the folder is
       moved back and the event comes back as it was);
    5. remove the moved folder; if a file is locked it is recorded and the
       scheduler finishes the job later.

    Camera Setup (saved_cameras) and other events are never touched."""
    import shutil
    import time as _time

    sleep = sleep or _time.sleep
    root = Path(events_root)
    row = db.execute("SELECT id, name, status FROM events WHERE slug = %s", (slug,), fetch="one")
    if not row:
        raise LookupError(slug)
    eid, name, status = row
    if confirm is None or " ".join(str(confirm).split()).casefold() != " ".join(name.split()).casefold():
        raise ValueError(f"Type the event name ({name}) to confirm")
    rec = db.execute("INSERT INTO event_deletions (slug, name, state) VALUES (%s, %s, 'started') RETURNING id",
                     (slug, name), fetch="one")[0]
    db.execute("UPDATE events SET deleting_at = now() WHERE id = %s", (eid,))
    log.warning("deleting event %s (%s)", slug, name)
    try:
        if status == "running":
            stopped = _time.time()
            db.execute("""UPDATE events SET status = 'stopped', ended_at = now(), phase = 'ending'
                          WHERE id = %s AND status = 'running'""", (eid,))
            if not _wait_for_processor_release(db, eid, stopped, wait_timeout, sleep):
                log.warning("event %s: camera processor did not confirm it stopped; deleting anyway", slug)
        event_dir = EventStorage(root, slug).event_dir
        trash = None
        if event_dir.exists() and _inside(root, event_dir):
            trash = root / ".deleting" / f"{event_dir.name}-{int(_time.time())}"
            trash.parent.mkdir(parents=True, exist_ok=True)
            try:
                event_dir.replace(trash)
            except OSError as exc:  # a locked file on Windows: delete in place later
                log.warning("event %s: folder could not be moved (%s); removing it in place", slug, exc)
                trash = event_dir
        try:
            with db._lock:
                with db.transaction():
                    with db._conn.cursor() as cur:
                        for table in EVENT_TABLES:
                            cur.execute(f"DELETE FROM {table} WHERE event_id = %s", (eid,))
                        cur.execute("DELETE FROM events WHERE id = %s", (eid,))
        except Exception:
            if trash is not None and trash != event_dir and trash.exists() and not event_dir.exists():
                trash.replace(event_dir)
            raise
        pending = []
        for folder in [trash] + ([Path(export_dir) / slug] if export_dir else []):
            if folder is None or not folder.exists():
                continue
            shutil.rmtree(folder, ignore_errors=True)
            if folder.exists():
                pending.append(str(folder))
        if pending:
            db.execute("UPDATE event_deletions SET state = 'files_pending', pending_path = %s WHERE id = %s",
                       ("\n".join(pending), rec))
            log.warning("event %s deleted from the database; files still to remove: %s", slug, ", ".join(pending))
            return {"deleted": slug, "files_pending": True}
        db.execute("UPDATE event_deletions SET state = 'done', finished_at = now() WHERE id = %s", (rec,))
        log.warning("event %s deleted (database rows and files)", slug)
        return {"deleted": slug, "files_pending": False}
    except Exception as exc:
        db.execute("UPDATE events SET deleting_at = NULL WHERE id = %s", (eid,))
        db.execute("UPDATE event_deletions SET state = 'failed', error = %s, finished_at = now() WHERE id = %s",
                   (str(exc)[:500], rec))
        log.error("deleting event %s failed, nothing was removed: %s", slug, exc)
        raise


def finish_pending_deletions(db, events_root: str | Path) -> int:
    """Retry removing folders a deletion couldn't remove (scheduler tick)."""
    import shutil

    rows = db.execute("SELECT id, pending_path FROM event_deletions WHERE state = 'files_pending'", fetch="all") or []
    done = 0
    for rid, paths in rows:
        left = []
        for p in (paths or "").splitlines():
            folder = Path(p)
            if folder.exists():
                shutil.rmtree(folder, ignore_errors=True)
            if folder.exists():
                left.append(p)
        if left:
            db.execute("UPDATE event_deletions SET pending_path = %s WHERE id = %s", ("\n".join(left), rid))
        else:
            db.execute("UPDATE event_deletions SET state = 'done', pending_path = NULL, finished_at = now() WHERE id = %s", (rid,))
            done += 1
    return done
