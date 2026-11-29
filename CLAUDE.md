# Headcounter

De-duplicated guest headcount from venue CCTV for wedding caterers. See README.md for the full design.

## Layout
- `headcounter/pipeline.py` main loop; `Processor` holds per-camera state and is testable with fake models.
- `identity.py` assigns unique person IDs (face first, outfit fallback, merges). Pure numpy, no ML imports.
- `models.py` is the only module importing ultralytics/insightface/torchreid/onnxruntime, all lazily.
- DEVICE: `cuda:0` (NVIDIA, Ultralytics track), `directml` (AMD/Intel on Windows: YOLO exported to ONNX, ONNX Runtime DirectML + supervision ByteTrack), `cpu`.
- `db.py` PostgreSQL (psycopg 3, plain Postgres, embeddings as REAL[]), autocommit; schema in `db/init/001_schema.sql` (idempotent).
- Default deployment is systemd on Ubuntu (`deploy/systemd`, `scripts/setup_ubuntu.sh`); Docker is optional.

## Commands
- Tests: `pip install -r requirements-dev.txt && pytest` (no GPU needed)
- DB tests: `HEADCOUNTER_TEST_DATABASE_URL=postgresql://... pytest tests/test_db.py`
- Replay a video without DB: `python -m headcounter.pipeline --cameras config/cameras.replay.yaml --dry-run`
- Dashboard: `uvicorn headcounter.api:app --port 8000`

## Rules
- Store no personal data beyond photo crops and embeddings (no names/contacts).
- Every write that matters after a power cut must be committed to PostgreSQL immediately; photos are written atomically.
- Keep heavy ML imports lazy so tests run without them.
