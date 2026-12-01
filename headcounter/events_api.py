"""Events page API: create an event (name + host), list and reopen events,
start and stop the running event."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException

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
        return {"events": reg.list_events(db_func()), "running": reg.running_event(db_func())}

    @router.post("/api/event-registry", status_code=201)
    def create(data: dict = Body(...), _: str = Depends(require_login)):
        try:
            return reg.create_event(db_func(), data.get("name"), data.get("host"), data.get("request_id"), events_root(settings),
                                    event_date=data.get("event_date"), use_saved_cameras=data.get("use_saved_cameras", True))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/api/event-registry/{slug}")
    def get_one(slug: str, _: str = Depends(require_login)):
        return found(reg.get_event(db_func(), slug))

    @router.put("/api/event-registry/{slug}")
    def update(slug: str, data: dict = Body(...), _: str = Depends(require_login)):
        try:
            extra = {k: data[k] for k in ("event_date", "consent_notice", "retention_days") if k in data}
            return found(reg.update_event(db_func(), slug, data.get("name"), data.get("host"), **extra))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/api/event-registry/{slug}/start")
    def start(slug: str, _: str = Depends(require_login)):
        return found(reg.start_event(db_func(), slug))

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

    return router
