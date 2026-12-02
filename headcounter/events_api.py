"""Events page API: create an event (name, host, type, banquet, schedule),
list and reopen events, start and end events (several can run at once, one
per banquet), cover photos, and permanent deletion."""

from __future__ import annotations

import time

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import Response

from . import event_registry as reg
from .config import Settings
from .storage import events_root


def build_events_router(settings: Settings, require_login, db_func) -> APIRouter:
    router = APIRouter()

    def found(ev):
        if ev is None:
            raise HTTPException(status_code=404, detail="no such event")
        return ev

    @router.get("/api/event-registry")
    def list_all(_: str = Depends(require_login)):
        running = reg.running_events(db_func())
        return {"events": reg.list_events(db_func()), "running": running[0] if running else None,
                "running_events": running, "timezone": settings.venue_timezone, "server_now": time.time()}

    @router.post("/api/event-registry", status_code=201)
    def create(data: dict = Body(...), _: str = Depends(require_login)):
        try:
            return reg.create_event(db_func(), data.get("name"), data.get("host"), data.get("request_id"), events_root(settings),
                                    event_date=data.get("event_date"), use_saved_cameras=data.get("use_saved_cameras", True),
                                    event_type=data.get("event_type"), event_type_other=data.get("event_type_other"),
                                    schedule=data, timezone_name=settings.venue_timezone,
                                    banquet=data.get("banquet_id"), require_banquet=True)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/api/event-registry/{slug}")
    def get_one(slug: str, _: str = Depends(require_login)):
        return found(reg.get_event(db_func(), slug))

    @router.put("/api/event-registry/{slug}")
    def update(slug: str, data: dict = Body(...), _: str = Depends(require_login)):
        try:
            extra = {k: data[k] for k in ("event_date", "consent_notice", "retention_days", "event_type", "event_type_other",
                                          "start_date", "start_time", "end_date", "end_time") if k in data}
            return found(reg.update_event(db_func(), slug, data.get("name"), data.get("host"), **extra))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/api/event-registry/{slug}/start")
    def start(slug: str, data: dict = Body(default={}), _: str = Depends(require_login)):
        """Start the event. Other live events keep running. Refused (409) when
        one of its cameras is used by another live event, unless the host
        confirmed ending that event ({"end_conflicting": true})."""
        try:
            return found(reg.start_event(db_func(), slug, end_conflicting=bool((data or {}).get("end_conflicting"))))
        except reg.CameraConflict as exc:
            raise HTTPException(status_code=409, detail={"message": str(exc), "conflicts": exc.conflicts})

    @router.post("/api/event-registry/{slug}/stop")
    def stop(slug: str, _: str = Depends(require_login)):
        return found(reg.stop_event(db_func(), slug))

    def event_db_id(slug: str) -> int:
        row = db_func().execute("SELECT id FROM events WHERE slug = %s", (slug,), fetch="one")
        if not row:
            raise HTTPException(status_code=404, detail="no such event")
        return row[0]

    @router.post("/api/event-registry/{slug}/cameras/from-setup")
    def add_from_setup(slug: str, data: dict = Body(default={}), _: str = Depends(require_login)):
        """Add cameras from Camera Setup that this event doesn't have yet
        (all enabled ones, or the ids given). Existing cameras are untouched."""
        from .camera_setup import copy_into_event

        ids = data.get("ids") if isinstance(data, dict) else None
        copied = copy_into_event(db_func(), event_db_id(slug), only=ids if ids else None)
        return {"added": copied}

    @router.post("/api/event-registry/{slug}/cameras/{cam_id}/reset")
    def reset_camera(slug: str, cam_id: str, _: str = Depends(require_login)):
        """Undo this event's own changes to one camera: copy it from Camera Setup again."""
        from .camera_setup import reset_event_camera

        if not reset_event_camera(db_func(), event_db_id(slug), cam_id):
            raise HTTPException(status_code=404, detail="this camera didn't come from Camera Setup, or it was removed there")
        return {"ok": True}

    # -- cover photo (stored in the event's own Cover folder, never with guest photos)
    max_cover = int(settings.cover_max_mb * 1024 * 1024)

    @router.put("/api/events/{slug}/cover")
    async def put_cover(slug: str, request: Request, x: float = Query(50), y: float = Query(50),
                        _: str = Depends(require_login)):
        """Upload or replace the cover photo. The body is the image itself
        (the browser sends the file as-is); its real type is checked."""
        from . import event_cover

        declared = int(request.headers.get("content-length") or 0)
        if declared > max_cover:
            raise HTTPException(status_code=413, detail=f"The photo is too large. The limit is {settings.cover_max_mb:.0f} MB.")
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > max_cover:
                raise HTTPException(status_code=413, detail=f"The photo is too large. The limit is {settings.cover_max_mb:.0f} MB.")
        try:
            event_cover.save_cover(db_func(), events_root(settings), slug, bytes(data), max_cover, x, y)
        except LookupError:
            raise HTTPException(status_code=404, detail="no such event")
        except event_cover.CoverError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return found(reg.get_event(db_func(), slug))

    @router.patch("/api/events/{slug}/cover")
    def move_cover(slug: str, data: dict = Body(...), _: str = Depends(require_login)):
        """Change how the cover is framed on the event card (0-100 %)."""
        from . import event_cover

        if not event_cover.set_position(db_func(), slug, data.get("x"), data.get("y")):
            raise HTTPException(status_code=404, detail="this event has no cover photo")
        return found(reg.get_event(db_func(), slug))

    @router.delete("/api/events/{slug}/cover")
    def delete_cover(slug: str, _: str = Depends(require_login)):
        from . import event_cover

        try:
            event_cover.remove_cover(db_func(), events_root(settings), slug)
        except LookupError:
            raise HTTPException(status_code=404, detail="no such event")
        return found(reg.get_event(db_func(), slug))

    @router.get("/api/events/{slug}/cover")
    def get_cover(slug: str, size: str = Query("full"), _: str = Depends(require_login)):
        from . import event_cover

        p = event_cover.cover_file(db_func(), events_root(settings), slug, "card" if size == "card" else "full")
        if p is None:
            raise HTTPException(status_code=404, detail="no cover photo")
        return Response(p.read_bytes(), media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})

    # -- schedule history and deletion
    @router.get("/api/event-registry/{slug}/schedule-log")
    def schedule_log(slug: str, _: str = Depends(require_login)):
        rows = db_func().execute(
            """SELECT extract(epoch from l.at), l.actor, l.action, l.from_phase, l.to_phase, l.note
               FROM event_schedule_log l JOIN events e ON e.id = l.event_id
               WHERE e.slug = %s ORDER BY l.at DESC, l.id DESC LIMIT 100""", (slug,), fetch="all")
        return {"log": [{"at": float(r[0]), "actor": r[1], "action": r[2], "from": r[3], "to": r[4], "note": r[5]}
                        for r in rows or []]}

    @router.delete("/api/event-registry/{slug}")
    def delete(slug: str, data: dict = Body(default={}), _: str = Depends(require_login)):
        """Permanently delete the event and all its data. Needs
        {"confirm": "<event name>"}. Camera Setup is kept."""
        # A plain (sync) route runs in FastAPI's thread pool, so waiting for
        # the processor here never blocks other requests.
        try:
            return reg.delete_event(db_func(), slug, events_root(settings), confirm=(data or {}).get("confirm"),
                                    export_dir=settings.fotoowl_export_dir)
        except LookupError:
            raise HTTPException(status_code=404, detail="no such event")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    return router
