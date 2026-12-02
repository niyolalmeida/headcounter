"""Gives every confirmed guest one permanent, anonymous ID (GUEST_001, GUEST_002 ...).

ONE REAL PERSON = ONE PERSON RECORD PER EVENT. Camera track numbers (from
ByteTrack, one camera only) are temporary and are never used as person IDs.
No face recognition is used: matching is on body appearance (OSNet
re-identification features, or colour histograms of the upper and lower
body when OSNet isn't installed), plus where and when people were seen.

How a camera track becomes a person:

1. Collect evidence. A track must be seen for MIN_TRACK_FRAMES frames over at
   least MIN_TRACK_SECONDS, with at least MIN_TRACK_SAMPLES clean appearance
   samples (not overlapped by someone else). Flickering false detections
   never get that far. The decision uses the average of the samples, never
   a single frame.
2. Track continuity. If the same camera lost a person's track a moment ago
   right where this new track starts (ByteTrack sometimes gives one person
   a new number), the new track continues that person.
3. Match. Compare against every confirmed guest. People visible at the same
   moment in the same camera can't be the same person, so they're excluded.
   - similarity >= REID_MATCH_THRESHOLD and clearly better than the next
     guest: same person (re-entry, another camera, walking past again).
   - similarity < REID_NEW_THRESHOLD: clearly nobody known. Only an ENTRY
     crossing makes a new guest: on an ENTRY camera with a counting line the
     track is decided when it has crossed the line inwards, and then a new
     guest is confirmed and gets the next number. Guests already inside
     can't be the person walking in, so they are left out of that
     comparison. On a HALL/BUFFET/EXIT camera nobody known means UNMATCHED:
     not counted, sent to review, never a new guest. (An event with no ENTRY
     camera at all keeps the old rule: any camera may confirm a new guest.)
   - anything in between, or two guests equally close: UNCERTAIN. The track
     is NOT counted. It keeps collecting evidence while visible; if still
     uncertain when it leaves, it goes to the review queue (People page),
     where a person decides.
4. Duplicate IDs found later can be merged on the People page.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Iterable, Protocol

import logging
import re

import numpy as np

log = logging.getLogger(__name__)

BODY = "outfit"  # embedding kind stored in the database (name kept for old databases)


def normalize(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32).ravel()
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def format_person_id(seq: int) -> str:
    """Permanent guest ID: GUEST_001, GUEST_002, ... (GUEST_1000 after 999)."""
    return f"GUEST_{seq:03d}"


def parse_person_id(text) -> str | None:
    """What a person may type for a guest: "GUEST_012", "guest 12", "012", "12"
    or an old "000012". Returns the canonical ID, or None."""
    m = re.fullmatch(r"\s*(?:guest[_\s-]*)?0*(\d{1,9})\s*", str(text or ""), re.IGNORECASE)
    if not m or int(m.group(1)) == 0:
        return None
    return format_person_id(int(m.group(1)))


class IdentityStore(Protocol):
    """Persistence used by the resolver (see db.PostgresStore / MemoryStore)."""

    def create_person(self, camera_id: str, seen_at: float) -> str: ...
    def add_embedding(self, person_id: str, kind: str, vector: np.ndarray, camera_id: str) -> None: ...
    def load_embeddings(self) -> Iterable[tuple[str, str, np.ndarray]]: ...
    def load_merges(self) -> Iterable[tuple[str, str]]: ...
    def load_persons(self) -> Iterable[str]: ...


class Gallery:
    """In-memory vector index (fast enough for venue scale).

    Each guest keeps several different views, and every camera that saw them
    gets its own share (`per_camera`): the hall camera's view of a guest is
    what the buffet camera's view is most like, so the views from the first
    camera must never fill the whole allowance."""

    def __init__(self, max_per_person: int = 48, diversity: float = 0.95, per_camera: int = 8):
        self.max_per_person = max_per_person
        self.per_camera = per_camera
        self.diversity = diversity
        self._vecs: list[np.ndarray] = []
        self._owners: list[str] = []
        self._cams: list[str] = []
        self._matrix: np.ndarray | None = None

    def __len__(self) -> int:
        return len(self._vecs)

    def persons(self) -> set[str]:
        return set(self._owners)

    def has(self, person_id: str) -> bool:
        return person_id in self._owners

    def add(self, person_id: str, vec: np.ndarray, camera_id: str | None = None) -> bool:
        """Add a vector unless it's a near-duplicate, or this person already
        has enough views from this camera. Returns True if stored."""
        vec = normalize(vec)
        cam = camera_id or ""
        if self._vecs and vec.shape != self._vecs[0].shape:
            # Made by a different matcher (e.g. OSNet installed mid-event):
            # vectors of two matchers can't be compared, so the newest wins.
            keep = [i for i, v in enumerate(self._vecs) if v.shape == vec.shape]
            self._vecs = [self._vecs[i] for i in keep]
            self._owners = [self._owners[i] for i in keep]
            self._cams = [self._cams[i] for i in keep]
            self._matrix = None
        own = [(v, c) for v, o, c in zip(self._vecs, self._owners, self._cams) if o == person_id]
        if own:
            if max(float(v @ vec) for v, _ in own) >= self.diversity:
                return False
            if len(own) >= self.max_per_person:
                return False
            if sum(1 for _, c in own if c == cam) >= self.per_camera:
                return False
        self._vecs.append(vec)
        self._owners.append(person_id)
        self._cams.append(cam)
        self._matrix = None
        return True

    def cameras_of(self, person_id: str) -> dict[str, int]:
        """How many views of this person each camera contributed."""
        out: dict[str, int] = {}
        for o, c in zip(self._owners, self._cams):
            if o == person_id:
                out[c] = out.get(c, 0) + 1
        return out

    def relabel(self, source: str, target: str) -> None:
        self._owners = [target if o == source else o for o in self._owners]

    def remove(self, person_id: str) -> None:
        keep = [i for i, o in enumerate(self._owners) if o != person_id]
        self._vecs = [self._vecs[i] for i in keep]
        self._owners = [self._owners[i] for i in keep]
        self._cams = [self._cams[i] for i in keep]
        self._matrix = None

    def ranked(self, vec: np.ndarray, exclude: set[str] = frozenset()) -> list[tuple[str, float]]:
        """Persons by best similarity (max over their vectors), best first."""
        if not self._vecs:
            return []
        if self._matrix is None:
            self._matrix = np.stack(self._vecs)
        if self._matrix.shape[1] != np.asarray(vec).size:
            return []
        sims = self._matrix @ normalize(vec)
        best: dict[str, float] = {}
        for owner, s in zip(self._owners, sims):
            if owner in exclude:
                continue
            if float(s) > best.get(owner, -2.0):
                best[owner] = float(s)
        return sorted(best.items(), key=lambda kv: -kv[1])

    def best(self, vec: np.ndarray, exclude: set[str] = frozenset()) -> tuple[str | None, float]:
        r = self.ranked(vec, exclude)
        return r[0] if r else (None, -1.0)

    def best_for(self, vec: np.ndarray, person_id: str) -> float:
        v = normalize(vec)
        own = [x for x, o in zip(self._vecs, self._owners) if o == person_id and x.shape == v.shape]
        if not own:
            return -1.0
        return max(float(o @ v) for o in own)


Box = tuple[float, float, float, float]  # normalised x1, y1, x2, y2


@dataclass
class TrackIdentity:
    camera_id: str
    track_id: int
    first_seen: float = 0.0
    last_seen: float = 0.0
    frames: int = 0
    samples: list[np.ndarray] = field(default_factory=list)
    person_id: str | None = None
    # tentative (collecting evidence) -> resolved (has a person) | uncertain
    state: str = "tentative"
    candidate: str | None = None       # closest guest while uncertain
    entering: bool = False             # crossed an ENTRY line inwards (see mark_entering)
    entering_from: int | None = None   # ...or continues the track (number) that did
    mismatches: int = 0                # clean samples in a row that don't look like its guest
    similarity: float | None = None
    second_similarity: float | None = None
    method: str | None = None          # appearance | continuity
    first_box: Box | None = None
    last_box: Box | None = None
    visible: set[int] | None = None    # track IDs in the current frame
    # Decision since the caller last asked (see pop_decision).
    decision: dict | None = None
    cand_info: dict = field(default_factory=dict)            # closest guest's last camera, for the logs

    def embedding(self) -> np.ndarray | None:
        if not self.samples:
            return None
        return normalize(np.mean(np.stack(self.samples), axis=0))


def _center(b: Box) -> tuple[float, float]:
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


class IdentityResolver:
    def __init__(
        self,
        store: IdentityStore,
        match_threshold: float = 0.78,
        new_threshold: float = 0.62,
        min_track_frames: int = 10,
        min_track_seconds: float = 1.0,
        min_samples: int = 3,
        ambiguity_margin: float = 0.03,
        continuity_seconds: float = 3.0,
        continuity_distance: float = 0.15,
        track_timeout: float = 5.0,
        max_samples: int = 12,
        transition_seconds: float = 180.0,
        transition_band: float = 0.04,
        transit_fraction: float = 0.45,
        transit_margin: float = 0.05,
    ):
        if new_threshold > match_threshold:
            raise ValueError("REID_NEW_THRESHOLD must not be above REID_MATCH_THRESHOLD")
        self.store = store
        self.match_threshold = match_threshold
        self.new_threshold = new_threshold
        self.min_track_frames = min_track_frames
        self.min_track_seconds = min_track_seconds
        self.min_samples = min_samples
        self.ambiguity_margin = ambiguity_margin
        self.continuity_seconds = continuity_seconds
        self.continuity_distance = continuity_distance
        self.track_timeout = track_timeout
        self.max_samples = max_samples
        # Venue layout: a guest who just left one camera and turns up on
        # another within `transition_seconds` (walking time) is the first
        # place to look. Among those guests "in transit", the closest one is
        # accepted down to `transit_floor` (45% of the way from the match
        # threshold to the new-guest threshold: OSNet 0.70/0.55 -> 0.633,
        # colour 0.84/0.72 -> 0.786; it was 40%) when it leads every other guest in transit by
        # `transit_margin` and no guest outside the transit group is about as
        # close. Lower than that, or two guests close together, it stays
        # uncertain (review, not counted). The floor is never above the old
        # `transition_band` rule (match threshold minus the band).
        self.transition_seconds = transition_seconds
        self.transition_band = transition_band
        self.transit_margin = transit_margin
        self.transit_floor = match_threshold - max(
            transition_band, transit_fraction * (match_threshold - new_threshold))
        self._roles: dict[str, str] = {}  # camera -> entry | exit | monitoring
        self._gates: set[str] = set()     # ENTRY cameras with a counting line
        self._exit_gates: set[str] = set()  # EXIT cameras with a counting line
        # Who is inside the venue now, and when they last walked in
        # (Processor wires these to its PersonBook). A guest inside can't be
        # the person walking in through an ENTRY door.
        self.is_inside = lambda pid: False
        self.entered_at = lambda pid: None
        self.entry_repeat_seconds = 20.0  # same walk seen by two ENTRY cameras
        self._person_last: dict[str, tuple[str, float]] = {}  # person -> (camera, last seen)
        self.gallery = Gallery()
        self._tracks: dict[tuple[str, int], TrackIdentity] = {}
        self._alias: dict[str, str] = {}
        self._persons: set[str] = set()
        self._lock = threading.RLock()
        self._restore()

    # -- restore after restart / power cut -----------------------------------
    def _restore(self) -> None:
        for source, target in self.store.load_merges():
            self._alias[source] = target
        for pid in self.store.load_persons():
            self._persons.add(self.resolve_alias(pid))
        for row in self.store.load_embeddings():
            person_id, kind, vec = row[:3]
            camera_id = row[3] if len(row) > 3 else None
            if kind != BODY:
                continue  # old face vectors are not used
            pid = self.resolve_alias(person_id)
            if pid in self._persons:
                self.gallery.add(pid, vec, camera_id)

    def resolve_alias(self, person_id: str) -> str:
        seen = set()
        while person_id in self._alias and person_id not in seen:
            seen.add(person_id)
            person_id = self._alias[person_id]
        return person_id

    def set_camera_role(self, camera_id: str, role: str | None, counts: bool = False) -> None:
        """Tell the resolver what each camera is for (venue layout). `counts`:
        the camera has a counting line, so on an ENTRY camera a track is
        decided (and may become a new guest) only after crossing it inwards."""
        if role is None:
            self._roles.pop(camera_id, None)
        else:
            self._roles[camera_id] = role
        self._gates.discard(camera_id)
        self._exit_gates.discard(camera_id)
        if role == "entry" and counts:
            self._gates.add(camera_id)
        elif role == "exit" and counts:
            self._exit_gates.add(camera_id)

    def forget_camera(self, camera_id: str) -> list[TrackIdentity]:
        """Camera removed or its worker restarted: its track numbers may start
        again from 1, so its old tracks must not hand their guest to a new
        one. Returns those tracks (ended now)."""
        with self._lock:
            self.set_camera_role(camera_id, None)
            return [self._tracks.pop(k) for k in [k for k in self._tracks if k[0] == camera_id]]

    def mark_entering(self, camera_id: str, track_id: int) -> None:
        """This track crossed the ENTRY line inwards (confirmed crossing)."""
        with self._lock:
            tr = self._tracks.get((camera_id, track_id))
            if tr is not None:
                tr.entering = True

    def may_create(self, tr: TrackIdentity) -> bool:
        """Can this track confirm a NEW guest? Only an ENTRY crossing can.
        Cameras without a role (tests, old replays) and events without any
        ENTRY camera keep the old rule (any camera)."""
        role = self._roles.get(tr.camera_id)
        if role is None or "entry" not in self._roles.values():
            return True
        if role != "entry":
            return False
        return tr.camera_id not in self._gates or tr.entering

    @property
    def unique_count(self) -> int:
        return len(self._persons)

    def persons(self) -> set[str]:
        return set(self._persons)

    # -- changes made on the People page (merge, delete, review) -----------------
    def apply_changes(self, embeddings=(), merges=(), active: set[str] | None = None) -> None:
        with self._lock:
            for source, target in merges:
                if self._alias.get(source) == target:
                    continue
                self._alias[source] = target
                self.gallery.relabel(source, target)
                self._persons.discard(source)
                if target not in self._persons and (active is None or target in active):
                    self._persons.add(target)
                for t in self._tracks.values():
                    if t.person_id == source:
                        t.person_id = target
            if active is not None:
                for pid in self._persons - active:
                    self.gallery.remove(pid)
                    for t in self._tracks.values():
                        if t.person_id == pid:
                            t.person_id, t.state = None, "tentative"
                self._persons = (self._persons & active) | {p for p in active if p not in self._alias}
            for row in embeddings:
                pid, vec = row[0], row[1]
                camera_id = row[2] if len(row) > 2 else None
                pid = self.resolve_alias(pid)
                if pid in self._persons:
                    self.gallery.add(pid, vec, camera_id)

    # -- main entry point ------------------------------------------------------
    def observe(
        self,
        camera_id: str,
        track_id: int,
        now: float,
        appearance: np.ndarray | None = None,
        visible: set[int] | None = None,
        box: Box | None = None,
    ) -> str | None:
        """Feed one observation of a track. Returns its person ID once confirmed.

        `appearance` is a body re-ID vector from a clean crop (None when the
        person was overlapped or too small this frame). `visible` is the set
        of all track IDs in the same camera frame; `box` is normalised.
        """
        with self._lock:
            key = (camera_id, track_id)
            tr = self._tracks.get(key)
            if tr is None:
                tr = self._tracks[key] = TrackIdentity(camera_id, track_id, first_seen=now, first_box=box)
            tr.frames += 1
            tr.last_seen = now
            tr.visible = visible
            if box is not None:
                tr.last_box = box
            if appearance is not None:
                tr.samples.append(normalize(appearance))
                if len(tr.samples) > self.max_samples:
                    # Keep the first sample (a different viewpoint) and the newest ones.
                    tr.samples = tr.samples[:1] + tr.samples[-(self.max_samples - 1):]

            if tr.state == "resolved":
                tr.person_id = self.resolve_alias(tr.person_id) if tr.person_id else None
                if tr.person_id is None:  # person was deleted on the People page
                    tr.state = "tentative"
                else:
                    self._person_last[tr.person_id] = (camera_id, now)
                    if appearance is not None and tr.person_id in self._persons:
                        self._learn(tr, normalize(appearance))
                    return tr.person_id

            if not self._ready(tr):
                return None
            self._decide(tr, now)
            return tr.person_id

    def decide_now(self, camera_id: str, track_id: int, now: float) -> str | None:
        """Decide this track now if it has enough evidence (called right after
        it crossed the ENTRY line, so the crossing isn't left waiting)."""
        with self._lock:
            tr = self._tracks.get((camera_id, track_id))
            if tr is None:
                return None
            if tr.state != "resolved" and self._ready(tr):
                self._decide(tr, now)
            return tr.person_id

    def track(self, camera_id: str, track_id: int) -> TrackIdentity | None:
        return self._tracks.get((camera_id, track_id))

    def pop_decision(self, camera_id: str, track_id: int) -> dict | None:
        """The identity decision made for this track since the last call, if any."""
        tr = self._tracks.get((camera_id, track_id))
        if tr is None or tr.decision is None:
            return None
        d, tr.decision = tr.decision, None
        return d

    def end_stale_tracks(self, now: float) -> list[TrackIdentity]:
        """Forget tracks not seen for track_timeout seconds; returns them."""
        with self._lock:
            ended = [k for k, t in self._tracks.items() if now - t.last_seen > self.track_timeout]
            return [self._tracks.pop(k) for k in ended]

    # -- internals ---------------------------------------------------------------
    def _ready(self, tr: TrackIdentity) -> bool:
        if tr.camera_id in self._gates and not tr.entering:
            # ENTRY camera: decide only once this person has walked in. People
            # standing at the door, or walking out through it, are not decided.
            # A track that continues one which walked in (the tracker gave the
            # person a new number just after the line) has walked in too.
            src = self._entering_predecessor(tr)
            if src is None:
                # Only "the same person a moment later in the same spot" (a
                # new track number for a guest already decided) is checked.
                return self._continuity_candidate(tr, self._busy_persons(tr)) is not None and self._has_evidence(tr)
            tr.entering, tr.entering_from = True, src.track_id
        return self._has_evidence(tr)

    def _has_evidence(self, tr: TrackIdentity) -> bool:
        return (
            tr.frames >= self.min_track_frames
            and tr.last_seen - tr.first_seen >= self.min_track_seconds
            and len(tr.samples) >= self.min_samples
        )

    def _entering_predecessor(self, tr: TrackIdentity) -> TrackIdentity | None:
        """An undecided track on this camera that crossed the ENTRY line and
        ended a moment ago right where `tr` began."""
        if tr.first_box is None:
            return None
        for t in self._tracks.values():
            if t is tr or t.camera_id != tr.camera_id or not t.entering or t.state == "resolved":
                continue
            if t.last_box is None or (tr.visible is not None and t.track_id in tr.visible):
                continue
            if not (0 <= tr.first_seen - t.last_seen <= self.continuity_seconds):
                continue
            (ax, ay), (bx, by) = _center(t.last_box), _center(tr.first_box)
            if ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5 < self.continuity_distance:
                return t
        return None

    def _inside_now(self, tr: TrackIdentity) -> set[str]:
        """Guests who are inside the venue: they can't be the person walking
        in through this ENTRY door. A guest who walked in a few seconds ago
        stays possible (the same walk seen by a second ENTRY camera). Only
        when the venue has an EXIT camera that counts: without one nobody
        is ever seen leaving, so everyone stays "inside"."""
        if not tr.entering or not self._exit_gates:
            return set()
        out = set()
        for pid in self._persons:
            if not self.is_inside(pid):
                continue
            at = self.entered_at(pid)
            if at is not None and 0 <= tr.last_seen - at < self.entry_repeat_seconds:
                continue
            out.add(pid)
        return out

    def _learn(self, tr: TrackIdentity, vec: np.ndarray) -> None:
        """A new view of an already confirmed track. Stored only if it still
        looks like the guest: if the tracker swapped two people's track
        numbers, the other person's look must not be added to this guest
        (it would make strangers match this guest later)."""
        own = self.gallery.best_for(vec, tr.person_id)
        if own != -1.0 and own < self.new_threshold:
            tr.mismatches += 1
            if tr.mismatches == 3:
                log.warning("%s track %s (%s): the last views don't look like %s (similarity %.3f); "
                            "not added to their appearance (possible track swap)",
                            tr.camera_id, tr.track_id, tr.person_id, tr.person_id, own)
            return
        tr.mismatches = 0
        self._remember(tr.person_id, vec, tr.camera_id)

    def _busy_persons(self, tr: TrackIdentity) -> set[str]:
        """IDs of other people visible in the same camera at the same moment."""
        def co_visible(t: TrackIdentity) -> bool:
            if tr.visible is not None:
                return t.track_id in tr.visible
            return abs(tr.last_seen - t.last_seen) < 0.5

        return {
            t.person_id
            for t in self._tracks.values()
            if t is not tr and t.camera_id == tr.camera_id and t.person_id and co_visible(t)
        }

    def _plausible_transition(self, tr: TrackIdentity, pid: str, now: float) -> bool:
        """`pid` was last seen on another camera a short while ago and is not
        in view anywhere now: walking from one camera to the next."""
        last = self._person_last.get(pid)
        if last is None:
            return False
        cam, t = last
        if cam == tr.camera_id or not (0 <= tr.first_seen - t <= self.transition_seconds):
            return False
        if not self._route_possible(cam, tr.camera_id):
            return False
        active = any(o.person_id == pid and o.state == "resolved" and now - o.last_seen < 1.0
                     for o in self._tracks.values() if o is not tr)
        return not active

    def _route_possible(self, from_cam: str, to_cam: str) -> bool:
        """Can a guest walk from one camera's view to the other's? Everyone
        inside came through an ENTRY camera, and an EXIT camera is the way out:
        after it, the next camera a guest can appear on is an ENTRY camera."""
        a, b = self._roles.get(from_cam), self._roles.get(to_cam)
        if a == "exit" and b is not None and b != "entry":
            return False
        return True

    def _in_transit(self, tr: TrackIdentity, now: float, busy: set[str]) -> set[str]:
        """Guests who could be walking into this camera right now."""
        return {pid for pid in self._person_last
                if pid in self._persons and pid not in busy and self._plausible_transition(tr, pid, now)}

    def _claimed_by_neighbour(self, tr: TrackIdentity, mine: str, other: str) -> bool:
        """Two look-alike people in the same frame (e.g. two dark suits), both
        still undecided: if another person in this frame is clearly `other`
        and looks more like `other` than like `mine`, the two can't both be
        the same guest, so the consistent answer is this track = `mine`."""
        for t in self._tracks.values():
            if t is tr or t.camera_id != tr.camera_id or t.person_id or not self._ready(t):
                continue
            if tr.visible is not None and t.track_id not in tr.visible:
                continue
            if tr.visible is None and abs(tr.last_seen - t.last_seen) >= 0.5:
                continue
            emb = t.embedding()
            if emb is None:
                continue
            ranked = self.gallery.ranked(emb, self._busy_persons(t))
            if ranked and ranked[0][0] == other and ranked[0][1] >= self.match_threshold:
                if self.gallery.best_for(emb, mine) < ranked[0][1]:
                    return True
        return False

    def _continuity_candidate(self, tr: TrackIdentity, busy: set[str]) -> str | None:
        """A person whose track in this camera ended just before, where this one began."""
        if tr.first_box is None:
            return None
        best, best_d = None, self.continuity_distance
        for t in self._tracks.values():
            if t is tr or t.camera_id != tr.camera_id or t.state != "resolved" or not t.person_id:
                continue
            if t.person_id in busy or (tr.visible is not None and t.track_id in tr.visible):
                continue
            gap = tr.first_seen - t.last_seen
            if not (0 <= gap <= self.continuity_seconds) or t.last_box is None:
                continue
            (ax, ay), (bx, by) = _center(t.last_box), _center(tr.first_box)
            d = ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5
            if d < best_d:
                best, best_d = t.person_id, d
        return best

    def _decide(self, tr: TrackIdentity, now: float) -> None:
        emb = tr.embedding()
        assert emb is not None
        busy = self._busy_persons(tr) | self._inside_now(tr)
        ranked = self.gallery.ranked(emb, busy)
        best, sim = ranked[0] if ranked else (None, -1.0)
        second = ranked[1][1] if len(ranked) > 1 else None
        tr.candidate, tr.similarity, tr.second_similarity = best, (sim if best else None), second

        tr.cand_info = self._candidate_info(tr, best, now, busy)
        # Someone who just walked in through the door is not "the same person a
        # moment later" or "walking over from another camera": those shortcuts
        # are for people already inside.
        cont = None if tr.entering else self._continuity_candidate(tr, busy)
        if cont is not None and self.gallery.best_for(emb, cont) >= self.new_threshold:
            # Same camera, same spot, a moment later, and not clearly a different person.
            self._resolve(tr, cont, "matched", "continuity", self.gallery.best_for(emb, cont))
            return
        if tr.camera_id in self._gates and not tr.entering:
            return  # ENTRY camera, not walked in: nothing else is decided

        clear_winner = second is None or second < sim - self.ambiguity_margin
        if best is not None and sim < self.match_threshold and not tr.entering:
            # Not sure from appearance alone: look first at the guests who
            # just walked out of another camera's view (venue layout).
            pick = self._transit_match(tr, ranked, now, busy)
            if pick is not None:
                self._resolve(tr, pick[0], "matched", "appearance+transition", pick[1])
                return
        if not clear_winner and best is not None and sim >= self.match_threshold:
            rest = [(p, v) for p, v in ranked[1:] if v >= sim - self.ambiguity_margin]
            if all(self._claimed_by_neighbour(tr, best, p) for p, _ in rest):
                clear_winner = True
        if best is not None and sim >= self.match_threshold and clear_winner:
            self._resolve(tr, best, "matched", "appearance", sim)
        elif (best is None or sim < self.new_threshold) and self.may_create(tr):
            pid = self.store.create_person(tr.camera_id, tr.first_seen)
            self._persons.add(pid)
            self._resolve(tr, pid, "new", "appearance", sim if best else None)
        elif best is None or sim < self.new_threshold:
            # Nobody known, and this camera can't make new guests (only an
            # ENTRY crossing can): unmatched. Not counted; keeps collecting
            # evidence while visible, then goes to review.
            if tr.state != "uncertain":
                log.info("%s track %s unmatched: no known guest is close (closest %s %s); only an ENTRY "
                         "crossing creates a guest", tr.camera_id, tr.track_id, best,
                         None if best is None else round(sim, 3))
                tr.state = "uncertain"
                tr.decision = {
                    "result": "unmatched", "person_id": None, "candidate": best, "method": "appearance",
                    "similarity": None if best is None else round(sim, 3),
                    "second_similarity": None if second is None else round(second, 3),
                    **tr.cand_info, "thresholds": self.thresholds(),
                }
        elif tr.state != "uncertain":
            log.info("%s track %s uncertain: closest %s %.3f, next %s, others in frame %s", tr.camera_id, tr.track_id, best, sim,
                     None if second is None else round(second, 3),
                     [(t.track_id, t.person_id or t.state, len(t.samples)) for t in self._tracks.values()
                      if t is not tr and t.camera_id == tr.camera_id and tr.visible is not None and t.track_id in tr.visible])
            tr.state = "uncertain"
            tr.decision = {
                "result": "uncertain", "person_id": None, "candidate": best, "method": "appearance",
                "similarity": round(sim, 3), "second_similarity": None if second is None else round(second, 3),
                **tr.cand_info, "thresholds": self.thresholds(),
            }

    def thresholds(self) -> dict:
        return {"match": round(self.match_threshold, 3), "new": round(self.new_threshold, 3),
                "transit": round(self.transit_floor, 3), "transit_margin": self.transit_margin,
                "walking_seconds": self.transition_seconds}

    def _candidate_info(self, tr: TrackIdentity, best: str | None, now: float, busy: set[str]) -> dict:
        """Where the closest guest was last seen, for the logs: another
        camera a short while ago is the cross-camera case."""
        if best is None or best not in self._person_last:
            return {}
        cam, t = self._person_last[best]
        return {"candidate_camera": cam, "candidate_seen_seconds_ago": round(max(0.0, tr.first_seen - t), 1),
                "candidate_in_transit": self._plausible_transition(tr, best, now) and best not in busy}

    def _transit_match(self, tr: TrackIdentity, ranked: list[tuple[str, float]], now: float,
                       busy: set[str]) -> tuple[str, float] | None:
        """The guest in transit this track clearly is, or None.

        Accepted only when: the guest was last seen on another camera within
        the walking time and isn't in view anywhere now, the route between the
        two cameras is possible, the appearance is close (>= transit_floor),
        it is clearly closer than every other guest
        in transit, and no guest outside the transit group looks about as
        close. Anything less stays uncertain (review, not counted)."""
        transit = self._in_transit(tr, now, busy)
        if not transit:
            return None
        inside = [(p, v) for p, v in ranked if p in transit]
        if not inside:
            return None
        pid, sim = inside[0]
        if sim < self.transit_floor:
            return None
        if len(inside) > 1 and inside[1][1] >= sim - self.transit_margin:
            return None  # two guests in transit both fit: review
        if any(v >= sim - self.ambiguity_margin for p, v in ranked if p not in transit):
            return None
        return pid, sim

    def _resolve(self, tr: TrackIdentity, pid: str, result: str, method: str, sim: float | None) -> None:
        was_uncertain = tr.state == "uncertain"
        tr.person_id, tr.state, tr.method = pid, "resolved", method
        self._person_last[pid] = (tr.camera_id, tr.last_seen)
        tr.similarity = None if sim is None else float(sim)
        tr.decision = {
            "result": result, "person_id": pid, "method": method,
            "similarity": None if sim is None else round(float(sim), 3),
            "second_similarity": None if tr.second_similarity is None else round(tr.second_similarity, 3),
            "was_uncertain": was_uncertain,
            "candidate": tr.candidate, **tr.cand_info, "thresholds": self.thresholds(),
        }
        for s in tr.samples:
            self._remember(pid, s, tr.camera_id)
        if tr.entering_from is not None:
            # The track that walked in and then got a new number is this person too.
            prev = self._tracks.get((tr.camera_id, tr.entering_from))
            if prev is not None and prev.state != "resolved":
                prev.person_id, prev.state, prev.method = pid, "resolved", "continuity"

    def _remember(self, pid: str, vec: np.ndarray, camera_id: str) -> None:
        if self.gallery.add(pid, vec, camera_id):
            self.store.add_embedding(pid, BODY, vec, camera_id)


class MemoryStore:
    """Non-persistent store, for tests and --dry-run."""

    def __init__(self):
        self.seq = 0
        self._lock = threading.Lock()
        self.embeddings: list[tuple[str, str, np.ndarray]] = []
        self.merges: list[tuple[str, str]] = []
        self.persons: dict[str, dict] = {}

    def create_person(self, camera_id: str, seen_at: float) -> str:
        with self._lock:  # two cameras at once still get two numbers
            self.seq += 1
            pid = format_person_id(self.seq)
            self.persons[pid] = {"camera": camera_id, "first_seen": seen_at}
        return pid

    def add_embedding(self, person_id, kind, vector, camera_id) -> None:
        self.embeddings.append((person_id, kind, np.asarray(vector), camera_id))

    def merge_persons(self, source, target) -> None:
        self.merges.append((source, target))

    def load_embeddings(self):
        return list(self.embeddings)

    def load_merges(self):
        return list(self.merges)

    def load_persons(self):
        merged = {s for s, _ in self.merges}
        return [p for p in self.persons if p not in merged]
