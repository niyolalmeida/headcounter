"""Camera Setup API: the venue's permanent cameras (configure once).

* GET    /api/camera-setup                  cameras (masked links), last test, live status, events using each
* POST   /api/camera-setup                  add a camera
* PUT    /api/camera-setup/{id}             edit (existing events keep their own copy)
* DELETE /api/camera-setup/{id}             remove (existing events keep their own copy)
* POST   /api/camera-setup/test             test a link (or a saved camera) and remember the result
* GET    /api/camera-setup/{id}/snapshot    one picture, for the counting-line editor
* POST   /api/camera-setup/order            {"ids": [...]} display order

Passwords never leave this computer: responses carry `user:****@` links and
error messages are scrubbed with `redact`.
"""

from __future__ import annotations

import asyncio
import base64

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import Response

from .camera_manager import CameraManager, merge_source, redact, validate_source
from .camera_setup import SavedCameraManager, seed_from_latest_event


def build_camera_setup_router(settings, require_login, db_func, link) -> APIRouter:
    router = APIRouter()

    def manager() -> SavedCameraManager:
        m = SavedCameraManager(db_func())
        try:
            seed_from_latest_event(m.db)
        except Exception:  # noqa: BLE001 - an empty setup is still usable
            pass
        return m

    def running_slug():
        from .event_registry import running_event

        try:
            return running_event(db_func())
        except Exception:  # noqa: BLE001
            return None

    @router.get("/api/camera-setup")
    async def list_saved(_: str = Depends(require_login)):
        await link.refresh()
        m = manager()
        tests, usage = m.test_results(), m.usage()
        running = running_slug()
        # Live status of the running event's copy of each camera (same id).
        running_ids = set()
        if running:
            rows = db_func().execute(
                "SELECT c.library_id FROM cameras c JOIN events e ON e.id = c.event_id WHERE e.slug = %s AND c.library_id IS NOT NULL",
                (running,), fetch="all") or []
            running_ids = {r[0] for r in rows}
        out = []
        for cam in m.load():
            view = CameraManager.public_view(cam)
            view["test"] = tests.get(cam.id) or {"ok": None, "at": None, "error": ""}
            view["events"] = usage.get(cam.id, [])
            live = link.cameras.get(cam.id) if link.online and cam.id in running_ids else None
            view["live"] = {k: live.get(k) for k in ("status", "input_fps", "people_now", "last_frame_at", "frame_size")} if live else None
            if not cam.enabled:
                view["status"] = "DISABLED"
            elif live:
                view["status"] = live.get("status", "CONNECTING")
            elif view["test"]["ok"] is True:
                view["status"] = "TESTED"
            elif view["test"]["ok"] is False:
                view["status"] = "TEST FAILED"
            else:
                view["status"] = "NOT TESTED"
            out.append(view)
        return {"cameras": out, "processor_online": link.online, "running_event": running}

    @router.post("/api/camera-setup", status_code=201)
    def add_saved(data: dict = Body(...), _: str = Depends(require_login)):
        try:
            return CameraManager.public_view(manager().add(data))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.put("/api/camera-setup/{cam_id}")
    def update_saved(cam_id: str, data: dict = Body(...), _: str = Depends(require_login)):
        try:
            return CameraManager.public_view(manager().update(cam_id, data))
        except KeyError:
            raise HTTPException(status_code=404, detail="camera not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.delete("/api/camera-setup/{cam_id}")
    def delete_saved(cam_id: str, _: str = Depends(require_login)):
        try:
            manager().remove(cam_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="camera not found")
        return {"ok": True}

    @router.post("/api/camera-setup/order")
    def order_saved(data: dict = Body(...), _: str = Depends(require_login)):
        ids = [str(x) for x in (data.get("ids") or [])]
        manager().reorder(ids)
        return {"ok": True}

    @router.post("/api/camera-setup/test")
    async def test_saved(data: dict = Body(...), _: str = Depends(require_login)):
        from .cameras_api import test_source

        m = manager()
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

    @router.get("/api/camera-setup/{cam_id}/snapshot")
    async def snapshot_saved(cam_id: str, _: str = Depends(require_login)):
        from .cameras_api import test_source

        cam = manager().get(cam_id)
        if cam is None:
            raise HTTPException(status_code=404, detail="camera not found")
        result = await asyncio.to_thread(test_source, cam.source)
        if not result.get("ok"):
            raise HTTPException(status_code=502, detail=redact(result.get("error", "no picture")))
        return Response(base64.b64decode(result["snapshot"].split(",", 1)[1]), media_type="image/jpeg",
                        headers={"Cache-Control": "no-store"})

    return router
