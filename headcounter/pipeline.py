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
from pathlib import Path

from .counting import LineCounter, PersonBook, zone_for
from .colour import CameraColour
from .events import DetectionEventService, LiveHub
from .identity import IdentityResolver, MemoryStore, normalize
from .models import REID_DEFAULTS
from .photos import BestShotKeeper, PhotoCapture, crop, cut_off, overlap_fraction, sharpness, write_jpeg_atomic
from .storage import EventStorage, events_root

log = logging.getLogger("headcounter")

OUTFIT_EVERY_N_FRAMES = 5   # appearance refresh once a track is confirmed (more views per camera)
PHOTO_EVERY_N_FRAMES = 3    # photo check per confirmed person
MIN_REID_HEIGHT_PX = 48     # never match on boxes smaller than this
MAX_REID_HEIGHT_PX = 96     # automatic size rule: 18% of the frame height, between these two
REID_MAX_OVERLAP = 0.15     # skip appearance samples when someone overlaps the person
REID_MIN_CONFIDENCE = 0.45  # detector must be fairly sure it is a person
REID_MIN_SHARPNESS = 10.0   # motion-blurred crops give misleading vectors
META_SEEN_EVERY = 30.0      # seconds between metadata.json refreshes for "last seen" only
QUEUE_GROUP_SECONDS = 900   # uncertain tracks this alike (same camera, same closest guest)
QUEUE_GROUP_SIMILARITY = 0.95  # share one review item


def iou(a, b) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def dedupe_detections(detections, threshold: float = 0.7):
    """Drop a second box on the same person (two tracks for one body)."""
    kept = []
    for d in sorted(detections, key=lambda d: -d.confidence):
        if all(iou(d.box, k.box) < threshold for k in kept):
            kept.append(d)
    return kept


class DryRunStore(MemoryStore):
    """MemoryStore plus in-memory activity records: run without PostgreSQL."""

    event_id = 0

    def __init__(self):
        super().__init__()
        self.crossings: list[dict] = []
        self.matches: list[dict] = []
        self.tracks: dict[tuple, dict] = {}
        self.photos: dict[tuple[str, str, int], str] = {}   # (person, camera, snapshot) -> path
        self.photo_info: dict[tuple[str, str, int], dict] = {}
        self.states: dict[str, tuple] = {}
        self.last_seen: dict[str, float] = {}
        self.cameras_seen: dict[str, set] = {}

    def upsert_camera(self, *a): ...
    def save_counts(self, *a): ...
    def add_detection_event(self, *a): ...
    def set_review_photo(self, match_id, path):
        self.matches[match_id - 1]["photo_path"] = path

    def touch_persons(self, last_seen):
        for pid, t in last_seen.items():
            self.last_seen[pid] = max(t, self.last_seen.get(pid, 0))

    def add_sighting(self, person_id, camera_id, zone, at):
        self.cameras_seen.setdefault(person_id, set()).add(camera_id)

    def add_crossing(self, camera_id, person_id, direction, at, status="confirmed", track_ref=None, dedupe_key=None):
        if dedupe_key is not None and any(c.get("key") == dedupe_key for c in self.crossings):
            return False  # the same crossing again: the ledger already has it
        self.crossings.append({"camera": camera_id, "person": person_id, "direction": direction, "at": at, "status": status,
                               "key": dedupe_key})
        return True

    def upsert_photo(self, person_id, camera_id, path, score=None, width=None, height=None, slot=1, zone=None,
                     captured_at=None):
        self.photos[(person_id, camera_id, slot)] = path
        self.photo_info[(person_id, camera_id, slot)] = {"score": score, "width": width, "height": height,
                                                         "updated_at": time.time(), "zone": zone,
                                                         "captured_at": captured_at}

    def update_person_state(self, person_id, status, entries, exits):
        self.states[person_id] = (status, entries, exits)

    def save_track(self, camera_id, session, track_id, person_id, status, similarity, first_seen, last_seen, frames):
        key = (camera_id, session, track_id)
        row = self.tracks.setdefault(key, {"id": len(self.tracks) + 1, "person": None})
        if row["person"] is None:
            row.update(person=person_id, status=status)
        return row["id"]

    def add_identity_match(self, track_ref, camera_id, track_id, decision, method, candidate, similarity, second, status,
                           resolved_person=None, embedding=None):
        self.matches.append({"track_ref": track_ref, "camera": camera_id, "track_id": track_id, "decision": decision,
                             "candidate": candidate, "similarity": similarity, "status": status, "person": resolved_person})
        return len(self.matches)

    def pending_reviews(self):
        return sum(1 for m in self.matches if m["status"] == "pending")

    def unresolved_crossings(self):
        return sum(1 for c in self.crossings if c["status"] == "unresolved")

    def photo_scores(self):
        return []

    def last_counts(self):
        return None

    def load_person_states(self):
        return [(p, *s) for p, s in self.states.items()]

    def person_details(self, person_ids):
        out = {}
        for pid in person_ids:
            if pid not in self.persons:
                continue
            status, entries, exits = self.states.get(pid, ("unknown", 0, 0))
            first = self.persons[pid]["first_seen"]
            out[pid] = {
                "person_id": pid, "number": int(pid.split("_")[-1]), "first_seen": first,
                "last_seen": self.last_seen.get(pid, first), "first_camera": self.persons[pid]["camera"],
                "status": status, "entries": entries, "exits": exits,
                "photos": sorted(({"camera": c, "path": p, **self.photo_info.get((q, c, n), {})}
                                  for (q, c, n), p in self.photos.items() if q == pid),
                                 key=lambda ph: -(ph.get("score") or 0)),
                "cameras": sorted(self.cameras_seen.get(pid, set()) | {self.persons[pid]["camera"]}),
                "attendance": [{"camera": c["camera"], "direction": c["direction"], "at": c["at"]}
                               for c in self.crossings if c["person"] == pid and c["status"] == "confirmed"],
            }
        return out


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
    guests_seen: set = field(default_factory=set)      # confirmed guest IDs seen on this camera
    guests_matched: set = field(default_factory=set)   # ...recognised as a guest seen before
    uncertain: int = 0            # tracks whose identity was uncertain (not counted)
    last_analysed_at: float = 0.0
    tracks: dict = field(default_factory=dict)          # track_id -> _TrackInfo


@dataclass
class _TrackInfo:
    first_seen: float
    last_seen: float
    confidence: float
    zone: str | None = None
    match: str | None = None        # new | matched | uncertain
    similarity: float | None = None
    last_update_event: float = 0.0


@dataclass
class _TrackData:
    """Kept until the identity resolver forgets the track (a few seconds after
    it was last seen): the best crop so far, crossings waiting for the person
    to be confirmed, and the track's database row."""

    best_img: np.ndarray | None = None
    best_score: float = -1.0
    pending_crossings: list = field(default_factory=list)
    db_ref: int | None = None


TRACK_LOST_AFTER = 1.5        # seconds unseen before "left the camera view"
TRACK_UPDATE_EVERY = 30.0     # seconds between "track updated" events for a long-lived track


class Processor:
    def __init__(self, settings: Settings, cameras: list[CameraConfig], store, tracker, outfit_embedder,
                 publisher=None, exporter=None, clock=time.time, hub: LiveHub | None = None,
                 storage: EventStorage | None = None, photo_thread: bool = True):
        self.s = settings
        self.store = store
        self.tracker = tracker
        self.outfit = outfit_embedder
        self.publisher = publisher
        self.exporter = exporter
        self.clock = clock
        self.hub = hub or LiveHub()
        self.camera_names: dict[str, str] = {}
        self.events = DetectionEventService(self.hub, store, self.camera_names, clock=clock)
        self.cams: dict[str, _CamState] = {}
        self.session = f"{int(time.time())}"
        self.storage = storage or EventStorage(events_root(settings), settings.event_slug)

        kind = getattr(outfit_embedder, "kind", "color")
        match_t, new_t = REID_DEFAULTS.get(kind, REID_DEFAULTS["color"])
        self.resolver = IdentityResolver(
            store,
            match_threshold=settings.reid_match_threshold if settings.reid_match_threshold is not None else match_t,
            new_threshold=settings.reid_new_threshold if settings.reid_new_threshold is not None else new_t,
            min_track_frames=settings.min_track_frames,
            min_track_seconds=settings.min_track_seconds,
            min_samples=settings.min_track_samples,
            transition_seconds=settings.transition_seconds,
        )
        r = self.resolver
        source = getattr(outfit_embedder, "weights", "") or getattr(outfit_embedder, "why", "")
        log.info("unique-person matching: %s%s | same guest >= %.2f | new guest < %.2f | in between = review | "
                 "guest just seen on another camera (within %ds): accepted from %.3f if %.2f ahead of the next",
                 "OSNet" if kind == "osnet" else kind, f" ({source})" if source else "", r.match_threshold,
                 r.new_threshold, int(r.transition_seconds), r.transit_floor, r.transit_margin)
        if kind != "osnet":
            log.warning("re-identification is using the %s fallback, NOT OSNet: the same person on two cameras is "
                        "often taken for two guests. Fix: put osnet_x1_0_msmt17.pth in the models folder", kind)
        self.photos = BestShotKeeper(self.storage, settings.photo_min_height_px, settings.photo_replace_margin,
                                     per_camera=settings.photos_per_camera, min_gap_seconds=settings.photo_min_gap_seconds)
        self.colour = CameraColour(settings.colour_correction)
        self.photos.load_scores(store.photo_scores())
        # Photos of confirmed guests: chosen, cropped, encoded and saved on a
        # background thread, so they can never slow down tracking.
        self.photo_capture = PhotoCapture(self.storage, store, self.photos, per_zone=settings.photos_per_camera,
                                          min_gap_seconds=settings.photo_min_gap_seconds, exporter=exporter,
                                          on_saved=self._photo_saved, start=photo_thread)
        if hasattr(store, "photo_rows"):
            self.photo_capture.load(store.photo_rows())
        self.book = PersonBook(settings.crossing_debounce_seconds)
        self.book.restore(store.load_person_states())
        # Someone walking in through an ENTRY door can't be a guest who is
        # already inside: the resolver leaves those guests out (see identity.py).
        self.resolver.is_inside = lambda pid: getattr(self.book.people.get(pid), "status", None) == "inside"
        self.resolver.entered_at = lambda pid: (
            self.book.people[pid].last_crossing.get("in") if pid in self.book.people else None)
        self.resolver.entry_repeat_seconds = settings.crossing_debounce_seconds
        if self.resolver.unique_count:
            log.info("restored %d confirmed guests (inside %d, entries %d, exits %d)",
                     self.resolver.unique_count, self.book.inside, self.book.entries, self.book.exits)

        self.track_data: dict[tuple[str, int], _TrackData] = {}
        self._last_seen: dict[str, float] = {}
        self._last_sighting: dict[tuple[str, str, str | None], float] = {}
        self._last_checkpoint = 0.0
        self._dirty: set[str] = set()                 # metadata.json to rewrite now
        self._meta_written: dict[str, float] = {}
        self._sync_id = store.max_embedding_id() if hasattr(store, "max_embedding_id") else 0
        self._pending_reviews = store.pending_reviews() if hasattr(store, "pending_reviews") else 0
        self._unresolved = store.unresolved_crossings() if hasattr(store, "unresolved_crossings") else 0
        self._queued: list = []  # recent review items: (id, camera, candidate, vector, time)
        # Set by the event session: banquet and load warnings, shown with the counts.
        self.status_extra: dict = {}
        self._crossing_keys: set[str] = set()
        for c in cameras:
            self.add_camera(c)

    # -- camera list (changes while running, from the dashboard) -------------------
    def _make_counter(self, c: CameraConfig) -> LineCounter | None:
        if c.role not in ("entry", "exit") or not c.line:
            return None  # monitoring cameras never count entries or exits
        return LineCounter(tuple(c.line[0]), tuple(c.line[1]), c.in_side, confirm_frames=self.s.crossing_confirm_frames)

    def add_camera(self, c: CameraConfig) -> None:
        st = self.cams[c.id] = _CamState(c, self._make_counter(c))
        self.resolver.set_camera_role(c.id, c.role, counts=st.counter is not None)
        self._warn_without_entry()
        self.camera_names[c.id] = c.name or c.id
        self.store.upsert_camera(c.id, c.name, c.role, c.source)

    def update_camera(self, c: CameraConfig) -> None:
        st = self.cams.get(c.id)
        if st is None:
            self.add_camera(c)
            return
        old = st.cam
        st.cam = c
        self.camera_names[c.id] = c.name or c.id
        if old.source != c.source:
            self.colour.forget(c.id)  # another camera now: measure its colours again
        if (old.role, old.line, old.in_side) != (c.role, c.line, c.in_side):
            st.counter = self._make_counter(c)  # entries already counted are kept per person
        self.resolver.set_camera_role(c.id, c.role, counts=st.counter is not None)
        self._warn_without_entry()

    def _warn_without_entry(self) -> None:
        cams = [st.cam for st in self.cams.values()]
        if cams and not any(c.role == "entry" for c in cams):
            log.warning("no ENTRY camera in this event: any camera may confirm a new guest, so the same person "
                        "on two cameras can become two guests. Set the door camera's role to ENTRY.")
        for c in cams:
            if c.role == "entry" and not c.line:
                log.warning("ENTRY camera %s has no counting line: its tracks become guests without walking in. "
                            "Draw the line on Camera Setup.", c.id)

    def remove_camera(self, camera_id: str) -> None:
        self.cams.pop(camera_id, None)
        self._finish_tracks(self.resolver.forget_camera(camera_id), self.clock())
        self.colour.forget(camera_id)
        self.hub.remove_camera(camera_id)

    # -- counts ------------------------------------------------------------------
    @property
    def total_in(self) -> int:
        return self.book.entries

    @property
    def total_out(self) -> int:
        return self.book.exits

    def snapshot(self, streams: dict | None = None) -> dict:
        return {
            "event": self.s.event_slug,
            "event_name": self.s.event_name,
            "unique_guests": self.resolver.unique_count,
            "inside": self.book.inside,
            "total_in": self.book.entries,
            "total_out": self.book.exits,
            "total_detections": sum(st.total_detections for st in self.cams.values()),
            "pending_review": self._pending_reviews,
            "unresolved_crossings": self._unresolved,
            # Seen but not counted: crossings by unconfirmed people + uncertain matches.
            "unresolved_observations": self._unresolved + self._pending_reviews,
            "photo_worker": self.photo_capture.summary(),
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
        detections = dedupe_detections(detections)
        st.total_detections += len(detections)
        st.people_now = len(detections)
        st.last_analysed_at = now

        h, w = image.shape[:2]
        self.colour.observe(camera_id, image)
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
            td = self.track_data.setdefault((camera_id, d.track_id), _TrackData())
            others = [b for j, b in enumerate(boxes) if j != i]
            nbox = (d.box[0] / w, d.box[1] / h, d.box[2] / w, d.box[3] / h)

            # Appearance sample, only from a clean view of this one person.
            known = self.resolver.track(camera_id, d.track_id)
            confirmed = known is not None and known.state == "resolved"
            appearance = None
            if (not confirmed or st.frames % OUTFIT_EVERY_N_FRAMES == 0) and self._clean_view(d, others, w, h):
                person_crop = crop(image, d.box, pad=0.0)
                if person_crop.size and sharpness(person_crop) >= REID_MIN_SHARPNESS:
                    # Same outfit, same colours on every camera: correct this camera's colour cast first.
                    appearance = self.outfit(self.colour.correct(camera_id, person_crop))
            pid = self.resolver.observe(camera_id, d.track_id, now, appearance=appearance, visible=visible, box=nbox)

            # Best photo: kept with the track until the person is confirmed.
            if pid is None:
                cand = self.photos.candidate(image, d.box, others)
                if cand is not None and cand[1] > td.best_score:
                    td.best_img, td.best_score = cand
            elif st.frames % PHOTO_EVERY_N_FRAMES == 0:
                # Confirmed guest: hand the frame to the photo thread (no work here).
                self.photo_capture.offer_frame(pid, camera_id, self._zone_of(camera_id), image, d.box, others, now)

            dec = self.resolver.pop_decision(camera_id, d.track_id)
            if dec:
                self._on_decision(st, camera_id, d, info, td, dec, now)
                pid = self.resolver.track(camera_id, d.track_id).person_id

            foot = (((d.box[0] + d.box[2]) / 2) / w, d.box[3] / h)
            if st.counter is not None:
                direction = st.counter.update(d.track_id, foot, now)
                wanted = "in" if st.cam.role == "entry" else "out"
                if direction and direction != wanted:
                    # An ENTRY camera only records entries, an EXIT camera only exits.
                    self.events.emit("crossing_ignored", camera_id, track_id=d.track_id, person_id=pid, confidence=d.confidence,
                                     detail=f"{'inside to outside' if direction == 'out' else 'outside to inside'} on an "
                                            f"{st.cam.role.upper()} camera: not counted", at=now)
                    direction = None
                if direction:
                    if pid:
                        self._person_crossing(camera_id, d.track_id, pid, direction, now, td, d.confidence)
                    else:
                        td.pending_crossings.append((direction, now, d.confidence))
                        if direction == "in":
                            # Walked in through the ENTRY door: now (and only
                            # now) this track may become a new guest.
                            self.resolver.mark_entering(camera_id, d.track_id)
                            pid = self.resolver.decide_now(camera_id, d.track_id, now)
                            dec = self.resolver.pop_decision(camera_id, d.track_id)
                            if dec:
                                self._on_decision(st, camera_id, d, info, td, dec, now)
                                pid = self.resolver.track(camera_id, d.track_id).person_id
                        if not pid:
                            self.events.emit("line_crossed", camera_id, track_id=d.track_id, confidence=d.confidence,
                                             detail=f"{'IN' if direction == 'in' else 'OUT'} by track #{d.track_id}, waiting for the person to be confirmed", at=now)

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
                "match": info.match if pid or info.match in ("uncertain", "unmatched") else None,
                "similarity": info.similarity,
                "confidence": round(float(d.confidence), 3),
                "box": [round(v, 4) for v in nbox],
                "zone": zone,
            })

            if pid is None:
                continue
            st.guests_seen.add(pid)
            self._last_seen[pid] = now
            if st.cam.role == "monitoring" and self.book.seen_inside(pid, now):
                self._save_state(pid)
            skey = (pid, camera_id, zone)
            if now - self._last_sighting.get(skey, 0) >= self.s.sighting_interval_seconds:
                self._last_sighting[skey] = now
                self.store.add_sighting(pid, camera_id, zone, now)

        self._expire_tracks(camera_id, now)
        self.hub.publish_detections(camera_id, {
            "camera_id": camera_id,
            "at": now,
            "width": w,
            "height": h,
            "frame": st.frames,
            "people": people,
        })

    def _clean_view(self, d, others, w: int, h: int) -> bool:
        """Is this a good enough view of one whole person to compare
        appearances? Big enough for this camera's resolution, not overlapped
        by anyone, not cut off at the left/right/top, a confident detection,
        and shaped like a person (not a wide blob of several people)."""
        bw, bh = d.box[2] - d.box[0], d.box[3] - d.box[1]
        need = self.s.reid_min_height_px or max(MIN_REID_HEIGHT_PX, min(MAX_REID_HEIGHT_PX, 0.18 * h))
        if bh < need or bw > 1.2 * bh:
            return False
        if d.confidence is not None and d.confidence < REID_MIN_CONFIDENCE:
            return False
        if any(overlap_fraction(d.box, o) > REID_MAX_OVERLAP for o in others):
            return False
        return not cut_off(d.box, w, h)

    def _save_photo(self, pid: str, camera_id: str, img: np.ndarray, score: float, now: float | None = None) -> None:
        self.photo_capture.offer_crop(pid, camera_id, self._zone_of(camera_id), img, score,
                                      now if now is not None else self.clock())

    def _zone_of(self, camera_id: str) -> str:
        """The camera's zone name for photo labels (its location, else its name)."""
        st = self.cams.get(camera_id)
        if st is None:
            return camera_id
        return (st.cam.location or st.cam.name or camera_id).strip()

    def _photo_saved(self, res, zone: str, at: float) -> None:
        """Called on the photo thread after a photo is safely on disk."""
        from .storage import display_code

        self.events.emit("photo_captured", res.camera_id, person_id=res.person_id,
                         detail=f"{display_code(res.person_id)} at {zone or res.camera_id}",
                         extra={"file": Path(res.path).name, "zone": zone, "slot": res.slot}, at=at)

    def _save_state(self, pid: str) -> None:
        p = self.book.get(pid)
        self.store.update_person_state(pid, p.status, p.entries, p.exits)
        self._dirty.add(pid)

    def _person_crossing(self, camera_id: str, track_id: int, pid: str, direction: str, at: float, td: _TrackData, conf) -> None:
        key = f"{self.session}:{camera_id}:{track_id}:{direction}:{int(round(at * 1000))}"
        if key in self._crossing_keys:
            return  # this exact crossing was already recorded
        self._crossing_keys.add(key)
        result = self.book.crossing(pid, direction, at)
        if self.store.add_crossing(camera_id, pid, direction, at, result, td.db_ref, dedupe_key=key) is False:
            return
        word = "Entry" if direction == "in" else "Exit"
        if result == "confirmed":
            self._save_state(pid)
            log.info("%s %s at %s", pid, direction.upper(), camera_id)
            self.events.emit("entry_confirmed" if direction == "in" else "exit_confirmed", camera_id, track_id=track_id,
                             person_id=pid, confidence=conf, detail=f"{pid} (track #{track_id})", at=at)
        else:
            self.events.emit("crossing_ignored", camera_id, track_id=track_id, person_id=pid, confidence=conf,
                             detail=f"{word.lower()} by {pid} within {int(self.book.debounce)} s of the last one", at=at)

    def _on_decision(self, st: _CamState, camera_id: str, d, info: _TrackInfo, td: _TrackData, dec: dict, now: float) -> None:
        tr = self.resolver.track(camera_id, d.track_id)
        result = dec["result"]
        log.info("re-id %s", describe_decision(camera_id, d.track_id, dec))
        info.match = result
        info.similarity = dec.get("similarity")
        if result == "uncertain":
            st.uncertain += 1
            self.events.emit("match_uncertain", camera_id, track_id=d.track_id, confidence=dec.get("similarity"),
                             detail=f"track #{d.track_id} might be {dec.get('candidate')} (similarity {dec.get('similarity')}); "
                                    "not counted, collecting more evidence", extra=dec, at=now)
            return
        if result == "unmatched":
            st.uncertain += 1
            self.events.emit("match_uncertain", camera_id, track_id=d.track_id, confidence=dec.get("similarity"),
                             detail=f"track #{d.track_id} unmatched: no known guest is close"
                                    + (f" (closest {dec.get('candidate')} {dec.get('similarity')})" if dec.get("candidate") else "")
                                    + "; not counted, no new guest (only an ENTRY crossing creates one)", extra=dec, at=now)
            return
        pid = dec["person_id"]
        if tr.entering_from is not None:
            # This track continues the one that walked in: its entry is this person's.
            prev = self.track_data.get((camera_id, tr.entering_from))
            if prev is not None and prev.pending_crossings:
                td.pending_crossings = prev.pending_crossings + td.pending_crossings
                prev.pending_crossings = []
        td.db_ref = self.store.save_track(camera_id, self.session, d.track_id, pid, result, dec.get("similarity"),
                                          tr.first_seen, now, tr.frames)
        self.store.add_identity_match(td.db_ref, camera_id, d.track_id, result, dec.get("method"),
                                      pid if result == "matched" else tr.candidate, dec.get("similarity"),
                                      dec.get("second_similarity"), "auto", resolved_person=pid)
        if result == "new":
            self.storage.ensure_person(pid)
            self.events.emit("guest_new", camera_id, track_id=d.track_id, person_id=pid,
                             detail=f"{pid} (track #{d.track_id})", extra=dec, at=now)
        else:
            st.guests_matched.add(pid)
            how = {"continuity": "same spot a moment later",
                   "appearance+transition": f"appearance similarity {dec.get('similarity')}, just left another camera"}.get(
                dec.get("method"), f"appearance similarity {dec.get('similarity')}")
            self.events.emit("guest_matched", camera_id, track_id=d.track_id, person_id=pid, confidence=dec.get("similarity"),
                             detail=f"track #{d.track_id} is {pid} ({how})", extra=dec, at=now)
        self._dirty.add(pid)
        if td.best_img is not None:
            self._save_photo(pid, camera_id, td.best_img, td.best_score, now)
            td.best_img, td.best_score = None, -1.0
        for direction, at, conf in td.pending_crossings:
            self._person_crossing(camera_id, d.track_id, pid, direction, at, td, conf)
        td.pending_crossings.clear()

    def _expire_tracks(self, camera_id: str, now: float) -> None:
        st = self.cams.get(camera_id)
        if not st:
            return
        for tid in [t for t, info in st.tracks.items() if now - info.last_seen > TRACK_LOST_AFTER]:
            info = st.tracks.pop(tid)
            tr = self.resolver.track(camera_id, tid)
            pid = tr.person_id if tr else None
            self.events.emit("track_lost", camera_id, track_id=tid, person_id=pid,
                             detail=f"track #{tid} after {max(1, int(info.last_seen - info.first_seen))} s"
                                    + ("" if pid else " (not confirmed as a person)"), at=now)

    def _end_tracks(self, now: float) -> None:
        """Tracks the resolver has forgotten: finish their records. Uncertain
        ones go to the review queue; their crossings stay unresolved."""
        self._finish_tracks(self.resolver.end_stale_tracks(now), now)

    def _finish_tracks(self, tracks, now: float) -> None:
        for tr in tracks:
            td = self.track_data.pop((tr.camera_id, tr.track_id), None) or _TrackData()
            if tr.state == "resolved" and tr.person_id:
                if td.db_ref:
                    self.store.save_track(tr.camera_id, self.session, tr.track_id, tr.person_id, "matched",
                                          None, tr.first_seen, tr.last_seen, tr.frames)
                continue
            if tr.state == "uncertain":
                ref = self.store.save_track(tr.camera_id, self.session, tr.track_id, None, "uncertain", tr.similarity,
                                            tr.first_seen, tr.last_seen, tr.frames)
                emb = tr.embedding()
                same = self._same_as_queued(tr, emb, now)
                if same is not None and not td.pending_crossings:
                    # The same look-alike again (e.g. a new track number for
                    # someone standing still): one review item is enough.
                    log.info("track #%s on %s looks like review #%s again; not queued twice", tr.track_id, tr.camera_id, same)
                    continue
                mid = self.store.add_identity_match(ref, tr.camera_id, tr.track_id, "uncertain", "appearance", tr.candidate,
                                                    tr.similarity, tr.second_similarity, "pending", embedding=emb)
                if emb is not None:
                    self._queued.append((mid, tr.camera_id, tr.candidate, normalize(emb), now))
                if td.best_img is not None:
                    path = self.storage.review_path(mid)
                    write_jpeg_atomic(path, td.best_img)
                    self.store.set_review_photo(mid, str(path))
                self._pending_reviews += 1
                maybe = (f"might be {tr.candidate}" if tr.similarity is not None and tr.similarity >= self.resolver.new_threshold
                         else "unmatched (no known guest close)")
                self.events.emit("review_queued", tr.camera_id, track_id=tr.track_id, confidence=tr.similarity,
                                 detail=f"track #{tr.track_id} {maybe}; not counted until reviewed on the People page",
                                 at=now)
            elif tr.frames >= self.resolver.min_track_frames or td.pending_crossings:
                ref = self.store.save_track(tr.camera_id, self.session, tr.track_id, None, "unconfirmed", None,
                                            tr.first_seen, tr.last_seen, tr.frames)
            else:
                continue  # a brief flicker: nothing to record
            for direction, at, conf in td.pending_crossings:
                added = self.store.add_crossing(tr.camera_id, None, direction, at, "unresolved", ref,
                                                dedupe_key=f"{self.session}:{tr.camera_id}:{tr.track_id}:{direction}:{int(round(at * 1000))}")
                if added is not False:
                    self._unresolved += 1
                self.events.emit("crossing_unresolved", tr.camera_id, track_id=tr.track_id, confidence=conf,
                                 detail=f"{'in' if direction == 'in' else 'out'} by track #{tr.track_id}, person not confirmed; not counted",
                                 at=now)

    def _same_as_queued(self, tr, emb, now: float):
        """A review item queued in the last 15 minutes for the same camera,
        candidate and look, if any."""
        self._queued = [q for q in self._queued if now - q[4] < QUEUE_GROUP_SECONDS]
        if emb is None:
            return None
        v = normalize(emb)
        for mid, cam, cand, vec, _ in self._queued:
            if cam == tr.camera_id and cand == tr.candidate and vec.shape == v.shape and float(vec @ v) >= QUEUE_GROUP_SIMILARITY:
                return mid
        return None

    def preview(self, camera_id: str, image: np.ndarray, now: float) -> None:
        """AI switched off for this camera: video only, no boxes."""
        st = self.cams[camera_id]
        st.people_now = 0
        st.tracks.clear()
        h, w = image.shape[:2]
        self.hub.publish_detections(camera_id, {"camera_id": camera_id, "at": now, "width": w, "height": h,
                                                "frame": 0, "people": [], "detection": False})

    # -- changes made on the People page -------------------------------------------
    def sync_identity(self) -> None:
        if not hasattr(self.store, "identity_changes"):
            return
        self._sync_id, embs, merges, active = self.store.identity_changes(self._sync_id)
        known = self.resolver.persons()
        removed = []
        for source, target in merges:
            if source in known:
                log.info("%s was merged into %s on the People page", source, target)
                self.book.merge(source, target)
                self.photos.forget(source)
                self.photo_capture.forget(source)
                removed.append(source)
        for pid in known - active - {s for s, _ in merges}:
            log.info("%s was deleted on the People page", pid)
            self.book.remove(pid)
            self.photos.forget(pid)
            self.photo_capture.forget(pid)
            removed.append(pid)
        for pid in removed:
            # A photo saved in the moment before this was noticed must not
            # bring the folder back.
            self.storage.remove_person(pid)
            self._dirty.discard(pid)
            self._last_seen.pop(pid, None)
        for pid in active - known:
            self.book.get(pid)
        if hasattr(self.store, "deleted_profiles"):
            # Profiles deleted on request: keep counting them, take no more photos.
            for pid in self.store.deleted_profiles():
                if pid not in self.photo_capture._removed:
                    self.photo_capture.forget(pid)
        self.resolver.apply_changes(embs, merges, active)
        if hasattr(self.store, "load_person_states"):
            self.book.restore(self.store.load_person_states())
        if hasattr(self.store, "photo_scores"):
            self.photos.load_scores(self.store.photo_scores())
        if hasattr(self.store, "pending_reviews"):
            self._pending_reviews = self.store.pending_reviews()
        if hasattr(self.store, "unresolved_crossings"):
            self._unresolved = self.store.unresolved_crossings()

    def write_metadata(self, now: float) -> None:
        while self.photo_capture.dirty:
            self._dirty.add(self.photo_capture.dirty.popleft())
        due = set(self._dirty)
        due |= {p for p, t in self._last_seen.items() if now - self._meta_written.get(p, 0) >= META_SEEN_EVERY}
        self._dirty.clear()
        if not due or not hasattr(self.store, "person_details"):
            return
        for pid, info in self.store.person_details(sorted(due)).items():
            try:
                self.storage.ensure_person(pid)
                self.storage.write_metadata(pid, metadata_document(info, self.s.event_slug, self.s.event_name))
                self._meta_written[pid] = now
            except OSError as exc:
                log.warning("could not write metadata for %s: %s", pid, exc)

    # -- periodic -----------------------------------------------------------------------
    def maybe_checkpoint(self, now: float, streams: dict | None = None, force: bool = False) -> None:
        if not force and now - self._last_checkpoint < self.s.checkpoint_seconds:
            return
        self._last_checkpoint = now
        self._end_tracks(now if not force else now + self.resolver.track_timeout + 1)
        if force:
            self.photo_capture.drain()
        try:
            self.sync_identity()
        except Exception as exc:  # noqa: BLE001 - never stop counting for this
            log.warning("could not read People page changes: %s", exc)
        self.store.touch_persons(dict(self._last_seen))
        self.write_metadata(now)
        self._last_seen.clear()
        snap = self.snapshot(streams)
        self.store.save_counts(
            snap["inside"], snap["total_in"], snap["total_out"], snap["unique_guests"],
            {"cameras": snap["cameras"], "event_name": snap["event_name"],
             "total_detections": snap["total_detections"], "pending_review": snap["pending_review"],
             "unresolved_crossings": snap["unresolved_crossings"], **self.status_extra},
        )
        if self.publisher:
            self.publisher.publish(snap)
        self.hub.set_summary({k: snap[k] for k in ("event", "event_name", "inside", "total_in", "total_out", "unique_guests",
                                                   "total_detections", "pending_review", "updated_at")}
                             | self.status_extra)
        for cid, st in self.cams.items():
            if st.counter:
                st.counter.prune(now)
            self._expire_tracks(cid, now)
        cutoff = now - 3600
        self._last_sighting = {k: v for k, v in self._last_sighting.items() if v > cutoff}


def describe_decision(camera_id: str, track_id: int, dec: dict) -> str:
    """One log line per decision: result, score, thresholds and, for the
    cross-camera case, where the closest guest was last seen."""
    th = dec.get("thresholds") or {}
    parts = [f"{camera_id} track #{track_id}: {dec['result'].upper()}"]
    if dec.get("person_id"):
        parts[0] += f" {dec['person_id']}"
    parts.append(f"method {dec.get('method')}")
    if dec.get("similarity") is not None:
        parts.append(f"closest {dec.get('candidate') or dec.get('person_id')} similarity {dec['similarity']:.3f}"
                     + (f" (next {dec['second_similarity']:.3f})" if dec.get("second_similarity") is not None else ""))
    else:
        parts.append("no guest to compare with")
    if dec.get("candidate_camera") and dec["candidate_camera"] != camera_id:
        parts.append(f"CROSS-CAMERA: closest guest last seen on {dec['candidate_camera']} "
                     f"{dec.get('candidate_seen_seconds_ago')} s earlier"
                     + (", in transit" if dec.get("candidate_in_transit") else ", not in transit"))
    if th:
        parts.append(f"thresholds same >= {th.get('match')}, in transit >= {th.get('transit')}, new < {th.get('new')}")
    return " | ".join(parts)


def metadata_document(info: dict, event_slug: str, event_name: str) -> dict:
    from datetime import datetime, timezone

    def iso(t):
        return datetime.fromtimestamp(float(t), tz=timezone.utc).isoformat() if t is not None else None

    return {
        "person_id": info["person_id"],
        "event_id": event_slug,
        "event": event_slug,
        "event_name": event_name,
        "first_detected": iso(info["first_seen"]),
        "last_detected": iso(info["last_seen"]),
        "cameras": info["cameras"],
        "status": info["status"],
        "confirmed_entries": info["entries"],
        "confirmed_exits": info["exits"],
        "attendance": [{"direction": "entry" if a["direction"] == "in" else "exit", "camera": a["camera"], "at": iso(a["at"])}
                       for a in info.get("attendance", [])],
        "photos": [
            {"camera": p["camera"], "file": "photos/" + Path(p["path"]).name, "saved": iso(p.get("updated_at")),
             "quality": None if p.get("score") is None else round(float(p["score"]), 3),
             "width": p.get("width"), "height": p.get("height")}
            for p in info["photos"]
        ],
        "note": "Anonymous event guest. No name, contact details or face data are stored.",
    }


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

    def check(self, cameras: dict[str, CameraConfig], streams: dict, blocked: dict | None = None) -> None:
        now = time.time()
        blocked = blocked or {}
        for cid, cam in cameras.items():
            stream = streams.get(cid)
            status = "IN USE" if cid in blocked and cam.enabled else self.status_of(cam, stream)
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
                elif status == "IN USE":
                    self.proc.events.emit("camera_disconnected", cid, detail=f"in use by event {blocked[cid]}")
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
                "error": (f"This camera is in use by another live event ({blocked[cid]})" if status == "IN USE"
                          else stream.last_error if stream and status != "ONLINE" else ""),
                "updated_at": now,
            }
            if cid in self.proc.cams:
                info.update(self.proc.camera_stats(cid))
            self.proc.hub.set_camera(cid, info)
        for cid in [c for c in self._status if c not in cameras]:
            self._status.pop(cid, None)


class StreamClaims:
    """Which event session holds each physical camera stream (by source_key),
    shared by all sessions of the processor: one RTSP connection per camera,
    never two, even if two events were started with the same camera."""

    def __init__(self):
        self._owner: dict[str, tuple[str, str]] = {}

    def claim(self, key: str, owner: tuple[str, str]) -> tuple[str, str] | None:
        """Take the stream for owner (event, camera); returns the other owner
        when someone else already has it."""
        held = self._owner.get(key)
        if held is not None and held != owner:
            return held
        self._owner[key] = owner
        return None

    def release(self, key: str, owner: tuple[str, str]) -> None:
        if self._owner.get(key) == owner:
            self._owner.pop(key, None)

    def held(self) -> dict[str, tuple[str, str]]:
        return dict(self._owner)


class CameraWorkers:
    """Starts, restarts and stops one CameraStreamWorker per enabled camera
    of one event session."""

    def __init__(self, stream_factory, owner: str = "", claims: StreamClaims | None = None):
        self.factory = stream_factory
        self.owner = owner
        self.claims = claims
        self.streams: dict = {}
        self.configs: dict[str, CameraConfig] = {}
        self.blocked: dict[str, str] = {}   # camera -> event that holds its stream
        self._keys: dict[str, str] = {}

    def _open(self, cam: CameraConfig) -> None:
        if self.claims is not None:
            from .camera_manager import source_key

            key = source_key(cam.source)
            other = self.claims.claim(key, (self.owner, cam.id))
            if other is not None:
                if self.blocked.get(cam.id) != other[0]:
                    log.error("event %s: camera %s not opened, its stream is already used by event %s",
                              self.owner, cam.id, other[0])
                self.blocked[cam.id] = other[0]
                return
            self._keys[cam.id] = key
        self.blocked.pop(cam.id, None)
        self.streams[cam.id] = self.factory(cam).start()

    def retry_blocked(self) -> None:
        """A camera that was in use by another event connects once it's free."""
        for cid in list(self.blocked):
            cam = self.configs.get(cid)
            if cam is None or not cam.enabled:
                self.blocked.pop(cid, None)
            elif cid not in self.streams:
                self._open(cam)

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
                self._open(cam)
            elif not cam.enabled:
                self._stop(cid)
            elif cid in self.streams:
                self.streams[cid].cam = cam
        return added, changed, removed

    def _stop(self, cid: str) -> None:
        s = self.streams.pop(cid, None)
        self.blocked.pop(cid, None)
        key = self._keys.pop(cid, None)
        if key is not None and self.claims is not None:
            self.claims.release(key, (self.owner, cid))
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


class LoadMonitor:
    """Measures how many frames per second each camera of one event really
    gets analysed, against what it should get. When the computer can't keep
    up (too many live events or cameras for the GPU/CPU), it says so, with
    numbers, instead of pretending everything is fine."""

    WINDOW = 10.0       # seconds per measurement
    SLOW = 0.6          # warn below 60 % of the target rate ...
    WINDOWS = 2         # ... for this many windows in a row

    def __init__(self):
        self._count: dict[str, int] = {}
        self._start = time.time()
        self._slow_windows = 0
        self.warning: str = ""
        self.rates: dict[str, float] = {}

    def analysed(self, cid: str) -> None:
        self._count[cid] = self._count.get(cid, 0) + 1

    def check(self, now: float, targets: dict[str, float], sessions: int, cameras: int) -> bool:
        """Close a window when it is due; True when the warning changed."""
        elapsed = now - self._start
        if elapsed < self.WINDOW:
            return False
        self.rates = {cid: self._count.get(cid, 0) / elapsed for cid in targets}
        self._count, self._start = {}, now
        slow = {cid: (rate, targets[cid]) for cid, rate in self.rates.items() if targets[cid] > 0 and rate < self.SLOW * targets[cid]}
        self._slow_windows = self._slow_windows + 1 if slow else 0
        old = self.warning
        if self._slow_windows >= self.WINDOWS:
            worst = min(slow.items(), key=lambda kv: kv[1][0] / kv[1][1])
            self.warning = (f"This computer can’t keep up: cameras are analysed at {worst[1][0]:.1f} frames/s instead of "
                            f"{worst[1][1]:.1f} ({len(slow)} of {len(targets)} cameras slow; {sessions} live events, "
                            f"{cameras} cameras in total). Entries and exits can be missed. End an event, disable a "
                            "camera, or lower DETECTION_FPS.")
        elif not slow:
            self.warning = ""
        return self.warning != old


class _EventSession:
    """The cameras and processor of one running event. Several sessions run
    side by side (one per running event); each has its own Processor
    (identity, counting, People folder), camera workers and LiveHub, so
    nothing is shared between events except the loaded AI models."""

    def __init__(self, settings: Settings, manager, store, tracker, outfit, hub: LiveHub, publisher, exporter,
                 storage=None, claims: StreamClaims | None = None, banquet: dict | None = None, stream_factory=None):
        from .ingest import CameraStream

        self.settings, self.manager = settings, manager
        self.slug = settings.event_slug
        self.hub = hub
        self.banquet = banquet or {}
        self.version = self._version()
        try:
            cameras = manager.load()
        except Exception as exc:  # noqa: BLE001 - a typo in a file shouldn't stop the app
            log.error("could not read the cameras: %s", exc)
            cameras = []
        # Replay mode: every camera is a video file, so stop when they all end.
        self.replay = bool(cameras) and all(c.is_file for c in cameras)
        self.proc = Processor(settings, cameras, store, tracker, outfit, publisher, exporter, hub=hub, storage=storage)
        self.proc.status_extra = {"banquet_id": self.banquet.get("slug"), "banquet_name": self.banquet.get("name")}
        self.health = CameraHealthService(self.proc)
        self.workers = CameraWorkers(stream_factory or CameraStream, owner=self.slug, claims=claims)
        self.workers.apply(cameras)
        self.load = LoadMonitor()
        self.last_analysed: dict[str, float] = {}
        self.last_video: dict[str, float] = {}
        if not cameras:
            log.info("event %s has no cameras yet: add them on the website (Cameras > Add camera)", self.slug)
        log.info("processing %d cameras for event %s%s", len(cameras), self.slug,
                 f" (banquet {self.banquet.get('name')})" if self.banquet.get("name") else "")

    def tracker_key(self, cid: str) -> str:
        """Tracker state is kept per event and camera, so two events never
        share track numbers even if their cameras have the same id."""
        return f"{self.slug}/{cid}"

    def _version(self):
        return self.manager.version() if hasattr(self.manager, "version") else self.manager.mtime()

    def reload_cameras(self) -> None:
        """Pick up cameras added, edited or removed on the website."""
        v = self._version()
        if v == self.version:
            self.workers.retry_blocked()
            return
        self.version = v
        try:
            cams = self.manager.load()
        except Exception as exc:  # noqa: BLE001
            log.error("camera settings not applied: %s", exc)
            return
        added, changed, removed = self.workers.apply(cams)
        for c in added:
            self.proc.add_camera(c)
        for c in changed:
            self.proc.update_camera(c)
        for cid in removed:
            self.proc.remove_camera(cid)
        if added or changed or removed:
            log.info("event %s cameras updated: +%d ~%d -%d", self.slug, len(added), len(changed), len(removed))

    def due_frames(self, now: float, settings: Settings) -> tuple[list, bool]:
        """Frames of this event's cameras due for analysis (per-camera
        detection FPS). Cameras without detection only feed the live video."""
        batch, got_frame = [], False
        for cid, stream in list(self.workers.streams.items()):
            cam = self.workers.configs[cid]
            offline_replay = cam.is_file and not cam.realtime
            fps = cam.detection_fps or settings.detection_fps
            if not offline_replay and now - self.last_analysed.get(cid, 0) < 1.0 / fps:
                continue
            f = stream.latest()
            if f is None:
                continue
            got_frame = True
            self.last_analysed[cid] = now
            if cam.detection:
                batch.append(f)
            else:
                self.proc.preview(cid, f.image, f.timestamp)
                _maybe_video(self.hub, cid, f.image, now, self.last_video, settings)
        return batch, got_frame

    def handle(self, f, dets, settings: Settings) -> None:
        if f.camera_id not in self.proc.cams:
            return
        self.load.analysed(f.camera_id)
        self.proc.process(f.camera_id, f.image, dets, f.timestamp)
        # Video frames are the analysed frames, so boxes line up exactly.
        if self.hub.wants_video(f.camera_id):
            self.hub.publish_jpeg(f.camera_id, encode_jpeg(f.image, settings.stream_max_width))

    def check_load(self, now: float, settings: Settings, sessions: int, cameras: int) -> None:
        targets = {}
        for cid, stream in self.workers.streams.items():
            cam = self.workers.configs[cid]
            if not cam.detection or cam.is_file or getattr(stream, "state", "") != "online":
                continue
            fps = cam.detection_fps or settings.detection_fps
            input_fps = getattr(stream, "input_fps", 0.0) or 0.0
            targets[cid] = min(fps, input_fps) if input_fps > 0 else fps
        if self.load.check(now, targets, sessions, cameras):
            if self.load.warning:
                log.warning("event %s: %s", self.slug, self.load.warning)
            else:
                log.info("event %s: processing keeps up again", self.slug)
        self.proc.status_extra["resource_warning"] = self.load.warning or None

    def close(self, tracker=None) -> None:
        self.proc.maybe_checkpoint(time.time(), self.workers.streams, force=True)
        self.proc.photo_capture.stop()
        self.workers.stop_all()
        for cid in list(self.proc.cams):
            self.proc.remove_camera(cid)
            if tracker is not None and hasattr(tracker, "forget"):
                tracker.forget(self.tracker_key(cid))
        snap = self.proc.snapshot()
        log.info("event %s final: unique guests=%d inside=%d in=%d out=%d", self.slug,
                 snap["unique_guests"], snap["inside"], snap["total_in"], snap["total_out"])


def run(settings: Settings, dry_run: bool = False, max_seconds: float | None = None,
        cameras_file: str | None = None, sessions_out: dict | None = None,
        tracker=None, outfit=None, stream_factory=None, stop=None) -> Processor | None:
    """Camera processor main loop.

    Normally it follows every event that is running on the website (cameras
    stored in the database): one independent session per running event,
    opened when the event starts and closed when it ends, without touching
    the other sessions. With --cameras FILE or --dry-run it processes the
    cameras in that YAML file as event EVENT_SLUG (used for replaying
    recorded videos).

    All sessions share one loop and the loaded models: frames due from every
    live camera are analysed in one sequential batch, so GPU memory and load
    stay bounded however many events run. `sessions_out`, `tracker`,
    `outfit`, `stream_factory` and `stop` (a threading.Event) let tests drive
    it with fakes.
    """
    import dataclasses

    from .camera_manager import CameraManager, DbCameraManager
    from .fotoowl import FotoOwlExporter
    from .live import LivePublisher
    from .live_server import HubRegistry

    file_mode = dry_run or cameras_file is not None
    db = None
    if not dry_run:
        from .db import Database

        db = Database(settings.database_url)
        db.apply_schema()
        from .storage import migrate_legacy_photos

        try:
            migrate_legacy_photos(db, events_root(settings))
        except Exception as exc:  # noqa: BLE001
            log.warning("could not move old photos into the People folders: %s", exc)
        if not file_mode:
            from .event_registry import import_yaml_cameras

            import_yaml_cameras(db, settings.cameras_file, settings.event_slug, settings.event_name)

    if tracker is None or outfit is None:
        from .models import OutfitEmbedder, make_tracker

        tracker = tracker or make_tracker(settings.yolo_model, settings.device, settings.yolo_confidence)
        outfit = outfit or OutfitEmbedder(settings.device, settings.osnet_weights, settings.models_dir)
    hubs = HubRegistry()
    if sessions_out is None:
        from .live_server import start_live_server

        start_live_server(hubs, settings)
    claims = StreamClaims()

    def banquet_of(slug: str) -> dict:
        if db is None:
            return {}
        row = db.execute("""SELECT b.slug, b.name FROM events e JOIN banquets b ON b.id = e.banquet_id
                            WHERE e.slug = %s""", (slug,), fetch="one")
        return {"slug": row[0], "name": row[1]} if row else {}

    def open_session(slug: str, name: str) -> _EventSession:
        s = dataclasses.replace(settings, event_slug=slug, event_name=name)
        if dry_run:
            store = DryRunStore()
        else:
            from .db import PostgresStore

            store = PostgresStore(db, slug, name)
            s = dataclasses.replace(s, event_name=store.event_name)
        store.embedding_model = outfit.kind
        manager = CameraManager(cameras_file or settings.cameras_file) if file_mode else DbCameraManager(db, slug)
        publisher = None if dry_run or sessions_out is not None else LivePublisher(settings.redis_url, slug)
        exporter = FotoOwlExporter(settings.fotoowl_export_dir, slug, settings.fotoowl_webhook_url,
                                   settings.fotoowl_webhook_secret, settings.fotoowl_api_key)
        hub = hubs.add(slug)
        try:
            return _EventSession(s, manager, store, tracker, outfit, hub, publisher, exporter, claims=claims,
                                 banquet=banquet_of(slug), stream_factory=stream_factory)
        except Exception:
            hubs.remove(slug)
            raise

    def close_session(slug: str) -> None:
        sess = sessions.pop(slug, None)
        if sess is None:
            return
        try:
            sess.close(tracker)
        except Exception as exc:  # noqa: BLE001 - one event's failure must not stop the others
            log.error("event %s did not close cleanly: %s", slug, exc)
        finally:
            hubs.remove(slug)
        publish_sessions()

    def publish_sessions() -> None:
        hubs.root.set_summary({"events": {
            slug: {"banquet": sess.banquet or None, "cameras": len(sess.workers.configs),
                   "resource_warning": sess.load.warning or None}
            for slug, sess in sessions.items()}})

    stopping = False

    def _stop(*_):
        nonlocal stopping
        stopping = True

    if sessions_out is None:
        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)

    # One session per running event, keyed by its Event ID: an event can never
    # get two sessions (and so never two sets of camera workers).
    sessions: dict[str, _EventSession] = sessions_out if sessions_out is not None else {}
    if file_mode:
        sessions[settings.event_slug] = open_session(settings.event_slug, settings.event_name)
    started = time.time()
    last_health = last_config_check = 0.0
    last_proc = None
    try:
        while not stopping and not (stop is not None and stop.is_set()):
            now = time.time()
            if now - last_config_check >= 2.0:
                last_config_check = now
                if not file_mode:
                    from .event_registry import running_events

                    try:
                        wanted = running_events(db)
                    except Exception as exc:  # noqa: BLE001 - keep what is running if the database blips
                        log.warning("could not check the running events: %s", exc)
                        wanted = list(sessions)
                    for slug in [s for s in sessions if s not in wanted]:
                        log.info("event %s ended on the website", slug)
                        close_session(slug)
                    for slug in wanted:
                        if slug in sessions:
                            continue
                        log.info("event %s started on the website", slug)
                        try:
                            sessions[slug] = open_session(slug, slug)
                        except Exception as exc:  # noqa: BLE001 - other events keep running
                            log.error("event %s could not be started: %s", slug, exc)
                            continue
                        publish_sessions()
                for sess in list(sessions.values()):
                    try:
                        sess.reload_cameras()
                    except Exception as exc:  # noqa: BLE001
                        log.error("event %s: cameras not reloaded: %s", sess.slug, exc)
            if not sessions:
                time.sleep(0.2)  # no event running: cameras are disconnected
                if max_seconds and now - started > max_seconds:
                    break
                continue

            # Collect the frames due for analysis from every live event, then
            # analyse them in one batch. Each frame goes back to its own event.
            batch, owners, got_frame = [], [], False
            for sess in list(sessions.values()):
                last_proc = sess.proc
                frames, got = sess.due_frames(now, settings)
                got_frame = got_frame or got
                for f in frames:
                    batch.append(f)
                    owners.append(sess)
            if batch:
                results = tracker.detect_batch([o.tracker_key(f.camera_id) for o, f in zip(owners, batch)],
                                               [f.image for f in batch])
                for sess, f, dets in zip(owners, batch, results):
                    try:
                        sess.handle(f, dets, settings)
                    except Exception as exc:  # noqa: BLE001 - one event's error must not stop the others
                        log.exception("event %s camera %s: frame not processed: %s", sess.slug, f.camera_id, exc)
            if not got_frame:
                if file_mode and all(sess.replay and sess.workers.streams and
                                     all(st.finished.is_set() for st in sess.workers.streams.values())
                                     for sess in sessions.values()):
                    log.info("all video files finished")
                    break
                time.sleep(0.005)

            if now - last_health >= 1.0:
                last_health = now
                n_cams = sum(len(x.workers.streams) for x in sessions.values())
                changed = False
                for sess in sessions.values():
                    sess.health.check(sess.workers.configs, sess.workers.streams, sess.workers.blocked)
                    before = sess.load.warning
                    sess.check_load(now, settings, len(sessions), n_cams)
                    changed = changed or before != sess.load.warning
                if changed:
                    publish_sessions()
            for sess in list(sessions.values()):
                try:
                    sess.proc.maybe_checkpoint(now, sess.workers.streams)
                except Exception as exc:  # noqa: BLE001 - one event's error must not stop the others
                    log.exception("event %s: checkpoint failed: %s", sess.slug, exc)
            if max_seconds and now - started > max_seconds:
                break
    finally:
        for slug in list(sessions):
            close_session(slug)
    return last_proc


def _maybe_video(hub: LiveHub, cid: str, image, now: float, last_video: dict, settings: Settings) -> None:
    if hub.wants_video(cid) and now - last_video.get(cid, 0) >= 1.0 / settings.stream_fps:
        last_video[cid] = now
        hub.publish_jpeg(cid, encode_jpeg(image, settings.stream_max_width))


def main() -> None:
    ap = argparse.ArgumentParser(description="Headcounter camera processor")
    ap.add_argument("--cameras", help="replay the cameras in this YAML file as event EVENT_SLUG, instead of "
                                      "following the event started on the website")
    ap.add_argument("--dry-run", action="store_true", help="run without PostgreSQL/Redis (nothing is saved except photos)")
    ap.add_argument("--max-seconds", type=float, default=None)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    load_env_file()
    settings = Settings()
    run(settings, dry_run=args.dry_run, max_seconds=args.max_seconds, cameras_file=args.cameras)


if __name__ == "__main__":
    main()
