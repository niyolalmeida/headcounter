from headcounter.counting import LineCounter, point_in_polygon, zone_for


def test_crossing_in_and_out():
    # Horizontal line at y=0.5; walking A->B is left-to-right, so "right" of
    # the line (in image coords, y down) is below it.
    c = LineCounter((0.0, 0.5), (1.0, 0.5), in_side="right")
    assert c.update(1, (0.5, 0.3), 0) is None
    assert c.update(1, (0.5, 0.45), 1) is None
    assert c.update(1, (0.5, 0.7), 2) == "in"
    assert c.update(1, (0.5, 0.2), 3) == "out"
    assert (c.count_in, c.count_out) == (1, 1)


def test_jitter_on_line_is_ignored():
    c = LineCounter((0.0, 0.5), (1.0, 0.5), in_side="right")
    c.update(1, (0.5, 0.4), 0)
    for i, y in enumerate([0.505, 0.495, 0.51, 0.49, 0.505]):
        assert c.update(1, (0.5, y), i + 1) is None
    assert c.count_in == 0


def test_track_first_seen_inside_is_not_counted():
    c = LineCounter((0.0, 0.5), (1.0, 0.5), in_side="right")
    assert c.update(7, (0.5, 0.9), 0) is None
    assert c.count_in == 0


def test_in_side_left_flips_direction():
    c = LineCounter((0.0, 0.5), (1.0, 0.5), in_side="left")
    c.update(1, (0.5, 0.8), 0)
    assert c.update(1, (0.5, 0.2), 1) == "in"


def test_prune_forgets_old_tracks():
    c = LineCounter((0.0, 0.5), (1.0, 0.5))
    c.update(1, (0.5, 0.2), 0)
    c.prune(100)
    assert c._tracks == {}


def test_zones():
    square = [(0.0, 0.0), (0.5, 0.0), (0.5, 0.5), (0.0, 0.5)]
    assert point_in_polygon((0.25, 0.25), square)
    assert not point_in_polygon((0.75, 0.25), square)
    assert zone_for((0.1, 0.1), {"buffet": square}) == "buffet"
    assert zone_for((0.9, 0.9), {"buffet": square}) is None
