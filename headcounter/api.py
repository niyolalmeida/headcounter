"""Dashboard and API (FastAPI).

Run:  uvicorn headcounter.api:app --host 0.0.0.0 --port 8000

Everything except /healthz requires the DASHBOARD_USER / DASHBOARD_PASSWORD
login, because the photos are of real guests.
"""

from __future__ import annotations

import asyncio
import json
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from fastapi.responses import HTMLResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from .config import Settings, load_env_file
from .live import live_key

load_env_file()
settings = Settings()
scheduler = None


@asynccontextmanager
async def lifespan(_app):
    """The event scheduler starts and stops with the dashboard. It reconciles
    events at once on startup (events due or overdue while the PC was off),
    then checks every SCHEDULER_INTERVAL_SECONDS. HC_SCHEDULER=off disables it
    (for a second dashboard pointing at the same database it is not needed:
    an advisory lock already lets only one act)."""
    import logging
    import os

    global scheduler
    if os.environ.get("HC_SCHEDULER", "on").lower() not in ("0", "off", "false", "no"):
        from .event_schedule import EventScheduler
        from .storage import events_root as _events_root

        try:
            db().apply_schema()
        except Exception as exc:  # noqa: BLE001 - the database may come up later
            logging.getLogger(__name__).warning("schema not applied yet: %s", exc)
        scheduler = EventScheduler(settings.database_url, settings.scheduler_interval_seconds, _events_root(settings))
        scheduler.start()
    try:
        yield
    finally:
        if scheduler:
            scheduler.stop()


app = FastAPI(title="Headcounter", docs_url=None, redoc_url=None, lifespan=lifespan)
security = HTTPBasic()
STATIC = Path(__file__).parent / "static"


def _check(credentials: HTTPBasicCredentials) -> bool:
    if not settings.dashboard_password:
        return False
    ok_user = secrets.compare_digest(credentials.username.encode(), settings.dashboard_user.encode())
    ok_pass = secrets.compare_digest(credentials.password.encode(), settings.dashboard_password.encode())
    return ok_user and ok_pass


def require_login(credentials: HTTPBasicCredentials = Depends(security)) -> str:
    if not _check(credentials):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Login required (set DASHBOARD_PASSWORD on the server)",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username


# -- data sources ----------------------------------------------------------------
_db = None
_redis = None


def db():
    global _db
    if _db is None:
        from .db import Database

        _db = Database(settings.database_url, retries=2)
    return _db


def redis_client():
    global _redis
    if _redis is None:
        import redis

        _redis = redis.Redis.from_url(settings.redis_url, socket_timeout=1, socket_connect_timeout=1)
    return _redis


def default_event() -> str:
    """The event shown when the page doesn't name one: the running event,
    else the most recently created one, else EVENT_SLUG from .env."""
    try:
        row = db().execute(
            "SELECT slug FROM events ORDER BY (status = 'running') DESC, created_at DESC, id DESC LIMIT 1", fetch="one")
        if row:
            return row[0]
    except Exception:  # noqa: BLE001 - no database yet
        pass
    return settings.event_slug


def event_info(slug: str) -> dict:
    try:
        row = db().execute("SELECT name, host, status FROM events WHERE slug = %s", (slug,), fetch="one")
    except Exception:  # noqa: BLE001
        row = None
    return {"event_name": row[0], "event_host": row[1], "event_status": row[2]} if row else {}


def event_id(slug: str) -> int | None:
    row = db().execute("SELECT id FROM events WHERE slug = %s", (slug,), fetch="one")
    return row[0] if row else None


def live_snapshot(slug: str) -> dict:
    snap = _live_snapshot(slug)
    snap.update(event_info(slug))
    return snap


def _live_snapshot(slug: str) -> dict:
    if settings.redis_url:
        try:
            raw = redis_client().get(live_key(slug))
            if raw:
                return json.loads(raw)
        except Exception:  # noqa: BLE001 - fall back to the database
            pass
    eid = event_id(slug)
    if eid is None:
        return {"event": slug, "inside": 0, "total_in": 0, "total_out": 0, "unique_guests": 0, "cameras": {}, "source": "none"}
    row = db().execute(
        """SELECT inside, total_in, total_out, unique_guests, extract(epoch from at), detail
           FROM counts WHERE event_id = %s ORDER BY at DESC LIMIT 1""",
        (eid,),
        fetch="one",
    )
    if not row:
        return {"event": slug, "inside": 0, "total_in": 0, "total_out": 0, "unique_guests": 0, "cameras": {}, "source": "database"}
    detail = row[5] or {}
    return {
        "event": slug,
        "event_name": detail.get("event_name"),
        "inside": row[0],
        "total_in": row[1],
        "total_out": row[2],
        "unique_guests": row[3],
        "total_detections": detail.get("total_detections"),
        "pending_review": detail.get("pending_review", 0),
        "unresolved_crossings": detail.get("unresolved_crossings", 0),
        "unresolved_observations": detail.get("unresolved_crossings", 0) + detail.get("pending_review", 0),
        "updated_at": float(row[4]),
        "cameras": detail.get("cameras", {}),
        "source": "database",
    }


# -- routes ----------------------------------------------------------------------------
@app.get("/healthz")
def healthz():
    return {"ok": True}


# The page, its stylesheet and its script are all UTF-8. They are read as
# bytes and sent with an explicit charset, never through the system's default
# text encoding or file-type registry: on Windows those are cp1252 and
# whatever the registry says for .css/.js (often text/plain), which broke the
# page (garbled symbols, no styling, no script).
UTF8 = "; charset=utf-8"
NO_CACHE = {"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"}


def static_text(name: str) -> str:
    return (STATIC / name).read_bytes().decode("utf-8")


def page_html() -> str:
    """index.html with the stylesheet and script inlined, so the page works
    even if a browser, proxy or antivirus mishandles separate files."""
    html = static_text("index.html")
    css, js = static_text("app.css"), static_text("app.js")
    html = html.replace('<link rel="stylesheet" href="app.css">', f"<style>\n{css}\n</style>", 1)
    html = html.replace('<script src="app.js"></script>', f"<script>\n{js}\n</script>", 1)
    return html


@app.get("/", response_class=HTMLResponse)
def index(_: str = Depends(require_login)):
    return Response(page_html().encode("utf-8"), media_type="text/html" + UTF8, headers=NO_CACHE)


@app.get("/api/live")
def api_live(event: str = Query(default=None), _: str = Depends(require_login)):
    return live_snapshot(event or default_event())


@app.get("/api/zones")
def api_zones(event: str = Query(default=None), _: str = Depends(require_login)):
    """How many different guests were seen in each zone (e.g. buffet)."""
    eid = event_id(event or default_event())
    if eid is None:
        return {}
    rows = db().execute(
        """SELECT zone, count(DISTINCT person_id) FROM sightings
           WHERE event_id = %s AND zone IS NOT NULL GROUP BY zone""",
        (eid,),
        fetch="all",
    )
    return {z: n for z, n in rows}


@app.get("/api/history")
def api_history(event: str = Query(default=None), _: str = Depends(require_login)):
    """Count over time, one point per minute."""
    eid = event_id(event or default_event())
    if eid is None:
        return []
    rows = db().execute(
        """SELECT date_trunc('minute', at) AS m, max(inside), max(unique_guests)
           FROM counts WHERE event_id = %s GROUP BY m ORDER BY m""",
        (eid,),
        fetch="all",
    )
    return [{"t": r[0].isoformat(), "inside": r[1], "unique_guests": r[2]} for r in rows]


def ws_authorized(ws: WebSocket) -> bool:
    # Browsers re-send the page's Basic-auth login on the WebSocket upgrade.
    import base64

    auth = ws.headers.get("authorization", "")
    try:
        user, _, pw = base64.b64decode(auth.split(" ", 1)[1]).decode().partition(":")
        return _check(HTTPBasicCredentials(username=user, password=pw))
    except Exception:  # noqa: BLE001
        return False


@app.get("/static/{name}")
def static_file(name: str, _: str = Depends(require_login)):
    allowed = {"app.js": "text/javascript", "app.css": "text/css"}
    if name not in allowed:
        raise HTTPException(status_code=404)
    return Response((STATIC / name).read_bytes(), media_type=allowed[name] + UTF8, headers=NO_CACHE)


FONTS = {"geist.woff2", "geist-mono.woff2", "instrument-serif.woff2", "mona-sans.woff2"}


@app.get("/static/fonts/{name}")
def font_file(name: str, _: str = Depends(require_login)):
    """The page's typefaces, served from this computer (works without internet)."""
    if name not in FONTS:
        raise HTTPException(status_code=404)
    return Response((STATIC / "fonts" / name).read_bytes(), media_type="font/woff2",
                    headers={"Cache-Control": "max-age=604800", "X-Content-Type-Options": "nosniff"})


@app.websocket("/ws/live")
async def ws_live(ws: WebSocket):
    ok = ws_authorized(ws)
    if not ok:
        await ws.close(code=4401)
        return
    await ws.accept()
    slug = ws.query_params.get("event") or default_event()
    try:
        while True:
            snap = await asyncio.to_thread(live_snapshot, slug)
            await ws.send_json(snap)
            await asyncio.sleep(1)
    except WebSocketDisconnect:
        return


# Cameras, Detection Logs, Analytics and Settings pages.
from .cameras_api import build_router  # noqa: E402

camera_router = build_router(settings, require_login, db, event_id, ws_authorized, default_event)
app.include_router(camera_router)

# People page: one folder per confirmed guest, and the review queue.
from .people_api import build_people_router  # noqa: E402

app.include_router(build_people_router(settings, require_login, db, event_id, default_event))

# Events: create, list, reopen, start and stop.
from .events_api import build_events_router  # noqa: E402

app.include_router(build_events_router(settings, require_login, db))

# Permanent Camera Setup (configure the venue's cameras once).
from .camera_setup_api import build_camera_setup_router  # noqa: E402

app.include_router(build_camera_setup_router(settings, require_login, db, camera_router.links))

# Event workspace: People profiles, photos, downloads, overview (all event-scoped).
from .event_people_api import build_event_people_router  # noqa: E402

app.include_router(build_event_people_router(settings, require_login, db, live_snapshot))

# People data ZIP (every guest of one event, photos by zone + metadata).
from .people_export import build_people_export_router  # noqa: E402

app.include_router(build_people_export_router(settings, require_login, db))
