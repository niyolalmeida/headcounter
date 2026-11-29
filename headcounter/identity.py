"""Gives every guest one permanent ID, so nobody is counted twice.

How a track (one person followed by ByteTrack inside one camera) becomes a
person ID:

1. Wait until the track has been seen for MIN_TRACK_FRAMES frames, or a face
   is visible. This filters out flickering false detections.
2. If a face is visible, compare it (ArcFace embedding, cosine similarity)
   against every known face. A match above FACE_MATCH_THRESHOLD reuses that
   person's ID.
3. Otherwise compare the outfit embedding (OSNet) against known outfits. An
   outfit match is only accepted when it cannot contradict a face: if this
   track shows a face and the outfit-match person has known faces that did
   not match, they are two different people (common at weddings, where
   families wear matching outfits).
4. Two people visible in the same camera at the same moment can never be the
   same person, so their IDs are excluded from each other's matches.
5. No match: a new ID (P-0001, P-0002, ...).

If a person first identified only by outfit later shows a face that strongly
matches an older ID, the two IDs are merged and the guest count drops by one.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Iterable, Protocol

import numpy as np

FACE = "face"
OUTFIT = "outfit"


def normalize(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32).ravel()
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


class IdentityStore(Protocol):
    """Persistence used by the resolver (see db.PostgresStore / MemoryStore)."""

    def create_person(self, camera_id: str, seen_at: float) -> str: ...
    def add_embedding(self, person_id: str, kind: str, vector: np.ndarray, camera_id: str) -> None: ...
    def merge_persons(self, source: str, target: str) -> None: ...
    def load_embeddings(self) -> Iterable[tuple[str, str, np.ndarray]]: ...
    def load_merges(self) -> Iterable[tuple[str, str]]: ...


class Gallery:
    """In-memory vector index for one embedding kind (fast for venue scale)."""

    def __init__(self, max_per_person: int = 12, diversity: float = 0.93):
        self.max_per_person = max_per_person
        self.diversity = diversity
        self._vecs: list[np.ndarray] = []
        self._owners: list[str] = []
        self._matrix: np.ndarray | None = None

    def __len__(self) -> int:
        return len(self._vecs)

    def persons(self) -> set[str]:
        return set(self._owners)

    def has(self, person_id: str) -> bool:
        return person_id in self._owners

    def add(self, person_id: str, vec: np.ndarray) -> bool:
        """Add a vector unless it's a near-duplicate. Returns True if stored."""
        vec = normalize(vec)
        own = [v for v, o in zip(self._vecs, self._owners) if o == person_id]
        if own:
            if max(float(v @ vec) for v in own) >= self.diversity:
                return False
            if len(own) >= self.max_per_person:
                return False
        self._vecs.append(vec)
        self._owners.append(person_id)
        self._matrix = None
        return True

    def relabel(self, source: str, target: str) -> None:
        self._owners = [target if o == source else o for o in self._owners]

    def best(self, vec: np.ndarray, exclude: set[str] = frozenset()) -> tuple[str | None, float]:
        """Best-matching person (max similarity over their vectors)."""
        if not self._vecs:
            return None, -1.0
        if self._matrix is None:
            self._matrix = np.stack(self._vecs)
        sims = self._matrix @ normalize(vec)
        best_id, best_sim = None, -1.0
        for i in np.argsort(-sims):
            owner = self._owners[i]
            if owner in exclude:
                continue
            best_id, best_sim = owner, float(sims[i])
            break
        return best_id, best_sim

    def best_for(self, vec: np.ndarray, person_id: str) -> float:
        own = [v for v, o in zip(self._vecs, self._owners) if o == person_id]
        if not own:
            return -1.0
        v = normalize(vec)
        return max(float(o @ v) for o in own)


@dataclass
class _Track:
    camera_id: str
    track_id: int
    frames: int = 0
    last_seen: float = 0.0
    person_id: str | None = None
    outfit: np.ndarray | None = None  # running mean
    faces: list[np.ndarray] = field(default_factory=list)
    visible: set[int] | None = None  # track IDs in the current frame
    # How the guest ID was decided, for the activity feed (set once, then
    # read and cleared by the caller with IdentityResolver.pop_decision).
    decision: dict | None = None


class IdentityResolver:
    def __init__(
        self,
        store: IdentityStore,
        face_threshold: float = 0.42,
        outfit_threshold: float = 0.80,
        min_track_frames: int = 8,
        merge_margin: float = 0.10,
        track_timeout: float = 5.0,
        uncertain_margin: float = 0.08,
    ):
        self.store = store
        self.face_threshold = face_threshold
        self.outfit_threshold = outfit_threshold
        self.min_track_frames = min_track_frames
        self.merge_margin = merge_margin
        self.uncertain_margin = uncertain_margin
        self.track_timeout = track_timeout
        self.faces = Gallery()
        self.outfits = Gallery()
        self._tracks: dict[tuple[str, int], _Track] = {}
        self._alias: dict[str, str] = {}
        self._persons: set[str] = set()
        self._lock = threading.RLock()
        # Called as on_merge(source, target) after two IDs are merged.
        self.on_merge = None
        self._restore()

    # -- restore after restart / power cut -----------------------------------
    def _restore(self) -> None:
        for source, target in self.store.load_merges():
            self._alias[source] = target
        for person_id, kind, vec in self.store.load_embeddings():
            pid = self.resolve_alias(person_id)
            (self.faces if kind == FACE else self.outfits).add(pid, vec)
            self._persons.add(pid)

    def resolve_alias(self, person_id: str) -> str:
        while person_id in self._alias:
            person_id = self._alias[person_id]
        return person_id

    @property
    def unique_count(self) -> int:
        return len(self._persons)

    # -- main entry point ------------------------------------------------------
    def observe(
        self,
        camera_id: str,
        track_id: int,
        now: float,
        face: np.ndarray | None = None,
        outfit: np.ndarray | None = None,
        visible: set[int] | None = None,
    ) -> str | None:
        """Feed one observation of a track. Returns its person ID once known.

        `visible` is the set of all track IDs in the same camera frame; those
        people can't be this person.
        """
        with self._lock:
            key = (camera_id, track_id)
            tr = self._tracks.get(key)
            if tr is None:
                tr = self._tracks[key] = _Track(camera_id, track_id)
            tr.frames += 1
            tr.last_seen = now
            tr.visible = visible
            if outfit is not None:
                o = normalize(outfit)
                tr.outfit = o if tr.outfit is None else normalize(0.8 * tr.outfit + 0.2 * o)
            if face is not None:
                tr.faces.append(normalize(face))
                tr.faces = tr.faces[-5:]

            if tr.person_id is None:
                if tr.frames < self.min_track_frames and face is None:
                    return None
                if tr.outfit is None and not tr.faces:
                    return None
                tr.person_id = self._assign(tr, now)
            else:
                tr.person_id = self.resolve_alias(tr.person_id)
                self._refine(tr)
            return tr.person_id

    def end_stale_tracks(self, now: float) -> None:
        with self._lock:
            for key in [k for k, t in self._tracks.items() if now - t.last_seen > self.track_timeout]:
                del self._tracks[key]

    # -- internals ---------------------------------------------------------------
    def _busy_persons(self, tr: _Track) -> set[str]:
        """IDs of other people currently visible in the same camera."""
        def co_visible(t: _Track) -> bool:
            if tr.visible is not None:
                return t.track_id in tr.visible
            return tr.last_seen - t.last_seen < 1.0

        return {
            t.person_id
            for t in self._tracks.values()
            if t is not tr and t.camera_id == tr.camera_id and t.person_id and co_visible(t)
        }

    def _assign(self, tr: _Track, now: float) -> str:
        exclude = self._busy_persons(tr)
        match: str | None = None
        method, similarity = None, None
        near: tuple[str, str, float] | None = None  # closest non-match (kind, id, sim)
        face = tr.faces[-1] if tr.faces else None

        if face is not None:
            pid, sim = self.faces.best(face, exclude)
            if pid and sim >= self.face_threshold:
                match, method, similarity = pid, "face", sim
            elif pid and sim >= self.face_threshold - self.uncertain_margin:
                near = ("face", pid, sim)

        if match is None and tr.outfit is not None:
            pid, sim = self.outfits.best(tr.outfit, exclude)
            if pid and sim >= self.outfit_threshold:
                # A face that didn't match a person with known faces = different person.
                contradicts = face is not None and self.faces.has(pid)
                if not contradicts:
                    match, method, similarity = pid, "outfit", sim
                elif near is None:
                    near = ("outfit", pid, sim)
            elif pid and sim >= self.outfit_threshold - self.uncertain_margin and near is None:
                near = ("outfit", pid, sim)

        if match is None:
            match = self.store.create_person(tr.camera_id, now)
            self._persons.add(match)
            tr.decision = {"result": "new", "person_id": match}
            if near:
                # Close to an existing guest but below the threshold: counted as
                # new, flagged so a person can review it.
                tr.decision.update(result="uncertain", method=near[0], candidate=near[1], similarity=round(near[2], 3))
        else:
            tr.decision = {"result": "matched", "person_id": match, "method": method, "similarity": round(float(similarity), 3)}

        self._remember(match, tr)
        return match

    def pop_decision(self, camera_id: str, track_id: int) -> dict | None:
        """The identity decision made for this track since the last call, if any."""
        tr = self._tracks.get((camera_id, track_id))
        if tr is None or tr.decision is None:
            return None
        d, tr.decision = tr.decision, None
        return d

    def _refine(self, tr: _Track) -> None:
        pid = tr.person_id
        assert pid is not None
        if tr.faces:
            face = tr.faces[-1]
            own = self.faces.best_for(face, pid)
            if own < self.face_threshold:
                # Face doesn't match this person's known faces (or they had none).
                other, sim = self.faces.best(face, exclude={pid} | self._busy_persons(tr))
                if other and sim >= self.face_threshold + self.merge_margin and own < 0:
                    # Outfit-only ID turned out to be someone we already know.
                    self._merge(pid, other)
                    tr.person_id = self.resolve_alias(pid)
                    tr.decision = {"result": "merged", "person_id": tr.person_id, "merged_from": pid, "method": "face", "similarity": round(float(sim), 3)}
                    pid = tr.person_id
        self._remember(pid, tr)

    def _remember(self, pid: str, tr: _Track) -> None:
        if tr.faces and self.faces.add(pid, tr.faces[-1]):
            self.store.add_embedding(pid, FACE, tr.faces[-1], tr.camera_id)
        if tr.outfit is not None and self.outfits.add(pid, tr.outfit):
            self.store.add_embedding(pid, OUTFIT, tr.outfit, tr.camera_id)

    def _merge(self, source: str, target: str) -> None:
        # Keep the older ID (lower number) so photos and history stay put.
        if source < target:
            source, target = target, source
        self._alias[source] = target
        self.faces.relabel(source, target)
        self.outfits.relabel(source, target)
        self._persons.discard(source)
        self._persons.add(target)
        for t in self._tracks.values():
            if t.person_id == source:
                t.person_id = target
        self.store.merge_persons(source, target)
        if self.on_merge:
            self.on_merge(source, target)


class MemoryStore:
    """Non-persistent store, for tests and --no-db dry runs."""

    def __init__(self):
        self.seq = 0
        self.embeddings: list[tuple[str, str, np.ndarray]] = []
        self.merges: list[tuple[str, str]] = []
        self.persons: dict[str, dict] = {}

    def create_person(self, camera_id: str, seen_at: float) -> str:
        self.seq += 1
        pid = f"P-{self.seq:04d}"
        self.persons[pid] = {"camera": camera_id, "first_seen": seen_at}
        return pid

    def add_embedding(self, person_id, kind, vector, camera_id) -> None:
        self.embeddings.append((person_id, kind, np.asarray(vector)))

    def merge_persons(self, source, target) -> None:
        self.merges.append((source, target))

    def load_embeddings(self):
        return list(self.embeddings)

    def load_merges(self):
        return list(self.merges)
