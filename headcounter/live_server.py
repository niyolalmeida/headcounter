"""The processor's private web server (this computer only).

The dashboard talks to it to get live video and detection data; browsers
never connect to it directly. It listens on 127.0.0.1:PROCESSOR_PORT
(8001) and every request must carry the shared internal token.

  GET /internal/updates?since=N   detection boxes, camera health and
                                  activity events newer than N (long-poll)
  GET /internal/stream/{camera}   MJPEG video (only encoded while watched)
  GET /internal/frame/{camera}    one JPEG (for drawing zones)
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


def create_app(hub: LiveHub, token: str) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def check(x_internal_token: str | None) -> None:
        if not x_internal_token or not secrets.compare_digest(x_internal_token, token):
            raise HTTPException(status_code=403)

    @app.get("/internal/health")
    def health(x_internal_token: str | None = Header(default=None)):
        check(x_internal_token)
        return {"ok": True, "version": hub.version}

    @app.get("/internal/updates")
    def updates(since: int = 0, timeout: float = Query(default=10.0, le=30), boot: str = "",
                x_internal_token: str | None = Header(default=None)):
        check(x_internal_token)
        if since <= 0 or (boot and boot != hub.boot):
            return hub.snapshot()  # first call, or the processor restarted since
        return hub.updates(since, timeout)

    @app.get("/internal/frame/{camera_id}")
    def frame(camera_id: str, x_internal_token: str | None = Header(default=None)):
        check(x_internal_token)
        hub.viewers[camera_id] += 1
        try:
            item = hub.next_jpeg(camera_id, 0, timeout=8)
        finally:
            hub.viewers[camera_id] -= 1
        if not item:
            raise HTTPException(status_code=404, detail="no video from this camera right now")
        return Response(item[1], media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/internal/stream/{camera_id}")
    def stream(camera_id: str, x_internal_token: str | None = Header(default=None)):
        check(x_internal_token)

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


def start_live_server(hub: LiveHub, settings: Settings) -> threading.Thread | None:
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
