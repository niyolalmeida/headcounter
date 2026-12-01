"""Events (weddings/functions) created on the website.

Each event has a permanent Event ID (e.g. ``sharma-wedding-3f9a``), a name
and a host, its own cameras and its own People folders. One event runs at a
time: the camera processor follows the running event, so starting another
event on the website switches the cameras over without a restart.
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


def _row(r) -> dict:
    return {
        "event_id": r[0], "slug": r[0], "name": r[1], "host": r[2], "status": r[3],
        "created_at": r[4].timestamp() if r[4] else None,
        "guests": int(r[5] or 0), "cameras": int(r[6] or 0),
        "event_date": r[7].isoformat() if r[7] else None,
        "entries": int(r[8] or 0), "exits": int(r[9] or 0),
        "consent_notice": r[10] or "", "retention_days": r[11],
        "started_at": r[12].timestamp() if r[12] else None,
        "ended_at": r[13].timestamp() if r[13] else None,
        "enabled_cameras": int(r[14] or 0),
    }


SELECT = """SELECT e.slug, e.name, e.host, e.status, e.created_at,
                   (SELECT count(*) FROM persons p WHERE p.event_id = e.id AND p.merged_into IS NULL),
                   (SELECT count(*) FROM cameras c WHERE c.event_id = e.id),
                   e.event_date,
                   (SELECT count(*) FROM crossings x WHERE x.event_id = e.id AND x.status = 'confirmed' AND x.direction = 'in'),
                   (SELECT count(*) FROM crossings x WHERE x.event_id = e.id AND x.status = 'confirmed' AND x.direction = 'out'),
                   e.consent_notice, e.retention_days, e.started_at, e.ended_at,
                   (SELECT count(*) FROM cameras c WHERE c.event_id = e.id AND c.enabled)
            FROM events e"""


def _date(value):
    """'2026-12-05' -> date, '' -> None; anything else is an error."""
    from datetime import date

    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise ValueError("Event date must be a date, e.g. 2026-12-05")


def create_event(db, name, host, request_id: str | None, events_root: str | Path, event_date=None,
                 use_saved_cameras: bool = True) -> dict:
    """Create an event, or return the one this request already created (a
    double click or a retried request never makes two events). The enabled
    cameras from Camera Setup are copied into the new event in the same
    transaction, so the host never types the camera links again."""
    from .camera_setup import copy_into_event, seed_from_latest_event

    try:
        seed_from_latest_event(db)  # cameras from an earlier event become the permanent setup, once
    except Exception as exc:  # noqa: BLE001 - never block creating an event
        log.warning("camera setup not prepared: %s", exc)
    name, host = _clean(name, "Event name"), _clean(host, "Event host")
    day = _date(event_date)
    request_id = (str(request_id).strip()[:80] or None) if request_id else None
    if request_id:
        existing = db.execute(SELECT + " WHERE e.request_id = %s", (request_id,), fetch="one")
        if existing:
            return _row(existing)
    for _ in range(5):
        slug = f"{_slug(name)}-{secrets.token_hex(2)}"
        with db._lock:
            with db.transaction():
                with db._conn.cursor() as cur:
                    cur.execute(
                        """INSERT INTO events (slug, name, host, status, request_id, event_date)
                           VALUES (%s, %s, %s, 'setup', %s, %s)
                           ON CONFLICT DO NOTHING RETURNING id""",
                        (slug, name, host, request_id, day),
                    )
                    row = cur.fetchone()
                    if row and use_saved_cameras:
                        copied = copy_into_event(db, row[0], cur=cur)
                        if copied:
                            log.info("event %s uses %d cameras from Camera Setup: %s", slug, len(copied), ", ".join(copied))
        if row:
            break
        if request_id:  # another request with the same id won the race
            existing = db.execute(SELECT + " WHERE e.request_id = %s", (request_id,), fetch="one")
            if existing:
                return _row(existing)
    else:
        raise RuntimeError("could not create a unique event ID")
    EventStorage(events_root, slug).people_dir.mkdir(parents=True, exist_ok=True)
    log.info("event %s created (%s, host %s)", slug, name, host)
    return get_event(db, slug)


def get_event(db, slug: str) -> dict | None:
    r = db.execute(SELECT + " WHERE e.slug = %s", (slug,), fetch="one")
    return _row(r) if r else None


def list_events(db) -> list[dict]:
    rows = db.execute(SELECT + " ORDER BY (e.status = 'running') DESC, e.created_at DESC, e.id DESC", fetch="all")
    return [_row(r) for r in rows]


def update_event(db, slug: str, name=None, host=None, **extra) -> dict | None:
    """Change an event's details. Only the keys given are changed:
    name, host, event_date, consent_notice, retention_days."""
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
    db.execute("""UPDATE events SET name = %s, host = %s, event_date = %s, consent_notice = %s, retention_days = %s
                  WHERE slug = %s""",
               (_clean(name if name is not None else ev["name"], "Event name"),
                _clean(host if host is not None else ev["host"], "Event host"), day, notice, keep, slug))
    return get_event(db, slug)


def start_event(db, slug: str) -> dict | None:
    """Make this the running event (any other running event is stopped)."""
    if get_event(db, slug) is None:
        return None
    with db._lock:
        with db.transaction():
            with db._conn.cursor() as cur:
                cur.execute("UPDATE events SET status = 'stopped', ended_at = now() WHERE status = 'running' AND slug <> %s", (slug,))
                cur.execute("UPDATE events SET status = 'running', ended_at = NULL WHERE slug = %s", (slug,))
    log.info("event %s started", slug)
    return get_event(db, slug)


def stop_event(db, slug: str) -> dict | None:
    if get_event(db, slug) is None:
        return None
    db.execute("UPDATE events SET status = 'stopped', ended_at = now() WHERE slug = %s AND status = 'running'", (slug,))
    log.info("event %s stopped", slug)
    return get_event(db, slug)


def running_event(db) -> str | None:
    row = db.execute("SELECT slug FROM events WHERE status = 'running'", fetch="one")
    return row[0] if row else None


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
