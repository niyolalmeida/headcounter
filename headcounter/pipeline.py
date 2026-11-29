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

from .config import CameraConfig, Settings, load_env_file
from .counting import LineCounter, zone_for
from .events import DetectionEventService, LiveHub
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
    def add_detection_event(self, *a): ...
    def photo_scores(self):
        return []
    def last_counts(self):
        return None


@dataclass
class _CamState:
    cam: CameraConfig
    counter: LineCounter | None
    frames: int = 0
    fps: float = 0.0              # frames analysed per second
    _fps_t: float = field(default_factory=time.time)
    _fps_n: int = 0
    # Statistics shown on the Cameras page. Detections, camera tracks and
    # guests are different things and are counted separately.
    total_detections: int = 0     # person boxes found, summed over all analysed frames
    tracks_created: int = 0       # camera-local tracks started (ByteTrack IDs)
    people_now: int = 0           # people in the latest analysed frame
    guests_seen: set = field(default_factory=set)      # guest IDs identified on this camera
    guests_matched: set = field(default_factory=set)   # ...of which re-ID matched to an existing guest
    uncertain: int = 0            # identity decisions flagged as uncertain
    last_analysed_at: float = 0.0
    tracks: dict = field(default_factory=dict)          # track_id -> _TrackInfo


@dataclass
class _TrackInfo:
    first_seen: float
    last_seen: float
    confidence: float
    zone: str | None = None
    match: str | None = None        # new | matched | uncertain | merged
    similarity: float | None = None
    last_update_event: float = 0.0


TRACK_LOST_AFTER = 1.5        # seconds unseen before "left the camera view"
TRACK_UPDATE_EVERY = 30.0     # seconds between "track updated" events for a long-lived track


class Processor:
    def __init__(self, settings: Settings, cameras: list[CameraConfig], store, tracker, face_embedder, outfit_embedder, publisher=None, exporter=None, clock=time.time, hub: LiveHub | None = None):
        self.s = settings
        self.store = store
        self.tracker = tracker
        self.face = face_embedder
        self.outfit = outfit_embedder
        self.publisher = publisher
        self.exporter = exporter
        self.clock = clock
        self.hub = hub or LiveHub()
        self.camera_names: dict[str, str] = {}
        self.events = DetectionEventService(self.hub, store, self.camera_names, clock=clock)
        self.cams: dict[str, _CamState] = {}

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
        for c in cameras:
            self.add_camera(c)

    # -- camera list (changes while running, from the dashboard) -------------------
    def add_camera(self, c: CameraConfig) -> None:
        counter = LineCounter(tuple(c.line[0]), tuple(c.line[1]), c.in_side) if c.role == "gate" and c.line else None
        self.cams[c.id] = _CamState(c, counter)
        self.camera_names[c.id] = c.name or c.id
        self.store.upsert_camera(c.id, c.name, c.role)

    def update_camera(self, c: CameraConfig) -> None:
        st = self.cams.get(c.id)
        if st is None:
            self.add_camera(c)
            return
        old = st.cam
        st.cam = c
        self.camera_names[c.id] = c.name or c.id
        if (old.role, old.line, old.in_side) != (c.role, c.line, c.in_side):
            # New entry line: keep the counts made so far.
            if st.counter:
                self.base_in += st.counter.count_in
                self.base_out += st.counter.count_out
            st.counter = LineCounter(tuple(c.line[0]), tuple(c.line[1]), c.in_side) if c.role == "gate" and c.line else None
        self.store.upsert_camera(c.id, c.name, c.role)

    def remove_camera(self, camera_id: str) -> None:
        st = self.cams.pop(camera_id, None)
        if st and st.counter:
            self.base_in += st.counter.count_in
            self.base_out += st.counter.count_out
        self.hub.remove_camera(camera_id)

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

    def camera_stats(self, camera_id: str) -> dict:
        st = self.cams[camera_id]
        return {
            "detection_fps": round(st.fps, 1),
            "people_now": st.people_now,
            "total_detections": st.total_detections,
            "active_tracks": len(st.tracks),
            "tracks_created": st.tracks_created,
            "unique_guests": len(st.guests_seen),
            "guest_matches": len(st.guests_matched),
            "uncertain_matches": st.uncertain,
            "last_analysed_at": st.last_analysed_at or None,
        }

    # -- per-frame work -------------------------------------------------------------
    def process(self, camera_id: str, image: np.ndarray, detections, now: float) -> None:
        st = self.cams[camera_id]
        st.frames += 1
        st._fps_n += 1
        if now - st._fps_t >= 2:
            st.fps = st._fps_n / (now - st._fps_t)
            st._fps_t, st._fps_n = now, 0
        st.total_detections += len(detections)
        st.people_now = len(detections)
        st.last_analysed_at = now

        h, w = image.shape[:2]
        boxes = [d.box for d in detections]
        visible = {d.track_id for d in detections}
        people = []
        for i, d in enumerate(detections):
            info = st.tracks.get(d.track_id)
            if info is None:
                info = st.tracks[d.track_id] = _TrackInfo(first_seen=now, last_seen=now, confidence=d.confidence, last_update_event=now)
                st.tracks_created += 1
                self.events.emit("track_created", camera_id, track_id=d.track_id, confidence=d.confidence, detail=f"track #{d.track_id}", at=now)
            info.last_seen, info.confidence = now, d.confidence

            person_crop = crop(image, d.box, pad=0.0)
            pid = None
            face = None
            if person_crop.size:
                known = self._track_person(camera_id, d.track_id)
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
                self._report_decision(st, camera_id, d, info, now)

            foot = (((d.box[0] + d.box[2]) / 2) / w, d.box[3] / h)
            if st.counter is not None:
                direction = st.counter.update(d.track_id, foot, now)
                if direction:
                    self.store.add_crossing(camera_id, pid, direction, now)
                    log.info("%s %s at %s", pid or f"track {d.track_id}", direction.upper(), camera_id)
                    self.events.emit("line_crossed", camera_id, track_id=d.track_id, person_id=pid,
                                     confidence=d.confidence, detail="IN" if direction == "in" else "OUT", at=now)

            zone = zone_for(foot, st.cam.zones) if st.cam.zones else None
            if zone != info.zone:
                if zone:
                    self.events.emit("zone_entered", camera_id, track_id=d.track_id, person_id=pid,
                                     confidence=d.confidence, detail=zone, at=now)
                info.zone = zone
            elif now - info.last_update_event >= TRACK_UPDATE_EVERY:
                info.last_update_event = now
                self.events.emit("track_updated", camera_id, track_id=d.track_id, person_id=pid, confidence=d.confidence,
                                 detail=f"track #{d.track_id} still in view ({int(now - info.first_seen)} s)", at=now)

            people.append({
                "track_id": d.track_id,
                "person_id": pid,
                "match": info.match,
                "similarity": info.similarity,
                "confidence": round(float(d.confidence), 3),
                "box": [round(d.box[0] / w, 4), round(d.box[1] / h, 4), round(d.box[2] / w, 4), round(d.box[3] / h, 4)],
                "zone": zone,
            })

            if pid is None:
                continue
            st.guests_seen.add(pid)
            self._last_seen[pid] = now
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

        self._expire_tracks(camera_id, now)
        self.hub.publish_detections(camera_id, {
            "camera_id": camera_id,
            "at": now,
            "width": w,
            "height": h,
            "frame": st.frames,
            "people": people,
        })

    def _report_decision(self, st: _CamState, camera_id: str, d, info: _TrackInfo, now: float) -> None:
        dec = self.resolver.pop_decision(camera_id, d.track_id)
        if not dec:
            return
        info.match = dec["result"]
        info.similarity = dec.get("similarity")
        pid = dec["person_id"]
        how = f"{dec.get('method')} similarity {dec.get('similarity')}" if dec.get("method") else ""
        if dec["result"] == "matched":
            st.guests_matched.add(pid)
            self.events.emit("guest_matched", camera_id, track_id=d.track_id, person_id=pid,
                             confidence=dec.get("similarity"), detail=f"track #{d.track_id} is {pid} ({how})", extra=dec, at=now)
        elif dec["result"] == "uncertain":
            st.uncertain += 1
            self.events.emit("match_uncertain", camera_id, track_id=d.track_id, person_id=pid,
                             confidence=dec.get("similarity"),
                             detail=f"track #{d.track_id} looks like {dec.get('candidate')} ({how}) but below the threshold; counted as {pid}",
                             extra=dec, at=now)
        elif dec["result"] == "merged":
            st.guests_matched.add(pid)
            self.events.emit("guest_merged", camera_id, track_id=d.track_id, person_id=pid, confidence=dec.get("similarity"),
                             detail=f"{dec.get('merged_from')} was {pid} ({how})", extra=dec, at=now)
        else:
            self.events.emit("guest_new", camera_id, track_id=d.track_id, person_id=pid,
                             detail=f"track #{d.track_id} -> {pid}", extra=dec, at=now)

    def _expire_tracks(self, camera_id: str, now: float) -> None:
        st = self.cams.get(camera_id)
        if not st:
            return
        for tid in [t for t, info in st.tracks.items() if now - info.last_seen > TRACK_LOST_AFTER]:
            info = st.tracks.pop(tid)
            pid = self._track_person(camera_id, tid)
            self.events.emit("track_lost", camera_id, track_id=tid, person_id=pid,
                             detail=f"track #{tid} after {max(1, int(info.last_seen - info.first_seen))} s", at=now)

    def preview(self, camera_id: str, image: np.ndarray, now: float) -> None:
        """AI switched off for this camera: video only, no boxes."""
        st = self.cams[camera_id]
        st.people_now = 0
        st.tracks.clear()
        h, w = image.shape[:2]
        self.hub.publish_detections(camera_id, {"camera_id": camera_id, "at": now, "width": w, "height": h,
                                                "frame": 0, "people": [], "detection": False})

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
        self.hub.set_summary({k: snap[k] for k in ("event", "event_name", "inside", "total_in", "total_out", "unique_guests", "updated_at")})
        self.resolver.end_stale_tracks(now)
        for cid, st in self.cams.items():
            if st.counter:
                st.counter.prune(now)
            self._expire_tracks(cid, now)
        cutoff = now - 3600
        self._last_sighting = {k: v for k, v in self._last_sighting.items() if v > cutoff}


class CameraHealthService:
    """Works out ONLINE / OFFLINE / CONNECTING / DISABLED for each camera,
    reports connection changes as events and publishes camera stats."""

    ONLINE_WITHIN = 5.0  # seconds since the last frame

    def __init__(self, proc: Processor):
        self.proc = proc
        self._status: dict[str, str] = {}
        self._was_online: set[str] = set()

    def status_of(self, cam: CameraConfig, stream) -> str:
        if not cam.enabled:
            return "DISABLED"
        if stream is None:
            return "OFFLINE"
        if stream.state == "finished":
            return "FINISHED"
        if stream.state == "online" and time.time() - stream.last_frame_at <= self.ONLINE_WITHIN:
            return "ONLINE"
        if stream.state == "connecting":
            return "CONNECTING"
        return "OFFLINE"

    def check(self, cameras: dict[str, CameraConfig], streams: dict) -> None:
        now = time.time()
        for cid, cam in cameras.items():
            stream = streams.get(cid)
            status = self.status_of(cam, stream)
            prev = self._status.get(cid)
            if status != prev:
                if status == "ONLINE":
                    kind = "camera_reconnected" if cid in self._was_online else "camera_connected"
                    self._was_online.add(cid)
                    size = f"{stream.frame_size[0]}x{stream.frame_size[1]}" if stream and stream.frame_size else ""
                    self.proc.events.emit(kind, cid, detail=size)
                elif status == "OFFLINE" and prev in ("ONLINE", "CONNECTING", None) and cam.enabled:
                    reason = stream.last_error if stream and stream.last_error else "no video"
                    if prev == "ONLINE" or prev is None or cid not in self._was_online:
                        self.proc.events.emit("camera_disconnected", cid, detail=reason)
                elif status == "CONNECTING" and prev is None:
                    self.proc.events.emit("camera_connecting", cid)
                self._status[cid] = status
            info = {
                "id": cid,
                "name": cam.name or cid,
                "location": cam.location,
                "role": cam.role,
                "status": status,
                "detection": cam.detection,
                "input_fps": stream.input_fps if stream else 0.0,
                "last_frame_at": (stream.last_frame_at or None) if stream else None,
                "frame_size": list(stream.frame_size) if stream and stream.frame_size else None,
                "reconnects": stream.reconnects if stream else 0,
                "error": (stream.last_error if stream and status != "ONLINE" else ""),
                "updated_at": now,
            }
            if cid in self.proc.cams:
                info.update(self.proc.camera_stats(cid))
            self.proc.hub.set_camera(cid, info)
        for cid in [c for c in self._status if c not in cameras]:
            self._status.pop(cid, None)


class CameraWorkers:
    """Starts, restarts and stops one CameraStreamWorker per enabled camera."""

    def __init__(self, stream_factory):
        self.factory = stream_factory
        self.streams: dict = {}
        self.configs: dict[str, CameraConfig] = {}

    def apply(self, cameras: list[CameraConfig]) -> tuple[list, list, list]:
        new = {c.id: c for c in cameras}
        added, changed, removed = [], [], []
        for cid in list(self.configs):
            if cid not in new:
                self._stop(cid)
                self.configs.pop(cid)
                removed.append(cid)
        for cid, cam in new.items():
            old = self.configs.get(cid)
            if old is None:
                added.append(cam)
            elif old != cam:
                changed.append(cam)
                # Only reconnect when the connection itself changed.
                if (old.source, old.enabled, old.loop, old.realtime) != (cam.source, cam.enabled, cam.loop, cam.realtime):
                    self._stop(cid)
            self.configs[cid] = cam
            if cam.enabled and cid not in self.streams:
                self.streams[cid] = self.factory(cam).start()
            elif not cam.enabled:
                self._stop(cid)
            elif cid in self.streams:
                self.streams[cid].cam = cam
        return added, changed, removed

    def _stop(self, cid: str) -> None:
        s = self.streams.pop(cid, None)
        if s is not None:
            s.stop()

    def stop_all(self) -> None:
        for cid in list(self.streams):
            self._stop(cid)


def encode_jpeg(image: np.ndarray, max_width: int, quality: int = 75) -> bytes:
    import cv2

    h, w = image.shape[:2]
    if w > max_width:
        image = cv2.resize(image, (max_width, int(h * max_width / w)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes() if ok else b""


def run(settings: Settings, dry_run: bool = False, max_seconds: float | None = None) -> Processor:
    from .camera_manager import CameraManager
    from .fotoowl import FotoOwlExporter
    from .ingest import CameraStream
    from .live import LivePublisher
    from .models import FaceEmbedder, OutfitEmbedder, make_tracker

    manager = CameraManager(settings.cameras_file)
    try:
        cameras = manager.load()
    except Exception as exc:  # noqa: BLE001 - a typo in the file shouldn't stop the app
        log.error("could not read %s: %s", settings.cameras_file, exc)
        cameras = []
    config_mtime = manager.mtime()
    # Replay mode: every camera is a video file, so stop when they all end.
    replay = bool(cameras) and all(c.is_file for c in cameras)

    if dry_run:
        store = DryRunStore()
    else:
        from .db import Database, PostgresStore

        db = Database(settings.database_url)
        db.apply_schema()
        store = PostgresStore(db, settings.event_slug, settings.event_name)

    tracker = make_tracker(settings.yolo_model, settings.device, settings.yolo_confidence)
    try:
        face = FaceEmbedder(settings.device, models_dir=settings.models_dir)
    except Exception as exc:  # noqa: BLE001
        log.warning("face recognition unavailable (%s); using outfit matching only", exc)
        face = None
    outfit = OutfitEmbedder(settings.device, settings.osnet_weights)
    publisher = None if dry_run else LivePublisher(settings.redis_url, settings.event_slug)
    exporter = FotoOwlExporter(settings.fotoowl_export_dir, settings.event_slug, settings.fotoowl_webhook_url, settings.fotoowl_webhook_secret, settings.fotoowl_api_key)

    hub = LiveHub()
    proc = Processor(settings, cameras, store, tracker, face, outfit, publisher, exporter, hub=hub)
    health = CameraHealthService(proc)
    workers = CameraWorkers(CameraStream)
    workers.apply(cameras)

    from .live_server import start_live_server

    start_live_server(hub, settings)

    stopping = False

    def _stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    started = time.time()
    last_analysed: dict[str, float] = {}
    last_video: dict[str, float] = {}
    last_health = last_config_check = 0.0
    if not cameras:
        log.info("no cameras yet: add one on the dashboard (Cameras > Add camera)")
    log.info("processing %d cameras for event %s", len(cameras), settings.event_slug)
    try:
        while not stopping:
            now = time.time()
            # Pick up cameras added/edited/removed on the dashboard.
            if now - last_config_check >= 2.0:
                last_config_check = now
                mtime = manager.mtime()
                if mtime != config_mtime:
                    config_mtime = mtime
                    try:
                        new_cams = manager.load()
                    except Exception as exc:  # noqa: BLE001
                        log.error("camera settings not applied, file has an error: %s", exc)
                    else:
                        added, changed, removed = workers.apply(new_cams)
                        for c in added:
                            proc.add_camera(c)
                        for c in changed:
                            proc.update_camera(c)
                        for cid in removed:
                            proc.remove_camera(cid)
                        if added or changed or removed:
                            log.info("cameras updated: +%d ~%d -%d", len(added), len(changed), len(removed))

            # Collect frames that are due for analysis (per-camera detection FPS).
            batch = []
            got_frame = False
            for cid, stream in list(workers.streams.items()):
                cam = workers.configs[cid]
                offline_replay = cam.is_file and not cam.realtime
                fps = cam.detection_fps or settings.detection_fps
                if not offline_replay and now - last_analysed.get(cid, 0) < 1.0 / fps:
                    continue
                f = stream.latest()
                if f is None:
                    continue
                got_frame = True
                last_analysed[cid] = now
                if cam.detection:
                    batch.append(f)
                else:
                    proc.preview(cid, f.image, f.timestamp)
                    _maybe_video(hub, cid, f.image, now, last_video, settings)
            if batch:
                results = tracker.detect_batch([f.camera_id for f in batch], [f.image for f in batch])
                for f, dets in zip(batch, results):
                    if f.camera_id not in proc.cams:
                        continue
                    proc.process(f.camera_id, f.image, dets, f.timestamp)
                    # Video frames are the analysed frames, so boxes line up exactly.
                    if hub.wants_video(f.camera_id):
                        hub.publish_jpeg(f.camera_id, encode_jpeg(f.image, settings.stream_max_width))
            if not got_frame:
                if replay and workers.streams and all(s.finished.is_set() for s in workers.streams.values()):
                    log.info("all video files finished")
                    break
                time.sleep(0.005)

            if now - last_health >= 1.0:
                last_health = now
                health.check(workers.configs, workers.streams)
            proc.maybe_checkpoint(now, workers.streams)
            if max_seconds and now - started > max_seconds:
                break
    finally:
        proc.maybe_checkpoint(time.time(), workers.streams, force=True)
        workers.stop_all()
        snap = proc.snapshot()
        log.info("final: unique guests=%d inside=%d in=%d out=%d", snap["unique_guests"], snap["inside"], snap["total_in"], snap["total_out"])
    return proc


def _maybe_video(hub: LiveHub, cid: str, image, now: float, last_video: dict, settings: Settings) -> None:
    if hub.wants_video(cid) and now - last_video.get(cid, 0) >= 1.0 / settings.stream_fps:
        last_video[cid] = now
        hub.publish_jpeg(cid, encode_jpeg(image, settings.stream_max_width))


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
