"""Event schedules: automatic start and end, driven by the dashboard backend.

How it fits the existing system
-------------------------------
The camera processor follows every event that has ``status = 'running'``
in PostgreSQL: it opens one independent session per running event (its
camera workers, tracking, Re-ID and counting) and closes only that session
(final checkpoint, pending photos drained) when its status changes. The
scheduler never talks to cameras. It only flips that same status at the
right moment, exactly like the Start and End buttons do, so camera workers
are never duplicated. Several events (in different banquets) can run at
once and start and end independently; two running events can never share a
camera (event_registry.camera_conflicts).

Lifecycle (``events.phase``, shown on the website)::

    draft ──(schedule set)──> scheduled ──(start time)──> starting ──(processor checkpoint)──> live
    live ──(end time / End now)──> ending ──(processor's final checkpoint)──> completed
    scheduled ──(end time passed, never started: PC was off)──> missed
    starting ──(no checkpoint within START_TIMEOUT)──> error  (still running; becomes live when the processor answers)

Rules (also in README "Event scheduling"):

* Due to start: ``phase = scheduled`` and ``starts_at <= now < ends_at``.
  Other running events don't matter, unless one uses the same camera (an
  event of the same banquet started by hand): then the scheduled event
  waits, with a note, until that one ends; it never stops someone else's
  live event.
* Due to end: ``status = running``, ``auto_end`` and ``ends_at <= now``.
* Missed: ``phase = scheduled`` and ``ends_at <= now``. An event whose whole
  window passed while the PC was off is never started late; it is marked
  *missed* and the host can still start it by hand.
* Every transition is one transaction guarded by a PostgreSQL advisory lock
  and a conditional UPDATE on the current phase, so two scheduler instances,
  a restart halfway, or a manual click at the same moment can never start an
  event twice. All state lives in PostgreSQL, so schedules survive restarts
  and the scheduler needs no internet connection.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone, tzinfo

log = logging.getLogger(__name__)

DEFAULT_TZ = "Asia/Kolkata"
LOCK_KEY = 7_391_022_401  # pg advisory lock: one active scheduler per database
START_TIMEOUT = 120.0      # seconds without a processor checkpoint before "error"
ENDING_GRACE = 30.0        # seconds to wait for the processor's final checkpoint
MAX_EVENT_DAYS = 14

EVENT_TYPES = ("Wedding", "Engagement", "Pre-wedding", "Baby Shoot", "Birthday Party", "Communion",
               "Anniversary", "Corporate Event", "Other")
PHASES = ("draft", "scheduled", "starting", "live", "ending", "completed", "missed", "error")
_FIXED = {"Asia/Kolkata": timedelta(hours=5, minutes=30), "Asia/Calcutta": timedelta(hours=5, minutes=30), "UTC": timedelta(0)}


def venue_tz(name: str | None) -> tzinfo:
    """ZoneInfo for the venue. Windows Python has no time-zone database of
    its own (the tzdata package provides it); India has no daylight saving,
    so a fixed +05:30 is an exact fallback for the default zone."""
    name = (name or DEFAULT_TZ).strip() or DEFAULT_TZ
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - ZoneInfoNotFoundError, missing tzdata
        if name in _FIXED:
            return timezone(_FIXED[name], name)
        log.warning("time zone %s not available (pip install tzdata); using %s", name, DEFAULT_TZ)
        return timezone(_FIXED[DEFAULT_TZ], DEFAULT_TZ)


def valid_tz_name(name: str | None) -> str:
    name = (name or DEFAULT_TZ).strip() or DEFAULT_TZ
    venue_tz(name)  # logs and falls back if unknown
    return name


def parse_local(day, clock, tz: tzinfo, what: str) -> datetime:
    """'2026-12-05' + '18:30' in the venue zone -> aware datetime."""
    try:
        d = date.fromisoformat(str(day or "")[:10])
    except ValueError:
        raise ValueError(f"{what} date is missing or not a date (e.g. 2026-12-05)")
    text = str(clock or "").strip()
    try:
        hh, mm = text.split(":")[:2]
        h, m = int(hh), int(mm)
        if not (0 <= h <= 23 and 0 <= m <= 59):
            raise ValueError
    except ValueError:
        raise ValueError(f"{what} time is missing or not a time (e.g. 18:30)")
    return datetime(d.year, d.month, d.day, h, m, tzinfo=tz)


def clean_event_type(kind, other) -> tuple[str, str | None]:
    kind = " ".join(str(kind or "").split())
    match = next((t for t in EVENT_TYPES if t.lower() == kind.lower()), None)
    if not match:
        raise ValueError("Choose an event type: " + ", ".join(EVENT_TYPES))
    if match != "Other":
        return match, None
    text = " ".join(str(other or "").split())
    if not text:
        raise ValueError("Describe the event type (you chose Other)")
    if len(text) > 60:
        raise ValueError("The event type is too long (at most 60 characters)")
    return match, text


def clean_schedule(data: dict, tz: tzinfo) -> tuple[datetime, datetime]:
    """Start/end from the form: start_date, start_time, end_date, end_time."""
    start = parse_local(data.get("start_date"), data.get("start_time"), tz, "Start")
    end = parse_local(data.get("end_date"), data.get("end_time"), tz, "End")
    if end <= start:
        raise ValueError("The end date and time must be later than the start")
    if end - start > timedelta(days=MAX_EVENT_DAYS):
        raise ValueError(f"An event can last at most {MAX_EVENT_DAYS} days")
    return start, end


# ----------------------------------------------------------------- the planner
@dataclass
class EventState:
    id: int
    slug: str
    status: str                  # setup / running / stopped (what the processor follows)
    phase: str
    starts_at: float | None
    ends_at: float | None
    auto_end: bool
    run_started_at: float | None
    ended_at: float | None
    phase_changed_at: float | None
    last_checkpoint: float | None  # newest counts row for the event
    phase_note: str = ""


def plan(events: list[EventState], now: float) -> list[tuple]:
    """Decide the transitions due at `now`. Pure function (unit tested):
    returns (action, event_id, note) tuples in the order to apply them."""
    actions: list[tuple] = []
    running = {e.id for e in events if e.status == "running"}
    for e in events:
        cp = e.last_checkpoint or 0.0
        if e.status == "running":
            if e.auto_end and e.ends_at is not None and e.ends_at <= now:
                actions.append(("end", e.id, "scheduled end time reached"))
                running.discard(e.id)
                continue
            if e.phase in ("starting", "error", "ending", "completed", "scheduled", "missed", "draft"):
                if e.run_started_at is not None and cp >= e.run_started_at:
                    actions.append(("live", e.id, "camera processor is processing the event"))
                elif e.phase == "starting" and e.run_started_at is not None and now - e.run_started_at > START_TIMEOUT:
                    actions.append(("error", e.id, "The camera processor has not picked this event up. "
                                                   "Check that it is running (hc status)."))
        elif e.phase == "ending":
            done = e.ended_at is not None and cp >= e.ended_at
            if done or (e.phase_changed_at is not None and now - e.phase_changed_at > ENDING_GRACE):
                actions.append(("completed", e.id, "final counts saved" if done else "camera processor released the event"))
        elif e.phase == "scheduled" and e.ends_at is not None and e.ends_at <= now:
            actions.append(("missed", e.id, "the scheduled time passed while the computer was off; not started late"))
    # Every due event starts, independently of the others. Whether its cameras
    # are free is checked when the start is applied (apply_action), because it
    # depends on which cameras the events have.
    due = sorted((e for e in events if e.phase == "scheduled" and e.status != "running" and e.starts_at is not None
                  and e.starts_at <= now and (e.ends_at is None or e.ends_at > now)), key=lambda e: e.starts_at)
    for e in due:
        actions.append(("start", e.id, "scheduled start time reached"))
        running.add(e.id)
    return actions


# ------------------------------------------------------------- applying plans
STATE_SQL = """
SELECT e.id, e.slug, e.status, coalesce(e.phase, 'draft'),
       extract(epoch from e.starts_at), extract(epoch from e.ends_at), e.auto_end,
       extract(epoch from e.run_started_at), extract(epoch from e.ended_at), extract(epoch from e.phase_changed_at),
       (SELECT extract(epoch from max(c.at)) FROM counts c WHERE c.event_id = e.id), e.phase_note
FROM events e
WHERE e.deleting_at IS NULL
  AND (e.status = 'running' OR e.phase IN ('scheduled', 'starting', 'ending', 'error'))
FOR UPDATE OF e
"""


def _f(v):
    return float(v) if v is not None else None


def log_transition(cur, event_id: int, actor: str, action: str, from_phase, to_phase, note: str = "") -> None:
    cur.execute("""INSERT INTO event_schedule_log (event_id, actor, action, from_phase, to_phase, note)
                   VALUES (%s, %s, %s, %s, %s, %s)""", (event_id, actor, action, from_phase, to_phase, note[:500]))


def apply_action(cur, action: str, event_id: int, note: str, actor: str = "scheduler") -> bool:
    """Apply one transition with a conditional UPDATE (idempotent: a repeat
    or a race finds the phase already changed and does nothing)."""
    if action == "start":
        from .event_registry import START_LOCK_KEY, camera_conflicts

        cur.execute("SELECT pg_advisory_xact_lock(%s)", (START_LOCK_KEY,))
        if camera_conflicts(cur, event_id):
            return False  # see start_or_wait
        cur.execute("""UPDATE events SET status = 'running', ended_at = NULL, phase = 'starting', phase_note = '',
                              phase_changed_at = now(), run_started_at = now()
                       WHERE id = %s AND phase = 'scheduled' AND status <> 'running' AND deleting_at IS NULL
                       RETURNING slug""", (event_id,))
        frm, to = "scheduled", "starting"
    elif action == "end":
        cur.execute("""UPDATE events SET status = 'stopped', ended_at = now(), phase = 'ending', phase_note = '',
                              phase_changed_at = now()
                       WHERE id = %s AND status = 'running' RETURNING slug""", (event_id,))
        frm, to = "live", "ending"
    elif action == "live":
        cur.execute("""UPDATE events SET phase = 'live', phase_note = '', phase_changed_at = now()
                       WHERE id = %s AND status = 'running' AND phase <> 'live' RETURNING slug""", (event_id,))
        frm, to = "starting", "live"
    elif action == "error":
        cur.execute("""UPDATE events SET phase = 'error', phase_note = %s, phase_changed_at = now()
                       WHERE id = %s AND phase = 'starting' RETURNING slug""", (note, event_id))
        frm, to = "starting", "error"
    elif action == "completed":
        cur.execute("""UPDATE events SET phase = 'completed', phase_note = '', phase_changed_at = now()
                       WHERE id = %s AND phase = 'ending' AND status <> 'running' RETURNING slug""", (event_id,))
        frm, to = "ending", "completed"
    elif action == "missed":
        cur.execute("""UPDATE events SET phase = 'missed', status = 'stopped', phase_note = %s, phase_changed_at = now()
                       WHERE id = %s AND phase = 'scheduled' AND status <> 'running' RETURNING slug""", (note, event_id))
        frm, to = "scheduled", "missed"
    elif action == "waiting":
        cur.execute("UPDATE events SET phase_note = %s WHERE id = %s AND phase = 'scheduled' RETURNING slug", (note, event_id))
        frm, to = "scheduled", "scheduled"
    else:
        raise ValueError(action)
    row = cur.fetchone()
    if not row:
        return False
    log_transition(cur, event_id, actor, action, frm, to, note)
    level = logging.WARNING if action in ("error", "missed") else logging.INFO
    log.log(level, "event %s: %s -> %s (%s, %s)", row[0], frm, to, actor, note)
    return True


def start_or_wait(cur, action: tuple, current_note: str) -> tuple | None:
    """A due start whose cameras are used by another live event becomes a
    "waiting" note (once) instead; None when there is nothing to do."""
    if action[0] != "start":
        return action
    from .event_registry import START_LOCK_KEY, camera_conflicts

    cur.execute("SELECT pg_advisory_xact_lock(%s)", (START_LOCK_KEY,))
    conflicts = camera_conflicts(cur, action[1])
    if not conflicts:
        return action
    note = "waiting: its cameras are in use by " + ", ".join(f"“{c['name']}”" for c in conflicts) + " (still live)"
    return None if current_note == note else ("waiting", action[1], note)


class EventScheduler:
    """Background thread in the dashboard process. Uses its own database
    connection so it never waits behind web requests."""

    def __init__(self, database_url: str, interval: float = 5.0, events_root=None, db=None):
        self.database_url = database_url
        self.interval = max(0.5, float(interval))
        self.events_root = events_root
        self._db = db
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_tick: float | None = None
        self.last_error: str = ""

    @property
    def db(self):
        if self._db is None:
            from .db import Database

            self._db = Database(self.database_url, retries=2)
        return self._db

    def tick(self, now: float | None = None) -> list[tuple]:
        """One pass: reconcile every event against the clock. Safe to call at
        any time and any number of times (startup recovery is just a tick)."""
        db = self.db
        applied: list[tuple] = []
        with db._lock:
            with db.transaction():
                with db._conn.cursor() as cur:
                    cur.execute("SELECT pg_try_advisory_xact_lock(%s)", (LOCK_KEY,))
                    if not cur.fetchone()[0]:
                        return []  # another scheduler (a second dashboard) is doing it
                    cur.execute("SELECT extract(epoch from now())")
                    db_now = float(cur.fetchone()[0])
                    cur.execute(STATE_SQL)
                    states = [EventState(r[0], r[1], r[2], r[3], _f(r[4]), _f(r[5]), bool(r[6]), _f(r[7]), _f(r[8]),
                                         _f(r[9]), _f(r[10]), r[11] or "") for r in cur.fetchall()]
                    notes = {e.id: e.phase_note for e in states}
                    for action in plan(states, db_now if now is None else now):
                        action = start_or_wait(cur, action, notes.get(action[1], ""))
                        if action and apply_action(cur, *action):
                            applied.append(action)
        try:
            from .event_registry import finish_pending_deletions

            if self.events_root is not None:
                finish_pending_deletions(db, self.events_root)
        except Exception as exc:  # noqa: BLE001
            log.warning("could not finish pending event deletions: %s", exc)
        self.last_tick = time.time()
        return applied

    def _run(self) -> None:
        log.info("event scheduler started (checks every %.0f s)", self.interval)
        while not self._stop.is_set():
            try:
                self.tick()
                self.last_error = ""
            except Exception as exc:  # noqa: BLE001 - log and keep going
                self.last_error = str(exc)
                log.error("event scheduler: %s", exc)
            self._stop.wait(self.interval)
        log.info("event scheduler stopped")

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="event-scheduler", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)
