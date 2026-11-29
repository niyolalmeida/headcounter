"""Dashboard and API (FastAPI).

Run:  uvicorn headcounter.api:app --host 0.0.0.0 --port 8000

Everything except /healthz requires the DASHBOARD_USER / DASHBOARD_PASSWORD
login, because the photos are of real guests.
"""

from __future__ import annotations

import asyncio
import json
import secrets
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from .config import Settings, load_env_file
from .live import live_key

load_env_file()
settings = Settings()
app = FastAPI(title="Headcounter", docs_url=None, redoc_url=None)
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


def event_id(slug: str) -> int | None:
    row = db().execute("SELECT id FROM events WHERE slug = %s", (slug,), fetch="one")
    return row[0] if row else None


def live_snapshot(slug: str) -> dict:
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
        "updated_at": float(row[4]),
        "cameras": detail.get("cameras", {}),
        "source": "database",
    }


# -- routes ----------------------------------------------------------------------------
@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def index(_: str = Depends(require_login)):
    return (STATIC / "index.html").read_text()


@app.get("/api/live")
def api_live(event: str = Query(default=None), _: str = Depends(require_login)):
    return live_snapshot(event or settings.event_slug)


@app.get("/api/persons")
def api_persons(
    event: str = Query(default=None),
    limit: int = Query(default=200, le=1000),
    offset: int = 0,
    _: str = Depends(require_login),
):
    slug = event or settings.event_slug
    eid = event_id(slug)
    if eid is None:
        return {"persons": [], "total": 0}
    rows = db().execute(
        """SELECT p.id, p.first_seen, p.last_seen, p.first_camera,
                  COALESCE(json_agg(json_build_object('camera', ph.camera_id, 'score', ph.score))
                           FILTER (WHERE ph.camera_id IS NOT NULL), '[]')
           FROM persons p LEFT JOIN photos ph ON ph.event_id = p.event_id AND ph.person_id = p.id
           WHERE p.event_id = %s AND p.merged_into IS NULL
           GROUP BY p.id, p.first_seen, p.last_seen, p.first_camera
           ORDER BY p.id LIMIT %s OFFSET %s""",
        (eid, limit, offset),
        fetch="all",
    )
    total = db().execute("SELECT count(*) FROM persons WHERE event_id = %s AND merged_into IS NULL", (eid,), fetch="one")[0]
    return {
        "total": total,
        "persons": [
            {
                "id": r[0],
                "first_seen": r[1].isoformat(),
                "last_seen": r[2].isoformat(),
                "first_camera": r[3],
                "photos": [
                    {"camera": p["camera"], "score": p["score"], "url": f"/photos/{slug}/{r[0]}/{p['camera']}.jpg"}
                    for p in r[4]
                ],
            }
            for r in rows
        ],
    }


@app.get("/api/zones")
def api_zones(event: str = Query(default=None), _: str = Depends(require_login)):
    """How many different guests were seen in each zone (e.g. buffet)."""
    eid = event_id(event or settings.event_slug)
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
    eid = event_id(event or settings.event_slug)
    if eid is None:
        return []
    rows = db().execute(
        """SELECT date_trunc('minute', at) AS m, max(inside), max(unique_guests)
           FROM counts WHERE event_id = %s GROUP BY m ORDER BY m""",
        (eid,),
        fetch="all",
    )
    return [{"t": r[0].isoformat(), "inside": r[1], "unique_guests": r[2]} for r in rows]


@app.get("/photos/{event}/{person}/{camera}.jpg")
def photo(event: str, person: str, camera: str, _: str = Depends(require_login)):
    root = Path(settings.photo_root).resolve()
    path = (root / event / person / f"{camera}.jpg").resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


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
    return FileResponse(STATIC / name, media_type=allowed[name], headers={"Cache-Control": "no-cache"})


@app.websocket("/ws/live")
async def ws_live(ws: WebSocket):
    ok = ws_authorized(ws)
    if not ok:
        await ws.close(code=4401)
        return
    await ws.accept()
    slug = ws.query_params.get("event") or settings.event_slug
    try:
        while True:
            snap = await asyncio.to_thread(live_snapshot, slug)
            await ws.send_json(snap)
            await asyncio.sleep(1)
    except WebSocketDisconnect:
        return


# Cameras, Detection Logs, Analytics and Settings pages.
from .cameras_api import build_router  # noqa: E402

camera_router = build_router(settings, require_login, db, event_id, ws_authorized)
app.include_router(camera_router)
