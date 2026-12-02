"""Banquets: the venue's banquet halls, each with its own permanent cameras.

* A banquet has a permanent Banquet ID (``slug``, e.g. ``grand-ballroom-3f9a``),
  a name and a status (active / inactive). Only active banquets can be chosen
  when an event is created.
* Its cameras are the rows of ``saved_cameras`` with its ``banquet_id``
  (see camera_setup.SavedCameraManager). Creating an event copies the
  banquet's enabled cameras into the event's own snapshot rows, so changing a
  banquet's cameras later never changes an existing event.
* A banquet that has events is never removed from the database: deleting it
  hides it (status ``deleted``) and removes its permanent cameras, while every
  event keeps its records, its camera snapshot and the banquet's name. A
  banquet with a running or upcoming event can't be deleted at all.
"""

from __future__ import annotations

import logging
import re
import secrets

log = logging.getLogger(__name__)

MAX_NAME = 60
STATUSES = ("active", "inactive")
# Events that still need their banquet: running, about to run, or scheduled
# (the same rule as the overlap check; an event that is only wrapping up its
# final save after it ended keeps its own camera copy and doesn't block).
BUSY_SQL = "(e.status = 'running' OR e.phase IN ('scheduled', 'starting', 'live', 'error'))"


class BanquetInUse(Exception):
    def __init__(self, message: str, events: list[dict]):
        super().__init__(message)
        self.events = events


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return s or "banquet"


def clean_name(name) -> str:
    text = " ".join(str(name or "").split())
    if not text:
        raise ValueError("Enter the banquet name, e.g. Grand Ballroom")
    if len(text) > MAX_NAME:
        raise ValueError(f"The banquet name is too long (at most {MAX_NAME} characters)")
    return text


SELECT = f"""SELECT b.slug, b.name, b.status, extract(epoch from b.created_at), extract(epoch from b.updated_at),
       (SELECT count(*) FROM saved_cameras s WHERE s.banquet_id = b.id),
       (SELECT count(*) FROM saved_cameras s WHERE s.banquet_id = b.id AND s.enabled),
       (SELECT count(*) FROM events e WHERE e.banquet_id = b.id AND e.deleting_at IS NULL),
       (SELECT count(*) FROM events e WHERE e.banquet_id = b.id AND e.deleting_at IS NULL AND e.status = 'running'),
       (SELECT count(*) FROM events e WHERE e.banquet_id = b.id AND e.deleting_at IS NULL AND {BUSY_SQL}),
       b.id
FROM banquets b"""


def _row(r) -> dict:
    return {
        "banquet_id": r[0], "slug": r[0], "name": r[1], "status": r[2],
        "created_at": float(r[3]) if r[3] is not None else None,
        "updated_at": float(r[4]) if r[4] is not None else None,
        "cameras": int(r[5] or 0), "enabled_cameras": int(r[6] or 0),
        "events": int(r[7] or 0), "live_events": int(r[8] or 0), "upcoming_events": int(r[9] or 0),
        "selectable": r[2] == "active",
    }


def list_banquets(db) -> list[dict]:
    rows = db.execute(SELECT + " WHERE b.status <> 'deleted' ORDER BY lower(b.name), b.id", fetch="all")
    return [_row(r) for r in rows or []]


def get_banquet(db, slug: str) -> dict | None:
    r = db.execute(SELECT + " WHERE b.slug = %s AND b.status <> 'deleted'", (slug,), fetch="one")
    return _row(r) if r else None


def banquet_db_id(db, slug: str | None, active_only: bool = False) -> int | None:
    if not slug:
        return None
    row = db.execute("SELECT id, status FROM banquets WHERE slug = %s AND status <> 'deleted'", (str(slug),), fetch="one")
    if not row or (active_only and row[1] != "active"):
        return None
    return row[0]


def _name_taken(db, name: str, exclude_id: int | None = None) -> bool:
    row = db.execute("SELECT 1 FROM banquets WHERE lower(name) = lower(%s) AND status <> 'deleted' AND id IS DISTINCT FROM %s",
                     (name, exclude_id), fetch="one")
    return bool(row)


def create_banquet(db, name, request_id: str | None = None) -> dict:
    """Save a new banquet. A repeated request (double click, retry) returns
    the banquet it already created."""
    name = clean_name(name)
    request_id = (str(request_id).strip()[:80] or None) if request_id else None
    if request_id:
        row = db.execute("SELECT slug FROM banquets WHERE request_id = %s AND status <> 'deleted'", (request_id,), fetch="one")
        if row:
            return get_banquet(db, row[0])
    if _name_taken(db, name):
        raise ValueError(f"There is already a banquet called “{name}”")
    for _ in range(5):
        slug = f"{_slug(name)}-{secrets.token_hex(2)}"
        try:
            row = db.execute(
                """INSERT INTO banquets (slug, name, request_id) VALUES (%s, %s, %s)
                   ON CONFLICT (slug) DO NOTHING RETURNING slug""", (slug, name, request_id), fetch="one")
        except Exception as exc:  # unique name/request id raced with another request
            if request_id:
                again = db.execute("SELECT slug FROM banquets WHERE request_id = %s", (request_id,), fetch="one")
                if again:
                    return get_banquet(db, again[0])
            if _name_taken(db, name):
                raise ValueError(f"There is already a banquet called “{name}”") from exc
            raise
        if row:
            log.info("banquet %s created (%s)", slug, name)
            return get_banquet(db, slug)
    raise RuntimeError("could not create a unique Banquet ID")


def update_banquet(db, slug: str, name=None, status=None) -> dict | None:
    bid = banquet_db_id(db, slug)
    if bid is None:
        return None
    if name is not None:
        name = clean_name(name)
        if _name_taken(db, name, bid):
            raise ValueError(f"There is already a banquet called “{name}”")
        db.execute("UPDATE banquets SET name = %s, updated_at = now() WHERE id = %s", (name, bid))
    if status is not None:
        if status not in STATUSES:
            raise ValueError("Status must be active or inactive")
        db.execute("UPDATE banquets SET status = %s, updated_at = now() WHERE id = %s", (status, bid))
    return get_banquet(db, slug)


def busy_events(db, banquet_id: int) -> list[dict]:
    rows = db.execute(
        f"""SELECT e.slug, e.name, coalesce(e.phase, ''), e.status FROM events e
            WHERE e.banquet_id = %s AND e.deleting_at IS NULL AND {BUSY_SQL}
            ORDER BY coalesce(e.starts_at, e.created_at)""", (banquet_id,), fetch="all") or []
    return [{"slug": r[0], "name": r[1], "phase": "live" if r[3] == "running" and r[2] in ("", "starting") else r[2]}
            for r in rows]


def delete_banquet(db, slug: str, confirm: str | None) -> dict:
    """Delete a banquet (typed name to confirm). Refused while a running or
    scheduled event uses it. Events that used it keep everything; the
    banquet row is kept, hidden, so their pages still show its name."""
    row = db.execute("SELECT id, name FROM banquets WHERE slug = %s AND status <> 'deleted'", (slug,), fetch="one")
    if not row:
        raise LookupError(slug)
    bid, name = row
    if confirm is None or " ".join(str(confirm).split()).casefold() != name.casefold():
        raise ValueError(f"Type the banquet name ({name}) to confirm")
    busy = busy_events(db, bid)
    if busy:
        names = ", ".join(f"“{e['name']}” ({e['phase'] or 'scheduled'})" for e in busy)
        raise BanquetInUse(f"{name} can’t be deleted while these events use it: {names}. "
                           "End or reschedule them, or move them first.", busy)
    used = db.execute("SELECT count(*) FROM events WHERE banquet_id = %s", (bid,), fetch="one")[0]
    with db._lock:
        with db.transaction():
            with db._conn.cursor() as cur:
                cur.execute("DELETE FROM saved_cameras WHERE banquet_id = %s", (bid,))
                if used:
                    cur.execute("""UPDATE banquets SET status = 'deleted', deleted_at = now(), updated_at = now(),
                                          request_id = NULL WHERE id = %s""", (bid,))
                else:
                    cur.execute("DELETE FROM banquets WHERE id = %s", (bid,))
    log.warning("banquet %s (%s) deleted%s", slug, name, f"; its {used} past events keep their records" if used else "")
    return {"deleted": slug, "past_events_kept": int(used)}
