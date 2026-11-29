"""Entry/exit counting and zone tests.

A gate camera has a virtual line across the doorway. Each tracked person's
foot point (bottom-centre of their box) is followed. A crossing is only
reported when the foot point has been clearly on one side (outside a dead
band around the line) for CROSSING_CONFIRM_FRAMES frames in a row, then
clearly on the other side for as many frames. Box jitter near the line, or
a box that briefly shrinks when legs are hidden, can't produce a crossing.

Crossings are then applied per PERSON (PersonBook), not per camera track:
* a crossing by a track that is never confirmed as a person stays
  "unresolved" and is not counted;
* the same person crossing the same way again within the debounce time is
  "ignored" (one walk-through = one entry);
* each person has a status: inside, exited or unknown. "Currently inside"
  is the number of confirmed people whose status is inside. Being seen on
  an inside (roaming) camera also means inside. Just appearing on the gate
  camera is never treated as entering.

The unique guest number comes from distinct confirmed person IDs (see
identity.py), so someone who walks in and out five times is one guest.
"""

from __future__ import annotations

from dataclasses import dataclass, field

Point = tuple[float, float]


def side_of_line(p: Point, a: Point, b: Point) -> float:
    """>0 if p is right of the direction a->b (image coords, y down), <0 if left."""
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def point_in_polygon(p: Point, poly: list[Point]) -> bool:
    x, y = p
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            x_cross = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < x_cross:
                inside = not inside
    return inside


def zone_for(p: Point, zones: dict[str, list[Point]]) -> str | None:
    for name, poly in zones.items():
        if point_in_polygon(p, [tuple(v) for v in poly]):
            return name
    return None


@dataclass
class _TrackState:
    side: int = 0          # confirmed side: -1 outside, +1 inside, 0 not yet known
    candidate: int = 0     # side seen in the latest frames
    streak: int = 0        # how many frames in a row on `candidate`
    last_seen: float = 0.0


@dataclass
class LineCounter:
    """Detects line crossings per track. Coordinates are normalised (0..1)."""

    a: Point
    b: Point
    in_side: str = "right"
    # Ignore jitter: the foot point must be this far (normalised) from the line.
    dead_band: float = 0.04
    confirm_frames: int = 3
    forget_after: float = 10.0
    count_in: int = 0      # raw track crossings (technical; not the entries count)
    count_out: int = 0
    _tracks: dict[int, _TrackState] = field(default_factory=dict)

    def _signed(self, p: Point) -> int:
        d = side_of_line(p, self.a, self.b)
        length = ((self.b[0] - self.a[0]) ** 2 + (self.b[1] - self.a[1]) ** 2) ** 0.5 or 1.0
        dist = d / length
        if abs(dist) < self.dead_band:
            return 0
        right = 1 if dist > 0 else -1
        return right if self.in_side == "right" else -right

    def update(self, track_id: int, foot: Point, now: float) -> str | None:
        """Feed one observation. Returns "in", "out" or None."""
        s = self._signed(foot)
        st = self._tracks.setdefault(track_id, _TrackState())
        st.last_seen = now
        if s == 0:
            return None  # on the line: wait
        if s == st.candidate:
            st.streak += 1
        else:
            st.candidate, st.streak = s, 1
        if st.streak < self.confirm_frames or s == st.side:
            return None
        previous, st.side = st.side, s
        if previous == -1 and s == 1:
            self.count_in += 1
            return "in"
        if previous == 1 and s == -1:
            self.count_out += 1
            return "out"
        return None  # first confirmed side of this track: no crossing yet

    def prune(self, now: float) -> None:
        stale = [t for t, st in self._tracks.items() if now - st.last_seen > self.forget_after]
        for t in stale:
            del self._tracks[t]


@dataclass
class PersonState:
    status: str = "unknown"        # inside | exited | unknown
    entries: int = 0
    exits: int = 0
    last_crossing: dict = field(default_factory=dict)  # direction -> time


class PersonBook:
    """In/out status of each confirmed person, and the confirmed totals."""

    def __init__(self, debounce_seconds: float = 20.0):
        self.debounce = debounce_seconds
        self.people: dict[str, PersonState] = {}

    def restore(self, rows) -> None:
        """rows of (person_id, status, entries, exits)."""
        for pid, status, entries, exits in rows:
            st = self.get(pid)  # keep debounce times of people already known
            st.status, st.entries, st.exits = status or "unknown", int(entries or 0), int(exits or 0)

    def get(self, pid: str) -> PersonState:
        return self.people.setdefault(pid, PersonState())

    def crossing(self, pid: str, direction: str, now: float) -> str:
        """Apply a crossing. Returns "confirmed" or "ignored"."""
        st = self.get(pid)
        # A repeat of the person's last confirmed move (a second track of the
        # same walk, or two gate cameras seeing one walk) is ignored. A move
        # the other way in between makes it a real new crossing.
        prev = max(st.last_crossing.items(), key=lambda kv: kv[1], default=None)
        if prev is not None and prev[0] == direction and now - prev[1] < self.debounce:
            return "ignored"
        st.last_crossing[direction] = now
        if direction == "in":
            st.entries += 1
            st.status = "inside"
        else:
            st.exits += 1
            st.status = "exited"
        return "confirmed"

    def seen_inside(self, pid: str, now: float) -> bool:
        """Seen on an inside camera. Returns True if the status changed."""
        st = self.get(pid)
        if st.status == "inside":
            return False
        # Just walked out through the gate: an inside camera may still see
        # them for a moment; don't flip back to inside straight away.
        out = st.last_crossing.get("out")
        if st.status == "exited" and out is not None and now - out < self.debounce:
            return False
        st.status = "inside"
        return True

    def merge(self, source: str, target: str) -> None:
        s = self.people.pop(source, None)
        if s is None:
            return
        t = self.get(target)
        t.entries += s.entries
        t.exits += s.exits
        if t.status == "unknown":
            t.status = s.status

    def remove(self, pid: str) -> None:
        self.people.pop(pid, None)

    @property
    def inside(self) -> int:
        return sum(1 for p in self.people.values() if p.status == "inside")

    @property
    def entries(self) -> int:
        return sum(p.entries for p in self.people.values())

    @property
    def exits(self) -> int:
        return sum(p.exits for p in self.people.values())
