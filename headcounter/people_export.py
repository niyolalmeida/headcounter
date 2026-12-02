"""People data export: one ZIP with every guest of one event, photos sorted
by camera zone, plus guest_info.json per guest and People/guest_list.csv.

* POST /api/events/{slug}/people-export           build the ZIP, returns a one-time download link + counts
* GET  /api/events/{slug}/people-export/{token}   send it (deleted once sent, or after EXPIRY_SECONDS)

ZIP layout::

    People/
      guest_list.csv
      export_report.txt
      GUEST_001/
        guest_info.json
        ENTRY/photo_001.jpg ...
        HALL/photo_001.jpg ...

Built on the dashboard side in a request thread, never in the processor, so
camera streams, tracking and counting carry on while it runs. It only reads
PostgreSQL and the photo files (photos are written atomically, so a file is
either complete or not there yet). Every query names the event, and a photo
is only included when its file sits inside that guest's own folder of that
event, so nothing from another event can end up in the archive. Photos are
copied into the ZIP as they are (stored, not recompressed), one at a time,
so memory use stays flat for large events. Each export gets its own
temporary folder, so two exports at once never touch each other's files.
No file-system paths, camera sources or credentials go into the ZIP or the
API answers.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
import secrets
import shutil
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from .event_schedule import venue_tz
from .storage import PERSON_ID_RE, EventStorage, display_code, events_root, zone_key

log = logging.getLogger(__name__)

EXPIRY_SECONDS = 3600  # an export nobody downloaded is removed after this
TOKEN_RE = re.compile(r"^[a-f0-9]{32}$")
ROLE_ORDER = {"entry": 0, "monitoring": 1, "exit": 2}


def exports_dir() -> Path:
    return Path(tempfile.gettempdir()) / "headcounter-exports"


def file_part(text: str) -> str:
    """'Grand Ballroom' -> 'Grand_Ballroom' (safe in a file name on Windows too)."""
    return re.sub(r"[^A-Za-z0-9]+", "_", text or "").strip("_")[:60]


def zip_filename(event_name: str, banquet_name: str | None = None, slug: str = "") -> str:
    """Grand_Ballroom_Wedding_People_Data.zip; the event name alone while
    events have no banquet."""
    parts = [file_part(banquet_name or ""), file_part(event_name) or file_part(slug) or "Event"]
    return "_".join(p for p in parts if p) + "_People_Data.zip"


def banquet_name_of(db, event_id: int) -> str | None:
    """The banquet hosting the event, if the database has banquets yet
    (they are being added separately); None otherwise."""
    try:
        cols = db.execute(
            """SELECT table_name, column_name FROM information_schema.columns
               WHERE table_schema = current_schema() AND
                     ((table_name = 'events' AND column_name = 'banquet_id') OR
                      (table_name = 'banquets' AND column_name IN ('id', 'banquet_id', 'name')))""",
            fetch="all") or []
        have = {(t, c) for t, c in cols}
        if ("events", "banquet_id") not in have or ("banquets", "name") not in have:
            return None
        key = "banquet_id" if ("banquets", "banquet_id") in have else "id"
        row = db.execute(f"SELECT b.name FROM events e JOIN banquets b ON b.{key} = e.banquet_id WHERE e.id = %s",
                         (event_id,), fetch="one")
        return (row[0] or None) if row else None
    except Exception:
        log.debug("banquet lookup failed", exc_info=True)
        return None


@dataclass
class Guest:
    person_id: str
    first_seen: float | None
    last_seen: float | None
    status: str = "unknown"
    entries: int = 0
    exits: int = 0
    first_zone: str = ""
    entered_at: float | None = None
    deleted: bool = False
    zones_seen: list[str] = field(default_factory=list)  # zones from sightings, in visit order


@dataclass
class Photo:
    person_id: str
    zone: str
    path: Path
    captured_at: float | None
    camera: str = ""


@dataclass
class ExportResult:
    guests: int
    photos: int
    skipped: list[str]


def _iso(t: float | None, tz=timezone.utc) -> str | None:
    return datetime.fromtimestamp(float(t), tz=tz).isoformat(timespec="seconds") if t is not None else None


def write_people_zip(out: Path, *, event_slug: str, event_name: str, banquet_name: str | None,
                     guests: list[Guest], photos: list[Photo], people_root: Path, tz=timezone.utc) -> ExportResult:
    """Write the ZIP. Pure (no database): guests and photos are already the
    event's own rows. A photo is skipped (and reported) when its file is
    missing, unreadable or not inside its guest's folder under people_root."""
    root = people_root.resolve()
    by_guest: dict[str, list[Photo]] = {}
    for p in photos:
        by_guest.setdefault(p.person_id, []).append(p)
    skipped: list[str] = []
    total_photos = 0
    rows = []
    made = datetime.now(timezone.utc)
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as z:
        def text(arc: str, data: str, bom: bool = False):
            z.writestr(arc, (("﻿" if bom else "") + data).encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)

        for g in guests:
            if not PERSON_ID_RE.match(g.person_id):
                continue
            folder = f"People/{g.person_id}"
            zones: dict[str, list[dict]] = {}
            if not g.deleted:
                base = (root / g.person_id).resolve()
                for ph in sorted(by_guest.get(g.person_id, []), key=lambda p: (p.captured_at or 0, p.path.name)):
                    label = f"{g.person_id}/{ph.path.name}"
                    try:
                        src = ph.path.resolve()
                        if not src.is_relative_to(base) or not src.is_file():
                            skipped.append(f"{label}: file not found")
                            continue
                        key = zone_key(ph.zone)
                        n = len(zones.get(key, [])) + 1
                        arc = f"{folder}/{key}/photo_{n:03d}.jpg"
                        z.write(src, arc)  # copied in chunks, as is
                    except OSError as e:
                        skipped.append(f"{label}: could not be read ({e.__class__.__name__})")
                        continue
                    zones.setdefault(key, []).append({"file": f"{key}/photo_{n:03d}.jpg", "camera": ph.camera,
                                       "captured_at": _iso(ph.captured_at), "captured_at_local": _iso(ph.captured_at, tz)})
                    total_photos += 1
            visited = list(dict.fromkeys([zone_key(z) for z in g.zones_seen if z] + list(zones)))
            info = {
                "guest_id": g.person_id,
                "guest_code": display_code(g.person_id),
                "event_id": event_slug,
                "event_name": event_name,
                "banquet_name": banquet_name,
                "first_seen": _iso(g.first_seen), "first_seen_local": _iso(g.first_seen, tz),
                "last_seen": _iso(g.last_seen), "last_seen_local": _iso(g.last_seen, tz),
                "entered_at": _iso(g.entered_at), "entered_at_local": _iso(g.entered_at, tz),
                "first_zone": zone_key(g.first_zone) if g.first_zone else None,
                "zones_detected": visited,
                "status": g.status, "entries": g.entries, "exits": g.exits,
                "photo_count": sum(len(v) for v in zones.values()),
                "photos": zones,
                "profile_deleted": g.deleted,
            }
            if not g.deleted:
                text(f"{folder}/guest_info.json", json.dumps(info, indent=2, ensure_ascii=False) + "\n")
            rows.append([g.person_id, display_code(g.person_id), info["first_seen_local"] or "", info["last_seen_local"] or "",
                         info["entered_at_local"] or "", " | ".join(visited), info["photo_count"], g.status, g.entries,
                         g.exits, "yes" if g.deleted else "no"])
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["guest_id", "guest_code", "first_seen", "last_seen", "entered_at", "zones_visited", "photos",
                    "status", "entries", "exits", "profile_deleted"])
        w.writerows(rows)
        text("People/guest_list.csv", buf.getvalue(), bom=True)  # opens cleanly in Excel
        report = [
            f"People data of '{event_name}' (Event ID {event_slug})" + (f", {banquet_name}" if banquet_name else ""),
            f"Exported {_iso(made.timestamp(), tz)}",
            f"Guests: {len(rows)}   Photos: {total_photos}   Skipped photos: {len(skipped)}",
            "Times in guest_list.csv are venue time; guest_info.json has UTC and venue time.",
            "Anonymous guest IDs only: no names, contact details or face data.",
            "Guests whose profile was deleted are listed in guest_list.csv without a folder.",
        ]
        if skipped:
            report += ["", "Skipped photos (missing or unreadable when exported):"] + [f"  {s}" for s in skipped]
        text("People/export_report.txt", "\n".join(report) + "\n")
    return ExportResult(len(rows), total_photos, skipped)


def cleanup_exports(now: float | None = None, max_age: float = EXPIRY_SECONDS) -> None:
    """Remove exports older than max_age (never downloaded, or download cut off)."""
    root = exports_dir()
    if not root.is_dir():
        return
    now = time.time() if now is None else now
    for d in root.iterdir():
        try:
            if d.is_dir() and now - d.stat().st_mtime > max_age:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue


def build_people_export_router(settings, require_login, db_func) -> APIRouter:
    router = APIRouter()
    lock = threading.Lock()  # guards the folder sweep only; exports run side by side

    def event_row(slug: str):
        row = db_func().execute("SELECT id, name, timezone FROM events WHERE slug = %s", (slug,), fetch="one")
        if not row:
            raise HTTPException(status_code=404, detail="no such event")
        return row

    def load(eid: int) -> tuple[list[Guest], list[Photo]]:
        db = db_func()
        cams = {cid: ((loc or name or cid).strip(), role, pos, name or cid) for cid, name, role, loc, pos in (db.execute(
            "SELECT id, name, role, location, position FROM cameras WHERE event_id = %s", (eid,), fetch="all") or [])}

        def zone_of(cid: str, zone: str | None = None) -> str:
            return (zone or (cams.get(cid) or (cid,))[0] or cid).strip()

        people = db.execute(
            """SELECT p.id, extract(epoch from p.first_seen), extract(epoch from p.last_seen), p.status, p.entries, p.exits,
                      p.first_camera, p.profile_deleted_at IS NOT NULL,
                      (SELECT extract(epoch from min(c.at)) FROM crossings c WHERE c.event_id = p.event_id
                         AND c.person_id = p.id AND c.status = 'confirmed' AND c.direction = 'in')
               FROM persons p WHERE p.event_id = %s AND p.merged_into IS NULL ORDER BY p.seq, p.id""",
            (eid,), fetch="all") or []
        seen = db.execute(
            """SELECT person_id, camera_id, zone, min(seen_at) AS t FROM sightings WHERE event_id = %s
               GROUP BY person_id, camera_id, zone ORDER BY t""", (eid,), fetch="all") or []
        zones_seen: dict[str, list[str]] = {}
        for pid, cid, zone, _t in seen:
            zones_seen.setdefault(pid, []).append(zone_of(cid, zone))
        guests = [Guest(person_id=r[0], first_seen=float(r[1]) if r[1] is not None else None,
                        last_seen=float(r[2]) if r[2] is not None else None, status=r[3], entries=r[4], exits=r[5],
                        first_zone=zone_of(r[6]) if r[6] else "", deleted=bool(r[7]),
                        entered_at=float(r[8]) if r[8] is not None else None, zones_seen=zones_seen.get(r[0], []))
                  for r in people]
        rows = db.execute(
            """SELECT ph.person_id, ph.camera_id, ph.zone, ph.path, extract(epoch from COALESCE(ph.captured_at, ph.updated_at))
               FROM photos ph JOIN persons p ON p.event_id = ph.event_id AND p.id = ph.person_id
               WHERE ph.event_id = %s AND p.merged_into IS NULL AND p.profile_deleted_at IS NULL
               ORDER BY COALESCE(ph.captured_at, ph.updated_at), ph.slot""", (eid,), fetch="all") or []
        photos = [Photo(person_id=pid, zone=zone_of(cid, zone), path=Path(path),
                        captured_at=float(t) if t is not None else None, camera=(cams.get(cid) or (0, 0, 0, cid))[3])
                  for pid, cid, zone, path, t in rows]
        return guests, photos

    @router.post("/api/events/{slug}/people-export")
    def prepare(slug: str, _: str = Depends(require_login)):
        eid, name, tzname = event_row(slug)
        with lock:
            cleanup_exports()
        guests, photos = load(eid)
        if not guests:
            raise HTTPException(status_code=404, detail="No people have been recorded in this event yet.")
        banquet = banquet_name_of(db_func(), eid)
        token = secrets.token_hex(16)
        folder = exports_dir() / token
        folder.mkdir(parents=True, exist_ok=False)
        filename = zip_filename(name, banquet, slug)
        started = time.monotonic()
        try:
            res = write_people_zip(folder / "people.zip", event_slug=slug, event_name=name, banquet_name=banquet,
                                   guests=guests, photos=photos,
                                   people_root=EventStorage(events_root(settings), slug).people_dir, tz=venue_tz(tzname))
            (folder / "meta.json").write_text(json.dumps({"slug": slug, "filename": filename}), encoding="utf-8")
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            log.exception("people export of %s failed", slug)
            raise HTTPException(status_code=500, detail="The ZIP could not be prepared. Please try again.") from None
        size = (folder / "people.zip").stat().st_size
        log.info("people export of %s: %d guests, %d photos, %d skipped, %.1f MB in %.1f s", slug, res.guests,
                 res.photos, len(res.skipped), size / 1e6, time.monotonic() - started)
        return {"filename": filename, "guests": res.guests, "photos": res.photos, "skipped": len(res.skipped),
                "bytes": size, "download_url": f"/api/events/{slug}/people-export/{token}"}

    @router.get("/api/events/{slug}/people-export/{token}")
    def download(slug: str, token: str, _: str = Depends(require_login)):
        event_row(slug)
        folder = exports_dir() / token
        if not TOKEN_RE.match(token or "") or not (folder / "people.zip").is_file():
            raise HTTPException(status_code=404, detail="This download has expired. Please prepare it again.")
        try:
            meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise HTTPException(status_code=404, detail="This download has expired. Please prepare it again.") from None
        if meta.get("slug") != slug:  # a link of one event never serves another event's ZIP
            raise HTTPException(status_code=404, detail="no such download for this event")
        return FileResponse(folder / "people.zip", media_type="application/zip", filename=meta["filename"],
                            background=BackgroundTask(shutil.rmtree, folder, True),
                            headers={"Cache-Control": "no-store"})

    return router
