"""People page: one folder per confirmed guest, read from the real folders
on disk and the database, plus the review queue for uncertain matches.

* GET    /api/people                        folders (search, sort), totals
* GET    /api/people/{id}                   one folder: details, photos, files
* GET    /api/people/{id}/files/{name}      a file in that folder (photo, metadata.json)
* DELETE /api/people/{id}/files/{name}      remove one photo
* POST   /api/people/{id}/merge             {"into": "000003"}: same person, fold together
* DELETE /api/people/{id}                   remove a person (not a real guest)
* GET    /api/review                        uncertain matches waiting for a decision
* GET    /api/review/{n}/photo
* POST   /api/review/{n}                    {"action": "same", "person_id": ...} | {"action": "new"} | {"action": "dismiss"}

The camera processor picks up merges, deletions and review decisions
within a few seconds (it re-reads the database), so counts stay correct.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import FileResponse

from .config import Settings
from .identity import parse_person_id
from .storage import PERSON_ID_RE, EventStorage, events_root

log = logging.getLogger(__name__)

SORTS = {
    "id": "p.seq",
    "first": "p.first_seen",
    "last": "p.last_seen",
}


def build_people_router(settings: Settings, require_login, db_func, event_id_func, default_event=None) -> APIRouter:
    default_event = default_event or (lambda: settings.event_slug)
    router = APIRouter()

    def ctx(event: str | None):
        slug = event or default_event()
        eid = event_id_func(slug)
        return slug, eid, EventStorage(events_root(settings), slug)

    def check_pid(pid: str) -> str:
        if not PERSON_ID_RE.match(pid):
            raise HTTPException(status_code=404, detail="no such person")
        return pid

    def photo_url(slug: str, pid: str, path: str) -> str:
        return f"/api/people/{pid}/files/{Path(path).name}?event={slug}"

    def event_name(slug: str) -> str:
        row = db_func().execute("SELECT name FROM events WHERE slug = %s", (slug,), fetch="one")
        return row[0] if row else slug

    def refresh_metadata(slug: str, eid: int, store: EventStorage, pids: list[str]) -> None:
        from .db import person_details
        from .pipeline import metadata_document

        for pid, info in person_details(db_func(), eid, pids).items():
            try:
                store.ensure_person(pid)
                store.write_metadata(pid, metadata_document(info, slug, event_name(slug)))
            except OSError as exc:
                log.warning("metadata for %s not written: %s", pid, exc)

    def recount(eid: int, pid: str) -> None:
        """Entries/exits/status of a person from their confirmed crossings."""
        db_func().execute(
            """UPDATE persons p SET
                 entries = (SELECT count(*) FROM crossings c WHERE c.event_id = p.event_id AND c.person_id = p.id
                            AND c.status = 'confirmed' AND c.direction = 'in'),
                 exits = (SELECT count(*) FROM crossings c WHERE c.event_id = p.event_id AND c.person_id = p.id
                          AND c.status = 'confirmed' AND c.direction = 'out'),
                 status = COALESCE((SELECT CASE c.direction WHEN 'in' THEN 'inside' ELSE 'exited' END FROM crossings c
                                    WHERE c.event_id = p.event_id AND c.person_id = p.id AND c.status = 'confirmed'
                                    ORDER BY c.at DESC LIMIT 1), p.status)
               WHERE p.event_id = %s AND p.id = %s""",
            (eid, pid),
        )

    # -- folders -----------------------------------------------------------------------
    @router.get("/api/people")
    def list_people(
        event: str = Query(default=None),
        q: str = Query(default=""),
        sort: str = Query(default="id"),
        order: str = Query(default="asc"),
        _: str = Depends(require_login),
    ):
        slug, eid, store = ctx(event)
        base = {"event": slug, "folder": "People", "total": 0, "people": [], "pending_review": 0}
        if eid is None:
            return base
        col = SORTS.get(sort, "p.seq")
        direction = "DESC" if order == "desc" else "ASC"
        params: list = [eid]
        where = "p.event_id = %s AND p.merged_into IS NULL"
        q = q.strip()
        if q:
            pid = parse_person_id(q)
            if pid is None:
                return base
            q = pid.split("_", 1)[1].lstrip("0")
            where += " AND p.seq::text LIKE %s"
            params.append(q + "%")
        rows = db_func().execute(
            f"""SELECT p.id, extract(epoch from p.first_seen), extract(epoch from p.last_seen), p.status, p.entries, p.exits,
                       (SELECT count(*) FROM photos ph WHERE ph.event_id = p.event_id AND ph.person_id = p.id),
                       (SELECT ph.path FROM photos ph WHERE ph.event_id = p.event_id AND ph.person_id = p.id
                        ORDER BY ph.score DESC LIMIT 1)
                FROM persons p WHERE {where} ORDER BY {col} {direction}, p.seq LIMIT 5000""",
            params,
            fetch="all",
        )
        total = db_func().execute(
            "SELECT count(*) FROM persons WHERE event_id = %s AND merged_into IS NULL", (eid,), fetch="one"
        )[0]
        pending = db_func().execute(
            "SELECT count(*) FROM identity_matches WHERE event_id = %s AND status = 'pending'", (eid,), fetch="one"
        )[0]
        base.update(total=total, pending_review=pending, people=[
            {
                "person_id": r[0], "first_seen": float(r[1]), "last_seen": float(r[2]), "status": r[3],
                "entries": r[4], "exits": r[5], "photo_count": r[6],
                "thumbnail": photo_url(slug, r[0], r[7]) if r[7] else None,
            }
            for r in rows
        ])
        return base

    @router.get("/api/people/{pid}")
    def get_person(pid: str, event: str = Query(default=None), _: str = Depends(require_login)):
        check_pid(pid)
        slug, eid, store = ctx(event)
        from .db import person_details

        info = person_details(db_func(), eid, [pid]).get(pid) if eid is not None else None
        if info is None:
            merged = db_func().execute(
                "SELECT merged_into FROM persons WHERE event_id = %s AND id = %s", (eid, pid), fetch="one"
            ) if eid is not None else None
            if merged and merged[0]:
                raise HTTPException(status_code=404, detail=f"{pid} was merged into {merged[0]}")
            raise HTTPException(status_code=404, detail="no such person")
        names = {Path(p["path"]).name: p for p in info["photos"]}
        info["folder"] = f"People/{pid}"  # relative: no paths of this computer in responses
        info["files"] = [
            {**f, "url": f"/api/people/{pid}/files/{f['name']}?event={slug}",
             "camera": names[f["name"]]["camera"] if f["name"] in names else None}
            for f in store.list_files(pid)
        ]
        info["photos"] = [
            {"camera": p["camera"], "file": Path(p["path"]).name, "url": photo_url(slug, pid, p["path"]),
             "width": p.get("width"), "height": p.get("height"), "score": p.get("score"), "updated_at": p.get("updated_at")}
            for p in info["photos"] if Path(p["path"]).is_file()
        ]
        info.pop("first_camera", None)
        return info

    @router.get("/api/people/{pid}/files/{name}")
    def get_file(pid: str, name: str, event: str = Query(default=None), _: str = Depends(require_login)):
        check_pid(pid)
        store = EventStorage(events_root(settings), event or default_event())
        path = store.file_path(pid, name)
        if path is None or path.suffix.lower() not in (".jpg", ".json"):
            raise HTTPException(status_code=404)
        media = "image/jpeg" if path.suffix.lower() == ".jpg" else "application/json"
        return FileResponse(path, media_type=media, headers={"Cache-Control": "no-store"})

    @router.delete("/api/people/{pid}/files/{name}")
    def delete_photo(pid: str, name: str, event: str = Query(default=None), _: str = Depends(require_login)):
        check_pid(pid)
        slug, eid, store = ctx(event)
        path = store.file_path(pid, name)
        if path is None or path.suffix.lower() != ".jpg" or eid is None:
            raise HTTPException(status_code=404)
        db_func().execute("DELETE FROM photos WHERE event_id = %s AND person_id = %s AND path = %s", (eid, pid, str(path)))
        path.unlink(missing_ok=True)
        refresh_metadata(slug, eid, store, [pid])
        return {"ok": True}

    @router.delete("/api/people/{pid}")
    def delete_person(pid: str, event: str = Query(default=None), _: str = Depends(require_login)):
        check_pid(pid)
        slug, eid, store = ctx(event)
        db = db_func()
        exists = db.execute("SELECT 1 FROM persons WHERE event_id = %s AND id = %s AND merged_into IS NULL", (eid, pid), fetch="one") if eid else None
        if not exists:
            raise HTTPException(status_code=404, detail="no such person")
        with db._lock:
            with db.transaction():
                with db._conn.cursor() as cur:
                    cur.execute("UPDATE crossings SET person_id = NULL, status = 'unresolved' WHERE event_id = %s AND person_id = %s", (eid, pid))
                    cur.execute("UPDATE camera_tracks SET person_id = NULL, status = 'dismissed' WHERE event_id = %s AND person_id = %s", (eid, pid))
                    # Embeddings, sightings and photo rows go with the person (ON DELETE CASCADE).
                    cur.execute("DELETE FROM persons WHERE event_id = %s AND merged_into = %s", (eid, pid))
                    cur.execute("DELETE FROM persons WHERE event_id = %s AND id = %s", (eid, pid))
        store.remove_person(pid)
        log.info("person %s deleted from event %s on the People page", pid, slug)
        return {"ok": True}

    @router.post("/api/people/{pid}/merge")
    def merge(pid: str, data: dict = Body(...), event: str = Query(default=None), _: str = Depends(require_login)):
        """`pid` is the same guest as data["into"]: keep the lower number."""
        check_pid(pid)
        other = check_pid(parse_person_id(data.get("into")) or "")
        if other == pid:
            raise HTTPException(status_code=400, detail="choose a different person")
        slug, eid, store = ctx(event)
        db = db_func()
        found = db.execute(
            "SELECT id FROM persons WHERE event_id = %s AND id = ANY(%s) AND merged_into IS NULL", (eid, [pid, other]), fetch="all"
        ) if eid else []
        if len(found) != 2:
            raise HTTPException(status_code=404, detail="both people must exist")
        source, target = max(pid, other), min(pid, other)
        photos = db.execute(
            "SELECT person_id, camera_id, slot, path, score, width, height FROM photos WHERE event_id = %s AND person_id = ANY(%s)",
            (eid, [source, target]), fetch="all",
        )
        from .db import merge_persons

        merge_persons(db, eid, source, target)
        # Per camera, keep the best snapshots of both folders (up to the usual number).
        keep_n = max(1, settings.photos_per_camera)
        by_cam: dict[str, list] = {}
        for row in photos:
            by_cam.setdefault(row[1], []).append(row)
        for cam, rows in by_cam.items():
            rows.sort(key=lambda r: (-float(r[4]), r[0] != target))
            kept, dropped = rows[:keep_n], rows[keep_n:]
            target_slots = {r[2] for r in kept if r[0] == target}
            free = (i for i in range(1, keep_n + len(rows) + 1) if i not in target_slots)
            for person, _, slot, path, score, width, height in dropped:
                if person == target:
                    db.execute("DELETE FROM photos WHERE event_id = %s AND person_id = %s AND camera_id = %s AND slot = %s",
                               (eid, target, cam, slot))
                    Path(path).unlink(missing_ok=True)
            for person, _, slot, path, score, width, height in kept:
                if person != source or not Path(path).is_file():
                    continue
                new_slot = next(free)
                dest = store.move_photo(Path(path), target, cam, new_slot)
                db.execute(
                    """INSERT INTO photos (event_id, person_id, camera_id, slot, path, score, width, height)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (event_id, person_id, camera_id, slot) DO UPDATE
                       SET path = EXCLUDED.path, score = EXCLUDED.score, width = EXCLUDED.width,
                           height = EXCLUDED.height, updated_at = now()""",
                    (eid, target, cam, new_slot, str(dest), score, width, height),
                )
        store.remove_person(source)
        refresh_metadata(slug, eid, store, [target])
        return {"ok": True, "kept": target, "removed": source}

    # -- review queue --------------------------------------------------------------------
    @router.get("/api/review")
    def list_review(event: str = Query(default=None), _: str = Depends(require_login)):
        slug, eid, store = ctx(event)
        if eid is None:
            return {"items": []}
        rows = db_func().execute(
            """SELECT m.id, m.camera_id, m.track_id, m.candidate_person, m.similarity, m.second_similarity,
                      extract(epoch from m.created_at), m.photo_path,
                      (SELECT ph.path FROM photos ph WHERE ph.event_id = m.event_id AND ph.person_id = m.candidate_person
                       ORDER BY ph.score DESC LIMIT 1),
                      cand.merged_into
               FROM identity_matches m LEFT JOIN persons cand ON cand.event_id = m.event_id AND cand.id = m.candidate_person
               WHERE m.event_id = %s AND m.status = 'pending' ORDER BY m.id""",
            (eid,), fetch="all",
        )
        return {"items": [
            {
                "id": r[0], "camera_id": r[1], "track_id": r[2], "candidate": r[9] or r[3], "similarity": r[4],
                "second_similarity": r[5], "at": float(r[6]),
                "photo": f"/api/review/{r[0]}/photo?event={slug}" if r[7] and Path(r[7]).is_file() else None,
                "candidate_photo": photo_url(slug, r[9] or r[3], r[8]) if r[8] else None,
            }
            for r in rows
        ]}

    @router.get("/api/review/{rid}/photo")
    def review_photo(rid: int, event: str = Query(default=None), _: str = Depends(require_login)):
        _, eid, store = ctx(event)
        row = db_func().execute("SELECT photo_path FROM identity_matches WHERE id = %s AND event_id = %s", (rid, eid), fetch="one") if eid else None
        if not row or not row[0]:
            raise HTTPException(status_code=404)
        path = Path(row[0])
        if path.parent != store.review_dir or not path.is_file():
            raise HTTPException(status_code=404)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @router.post("/api/review/{rid}")
    def decide(rid: int, data: dict = Body(...), event: str = Query(default=None), _: str = Depends(require_login)):
        slug, eid, store = ctx(event)
        db = db_func()
        row = db.execute(
            """SELECT m.track_ref, m.camera_id, m.candidate_person, m.embedding, m.photo_path, t.first_seen
               FROM identity_matches m LEFT JOIN camera_tracks t ON t.id = m.track_ref
               WHERE m.id = %s AND m.event_id = %s AND m.status = 'pending'""",
            (rid, eid), fetch="one",
        ) if eid else None
        if not row:
            raise HTTPException(status_code=404, detail="already decided or not found")
        track_ref, cam, candidate, embedding, photo_path, first_seen = row
        action = data.get("action")
        photo = Path(photo_path) if photo_path else None

        if action == "dismiss":
            db.execute("UPDATE identity_matches SET status = 'dismissed', resolved_at = now() WHERE id = %s", (rid,))
            if track_ref:
                db.execute("UPDATE camera_tracks SET status = 'dismissed' WHERE id = %s", (track_ref,))
            if photo:
                photo.unlink(missing_ok=True)
            return {"ok": True}

        if action == "same":
            pid = parse_person_id(data.get("person_id") or candidate) or ""
            check_pid(pid)
            target = db.execute("SELECT coalesce(merged_into, id) FROM persons WHERE event_id = %s AND id = %s", (eid, pid), fetch="one")
            if not target:
                raise HTTPException(status_code=404, detail="no such person")
            pid = target[0]
            status = "accepted"
        elif action == "new":
            from .db import create_person

            pid = create_person(db, eid, cam, first_seen.timestamp() if first_seen else time.time())
            status = "new_person"
        else:
            raise HTTPException(status_code=400, detail="action must be same, new or dismiss")

        with db._lock:
            with db.transaction():
                with db._conn.cursor() as cur:
                    if embedding:
                        cur.execute(
                            """INSERT INTO embeddings (event_id, person_id, kind, embedding, camera_id, model)
                               VALUES (%s, %s, 'outfit', %s, %s, (SELECT model FROM embeddings WHERE event_id = %s
                                       AND model IS NOT NULL AND cardinality(embedding) = %s ORDER BY id DESC LIMIT 1))""",
                            (eid, pid, embedding, cam, eid, len(embedding)),
                        )
                    if track_ref:
                        cur.execute("UPDATE camera_tracks SET person_id = %s, status = %s WHERE id = %s",
                                    (pid, "matched" if action == "same" else "new", track_ref))
                        cur.execute("UPDATE crossings SET person_id = %s, status = 'confirmed' WHERE track_ref = %s AND status = 'unresolved'",
                                    (pid, track_ref))
                    cur.execute("UPDATE identity_matches SET status = %s, resolved_person = %s, resolved_at = now() WHERE id = %s",
                                (status, pid, rid))
        recount(eid, pid)
        if photo and photo.is_file():
            has = db.execute("SELECT 1 FROM photos WHERE event_id = %s AND person_id = %s AND camera_id = %s", (eid, pid, cam), fetch="one")
            if has:
                photo.unlink(missing_ok=True)
            else:
                dest = store.move_photo(photo, pid, cam)
                # Low score: the camera processor replaces it with a better shot later.
                db.execute("INSERT INTO photos (event_id, person_id, camera_id, path, score) VALUES (%s, %s, %s, %s, 0)",
                           (eid, pid, cam, str(dest)))
        refresh_metadata(slug, eid, store, [pid])
        return {"ok": True, "person_id": pid}

    return router

