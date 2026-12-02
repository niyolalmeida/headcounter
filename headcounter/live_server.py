"""The processor's private web server (this computer only).

The dashboard talks to it to get live video and detection data; browsers
never connect to it directly. It listens on 127.0.0.1:PROCESSOR_PORT
(8001) and every request must carry the shared internal token.

  GET /internal/updates?event=E&since=N   detection boxes, camera health and
                                          activity events of event E newer than N (long-poll)
  GET /internal/stream/{camera}?event=E   MJPEG video (only encoded while watched)
  GET /internal/frame/{camera}?event=E    one JPEG (for drawing zones)
  GET /internal/sessions                  the running event sessions and load

Every running event has its own LiveHub (HubRegistry), so one event's
cameras, boxes and activity never appear in another event's stream, even when
two events have a camera with the same id. Without ?event= the processor-wide
hub is used (summary of all sessions).
"""

from __future__ import annotations

import logging
import secrets
import threading
import time

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import Response, StreamingResponse

from .config import Settings
from .events import LiveHub

log = logging.getLogger(__name__)
BOUNDARY = "frame"


class HubRegistry:
    """The processor-wide hub plus one LiveHub per running event session."""

    def __init__(self, root: LiveHub | None = None):
        self.root = root or LiveHub()
        self._hubs: dict[str, LiveHub] = {}
        self._cond = threading.Condition()

    def add(self, event: str) -> LiveHub:
        with self._cond:
            hub = self._hubs[event] = LiveHub()
            self._cond.notify_all()
            return hub

    def remove(self, event: str) -> None:
        with self._cond:
            self._hubs.pop(event, None)
            self._cond.notify_all()

    def events(self) -> list[str]:
        with self._cond:
            return list(self._hubs)

    def get(self, event: str | None, wait: float = 0.0) -> LiveHub | None:
        """The hub of `event` (the processor-wide one when empty). An event that
        isn't running yet is waited for up to `wait` seconds (long-poll)."""
        if not event:
            return self.root
        deadline = time.monotonic() + wait
        with self._cond:
            while event not in self._hubs:
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._cond.wait(left)
            return self._hubs[event]


def idle_snapshot(event: str) -> dict:
    """What a dashboard gets for an event the processor isn't running."""
    return {"boot": f"idle:{event}", "version": 0, "events": [], "detections": {}, "cameras": {}, "removed": [],
            "summary": None, "running": False}


def create_app(hubs, token: str) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    if isinstance(hubs, LiveHub):
        hubs = HubRegistry(hubs)
    hub = hubs.root

    def check(x_internal_token: str | None) -> None:
        if not x_internal_token or not secrets.compare_digest(x_internal_token, token):
            raise HTTPException(status_code=403)

    @app.get("/internal/health")
    def health(x_internal_token: str | None = Header(default=None)):
        check(x_internal_token)
        return {"ok": True, "version": hub.version, "events": hubs.events()}

    @app.get("/internal/sessions")
    def sessions(x_internal_token: str | None = Header(default=None)):
        check(x_internal_token)
        return {"events": hubs.events(), "summary": hub.summary or None}

    @app.get("/internal/updates")
    def updates(since: int = 0, timeout: float = Query(default=10.0, le=30), boot: str = "", event: str = "",
                x_internal_token: str | None = Header(default=None)):
        check(x_internal_token)
        h = hubs.get(event, wait=timeout if boot.startswith("idle:") or since > 0 else 0.0)
        if h is None:
            return idle_snapshot(event)
        if since <= 0 or (boot and boot != h.boot):
            return h.snapshot()  # first call, the processor restarted, or the event (re)started
        return h.updates(since, timeout)

    def hub_of(event: str) -> LiveHub:
        h = hubs.get(event)
        if h is None:
            raise HTTPException(status_code=404, detail="this event isn't running")
        return h

    @app.get("/internal/frame/{camera_id}")
    def frame(camera_id: str, event: str = "", x_internal_token: str | None = Header(default=None)):
        check(x_internal_token)
        hub = hub_of(event)
        hub.viewers[camera_id] += 1
        try:
            item = hub.next_jpeg(camera_id, 0, timeout=8)
        finally:
            hub.viewers[camera_id] -= 1
        if not item:
            raise HTTPException(status_code=404, detail="no video from this camera right now")
        return Response(item[1], media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/internal/stream/{camera_id}")
    def stream(camera_id: str, event: str = "", x_internal_token: str | None = Header(default=None)):
        check(x_internal_token)
        hub = hub_of(event)

        def gen():
            hub.viewers[camera_id] += 1
            last = 0
            started = time.monotonic()
            try:
                while True:
                    item = hub.next_jpeg(camera_id, last, timeout=5)
                    if item is None:
                        # A camera saved a moment ago appears within a few
                        # seconds; one that was removed ends the stream.
                        if camera_id not in hub.cameras and time.monotonic() - started > 30:
                            return
                        if event and hubs.get(event) is not hub:
                            return  # the event ended (or restarted): this stream is over
                        continue
                    last, data = item
                    yield (
                        f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(data)}\r\n\r\n".encode()
                        + data + b"\r\n"
                    )
            finally:
                hub.viewers[camera_id] -= 1

        return StreamingResponse(
            gen(),
            media_type=f"multipart/x-mixed-replace; boundary={BOUNDARY}",
            headers={"Cache-Control": "no-store"},
        )

    return app


def start_live_server(hub, settings: Settings) -> threading.Thread | None:
    """Run the private server in a background thread of the processor."""
    try:
        import uvicorn
    except ImportError:  # pragma: no cover
        log.warning("uvicorn missing: live video disabled")
        return None
    app = create_app(hub, settings.internal_token)
    config = uvicorn.Config(app, host=settings.processor_bind, port=settings.processor_port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)

    def _run():
        try:
            server.run()
        except SystemExit:
            log.error("live video server could not start on port %d (already in use?)", settings.processor_port)
        except Exception as exc:  # noqa: BLE001
            log.error("live video server stopped: %s", exc)

    t = threading.Thread(target=_run, name="live-server", daemon=True)
    t.start()
    log.info("live video for the dashboard on %s:%d", settings.processor_bind, settings.processor_port)
    return t
