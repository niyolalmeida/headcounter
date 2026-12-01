"""Event workspace API: People profiles, photos, downloads and overview, all
scoped to one event. Every query names the event, so a guest, photo or count
from one event can never show up in another, even when the guest codes are
the same (G-0001 exists in every event; the record underneath is the event's own).

* GET    /api/events/{slug}/overview                      counts, per-zone guests, camera list
* GET    /api/events/{slug}/people                        gallery: search, zone filter, sort, pages
* GET    /api/events/{slug}/people/{id}                   profile: photos by zone, timeline, zone history
* GET    /api/events/{slug}/people/{id}/photos/{file}     one photo (only if it belongs to this event and guest)
* GET    /api/events/{slug}/people/{id}/download          that guest's photos (zip)
* DELETE /api/events/{slug}/people/{id}                   delete the profile (photos + appearance data), totals unchanged
* GET    /api/events/{slug}/photos/download               every People photo of the event (zip)
* GET    /api/events/{slug}/export                        CSVs + photos of the event (zip)
* GET    /api/events/{slug}/unmatched                     seen but not counted: review items, unresolved crossings

No images go over WebSockets: the live feed carries events such as
"photo_captured" with the guest ID and file name, and the page fetches the
photo through these authenticated routes.
"""

from __future__ import annotations

import csv
import io
import logging
import os
import re
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from .storage import PERSON_ID_RE, EventStorage, display_code, events_root

log = logging.getLogger(__name__)

ROLE_ORDER = {"entry": 0, "monitoring": 1, "exit": 2}
PAGE_MAX = 120


def zone_label(role: str | None, zone: str) -> str:
    """Human label above a group of photos."""
    z = (zone or "").strip().upper()
    if role == "entry":
        return "GUEST ENTERED"
    if role == "exit":
        return "GUEST AT EXIT"
    return f"GUEST ENTERED {z}" if z else "GUEST SEEN"


def parse_code(text: str) -> str | None:
    """'G-0012', 'g12', 'GUEST_012', '12' -> '12' (the number, for search)."""
    m = re.fullmatch(r"\s*(?:g(?:uest)?[\s_-]*)?0*([0-9]{1,9})\s*", text or "", re.I)
    return m.group(1) if m else None


def iso(t) -> str | None:
    return datetime.fromtimestamp(float(t), tz=timezone.utc).isoformat() if t is not None else None


def build_event_people_router(settings, require_login, db_func, live_snapshot=None) -> APIRouter:
    router = APIRouter()

    # -- helpers ------------------------------------------------------------------------
    def event_row(slug: str):
        row = db_func().execute("SELECT id, name, status FROM events WHERE slug = %s", (slug,), fetch="one")
        if not row:
            raise HTTPException(status_code=404, detail="no such event")
        return row

    def check_pid(pid: str) -> str:
        if not PERSON_ID_RE.match(pid or ""):
            raise HTTPException(status_code=404, detail="no such guest")
        return pid

    def cameras_of(eid: int) -> dict[str, dict]:
        rows = db_func().execute(
            "SELECT id, name, role, location, position, enabled FROM cameras WHERE event_id = %s ORDER BY position, created_at, id",
            (eid,), fetch="all") or []
        out = {}
        for cid, name, role, location, position, enabled in rows:
            zone = (location or name or cid).strip()
            out[cid] = {"id": cid, "name": name or cid, "role": role, "zone": zone, "position": position,
                        "enabled": enabled, "label": zone_label(role, zone)}
        return out

    def cam_info(cams: dict, cid: str) -> dict:
        return cams.get(cid) or {"id": cid, "name": cid, "role": "monitoring", "zone": cid, "position": 999,
                                 "enabled": False, "label": zone_label("monitoring", cid)}

    def photo_url(slug: str, pid: str, path: str) -> str:
        return f"/api/events/{slug}/people/{pid}/photos/{Path(path).name}"

    # -- overview -----------------------------------------------------------------------
    @router.get("/api/events/{slug}/overview")
    def overview(slug: str, _: str = Depends(require_login)):
        eid, name, status = event_row(slug)
        db = db_func()
        cams = cameras_of(eid)
        r = db.execute(
            """SELECT
                 (SELECT count(*) FROM persons WHERE event_id = %s AND merged_into IS NULL),
                 (SELECT count(*) FROM persons WHERE event_id = %s AND merged_into IS NULL AND status = 'inside'),
                 (SELECT count(*) FROM crossings WHERE event_id = %s AND status = 'confirmed' AND direction = 'in'),
                 (SELECT count(*) FROM crossings WHERE event_id = %s AND status = 'confirmed' AND direction = 'out'),
                 (SELECT count(*) FROM crossings WHERE event_id = %s AND status = 'unresolved'),
                 (SELECT count(*) FROM identity_matches WHERE event_id = %s AND status = 'pending'),
                 (SELECT count(*) FROM sightings WHERE event_id = %s),
                 (SELECT count(*) FROM photos WHERE event_id = %s),
                 (SELECT count(*) FROM persons WHERE event_id = %s AND merged_into IS NULL AND profile_deleted_at IS NOT NULL)""",
            (eid,) * 9, fetch="one")
        per_cam = db.execute(
            "SELECT camera_id, count(DISTINCT person_id), count(*) FROM sightings WHERE event_id = %s GROUP BY camera_id",
            (eid,), fetch="all") or []
        zones: dict[str, dict] = {}
        for cid, guests, obs in per_cam:
            c = cam_info(cams, cid)
            z = zones.setdefault(c["zone"], {"zone": c["zone"], "role": c["role"], "guests": set(), "observations": 0,
                                             "cameras": []})
            z["observations"] += int(obs)
            z["cameras"].append(c["name"])
        # Distinct guests per zone across that zone's cameras.
        for zone_name, z in zones.items():
            ids = [cid for cid, c in cams.items() if c["zone"] == zone_name] or [zone_name]
            n = db.execute("SELECT count(DISTINCT person_id) FROM sightings WHERE event_id = %s AND camera_id = ANY(%s)",
                           (eid, ids), fetch="one")[0]
            z["guests"] = int(n)
        zone_list = sorted(zones.values(), key=lambda z: (ROLE_ORDER.get(z["role"], 1), z["zone"]))
        live = {}
        if live_snapshot is not None:
            try:
                live = live_snapshot(slug) or {}
            except Exception:  # noqa: BLE001
                live = {}
        return {
            "event": slug, "name": name, "status": status,
            # Database counts (the source of truth). The live numbers from the
            # processor are included separately; the page prefers them while
            # the event is running, because they update every second.
            "unique_guests": int(r[0]), "inside": int(r[1]), "entries": int(r[2]), "exits": int(r[3]),
            "unresolved_crossings": int(r[4]), "pending_review": int(r[5]), "zone_observations": int(r[6]),
            "photos": int(r[7]), "profiles_deleted": int(r[8]),
            "raw_detections": live.get("total_detections"),
            "live": {k: live.get(k) for k in ("inside", "total_in", "total_out", "unique_guests", "total_detections",
                                              "pending_review", "unresolved_crossings", "updated_at", "source")},
            "zones": zone_list,
            "cameras": sorted(cams.values(), key=lambda c: (c["position"], c["id"])),
            "demographics": None,  # men / women / children are not classified by this system
        }

    # -- people gallery -----------------------------------------------------------------
    @router.get("/api/events/{slug}/people")
    def list_people(slug: str, q: str = Query(default=""), zone: str = Query(default=""),
                    sort: str = Query(default="entry"), order: str = Query(default="asc"),
                    limit: int = Query(default=48, ge=1, le=PAGE_MAX), offset: int = Query(default=0, ge=0),
                    _: str = Depends(require_login)):
        eid, _name, _status = event_row(slug)
        db = db_func()
        cams = cameras_of(eid)
        where = ["p.event_id = %s", "p.merged_into IS NULL", "p.profile_deleted_at IS NULL"]
        params: list = [eid]
        if q.strip():
            num = parse_code(q)
            if num is None:
                return {"event": slug, "total": 0, "offset": offset, "limit": limit, "people": [], "zones": []}
            where.append("p.seq::text LIKE %s")
            params.append(num + "%")
        if zone.strip():
            ids = [cid for cid, c in cams.items() if c["zone"].lower() == zone.strip().lower()]
            where.append("""(EXISTS (SELECT 1 FROM sightings s WHERE s.event_id = p.event_id AND s.person_id = p.id AND s.camera_id = ANY(%s))
                          OR EXISTS (SELECT 1 FROM photos ph WHERE ph.event_id = p.event_id AND ph.person_id = p.id
                                     AND (ph.camera_id = ANY(%s) OR lower(ph.zone) = lower(%s))))""")
            params += [ids, ids, zone.strip()]
        sort_col = {"entry": 8, "last": 4, "code": 2}.get(sort, 8)  # columns of the query below
        direction = "DESC" if order == "desc" else "ASC"
        w = " AND ".join(where)
        total = db.execute(f"SELECT count(*) FROM persons p WHERE {w}", params, fetch="one")[0]
        rows = db.execute(
            f"""SELECT * FROM (
                  SELECT p.id, p.seq, extract(epoch from p.first_seen), extract(epoch from p.last_seen), p.status,
                         p.entries, p.exits,
                         COALESCE((SELECT extract(epoch from min(c.at)) FROM crossings c WHERE c.event_id = p.event_id
                                   AND c.person_id = p.id AND c.status = 'confirmed' AND c.direction = 'in'),
                                  extract(epoch from p.first_seen)) AS entry_at,
                         (SELECT min(c.at) IS NOT NULL FROM crossings c WHERE c.event_id = p.event_id AND c.person_id = p.id
                                   AND c.status = 'confirmed' AND c.direction = 'in'),
                         (SELECT ph.path FROM photos ph LEFT JOIN cameras cm ON cm.event_id = ph.event_id AND cm.id = ph.camera_id
                          WHERE ph.event_id = p.event_id AND ph.person_id = p.id
                          ORDER BY (cm.role = 'entry') DESC NULLS LAST, ph.captured_at ASC NULLS LAST, ph.score DESC LIMIT 1),
                         (SELECT count(*) FROM photos ph WHERE ph.event_id = p.event_id AND ph.person_id = p.id),
                         COALESCE((SELECT array_agg(DISTINCT x.c) FROM (
                             SELECT camera_id AS c FROM sightings s WHERE s.event_id = p.event_id AND s.person_id = p.id
                             UNION SELECT camera_id FROM photos ph WHERE ph.event_id = p.event_id AND ph.person_id = p.id
                             UNION SELECT p.first_camera) x), ARRAY[]::text[])
                  FROM persons p WHERE {w}) t
                ORDER BY {sort_col} {direction}, 2 ASC
                LIMIT %s OFFSET %s""",
            params + [limit, offset], fetch="all") or []
        people = []
        for r in rows:
            zs = sorted({cam_info(cams, c)["zone"] for c in (r[11] or [])},
                        key=lambda z: min((ROLE_ORDER.get(c["role"], 1), c["position"]) for c in cams.values() if c["zone"] == z)
                        if any(c["zone"] == z for c in cams.values()) else (3, 0))
            people.append({
                "person_id": r[0], "code": display_code(r[0]), "number": r[1],
                "first_seen": float(r[2]), "last_seen": float(r[3]), "status": r[4], "entries": r[5], "exits": r[6],
                "entry_at": float(r[7]) if r[7] is not None else None, "entered": bool(r[8]),
                "photo": photo_url(slug, r[0], r[9]) if r[9] else None, "photo_count": int(r[10]), "zones": zs,
            })
        zones = sorted({c["zone"] for c in cams.values()},
                       key=lambda z: min((ROLE_ORDER.get(c["role"], 1), c["position"]) for c in cams.values() if c["zone"] == z))
        return {"event": slug, "total": int(total), "offset": offset, "limit": limit, "people": people, "zones": zones}

    # -- profile ------------------------------------------------------------------------
    @router.get("/api/events/{slug}/people/{pid}")
    def profile(slug: str, pid: str, _: str = Depends(require_login)):
        check_pid(pid)
        eid, _name, _status = event_row(slug)
        db = db_func()
        row = db.execute(
            """SELECT id, seq, extract(epoch from first_seen), extract(epoch from last_seen), status, entries, exits,
                      first_camera, merged_into, profile_deleted_at
               FROM persons WHERE event_id = %s AND id = %s""", (eid, pid), fetch="one")
        if not row:
            raise HTTPException(status_code=404, detail="no such guest in this event")
        if row[8]:
            raise HTTPException(status_code=404, detail=f"{display_code(pid)} was merged into {display_code(row[8])}")
        if row[9]:
            raise HTTPException(status_code=404, detail=f"the profile of {display_code(pid)} was deleted")
        cams = cameras_of(eid)
        photos = db.execute(
            """SELECT camera_id, slot, path, zone, extract(epoch from COALESCE(captured_at, updated_at)), width, height, score
               FROM photos WHERE event_id = %s AND person_id = %s ORDER BY COALESCE(captured_at, updated_at), slot""",
            (eid, pid), fetch="all") or []
        seen = db.execute(
            """SELECT camera_id, extract(epoch from min(seen_at)), extract(epoch from max(seen_at)), count(*)
               FROM sightings WHERE event_id = %s AND person_id = %s GROUP BY camera_id""", (eid, pid), fetch="all") or []
        crossings = db.execute(
            """SELECT camera_id, direction, extract(epoch from at) FROM crossings
               WHERE event_id = %s AND person_id = %s AND status = 'confirmed' ORDER BY at""", (eid, pid), fetch="all") or []
        activity = db.execute(
            """SELECT extract(epoch from at), type, camera_id, message FROM detection_events
               WHERE event_id = %s AND person_id = %s
                 AND type IN ('guest_new', 'guest_matched', 'entry_confirmed', 'exit_confirmed', 'photo_captured', 'zone_entered')
               ORDER BY at LIMIT 400""", (eid, pid), fetch="all") or []

        groups: dict[str, dict] = {}

        def group_for(cid: str, zone: str | None):
            c = cam_info(cams, cid)
            z = (zone or c["zone"]).strip()
            g = groups.get(z)
            if g is None:
                g = groups[z] = {"zone": z, "role": c["role"], "label": zone_label(c["role"], z), "cameras": [],
                                 "first_seen": None, "last_seen": None, "sightings": 0, "photos": [],
                                 "_order": (ROLE_ORDER.get(c["role"], 1), c["position"])}
            if c["name"] not in g["cameras"]:
                g["cameras"].append(c["name"])
            return g

        for cid, slot, path, zone, at, w, h, score in photos:
            if not Path(path).is_file():
                continue
            g = group_for(cid, zone)
            g["photos"].append({"file": Path(path).name, "url": photo_url(slug, pid, path), "captured_at": float(at),
                                "width": w, "height": h, "camera": cam_info(cams, cid)["name"]})
        for cid, first, last, n in seen:
            g = group_for(cid, None)
            g["first_seen"] = min(x for x in (g["first_seen"], float(first)) if x is not None)
            g["last_seen"] = max(x for x in (g["last_seen"], float(last)) if x is not None)
            g["sightings"] += int(n)
        for g in groups.values():
            times = [p["captured_at"] for p in g["photos"]]
            if times:
                g["first_seen"] = min([t for t in (g["first_seen"],) if t is not None] + times)
                g["last_seen"] = max([t for t in (g["last_seen"],) if t is not None] + times)
        entry_at = next((float(t) for cid, d, t in crossings if d == "in"), None)
        ordered = sorted(groups.values(), key=lambda g: (g["_order"], g["first_seen"] or 0))
        for g in ordered:
            g.pop("_order", None)

        timeline = []
        for at, type_, cid, msg in activity:
            c = cam_info(cams, cid)
            text = {"guest_new": f"Registered at {c['zone']}", "guest_matched": f"Matched at {c['zone']}",
                    "entry_confirmed": "Entry confirmed", "exit_confirmed": "Exit confirmed",
                    "photo_captured": f"Photo captured at {c['zone']}",
                    "zone_entered": f"Entered zone {msg.split(': ', 1)[-1]}"}.get(type_, msg)
            timeline.append({"at": float(at), "type": type_, "camera": c["name"], "zone": c["zone"], "text": text})
        if not activity:  # older events: build the timeline from crossings and sightings
            for cid, d, t in crossings:
                timeline.append({"at": float(t), "type": "entry_confirmed" if d == "in" else "exit_confirmed",
                                 "camera": cam_info(cams, cid)["name"], "zone": cam_info(cams, cid)["zone"],
                                 "text": "Entry confirmed" if d == "in" else "Exit confirmed"})
            for g in ordered:
                if g["first_seen"]:
                    timeline.append({"at": g["first_seen"], "type": "zone_first_seen", "camera": ", ".join(g["cameras"]),
                                     "zone": g["zone"], "text": f"First seen at {g['zone']}"})
            timeline.sort(key=lambda e: e["at"])
        return {
            "event": slug, "person_id": pid, "code": display_code(pid), "number": row[1],
            "first_seen": float(row[2]), "last_seen": float(row[3]), "status": row[4], "entries": row[5], "exits": row[6],
            "entry_at": entry_at, "first_zone": cam_info(cams, row[7])["zone"],
            "total_photos": sum(len(g["photos"]) for g in ordered),
            "zones": ordered,
            "attendance": [{"direction": d, "camera": cam_info(cams, c)["name"], "at": float(t)} for c, d, t in crossings],
            "timeline": timeline,
        }

    def person_photo_paths(eid: int, slug: str, pid: str) -> list[Path]:
        store = EventStorage(events_root(settings), slug)
        base = store.person_dir(pid).resolve()
        rows = db_func().execute(
            "SELECT path FROM photos WHERE event_id = %s AND person_id = %s ORDER BY COALESCE(captured_at, updated_at), slot",
            (eid, pid), fetch="all") or []
        out = []
        for (path,) in rows:
            p = Path(path)
            try:
                if p.is_file() and p.resolve().is_relative_to(base):
                    out.append(p)
            except OSError:
                continue
        return out

    @router.get("/api/events/{slug}/people/{pid}/photos/{name}")
    def photo(slug: str, pid: str, name: str, _: str = Depends(require_login)):
        check_pid(pid)
        eid, _n, _s = event_row(slug)
        if "/" in name or "\\" in name or name.startswith(".") or not name.lower().endswith(".jpg"):
            raise HTTPException(status_code=404)
        for p in person_photo_paths(eid, slug, pid):
            if p.name == name:
                return FileResponse(p, media_type="image/jpeg",
                                    headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})
        raise HTTPException(status_code=404)

    def zip_response(entries: list[tuple[str, Path | bytes]], filename: str) -> FileResponse:
        fd, tmp = tempfile.mkstemp(prefix="headcounter-", suffix=".zip")
        os.close(fd)
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as z:
            for arc, src in entries:
                if isinstance(src, bytes):
                    z.writestr(arc, src, compress_type=zipfile.ZIP_DEFLATED)
                else:
                    z.write(src, arc)
        return FileResponse(tmp, media_type="application/zip", filename=filename,
                            background=BackgroundTask(lambda: os.path.exists(tmp) and os.unlink(tmp)),
                            headers={"Cache-Control": "no-store"})

    @router.get("/api/events/{slug}/people/{pid}/download")
    def download_person(slug: str, pid: str, _: str = Depends(require_login)):
        check_pid(pid)
        eid, _n, _s = event_row(slug)
        if not db_func().execute("SELECT 1 FROM persons WHERE event_id = %s AND id = %s AND merged_into IS NULL",
                                 (eid, pid), fetch="one"):
            raise HTTPException(status_code=404, detail="no such guest in this event")
        code = display_code(pid)
        files = person_photo_paths(eid, slug, pid)
        if not files:
            raise HTTPException(status_code=404, detail=f"{code} has no photos yet")
        return zip_response([(f"{code}/{p.name}", p) for p in files], f"{slug}-{code}-photos.zip")

    def event_photo_entries(eid: int, slug: str) -> list[tuple[str, Path]]:
        rows = db_func().execute(
            """SELECT ph.person_id, ph.path FROM photos ph JOIN persons p ON p.event_id = ph.event_id AND p.id = ph.person_id
               WHERE ph.event_id = %s AND p.merged_into IS NULL AND p.profile_deleted_at IS NULL
               ORDER BY p.seq, COALESCE(ph.captured_at, ph.updated_at), ph.slot""", (eid,), fetch="all") or []
        root = EventStorage(events_root(settings), slug).people_dir.resolve()
        out = []
        for pid, path in rows:
            p = Path(path)
            try:
                if p.is_file() and p.resolve().is_relative_to(root):
                    out.append((f"People/{display_code(pid)}/{p.name}", p))
            except OSError:
                continue
        return out

    @router.get("/api/events/{slug}/photos/download")
    def download_event_photos(slug: str, _: str = Depends(require_login)):
        eid, _n, _s = event_row(slug)
        entries = event_photo_entries(eid, slug)
        if not entries:
            raise HTTPException(status_code=404, detail="this event has no guest photos yet")
        return zip_response(entries, f"{slug}-people-photos.zip")

    @router.get("/api/events/{slug}/export")
    def export_event(slug: str, photos: bool = Query(default=True), _: str = Depends(require_login)):
        eid, name, status = event_row(slug)
        db = db_func()
        cams = cameras_of(eid)

        def table(header, rows) -> bytes:
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(header)
            w.writerows(rows)
            return buf.getvalue().encode("utf-8-sig")  # opens cleanly in Excel

        people = db.execute(
            """SELECT p.id, extract(epoch from p.first_seen), extract(epoch from p.last_seen), p.status, p.entries, p.exits,
                      (SELECT count(*) FROM photos ph WHERE ph.event_id = p.event_id AND ph.person_id = p.id),
                      p.profile_deleted_at IS NOT NULL
               FROM persons p WHERE p.event_id = %s AND p.merged_into IS NULL ORDER BY p.seq""", (eid,), fetch="all") or []
        crossings = db.execute(
            """SELECT extract(epoch from at), camera_id, direction, person_id, status FROM crossings
               WHERE event_id = %s ORDER BY at""", (eid,), fetch="all") or []
        cams_rows = [(c["name"], c["zone"], c["role"], "yes" if c["enabled"] else "no") for c in cams.values()]
        entries: list = [
            ("people.csv", table(["guest_code", "guest_id", "first_seen_utc", "last_seen_utc", "status", "entries", "exits",
                                  "photos", "profile_deleted"],
                                 [(display_code(r[0]), r[0], iso(r[1]), iso(r[2]), r[3], r[4], r[5], r[6],
                                   "yes" if r[7] else "no") for r in people])),
            ("crossings.csv", table(["time_utc", "camera", "direction", "guest_code", "status"],
                                    [(iso(r[0]), cam_info(cams, r[1])["name"], "entry" if r[2] == "in" else "exit",
                                      display_code(r[3]) if r[3] else "", r[4]) for r in crossings])),
            ("cameras.csv", table(["camera", "zone", "role", "enabled"], cams_rows)),
            ("README.txt", (f"Headcounter export of '{name}' ({slug}), {datetime.now(timezone.utc).isoformat()}.\n"
                            "Anonymous guest codes only: no names, contact details or face data.\n"
                            "Entries and exits count confirmed guests only. Times are UTC.\n").encode("utf-8")),
        ]
        if photos:
            entries += event_photo_entries(eid, slug)
        return zip_response(entries, f"{slug}-export.zip")

    # -- delete a profile ----------------------------------------------------------------
    @router.delete("/api/events/{slug}/people/{pid}")
    def delete_profile(slug: str, pid: str, data: dict = Body(default={}), _: str = Depends(require_login)):
        """Delete a guest's photos and appearance data (e.g. on request).
        The anonymous record stays, so entries, exits and the unique guest
        count of the event don't change. Only this event is touched."""
        check_pid(pid)
        eid, _n, _s = event_row(slug)
        code = display_code(pid)
        if (data or {}).get("confirm") not in (code, pid):
            raise HTTPException(status_code=400, detail=f"type {code} to confirm")
        db = db_func()
        found = db.execute(
            "SELECT 1 FROM persons WHERE event_id = %s AND id = %s AND merged_into IS NULL AND profile_deleted_at IS NULL",
            (eid, pid), fetch="one")
        if not found:
            raise HTTPException(status_code=404, detail="no such guest in this event")
        with db._lock:
            with db.transaction():
                with db._conn.cursor() as cur:
                    cur.execute("DELETE FROM photos WHERE event_id = %s AND person_id = %s", (eid, pid))
                    cur.execute("DELETE FROM embeddings WHERE event_id = %s AND person_id = %s", (eid, pid))
                    cur.execute("UPDATE persons SET profile_deleted_at = now() WHERE event_id = %s AND id = %s", (eid, pid))
        EventStorage(events_root(settings), slug).remove_person(pid)
        log.info("profile %s (%s) deleted in event %s; counts unchanged", code, pid, slug)
        return {"ok": True, "code": code}

    # -- not counted -------------------------------------------------------------------------
    @router.get("/api/events/{slug}/unmatched")
    def unmatched(slug: str, _: str = Depends(require_login)):
        eid, _n, _s = event_row(slug)
        db = db_func()
        cams = cameras_of(eid)
        reviews = db.execute(
            """SELECT id, camera_id, track_id, candidate_person, similarity, extract(epoch from created_at), photo_path
               FROM identity_matches WHERE event_id = %s AND status = 'pending' ORDER BY id DESC LIMIT 200""",
            (eid,), fetch="all") or []
        unresolved = db.execute(
            """SELECT camera_id, direction, extract(epoch from at) FROM crossings
               WHERE event_id = %s AND status = 'unresolved' ORDER BY at DESC LIMIT 200""", (eid,), fetch="all") or []
        return {
            "review": [{"id": r[0], "camera": cam_info(cams, r[1])["name"], "zone": cam_info(cams, r[1])["zone"],
                        "track_id": r[2], "candidate": r[3], "candidate_code": display_code(r[3]) if r[3] else None,
                        "similarity": r[4], "at": float(r[5]),
                        "photo": f"/api/review/{r[0]}/photo?event={slug}" if r[6] and Path(r[6]).is_file() else None}
                       for r in reviews],
            "unresolved_crossings": [{"camera": cam_info(cams, c)["name"], "direction": d, "at": float(t)}
                                     for c, d, t in unresolved],
        }

    return router
