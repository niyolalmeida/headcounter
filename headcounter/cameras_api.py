"""Dashboard API for the Cameras, Detection Logs, Analytics and Settings
pages.

Video and detection data come from the camera processor's private server
(see live_server.py) through ProcessorLink:

* /api/cameras/{id}/stream   authenticated MJPEG video, proxied from the processor
* /ws/cameras                WebSocket: camera health, detection boxes and
                             activity events, pushed as they happen

Camera links are stored by CameraManager on the server. Responses only ever
contain the masked link (user:****@...).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import Response, StreamingResponse

from .camera_manager import CameraManager, DbCameraManager, redact, validate_source
from .config import Settings

log = logging.getLogger(__name__)
VIDEO_EXTENSIONS = {".mp4", ".avi", ".mkv", ".mov", ".m4v", ".ts", ".mpg", ".mpeg"}
# Confirmed entries are grouped into fixed windows. 15 minutes is one rush
# at a wedding (the door is busy, then quiet) without splitting one walk
# into several bars. Windows sit on UTC quarter-hours, which are also
# quarter-hours in India (UTC+5:30).
ARRIVAL_BUCKET_MINUTES = 15


def _bucket_start(value, minutes: int) -> datetime:
    """Floor a timestamp onto the arrival window that contains it."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    step = minutes * 60
    floored = int(value.timestamp()) // step * step
    return datetime.fromtimestamp(floored, tz=timezone.utc)


def arrival_series(bucket_counts, *, minutes: int = ARRIVAL_BUCKET_MINUTES) -> dict:
    """Confirmed entries per window, from crossings already grouped by time.

    Quiet windows between the first and last entry stay in the series, so a
    gap is visible. The peak is the busiest window; a tie keeps the earlier one.
    ``entries`` is the sum of those windows (confirmed entries only).
    """
    step = timedelta(minutes=minutes)
    totals: dict[datetime, int] = {}
    for start, n in bucket_counts:
        key = _bucket_start(start, minutes)
        totals[key] = totals.get(key, 0) + int(n)
    if not totals:
        return {"bucket_minutes": minutes, "buckets": [], "peak": None, "entries": 0}
    begin, end = min(totals), max(totals)
    buckets = []
    t = begin
    while t <= end:
        buckets.append({"start": t.isoformat(), "end": (t + step).isoformat(), "entries": totals.get(t, 0)})
        t += step
    # max() keeps the first maximum, and the series is in time order.
    peak = max(buckets, key=lambda b: b["entries"])
    return {
        "bucket_minutes": minutes,
        "buckets": buckets,
        "peak": peak if peak["entries"] > 0 else None,
        "entries": sum(b["entries"] for b in buckets),
    }


def empty_arrivals() -> dict:
    """Analytics shape when there is no event, or no confirmed entries yet."""
    return {**arrival_series([]), "unique_guests": 0, "exits": 0, "has_exit_camera": False}


class ProcessorLink:
    """Follows one event's live updates from the processor and fans them out
    to the browsers watching that event (event="" = processor-wide)."""

    def __init__(self, settings: Settings, event: str = ""):
        self.settings = settings
        self.event = event or ""
        self.running = False  # the processor has a session for this event
        self.online = False
        self.version = 0
        self.boot = ""
        self.cameras: dict[str, dict] = {}
        self.detections: dict[str, dict] = {}
        self.events: list[dict] = []
        self.summary: dict | None = None
        self.clients: set[asyncio.Queue] = set()
        self._task: asyncio.Task | None = None

    @property
    def headers(self) -> dict:
        return {"X-Internal-Token": self.settings.internal_token}

    def ensure_running(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run())

    def state(self) -> dict:
        return {
            "type": "state",
            "processor_online": self.online,
            "event": self.event or None,
            "event_running": self.running,
            "cameras": self.cameras,
            "detections": self.detections,
            "events": self.events[-100:],
            "summary": self.summary,
        }

    def _broadcast(self, msg: dict) -> None:
        for q in list(self.clients):
            if q.qsize() > 50:  # slow browser: drop old frames rather than pile up
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(msg)

    def _apply(self, data: dict) -> dict:
        self.version = data["version"]
        self.running = data.get("running", True) if self.event else True
        self.cameras.update(data.get("cameras") or {})
        self.detections.update(data.get("detections") or {})
        for cid in data.get("removed") or []:
            self.cameras.pop(cid, None)
            self.detections.pop(cid, None)
        # An answer delivered twice (a retried request) must not repeat activity:
        # each event carries the processor's version number, so skip known ones.
        seen = self.events[-1].get("v", 0) if self.events else 0
        fresh = [e for e in data.get("events") or [] if e.get("v", 0) > seen or "v" not in e]
        if fresh:
            self.events = (self.events + fresh)[-300:]
        if data.get("summary"):
            self.summary = data["summary"]
        return {
            "type": "update",
            "cameras": data.get("cameras") or {},
            "detections": data.get("detections") or {},
            "removed": data.get("removed") or [],
            "events": fresh,
            "summary": data.get("summary"),
        }

    def _set_online(self, online: bool) -> None:
        if online != self.online:
            self.online = online
            if not online:
                self.version = 0
            self._broadcast({"type": "processor", "online": online})

    async def _run(self) -> None:
        base = self.settings.internal_url
        async with httpx.AsyncClient(base_url=base, headers=self.headers, timeout=httpx.Timeout(20, connect=2)) as client:
            while self.clients:
                try:
                    r = await client.get("/internal/updates", params={"since": self.version, "timeout": 10, "boot": self.boot,
                                                                     "event": self.event})
                    r.raise_for_status()
                    data = r.json()
                    restarted = data.get("boot", "") != self.boot
                    self.boot = data.get("boot", "")
                    self._set_online(True)
                    if self.version == 0 or restarted:  # a full snapshot
                        self.cameras, self.detections, self.events = {}, {}, []
                        self._apply(data)
                        self._broadcast(self.state())
                    else:
                        self._broadcast(self._apply(data))
                except (httpx.HTTPError, ValueError, KeyError):
                    self._set_online(False)
                    await asyncio.sleep(2)

    async def refresh(self) -> None:
        """One quick read of the processor's state, for requests made while no
        browser is following live updates (otherwise the state is current)."""
        if self.clients:
            return
        try:
            async with httpx.AsyncClient(base_url=self.settings.internal_url, headers=self.headers, timeout=3) as client:
                r = await client.get("/internal/updates", params={"since": 0, "timeout": 0, "event": self.event})
                r.raise_for_status()
                data = r.json()
            self.cameras, self.detections, self.events = {}, {}, []
            self._apply(data)
            self.online = True
        except (httpx.HTTPError, ValueError, KeyError):
            self.online = False
        self.version = 0  # the live follower starts from a full snapshot

    async def proxy_get(self, path: str, timeout: float = 10) -> httpx.Response:
        async with httpx.AsyncClient(base_url=self.settings.internal_url, headers=self.headers, timeout=timeout) as client:
            return await client.get(path, params={"event": self.event} if self.event else None)


class ProcessorLinks:
    """One ProcessorLink per event being watched, plus the processor-wide one
    (``root``). Links of events nobody watches are dropped again."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.root = ProcessorLink(settings)
        self._links: dict[str, ProcessorLink] = {}

    def get(self, event: str | None) -> ProcessorLink:
        if not event:
            return self.root
        link = self._links.get(event)
        if link is None:
            if len(self._links) > 64:  # forget idle links (events nobody is watching)
                for k in [k for k, v in self._links.items() if not v.clients][:32]:
                    self._links.pop(k, None)
            link = self._links[event] = ProcessorLink(self.settings, event)
        return link

    @property
    def online(self) -> bool:
        return self.root.online or any(link.online for link in self._links.values())

    async def refresh(self, event: str | None = None) -> ProcessorLink:
        link = self.get(event)
        await link.refresh()
        if event:
            self.root.online = link.online
        return link


def test_source(source: str, timeout_s: float = 10) -> dict:
    """Open a camera link, read a few frames, return size/FPS and a picture."""
    import os

    import cv2

    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
    t0 = time.time()
    is_url = "://" in source
    if not is_url:
        p = Path(source)
        if p.suffix.lower() not in VIDEO_EXTENSIONS:
            return {"ok": False, "error": "not a camera link (rtsp://...) or a video file"}
        if not p.exists():
            return {"ok": False, "error": "video file not found on the server"}
    params = [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, int(timeout_s * 1000), cv2.CAP_PROP_READ_TIMEOUT_MSEC, int(timeout_s * 1000)]
    try:
        cap = cv2.VideoCapture(source, cv2.CAP_FFMPEG, params) if is_url else cv2.VideoCapture(source)
    except Exception:  # noqa: BLE001 - older OpenCV without params
        cap = cv2.VideoCapture(source, cv2.CAP_FFMPEG) if is_url else cv2.VideoCapture(source)
    try:
        if not cap.isOpened():
            return {"ok": False, "error": "could not connect: check the IP address, port, username/password and that this computer can reach the camera"}
        frames, img, start = 0, None, time.time()
        while time.time() - start < 3:
            ok, f = cap.read()
            if not ok:
                break
            frames += 1
            img = f
        if img is None:
            return {"ok": False, "error": "connected, but the camera sent no pictures; try the main-stream or sub-stream link"}
        elapsed = max(0.5, time.time() - start)
        h, w = img.shape[:2]
        scale = min(1.0, 960 / w)
        small = cv2.resize(img, (int(w * scale), int(h * scale))) if scale < 1 else img
        _, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return {
            "ok": True,
            "width": w,
            "height": h,
            "fps": round(frames / elapsed, 1),
            "connect_seconds": round(start - t0, 1),
            "snapshot": "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode(),
        }
    finally:
        cap.release()


def build_router(settings: Settings, require_login, db_func, event_id_func, ws_authorized, default_event=None) -> APIRouter:
    router = APIRouter()
    default_event = default_event or (lambda: settings.event_slug)
    links = ProcessorLinks(settings)
    router.links = links  # type: ignore[attr-defined]  (used by the Banquet Setup API and tests)
    router.link = links.root  # type: ignore[attr-defined]

    def manager_for(event: str | None) -> DbCameraManager:
        slug = event or default_event()
        if event_id_func(slug) is None:
            raise HTTPException(status_code=404, detail="no such event; create it on the Events page first")
        return DbCameraManager(db_func(), slug)

    def is_running(slug: str) -> bool:
        from .event_registry import is_running as _is_running

        try:
            return _is_running(db_func(), slug)
        except Exception:  # noqa: BLE001
            return False

    def merged_cameras(manager: DbCameraManager) -> list[dict]:
        out = []
        is_running_now = is_running(manager.event_slug)
        link = links.get(manager.event_slug)
        for cam in manager.load():
            view = CameraManager.public_view(cam)
            live = link.cameras.get(cam.id) if link.online and is_running_now else None
            view["live"] = live
            if not cam.enabled:
                view["status"] = "DISABLED"
            elif not is_running_now:
                view["status"] = "EVENT STOPPED"  # only running events' cameras are connected
            elif live:
                view["status"] = live.get("status", "CONNECTING")
            else:
                view["status"] = "OFFLINE" if not link.online else "CONNECTING"
            out.append(view)
        return out

    @router.get("/api/cameras")
    async def list_cameras(event: str = Query(default=None), _: str = Depends(require_login)):
        manager = manager_for(event)
        link = await links.refresh(manager.event_slug)
        return {"processor_online": link.online, "event": manager.event_slug,
                "event_running": is_running(manager.event_slug), "cameras": merged_cameras(manager)}

    @router.post("/api/cameras", status_code=201)
    def add_camera(data: dict = Body(...), event: str = Query(default=None), _: str = Depends(require_login)):
        manager = manager_for(event)
        try:
            cam = manager.add(data)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return CameraManager.public_view(cam)

    @router.put("/api/cameras/{cam_id}")
    def update_camera(cam_id: str, data: dict = Body(...), event: str = Query(default=None), _: str = Depends(require_login)):
        manager = manager_for(event)
        try:
            cam = manager.update(cam_id, data)
        except KeyError:
            raise HTTPException(status_code=404, detail="camera not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return CameraManager.public_view(cam)

    @router.delete("/api/cameras/{cam_id}")
    def delete_camera(cam_id: str, event: str = Query(default=None), _: str = Depends(require_login)):
        manager = manager_for(event)
        try:
            manager.remove(cam_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="camera not found")
        return {"ok": True}

    @router.post("/api/cameras/test")
    async def test_camera(data: dict = Body(...), event: str = Query(default=None), _: str = Depends(require_login)):
        source = (data.get("source") or "").strip()
        cam_id = data.get("camera_id")
        if cam_id and (not source or "****" in source):
            cam = manager_for(event).get(cam_id)
            if cam is None:
                raise HTTPException(status_code=404, detail="camera not found")
            from .camera_manager import merge_source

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
        return result

    @router.get("/api/cameras/{cam_id}/snapshot")
    async def snapshot(cam_id: str, event: str = Query(default=None), _: str = Depends(require_login)):
        manager = manager_for(event)
        cam = manager.get(cam_id)
        if cam is None:
            raise HTTPException(status_code=404, detail="camera not found")
        try:
            if not is_running(manager.event_slug):
                raise httpx.HTTPError("event not running")
            r = await links.get(manager.event_slug).proxy_get(f"/internal/frame/{cam_id}", timeout=12)
            if r.status_code == 200:
                return Response(r.content, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
        except httpx.HTTPError:
            pass
        # Processor not running or camera not streaming: grab a frame directly.
        result = await asyncio.to_thread(test_source, cam.source)
        if not result.get("ok"):
            raise HTTPException(status_code=502, detail=redact(result.get("error", "no picture")))
        return Response(base64.b64decode(result["snapshot"].split(",", 1)[1]), media_type="image/jpeg")

    @router.get("/api/cameras/{cam_id}/stream")
    async def stream(cam_id: str, event: str = Query(default=None), _: str = Depends(require_login)):
        manager = manager_for(event)
        if manager.get(cam_id) is None:
            raise HTTPException(status_code=404, detail="camera not found")
        if not is_running(manager.event_slug):
            raise HTTPException(status_code=409, detail="this event isn't running; start it to see live video")
        client = httpx.AsyncClient(base_url=settings.internal_url, headers=links.root.headers, timeout=httpx.Timeout(None, connect=3))
        try:
            req = client.build_request("GET", f"/internal/stream/{cam_id}", params={"event": manager.event_slug})
            upstream = await client.send(req, stream=True)
        except httpx.HTTPError:
            await client.aclose()
            raise HTTPException(status_code=503, detail="camera processor is not running")
        if upstream.status_code != 200:
            await upstream.aclose()
            await client.aclose()
            raise HTTPException(status_code=502, detail="no video")

        async def body():
            try:
                async for chunk in upstream.aiter_raw():
                    yield chunk
            except httpx.HTTPError:
                return
            finally:
                await upstream.aclose()
                await client.aclose()

        return StreamingResponse(body(), media_type=upstream.headers.get("content-type", "multipart/x-mixed-replace; boundary=frame"),
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @router.websocket("/ws/cameras")
    async def ws_cameras(ws: WebSocket):
        if not ws_authorized(ws):
            await ws.close(code=4401)
            return
        await ws.accept()
        # Each browser follows the event it has open (?event=slug); several
        # live events are followed independently. No event: processor status only.
        event = ws.query_params.get("event") or ""
        link = links.get(event)
        q: asyncio.Queue = asyncio.Queue()
        link.clients.add(q)
        link.ensure_running()
        try:
            await ws.send_json(link.state())
            while True:
                msg = await q.get()
                await ws.send_json(msg)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            link.clients.discard(q)

    # -- Detection Logs -------------------------------------------------------------
    @router.get("/api/events")
    def list_events(
        event: str = Query(default=None),
        camera_id: str = Query(default=None),
        type: str = Query(default=None),
        before_id: int = Query(default=None),
        limit: int = Query(default=100, le=500),
        _: str = Depends(require_login),
    ):
        eid = event_id_func(event or default_event())
        if eid is None:
            return {"events": []}
        sql = """SELECT id, extract(epoch from at), camera_id, type, track_id, person_id, confidence, message
                 FROM detection_events WHERE event_id = %s"""
        params: list = [eid]
        if camera_id:
            sql += " AND camera_id = %s"
            params.append(camera_id)
        if type:
            sql += " AND type = %s"
            params.append(type)
        if before_id:
            sql += " AND id < %s"
            params.append(before_id)
        sql += " ORDER BY id DESC LIMIT %s"
        params.append(limit)
        rows = db_func().execute(sql, params, fetch="all")
        return {"events": [
            {"id": r[0], "at": float(r[1]), "camera_id": r[2], "type": r[3], "track_id": r[4],
             "person_id": r[5], "confidence": r[6], "message": r[7]}
            for r in rows
        ]}

    # -- Analytics -----------------------------------------------------------------------
    @router.get("/api/analytics")
    def analytics(event: str = Query(default=None), _: str = Depends(require_login)):
        eid = event_id_func(event or default_event())
        if eid is None:
            return {"cameras": [], "events_by_type": {}, "zones": {}, "arrivals": empty_arrivals()}
        d = db_func()
        per_cam: dict[str, dict] = {}
        for cam_id, n in d.execute(
            "SELECT camera_id, count(DISTINCT person_id) FROM sightings WHERE event_id = %s GROUP BY camera_id", (eid,), fetch="all"
        ):
            per_cam.setdefault(cam_id, {})["unique_guests"] = n
        for cam_id, direction, n in d.execute(
            "SELECT camera_id, direction, count(*) FROM crossings WHERE event_id = %s AND status = 'confirmed' GROUP BY camera_id, direction", (eid,), fetch="all"
        ):
            per_cam.setdefault(cam_id, {})["entries" if direction == "in" else "exits"] = n
        for cam_id, type_, n in d.execute(
            """SELECT camera_id, type, count(*) FROM detection_events WHERE event_id = %s
               AND type IN ('track_created', 'guest_matched', 'match_uncertain', 'guest_new', 'camera_disconnected')
               GROUP BY camera_id, type""", (eid,), fetch="all"
        ):
            per_cam.setdefault(cam_id, {})[type_] = n
        by_type = dict(d.execute(
            "SELECT type, count(*) FROM detection_events WHERE event_id = %s GROUP BY type", (eid,), fetch="all"
        ))
        zones = dict(d.execute(
            "SELECT zone, count(DISTINCT person_id) FROM sightings WHERE event_id = %s AND zone IS NOT NULL GROUP BY zone", (eid,), fetch="all"
        ))
        cameras = manager_for(event).load()
        names = {c.id: c.name or c.id for c in cameras}
        # Peak arrival uses confirmed entry timestamps only. Exits and the
        # guest total are separate, so a venue with no exit camera still
        # has a complete arrivals chart.
        bucket_rows = d.execute(
            f"""SELECT date_bin(INTERVAL '{ARRIVAL_BUCKET_MINUTES} minutes', at, TIMESTAMPTZ '2000-01-01 00:00:00+00'), count(*)
               FROM crossings
               WHERE event_id = %s AND status = 'confirmed' AND direction = 'in'
               GROUP BY 1 ORDER BY 1""",
            (eid,),
            fetch="all",
        )
        direction_rows = d.execute(
            """SELECT direction, count(*) FROM crossings
               WHERE event_id = %s AND status = 'confirmed' GROUP BY direction""",
            (eid,),
            fetch="all",
        )
        unique_guests = d.execute(
            "SELECT count(*) FROM persons WHERE event_id = %s AND merged_into IS NULL",
            (eid,),
            fetch="one",
        )[0]
        by_direction = {direction: int(n) for direction, n in direction_rows}
        arrivals = arrival_series(bucket_rows)
        arrivals.update({
            "unique_guests": int(unique_guests),
            "exits": by_direction.get("out", 0),
            "has_exit_camera": any(c.role == "exit" for c in cameras),
        })
        return {
            "cameras": [{"id": k, "name": names.get(k, k), **v} for k, v in sorted(per_cam.items())],
            "events_by_type": by_type,
            "zones": zones,
            "arrivals": arrivals,
        }

    # -- Settings (read-only; secrets never included) ---------------------------------------
    @router.get("/api/settings")
    def get_settings(_: str = Depends(require_login)):
        s = settings
        return {
            "event_slug": default_event(),
            "device": s.device,
            "yolo_model": s.yolo_model,
            "yolo_confidence": s.yolo_confidence,
            "detection_fps": s.detection_fps,
            "stream_fps": s.stream_fps,
            "reid_matcher": "body appearance (OSNet if installed, else colour); no face recognition",
            "reid_match_threshold": s.reid_match_threshold if s.reid_match_threshold is not None else "default",
            "reid_new_threshold": s.reid_new_threshold if s.reid_new_threshold is not None else "default",
            "min_track_frames": s.min_track_frames,
            "min_track_seconds": s.min_track_seconds,
            "crossing_debounce_seconds": s.crossing_debounce_seconds,
            "retention_days": s.retention_days,
            "photos_stored": "on this computer, in each event's People folder",
            "dashboard_user": s.dashboard_user,
            "redis": bool(s.redis_url),
        }

    return router
