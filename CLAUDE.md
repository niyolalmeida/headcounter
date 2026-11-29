# Headcounter

De-duplicated guest headcount from venue CCTV for wedding caterers. See README.md for the full design.

## Layout
- `headcounter/pipeline.py` main loop; `Processor` holds per-camera state and is testable with fake models.
- `identity.py` assigns anonymous person IDs (`000001`) from body appearance only: NO face recognition. A camera track is never a person: confirm over several frames/samples, decide on the averaged vector, (match, new) threshold band with an uncertain band that goes to review and is never counted. Pure numpy, no ML imports.
- `counting.py`: `LineCounter` (multi-frame side confirmation) + `PersonBook` (per-person entries/exits with debounce). Crossings of unconfirmed tracks wait, then become confirmed or `unresolved`.
- `storage.py`: People folders `<EVENTS_ROOT>/<event>/People/<id>/person_<id>_<camera>.jpg` + `metadata.json`, `Review/`. DB is the source of truth; People page edits (`people_api.py`) reach the processor via `sync_identity()`.
- `models.py` is the only module importing ultralytics/torchreid/onnxruntime, all lazily.
- DEVICE: `cuda:0` (NVIDIA, Ultralytics track), `directml` (AMD/Intel on Windows: YOLO exported to ONNX, ONNX Runtime DirectML + supervision ByteTrack), `cpu`.
- `db.py` PostgreSQL (psycopg 3, plain Postgres, embeddings as REAL[]), autocommit; schema in `db/init/001_schema.sql` (idempotent).
- Live monitoring: processor runs `live_server.py` (127.0.0.1:8001, X-Internal-Token derived from DATABASE_URL+DASHBOARD_PASSWORD) with `events.LiveHub`; dashboard's `cameras_api.ProcessorLink` long-polls it and fans out on `/ws/cameras`, proxies MJPEG at `/api/cameras/{id}/stream`. Boxes are normalised; video = analysed frames.
- Cameras live in `config/cameras.yaml`, edited via `camera_manager.CameraManager` (dashboard) and hot-reloaded by the processor. Never return or log RTSP passwords: use `mask_source`/`redact`.
- Frontend is plain JS (`static/app.js`, no build). Browser check: `tests/frontend/cameras_check.js`.
- Default deployment is systemd on Ubuntu (`deploy/systemd`, `scripts/setup_ubuntu.sh`); Docker is optional.

## Commands
- Tests: `pip install -r requirements-dev.txt && pytest` (no GPU needed)
- DB tests: `HEADCOUNTER_TEST_DATABASE_URL=postgresql://... pytest tests/test_db.py`
- Replay a video without DB: `python -m headcounter.pipeline --cameras config/cameras.replay.yaml --dry-run`
- Dashboard: `uvicorn headcounter.api:app --port 8000`
- Browser check (needs running processor + dashboard + a camera): `HC_PASSWORD=.. HC_SOURCE=.. node tests/frontend/cameras_check.js`
- Reset dashboard password: `python -m headcounter.admin reset-password [--password X] [--env .env]`

## Rules
- Store no personal data beyond photo crops and embeddings (no names/contacts).
- Every write that matters after a power cut must be committed to PostgreSQL immediately; photos are written atomically.
- Keep heavy ML imports lazy so tests run without them.
- No fake/sample camera feeds or simulated events or counts in the UI.
