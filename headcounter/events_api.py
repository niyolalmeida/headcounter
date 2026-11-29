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
            return reg.create_event(db_func(), data.get("name"), data.get("host"), data.get("request_id"), events_root(settings))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/api/event-registry/{slug}")
    def get_one(slug: str, _: str = Depends(require_login)):
        return found(reg.get_event(db_func(), slug))

    @router.put("/api/event-registry/{slug}")
    def update(slug: str, data: dict = Body(...), _: str = Depends(require_login)):
        try:
            return found(reg.update_event(db_func(), slug, data.get("name"), data.get("host")))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/api/event-registry/{slug}/start")
    def start(slug: str, _: str = Depends(require_login)):
        return found(reg.start_event(db_func(), slug))

    @router.post("/api/event-registry/{slug}/stop")
    def stop(slug: str, _: str = Depends(require_login)):
        return found(reg.stop_event(db_func(), slug))

    return router
