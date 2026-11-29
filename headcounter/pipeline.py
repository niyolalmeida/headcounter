"""The processing loop: frames -> people -> IDs -> counts, photos, database.

Run it with:  python -m headcounter.pipeline
"""

from __future__ import annotations

import argparse
import logging
import signal
import time
from dataclasses import dataclass, field

import numpy as np

from .config import CameraConfig, Settings, load_cameras, load_env_file
from .counting import LineCounter, zone_for
from .identity import IdentityResolver, MemoryStore
from .photos import BestShotKeeper, crop

log = logging.getLogger("headcounter")

FACE_EVERY_N_FRAMES = 5     # face check per tracked person once identified
OUTFIT_EVERY_N_FRAMES = 10  # outfit embedding refresh once identified


class DryRunStore(MemoryStore):
    """MemoryStore plus no-op activity methods: run without PostgreSQL."""

    event_id = 0

    def upsert_camera(self, *a): ...
    def touch_persons(self, *a): ...
    def add_sighting(self, *a): ...
    def add_crossing(self, *a): ...
    def upsert_photo(self, *a): ...
    def save_counts(self, *a): ...
    def photo_scores(self):
        return []
    def last_counts(self):
        return None


@dataclass
class _CamState:
    cam: CameraConfig
    counter: LineCounter | None
    frames: int = 0
    fps: float = 0.0
    _fps_t: float = field(default_factory=time.time)
    _fps_n: int = 0


class Processor:
    def __init__(self, settings: Settings, cameras: list[CameraConfig], store, tracker, face_embedder, outfit_embedder, publisher=None, exporter=None, clock=time.time):
        self.s = settings
        self.store = store
        self.tracker = tracker
        self.face = face_embedder
        self.outfit = outfit_embedder
        self.publisher = publisher
        self.exporter = exporter
        self.clock = clock
        self.cams: dict[str, _CamState] = {}
        for c in cameras:
            counter = LineCounter(tuple(c.line[0]), tuple(c.line[1]), c.in_side) if c.role == "gate" else None
            self.cams[c.id] = _CamState(c, counter)
            store.upsert_camera(c.id, c.name, c.role)

        self.resolver = IdentityResolver(
            store,
            face_threshold=settings.face_match_threshold,
            outfit_threshold=settings.outfit_match_threshold,
            min_track_frames=settings.min_track_frames,
        )
        self.resolver.on_merge = self._on_merge
        self.photos = BestShotKeeper(settings.photo_root, settings.event_slug, settings.photo_min_height_px, settings.photo_replace_margin)
        self.photos.load_scores(store.photo_scores())

        # Restore counts after a restart / power cut.
        restored = store.last_counts()
        self.base_in, self.base_out = restored if restored else (0, 0)
        if restored:
            log.info("restored counts: in=%d out=%d, %d known guests", *restored, self.resolver.unique_count)

        self._last_seen: dict[str, float] = {}
        self._last_sighting: dict[tuple[str, str, str | None], float] = {}
        self._last_checkpoint = 0.0

    # -- counts ------------------------------------------------------------------
    @property
    def total_in(self) -> int:
        return self.base_in + sum(c.counter.count_in for c in self.cams.values() if c.counter)

    @property
    def total_out(self) -> int:
        return self.base_out + sum(c.counter.count_out for c in self.cams.values() if c.counter)

    def snapshot(self, streams: dict | None = None) -> dict:
        return {
            "event": self.s.event_slug,
            "event_name": self.s.event_name,
            "inside": max(0, self.total_in - self.total_out),
            "total_in": self.total_in,
            "total_out": self.total_out,
            "unique_guests": self.resolver.unique_count,
            "cameras": {
                cid: {
                    "name": st.cam.name or cid,
                    "role": st.cam.role,
                    "fps": round(st.fps, 1),
                    "connected": bool(streams[cid].connected) if streams and cid in streams else None,
                }
                for cid, st in self.cams.items()
            },
            "updated_at": self.clock(),
        }

    # -- per-frame work -------------------------------------------------------------
    def process(self, camera_id: str, image: np.ndarray, detections, now: float) -> None:
        st = self.cams[camera_id]
        st.frames += 1
        st._fps_n += 1
        if now - st._fps_t >= 2:
            st.fps = st._fps_n / (now - st._fps_t)
            st._fps_t, st._fps_n = now, 0

        h, w = image.shape[:2]
        boxes = [d.box for d in detections]
        visible = {d.track_id for d in detections}
        for i, d in enumerate(detections):
            person_crop = crop(image, d.box, pad=0.0)
            if person_crop.size == 0:
                continue
            known = self._track_person(camera_id, d.track_id)
            face = None
            if self.face is not None and person_crop.shape[0] >= 80 and (known is None or st.frames % FACE_EVERY_N_FRAMES == 0):
                face = self.face(person_crop)
            outfit = None
            if known is None or st.frames % OUTFIT_EVERY_N_FRAMES == 0:
                outfit = self.outfit(person_crop)

            pid = self.resolver.observe(
                camera_id, d.track_id, now,
                face=face.embedding if face else None,
                outfit=outfit,
                visible=visible,
            )

            foot = (((d.box[0] + d.box[2]) / 2) / w, d.box[3] / h)
            if st.counter is not None:
                direction = st.counter.update(d.track_id, foot, now)
                if direction:
                    self.store.add_crossing(camera_id, pid, direction, now)
                    log.info("%s %s at %s", pid or f"track {d.track_id}", direction.upper(), camera_id)

            if pid is None:
                continue
            self._last_seen[pid] = now
            zone = zone_for(foot, st.cam.zones) if st.cam.zones else None
            skey = (pid, camera_id, zone)
            if now - self._last_sighting.get(skey, 0) >= self.s.sighting_interval_seconds:
                self._last_sighting[skey] = now
                self.store.add_sighting(pid, camera_id, zone, now)

            # Photo: try when we've just looked at the face (frontal score known),
            # or every few frames for people whose face is not visible.
            if face is not None or st.frames % FACE_EVERY_N_FRAMES == 0:
                others = [b for j, b in enumerate(boxes) if j != i]
                res = self.photos.consider(pid, camera_id, image, d.box, others, face.frontal if face else None)
                if res:
                    self.store.upsert_photo(res.person_id, res.camera_id, res.path, res.score, res.width, res.height)
                    if self.exporter:
                        self.exporter.on_photo(res.person_id, res.camera_id, res.path, res.score)

    def _track_person(self, camera_id: str, track_id: int) -> str | None:
        tr = self.resolver._tracks.get((camera_id, track_id))
        return tr.person_id if tr else None

    def _on_merge(self, source: str, target: str) -> None:
        log.info("merged duplicate %s into %s", source, target)
        for res in self.photos.merge(source, target):
            self.store.upsert_photo(res.person_id, res.camera_id, res.path, res.score, res.width, res.height)

    # -- periodic -----------------------------------------------------------------------
    def maybe_checkpoint(self, now: float, streams: dict | None = None, force: bool = False) -> None:
        if not force and now - self._last_checkpoint < self.s.checkpoint_seconds:
            return
        self._last_checkpoint = now
        self.store.touch_persons(dict(self._last_seen))
        self._last_seen.clear()
        snap = self.snapshot(streams)
        self.store.save_counts(
            snap["inside"], snap["total_in"], snap["total_out"], snap["unique_guests"],
            {"cameras": snap["cameras"], "event_name": snap["event_name"]},
        )
        if self.publisher:
            self.publisher.publish(snap)
        self.resolver.end_stale_tracks(now)
        for st in self.cams.values():
            if st.counter:
                st.counter.prune(now)
        cutoff = now - 3600
        self._last_sighting = {k: v for k, v in self._last_sighting.items() if v > cutoff}


def run(settings: Settings, dry_run: bool = False, max_seconds: float | None = None) -> Processor:
    from .fotoowl import FotoOwlExporter
    from .ingest import CameraStream
    from .live import LivePublisher
    from .models import FaceEmbedder, OutfitEmbedder, PersonTracker

    cameras = load_cameras(settings.cameras_file)
    if dry_run:
        store = DryRunStore()
    else:
        from .db import Database, PostgresStore

        db = Database(settings.database_url)
        db.apply_schema()
        store = PostgresStore(db, settings.event_slug, settings.event_name)

    tracker = PersonTracker(settings.yolo_model, settings.device, settings.yolo_confidence)
    try:
        face = FaceEmbedder(settings.device, models_dir=settings.models_dir)
    except Exception as exc:  # noqa: BLE001
        log.warning("face recognition unavailable (%s); using outfit matching only", exc)
        face = None
    outfit = OutfitEmbedder(settings.device, settings.osnet_weights)
    publisher = None if dry_run else LivePublisher(settings.redis_url, settings.event_slug)
    exporter = FotoOwlExporter(settings.fotoowl_export_dir, settings.event_slug, settings.fotoowl_webhook_url, settings.fotoowl_webhook_secret, settings.fotoowl_api_key)

    proc = Processor(settings, cameras, store, tracker, face, outfit, publisher, exporter)
    streams = {c.id: CameraStream(c).start() for c in cameras}

    stopping = False

    def _stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    started = time.time()
    log.info("processing %d cameras for event %s", len(cameras), settings.event_slug)
    try:
        while not stopping:
            frames = [f for f in (s.latest() for s in streams.values()) if f is not None]
            now = time.time()
            if frames:
                results = tracker.detect_batch([f.camera_id for f in frames], [f.image for f in frames])
                for f, dets in zip(frames, results):
                    proc.process(f.camera_id, f.image, dets, f.timestamp)
            else:
                if all(s.finished.is_set() for s in streams.values()):
                    log.info("all video files finished")
                    break
                time.sleep(0.005)
            proc.maybe_checkpoint(now, streams)
            if max_seconds and now - started > max_seconds:
                break
    finally:
        proc.maybe_checkpoint(time.time(), streams, force=True)
        for s in streams.values():
            s.stop()
        snap = proc.snapshot()
        log.info("final: unique guests=%d inside=%d in=%d out=%d", snap["unique_guests"], snap["inside"], snap["total_in"], snap["total_out"])
    return proc


def main() -> None:
    ap = argparse.ArgumentParser(description="Headcounter camera processor")
    ap.add_argument("--cameras", help="cameras YAML (default: $CAMERAS_FILE)")
    ap.add_argument("--dry-run", action="store_true", help="run without PostgreSQL/Redis (nothing is saved except photos)")
    ap.add_argument("--max-seconds", type=float, default=None)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    load_env_file()
    settings = Settings()
    if args.cameras:
        settings.cameras_file = args.cameras
    run(settings, dry_run=args.dry_run, max_seconds=args.max_seconds)


if __name__ == "__main__":
    main()
