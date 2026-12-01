# Headcounter

De-duplicated guest headcount from venue CCTV for wedding caterers. See README.md for the full design.

## Layout
- `headcounter/pipeline.py` main loop; `Processor` holds per-camera state and is testable with fake models.
- `identity.py` assigns anonymous person IDs (`GUEST_001`, `format_person_id`/`parse_person_id`) from body appearance only: NO face recognition. A camera track is never a person: confirm over several frames/samples, decide on the averaged vector, (match, new) threshold band with an uncertain band that goes to review and is never counted. Borderline matches below the match threshold (down to `transit_floor`) are accepted only for a clear best guest "in transit" (seen on another camera within `TRANSITION_SECONDS`, route allowed by camera roles). Gallery keeps up to 8 views per camera per person. Pure numpy, no ML imports.
- `colour.py`: per-camera grey-world white balance + gamma (`CameraColour`), applied to crops before embedding only (never to saved photos). Pipeline samples appearance only from clean views (`Processor._clean_view`: size, shape, confidence, overlap, not cut off, sharp).
- `counting.py`: `LineCounter` (multi-frame side confirmation) + `PersonBook` (per-person entries/exits with debounce). Crossings of unconfirmed tracks wait, then become confirmed or `unresolved`.
- `storage.py`: People folders `<EVENTS_ROOT>/<event>/People/GUEST_001/photos/G-0001_<ZONE>_01.jpg` (`display_code`, `zone_key`, `zone_photo_path`; `write_bytes_new` never overwrites) + `metadata.json`, `Review/`. DB is the source of truth (`photos.zone`, `captured_at`; PK includes `slot`); People page edits (`people_api.py`) reach the processor via `sync_identity()`.
- `photos.py` `PhotoCapture`: background thread + bounded queue (drops, never blocks the camera loop); up to `PHOTOS_PER_CAMERA` (3) per zone, best crop per `PHOTO_MIN_GAP_SECONDS` moment; emits `photo_captured`. `BestShotKeeper` still picks the in-thread crop for unconfirmed tracks.
- `camera_setup.py` / `camera_setup_api.py`: permanent Camera Setup (`saved_cameras`); `create_event` copies enabled cameras into the event's `cameras` rows (`library_id`), which are the event's own snapshot; `reset_event_camera`, `/cameras/from-setup`. Seeded once from the latest event (`app_settings.camera_setup_seeded`).
- `event_people_api.py`: event-scoped `/api/events/{slug}/overview|people|people/{id}|photos|download|export|unmatched`; profile DELETE needs `{"confirm": "G-0001"}`, removes photos + embeddings, sets `persons.profile_deleted_at`, keeps counts. Never return file-system paths.
- `models.py` is the only module importing ultralytics/onnxruntime/torch, all lazily; `osnet.py` (OSNet network, plain PyTorch, adapted from torchreid, MIT) is imported only from there. torchreid is NOT a dependency (its install needs a C++ compiler and failed on Windows, silently falling back to colour). `find_osnet_weights` takes OSNET_WEIGHTS or any `osnet*.pth` in MODELS_DIR. Startup logs the matcher + thresholds; every re-ID decision is logged (`pipeline.describe_decision`).
- DEVICE: `cuda:0` (NVIDIA, Ultralytics track), `directml` (AMD/Intel on Windows: YOLO exported to ONNX, ONNX Runtime DirectML + supervision ByteTrack), `cpu`.
- `db.py` PostgreSQL (psycopg 3, plain Postgres, embeddings as REAL[]), autocommit; schema in `db/init/001_schema.sql` (idempotent).
- Live monitoring: processor runs `live_server.py` (127.0.0.1:8001, X-Internal-Token derived from DATABASE_URL+DASHBOARD_PASSWORD) with `events.LiveHub`; dashboard's `cameras_api.ProcessorLink` long-polls it and fans out on `/ws/cameras`, proxies MJPEG at `/api/cameras/{id}/stream`. Boxes are normalised; video = analysed frames.
- Events (`event_registry.py`, `events_api.py`): created on the website (name + host, idempotent `request_id`), permanent slug = Event ID, statuses setup/running/stopped, one running at a time (partial unique index). The processor (`pipeline.run`) follows the running event and switches sessions without a restart; `--cameras FILE`/`--dry-run` replay YAML as EVENT_SLUG instead.
- Cameras live in PostgreSQL per event (`camera_manager.DbCameraManager`); every write is one transaction that bumps `events.cameras_version`, which the processor polls. Roles: `entry` (counts in only), `exit` (out only), `monitoring` (never counts). `config/cameras.yaml` is imported once and renamed. Never return or log RTSP passwords: use `mask_source`/`redact`.
- Attendance ledger = `crossings`, deduplicated by `dedupe_key` (unique per event).
- Frontend is plain JS (`static/app.js`, no build; `api.py` inlines CSS/JS into index.html, served as UTF-8; fonts self-hosted in `static/fonts`). Hash routes: app `#/events`, `#/cameras` (Camera Setup, line editor with draggable ends), `#/settings`; event `#/e/<slug>/overview|live|people|people/GUEST_001|people/review|activity|settings`. Tokens and rules: `docs/design-system.md`.
- Default deployment is systemd on Ubuntu (`deploy/systemd`, `scripts/setup_ubuntu.sh`); Docker is optional.

## Commands
- Tests: `pip install -r requirements-dev.txt && pytest` (no GPU needed)
- DB + acceptance tests: `HEADCOUNTER_TEST_DATABASE_URL=postgresql://... pytest` (`tests/test_acceptance.py` follows the spec groups A–F)
- Replay a video without DB: `python -m headcounter.pipeline --cameras config/cameras.replay.yaml --dry-run`
- Dashboard: `uvicorn headcounter.api:app --port 8000`
- Browser checks (need running processor + dashboard + cameras): `HC_PASSWORD=.. HC_SOURCES=a,b,c node tests/frontend/journey_check.js` (whole journey, starts a test event), `HC_PASSWORD=.. HC_SOURCE=.. node tests/frontend/cameras_check.js` (Camera Setup)
- Cross-camera re-ID test (one person ENTRY->...->EXIT, PASS/FAIL report in data/reid_tests/): `python -m headcounter.reid_test [--event SLUG] [--steps a,b,c,d] [--record]` or `--videos entry=..mp4 hall=.. buffet=.. exit=..` (`hc reid-test` on Windows); results go to a new stopped "Re-ID test" event, `--no-db` keeps them out of PostgreSQL.
- Reset dashboard password: `python -m headcounter.admin reset-password [--password X] [--env .env]`

## Rules
- Store no personal data beyond photo crops and embeddings (no names/contacts).
- Every write that matters after a power cut must be committed to PostgreSQL immediately; photos are written atomically.
- Keep heavy ML imports lazy so tests run without them.
- No fake/sample camera feeds or simulated events or counts in the UI.
