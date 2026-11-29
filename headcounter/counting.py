"""Gate-line counting and zone tests.

A gate camera has a virtual line across the doorway. Each tracked person's
foot point (bottom-centre of their box) is followed; when it moves from one
side of the line to the other, that is an IN or an OUT crossing.

People inside now = total IN - total OUT. The *unique guest* number for the
caterer comes from distinct person IDs instead (see identity.py), so someone
who walks in and out five times is still one guest.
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
    side: int = 0  # -1 outside, +1 inside, 0 unknown / on the line
    last_seen: float = 0.0


@dataclass
class LineCounter:
    """Counts crossings of one line. Coordinates are normalised (0..1)."""

    a: Point
    b: Point
    in_side: str = "right"
    # Ignore jitter: the foot point must be this far (normalised) from the line.
    dead_band: float = 0.02
    forget_after: float = 10.0
    count_in: int = 0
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
        event = None
        if s != 0:
            if st.side == -1 and s == 1:
                self.count_in += 1
                event = "in"
            elif st.side == 1 and s == -1:
                self.count_out += 1
                event = "out"
            st.side = s
        return event

    def prune(self, now: float) -> None:
        stale = [t for t, st in self._tracks.items() if now - st.last_seen > self.forget_after]
        for t in stale:
            del self._tracks[t]
