from headcounter.counting import LineCounter, PersonBook, point_in_polygon, zone_for


def feed(c, tid, ys, t0=0.0):
    out = []
    for i, y in enumerate(ys):
        r = c.update(tid, (0.5, y), t0 + i)
        if r:
            out.append(r)
    return out


def test_crossing_in_and_out_needs_several_frames_each_side():
    # Horizontal line at y=0.5; walking A->B is left-to-right, so "right" of
    # the line (in image coords, y down) is below it.
    c = LineCounter((0.0, 0.5), (1.0, 0.5), in_side="right", confirm_frames=3)
    assert feed(c, 1, [0.30, 0.32, 0.35, 0.45, 0.60, 0.65, 0.70]) == ["in"]
    assert feed(c, 1, [0.30, 0.25, 0.20], 10) == ["out"]
    assert (c.count_in, c.count_out) == (1, 1)


def test_jitter_and_box_jumps_near_the_line_are_not_crossings():
    c = LineCounter((0.0, 0.5), (1.0, 0.5), in_side="right", confirm_frames=3)
    # Clearly outside first, then the foot point jumps across and back
    # (legs hidden for a frame or two): no crossing.
    ys = [0.40, 0.40, 0.40, 0.56, 0.42, 0.57, 0.58, 0.41, 0.40, 0.505, 0.49, 0.51]
    assert feed(c, 1, ys) == []
    assert c.count_in == 0


def test_one_walk_through_is_one_crossing_even_when_lingering_at_the_door():
    c = LineCounter((0.0, 0.5), (1.0, 0.5), in_side="right", confirm_frames=3)
    ys = [0.3] * 3 + [0.47, 0.52, 0.49, 0.53, 0.5] + [0.6] * 4 + [0.53, 0.55] + [0.7] * 5
    assert feed(c, 1, ys) == ["in"]


def test_track_first_seen_inside_is_not_counted():
    c = LineCounter((0.0, 0.5), (1.0, 0.5), in_side="right")
    assert feed(c, 7, [0.9, 0.9, 0.9, 0.9]) == []
    assert c.count_in == 0


def test_in_side_left_flips_direction():
    c = LineCounter((0.0, 0.5), (1.0, 0.5), in_side="left", confirm_frames=2)
    assert feed(c, 1, [0.8, 0.8, 0.2, 0.2]) == ["in"]


def test_prune_forgets_old_tracks():
    c = LineCounter((0.0, 0.5), (1.0, 0.5))
    c.update(1, (0.5, 0.2), 0)
    c.prune(100)
    assert c._tracks == {}


def test_person_book_counts_entries_per_person_with_debounce():
    b = PersonBook(debounce_seconds=20)
    assert b.crossing("GUEST_001", "in", 0.0) == "confirmed"
    # Same person, same way, a few seconds later (a second track of the same walk): ignored.
    assert b.crossing("GUEST_001", "in", 5.0) == "ignored"
    assert (b.entries, b.inside) == (1, 1)
    assert b.crossing("GUEST_001", "out", 60.0) == "confirmed"
    assert b.inside == 0 and b.get("GUEST_001").status == "exited"
    # Comes back later: entry 2, still one person.
    assert b.crossing("GUEST_001", "in", 300.0) == "confirmed"
    assert (b.entries, b.exits, b.inside) == (2, 1, 1)


def test_in_out_in_quickly_is_three_real_crossings():
    b = PersonBook(debounce_seconds=20)
    assert [b.crossing("GUEST_003", d, t) for d, t in [("in", 0), ("out", 5), ("in", 10), ("in", 12)]] == [
        "confirmed", "confirmed", "confirmed", "ignored"]
    assert (b.entries, b.exits) == (2, 1)


def test_seen_inside_marks_inside_but_not_right_after_leaving():
    b = PersonBook(debounce_seconds=20)
    assert b.seen_inside("GUEST_002", 0.0) is True and b.inside == 1
    b.crossing("GUEST_002", "out", 10.0)
    assert b.seen_inside("GUEST_002", 15.0) is False  # hall camera still sees them leave
    assert b.seen_inside("GUEST_002", 100.0) is True  # back inside without being seen at the gate


def test_person_book_restore_and_merge():
    b = PersonBook()
    b.restore([("GUEST_001", "inside", 1, 0), ("GUEST_002", "exited", 1, 1)])
    assert (b.inside, b.entries, b.exits) == (1, 2, 1)
    b.merge("GUEST_002", "GUEST_001")
    assert (b.entries, b.exits) == (2, 1) and "GUEST_002" not in b.people



def test_two_people_through_the_door_a_second_apart_are_both_entries():
    gate = LineCounter((0.0, 0.5), (1.0, 0.5), in_side="right", confirm_frames=3)
    assert feed(gate, 1, [0.30, 0.30, 0.30, 0.70, 0.70, 0.70], 0.0) == ["in"]
    assert feed(gate, 2, [0.30, 0.30, 0.30, 0.70, 0.70, 0.70], 1.5) == ["in"]
    assert gate.count_in == 2
    book = PersonBook(debounce_seconds=20)
    assert book.crossing("GUEST_001", "in", 1.0) == "confirmed"
    assert book.crossing("GUEST_002", "in", 2.5) == "confirmed"
    assert (book.entries, book.inside) == (2, 2)


def test_a_quick_reversal_counts_but_the_same_direction_twice_does_not():
    gate = LineCounter((0.0, 0.5), (1.0, 0.5), in_side="right", confirm_frames=3)
    assert feed(gate, 1, [0.30, 0.30, 0.30, 0.70, 0.70, 0.70], 0.0) == ["in"]
    assert feed(gate, 1, [0.30, 0.30, 0.30], 2.0) == ["out"]
    book = PersonBook(debounce_seconds=20)
    assert book.crossing("GUEST_001", "in", 0.0) == "confirmed"
    assert book.crossing("GUEST_001", "out", 1.5) == "confirmed"  # real turnaround inside the debounce
    assert book.crossing("GUEST_001", "out", 2.2) == "ignored"    # the same walk seen twice
    assert (book.entries, book.exits) == (1, 1)
    assert book.get("GUEST_001").status == "exited"


def test_walking_along_the_line_then_crossing_is_one_entry():
    gate = LineCounter((0.0, 0.5), (1.0, 0.5), in_side="right", confirm_frames=3)
    # Beside the line, moving across the frame, then one step through it.
    path = [(x, 0.40) for x in (0.10, 0.25, 0.40, 0.55, 0.70, 0.85)]
    path += [(0.80, 0.70), (0.70, 0.72), (0.60, 0.75)]
    got = []
    for i, foot in enumerate(path):
        hit = gate.update(1, foot, float(i))
        if hit:
            got.append(hit)
    assert got == ["in"] and gate.count_in == 1 and gate.count_out == 0


def test_first_seen_inside_is_not_an_entry_until_a_hall_camera_sees_them():
    gate = LineCounter((0.0, 0.5), (1.0, 0.5), in_side="right", confirm_frames=3)
    assert feed(gate, 1, [0.80, 0.85, 0.90, 0.88]) == []
    book = PersonBook(debounce_seconds=20)
    assert book.entries == 0 and book.inside == 0
    assert book.seen_inside("GUEST_001", 5.0) is True
    assert book.entries == 0 and book.inside == 1
    assert book.get("GUEST_001").status == "inside"


def test_two_entry_cameras_seeing_one_walk_confirm_one_entry():
    main = LineCounter((0.0, 0.5), (1.0, 0.5), in_side="right", confirm_frames=3)
    side = LineCounter((0.0, 0.5), (1.0, 0.5), in_side="right", confirm_frames=3)
    assert feed(main, 4, [0.30, 0.30, 0.30, 0.70, 0.70, 0.70], 0.0) == ["in"]
    assert feed(side, 9, [0.30, 0.30, 0.30, 0.70, 0.70, 0.70], 1.0) == ["in"]
    book = PersonBook(debounce_seconds=20)
    assert book.crossing("GUEST_001", "in", 3.0) == "confirmed"
    assert book.crossing("GUEST_001", "in", 4.0) == "ignored"
    assert (book.entries, book.inside) == (1, 1)


def test_zones():
    square = [(0.0, 0.0), (0.5, 0.0), (0.5, 0.5), (0.0, 0.5)]
    assert point_in_polygon((0.25, 0.25), square)
    assert not point_in_polygon((0.75, 0.25), square)
    assert zone_for((0.1, 0.1), {"buffet": square}) == "buffet"
    assert zone_for((0.9, 0.9), {"buffet": square}) is None
