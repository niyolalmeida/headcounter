"""Banquet Setup API: banquets and their permanent cameras (configure once).

Banquets
* GET    /api/banquets                         banquets (cards) + cameras not in a banquet yet
* POST   /api/banquets                         {"name", "request_id"} create
* GET    /api/banquets/{id}                    one banquet
* PUT    /api/banquets/{id}                    {"name"?, "status"?: active|inactive}
* DELETE /api/banquets/{id}                    {"confirm": "<name>"}; refused (409) while events use it
* POST   /api/banquets/{id}/adopt              {"ids": [...]} move cameras of the old Camera Setup into it

Cameras of one banquet (the same calls exist for the cameras that are not in
a banquet yet, under /api/camera-setup, kept for older pages and scripts)
* GET    /api/banquets/{id}/cameras            cameras (masked links), last test, live status, events using each
* POST   /api/banquets/{id}/cameras            add a camera
* PUT    /api/banquets/{id}/cameras/{cam}      edit (existing events keep their own copy)
* DELETE /api/banquets/{id}/cameras/{cam}      remove (existing events keep their own copy)
* POST   /api/banquets/{id}/cameras/test       test a link (or a saved camera) and remember the result
* GET    /api/banquets/{id}/cameras/{cam}/snapshot   one picture, for the counting-line editor
* POST   /api/banquets/{id}/cameras/order      {"ids": [...]} display order

Passwords never leave this computer: responses carry `user:****@` links and
error messages are scrubbed with `redact`.
"""

from __future__ import annotations

import asyncio
import base64

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import Response

from . import banquets as bq
from .camera_manager import CameraManager, merge_source, redact, validate_source
from .camera_setup import SavedCameraManager, seed_from_latest_event


def _live_by_library(db, links) -> dict[str, dict]:
    """Live status of each permanent camera, from the running event that uses
    a copy of it (several events can run, each with its own cameras)."""
    rows = db.execute(
        """SELECT c.library_id, c.id, e.slug, e.name FROM cameras c JOIN events e ON e.id = c.event_id
           WHERE e.status = 'running' AND c.library_id IS NOT NULL AND e.deleting_at IS NULL""", fetch="all") or []
    out = {}
    for lib, cam_id, slug, name in rows:
        link = links.get(slug)
        live = link.cameras.get(cam_id) if link.online else None
        out[lib] = {"event": {"slug": slug, "name": name},
                    "live": {k: live.get(k) for k in ("status", "input_fps", "people_now", "last_frame_at", "frame_size")}
                    if live else None}
    return out


def _camera_views(m: SavedCameraManager, db, links) -> list[dict]:
    tests, usage, live = m.test_results(), m.usage(), _live_by_library(db, links)
    out = []
    for cam in m.load():
        view = CameraManager.public_view(cam)
        view["test"] = tests.get(cam.id) or {"ok": None, "at": None, "error": ""}
        view["events"] = usage.get(cam.id, [])
        running = live.get(cam.id)
        view["live"] = running["live"] if running else None
        view["live_event"] = running["event"] if running else None
        if not cam.enabled:
            view["status"] = "DISABLED"
        elif view["live"]:
            view["status"] = view["live"].get("status") or "CONNECTING"
        elif view["test"]["ok"] is True:
            view["status"] = "TESTED"
        elif view["test"]["ok"] is False:
            view["status"] = "TEST FAILED"
        else:
            view["status"] = "NOT TESTED"
        out.append(view)
    return out


async def _test(m: SavedCameraManager, data: dict) -> dict:
    from .cameras_api import test_source

    source = (data.get("source") or "").strip()
    cam_id = data.get("camera_id")
    cam = m.get(cam_id) if cam_id else None
    if cam_id and cam is None:
        raise HTTPException(status_code=404, detail="camera not found")
    if cam is not None and (not source or "****" in source):
        source = merge_source(source, cam.source) if source else cam.source
    if not source:
        raise HTTPException(status_code=400, detail="enter a camera link")
    if "****" in source:
        raise HTTPException(status_code=400, detail="enter the full camera link including the password")
    try:
        validate_source(source)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    try:
        result = await asyncio.wait_for(asyncio.to_thread(test_source, source), timeout=30)
    except asyncio.TimeoutError:
        result = {"ok": False, "error": "timed out connecting to the camera"}
    if result.get("error"):
        result["error"] = redact(result["error"])
    # Remember the result only when the saved link itself was tested.
    if cam is not None and source == cam.source:
        m.record_test(cam.id, bool(result.get("ok")), result.get("error", ""))
    return result


async def _snapshot(m: SavedCameraManager, cam_id: str) -> Response:
    from .cameras_api import test_source

    cam = m.get(cam_id)
    if cam is None:
        raise HTTPException(status_code=404, detail="camera not found")
    result = await asyncio.to_thread(test_source, cam.source)
    if not result.get("ok"):
        raise HTTPException(status_code=502, detail=redact(result.get("error", "no picture")))
    return Response(base64.b64decode(result["snapshot"].split(",", 1)[1]), media_type="image/jpeg",
                    headers={"Cache-Control": "no-store"})


def _add(m: SavedCameraManager, data: dict) -> dict:
    try:
        return CameraManager.public_view(m.add(data))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _update(m: SavedCameraManager, cam_id: str, data: dict) -> dict:
    try:
        return CameraManager.public_view(m.update(cam_id, data))
    except KeyError:
        raise HTTPException(status_code=404, detail="camera not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _remove(m: SavedCameraManager, cam_id: str) -> dict:
    try:
        m.remove(cam_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="camera not found")
    return {"ok": True}


def build_camera_setup_router(settings, require_login, db_func, links) -> APIRouter:
    router = APIRouter()

    def unassigned() -> SavedCameraManager:
        m = SavedCameraManager(db_func())
        try:
            seed_from_latest_event(m.db)
        except Exception:  # noqa: BLE001 - an empty setup is still usable
            pass
        return m

    def of_banquet(slug: str) -> SavedCameraManager:
        bid = bq.banquet_db_id(db_func(), slug)
        if bid is None:
            raise HTTPException(status_code=404, detail="no such banquet")
        return SavedCameraManager(db_func(), bid)

    def running_slugs() -> list[str]:
        from .event_registry import running_events

        try:
            return running_events(db_func())
        except Exception:  # noqa: BLE001
            return []

    async def refresh_running() -> None:
        for slug in running_slugs():
            await links.refresh(slug)

    # -- banquets ------------------------------------------------------------------
    @router.get("/api/banquets")
    async def list_banquets(_: str = Depends(require_login)):
        m = unassigned()
        loose = m.load()
        return {"banquets": bq.list_banquets(db_func()),
                "unassigned_cameras": [CameraManager.public_view(c) for c in loose]}

    @router.post("/api/banquets", status_code=201)
    def create_banquet(data: dict = Body(...), _: str = Depends(require_login)):
        try:
            return bq.create_banquet(db_func(), data.get("name"), data.get("request_id"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/api/banquets/{slug}")
    def get_banquet(slug: str, _: str = Depends(require_login)):
        b = bq.get_banquet(db_func(), slug)
        if b is None:
            raise HTTPException(status_code=404, detail="no such banquet")
        return b

    @router.put("/api/banquets/{slug}")
    def update_banquet(slug: str, data: dict = Body(...), _: str = Depends(require_login)):
        try:
            b = bq.update_banquet(db_func(), slug, name=data.get("name"), status=data.get("status"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if b is None:
            raise HTTPException(status_code=404, detail="no such banquet")
        return b

    @router.delete("/api/banquets/{slug}")
    def delete_banquet(slug: str, data: dict = Body(default={}), _: str = Depends(require_login)):
        try:
            return bq.delete_banquet(db_func(), slug, (data or {}).get("confirm"))
        except LookupError:
            raise HTTPException(status_code=404, detail="no such banquet")
        except bq.BanquetInUse as exc:
            raise HTTPException(status_code=409, detail={"message": str(exc), "events": exc.events})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/api/banquets/{slug}/adopt")
    def adopt(slug: str, data: dict = Body(...), _: str = Depends(require_login)):
        bid = bq.banquet_db_id(db_func(), slug)
        if bid is None:
            raise HTTPException(status_code=404, detail="no such banquet")
        try:
            moved = unassigned().move_to([str(x) for x in (data.get("ids") or [])], bid)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"moved": moved}

    # -- cameras of one banquet ------------------------------------------------------
    @router.get("/api/banquets/{slug}/cameras")
    async def list_banquet_cameras(slug: str, _: str = Depends(require_login)):
        await refresh_running()
        m = of_banquet(slug)
        return {"banquet": bq.get_banquet(db_func(), slug), "cameras": _camera_views(m, db_func(), links),
                "processor_online": links.online, "running_events": running_slugs()}

    @router.post("/api/banquets/{slug}/cameras", status_code=201)
    def add_banquet_camera(slug: str, data: dict = Body(...), _: str = Depends(require_login)):
        return _add(of_banquet(slug), data)

    @router.post("/api/banquets/{slug}/cameras/order")
    def order_banquet_cameras(slug: str, data: dict = Body(...), _: str = Depends(require_login)):
        of_banquet(slug).reorder([str(x) for x in (data.get("ids") or [])])
        return {"ok": True}

    @router.post("/api/banquets/{slug}/cameras/test")
    async def test_banquet_camera(slug: str, data: dict = Body(...), _: str = Depends(require_login)):
        return await _test(of_banquet(slug), data)

    @router.put("/api/banquets/{slug}/cameras/{cam_id}")
    def update_banquet_camera(slug: str, cam_id: str, data: dict = Body(...), _: str = Depends(require_login)):
        return _update(of_banquet(slug), cam_id, data)

    @router.delete("/api/banquets/{slug}/cameras/{cam_id}")
    def delete_banquet_camera(slug: str, cam_id: str, _: str = Depends(require_login)):
        return _remove(of_banquet(slug), cam_id)

    @router.get("/api/banquets/{slug}/cameras/{cam_id}/snapshot")
    async def snapshot_banquet_camera(slug: str, cam_id: str, _: str = Depends(require_login)):
        return await _snapshot(of_banquet(slug), cam_id)

    # -- cameras not in a banquet yet (the old venue-wide Camera Setup) ---------------
    @router.get("/api/camera-setup")
    async def list_saved(_: str = Depends(require_login)):
        await refresh_running()
        running = running_slugs()
        return {"cameras": _camera_views(unassigned(), db_func(), links), "processor_online": links.online,
                "running_event": running[0] if running else None, "running_events": running}

    @router.post("/api/camera-setup", status_code=201)
    def add_saved(data: dict = Body(...), _: str = Depends(require_login)):
        return _add(unassigned(), data)

    @router.put("/api/camera-setup/{cam_id}")
    def update_saved(cam_id: str, data: dict = Body(...), _: str = Depends(require_login)):
        return _update(unassigned(), cam_id, data)

    @router.delete("/api/camera-setup/{cam_id}")
    def delete_saved(cam_id: str, _: str = Depends(require_login)):
        return _remove(unassigned(), cam_id)

    @router.post("/api/camera-setup/order")
    def order_saved(data: dict = Body(...), _: str = Depends(require_login)):
        unassigned().reorder([str(x) for x in (data.get("ids") or [])])
        return {"ok": True}

    @router.post("/api/camera-setup/test")
    async def test_saved(data: dict = Body(...), _: str = Depends(require_login)):
        return await _test(unassigned(), data)

    @router.get("/api/camera-setup/{cam_id}/snapshot")
    async def snapshot_saved(cam_id: str, _: str = Depends(require_login)):
        return await _snapshot(unassigned(), cam_id)

    return router
