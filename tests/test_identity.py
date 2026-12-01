"""Unique-person identification (body appearance only, no faces).

Covers the duplicate scenarios: one person seen for a long time, walking
past again, another camera, leaving and returning, two people together,
two cameras at once, uncertain matches, track number changes, restarts,
similar wedding outfits, one person from a group seen later, monitoring
cameras only, and a short occlusion.
"""

import numpy as np
from conftest import near, unit

from headcounter.identity import IdentityResolver, MemoryStore


def make(store=None, **kw):
    store = store or MemoryStore()
    return store, IdentityResolver(store, **kw)


def mix(a, b, s):
    """A vector with similarity ~s to `a` (b is a random other direction)."""
    b = b - (b @ a) * a
    b = b / np.linalg.norm(b)
    v = s * a + np.sqrt(1 - s * s) * b
    return v / np.linalg.norm(v)


def walk(r, cam, tid, t0, look, frames=12, dt=0.2, visible=None, box=(0.4, 0.2, 0.5, 0.9), seed=0, noise=0.25):
    """Feed a track for `frames` frames; returns the last answer."""
    pid = None
    for i in range(frames):
        pid = r.observe(cam, tid, t0 + i * dt, appearance=near(look, noise, seed * 1000 + i),
                        visible=visible if visible is not None else {tid}, box=box)
    return pid


def test_one_person_for_30_seconds_is_one_person():
    store, r = make()
    alice = unit(1)
    ids = {r.observe("cam1", 1, i * 0.2, appearance=near(alice, 0.3, i), visible={1}) for i in range(150)}
    assert ids - {None} == {"GUEST_001"}
    assert r.unique_count == 1 and store.seq == 1


def test_needs_several_frames_and_samples_before_confirming():
    _, r = make(min_track_frames=10, min_track_seconds=1.0, min_samples=3)
    look = unit(2)
    # 9 frames: not enough.
    assert walk(r, "cam1", 1, 0.0, look, frames=9) is None
    # Many frames but within half a second: not enough time.
    assert walk(r, "cam1", 2, 10.0, look, frames=12, dt=0.04) is None
    # Many frames but no clean appearance sample (always overlapped): never.
    for i in range(30):
        assert r.observe("cam1", 3, 20 + i * 0.2, appearance=None, visible={3}) is None
    assert r.unique_count == 0


def test_flicker_never_creates_a_person():
    _, r = make()
    for tid in range(1, 20):  # 19 brief false detections
        walk(r, "cam1", tid, tid * 1.0, unit(100 + tid), frames=3)
    assert r.unique_count == 0


def test_walking_past_the_same_camera_again_keeps_the_id():
    _, r = make()
    bob = unit(3)
    a = walk(r, "cam1", 1, 0.0, bob, seed=1)
    r.end_stale_tracks(100.0)
    b = walk(r, "cam1", 17, 120.0, bob, seed=2)   # new ByteTrack number
    c = walk(r, "cam1", 40, 600.0, bob, seed=3)
    assert a == b == c == "GUEST_001"
    assert r.unique_count == 1


def test_same_person_on_another_camera_keeps_the_id():
    _, r = make()
    bob = unit(3)
    a = walk(r, "entrance", 1, 0.0, bob, seed=1)
    b = walk(r, "buffet", 5, 60.0, bob, seed=2)
    assert a == b and r.unique_count == 1


def test_leaving_and_returning_keeps_the_original_id():
    _, r = make()
    carol = unit(4)
    a = walk(r, "entrance", 1, 0.0, carol, seed=1)
    r.end_stale_tracks(1000.0)
    b = walk(r, "entrance", 99, 3600.0, carol, seed=2)
    assert a == b == "GUEST_001"


def test_two_different_people_together_get_two_ids():
    _, r = make()
    p1, p2 = unit(5), unit(6)
    ids = set()
    for i in range(15):
        t = i * 0.2
        ids.add(r.observe("cam1", 1, t, appearance=near(p1, 0.25, i), visible={1, 2}))
        ids.add(r.observe("cam1", 2, t, appearance=near(p2, 0.25, 100 + i), visible={1, 2}))
    assert ids - {None} == {"GUEST_001", "GUEST_002"}


def test_people_in_the_same_frame_are_never_one_person_even_if_they_look_alike():
    # Families in matching outfits: in the same frame, they are two people.
    _, r = make()
    outfit = unit(7)
    a = walk(r, "hall", 1, 0.0, outfit, visible={1, 2}, seed=1)
    b = walk(r, "hall", 2, 0.0, outfit, visible={1, 2}, seed=2)
    assert a and b and a != b


def test_two_cameras_seeing_a_new_person_at_once_create_one_person():
    store, r = make()
    dave = unit(8)
    ids = set()
    for i in range(15):
        t = i * 0.2
        ids.add(r.observe("cam1", 1, t, appearance=near(dave, 0.25, i), visible={1}))
        ids.add(r.observe("cam2", 7, t, appearance=near(dave, 0.25, 50 + i), visible={7}))
    assert ids - {None} == {"GUEST_001"}
    assert store.seq == 1


def test_uncertain_match_is_not_counted_and_goes_to_review():
    _, r = make(match_threshold=0.78, new_threshold=0.62)
    eve = unit(9)
    walk(r, "cam1", 1, 0.0, eve, noise=0.05)
    r.end_stale_tracks(100.0)
    lookalike = mix(eve, unit(10), 0.70)  # between the two thresholds
    assert walk(r, "cam2", 3, 200.0, lookalike, noise=0.02) is None
    d = r.pop_decision("cam2", 3)
    assert d["result"] == "uncertain" and d["candidate"] == "GUEST_001" and d["person_id"] is None
    assert r.unique_count == 1
    ended = r.end_stale_tracks(300.0)
    assert [(t.track_id, t.state, t.candidate) for t in ended] == [(3, "uncertain", "GUEST_001")]
    assert ended[0].embedding() is not None


def test_two_equally_close_guests_is_uncertain():
    _, r = make(match_threshold=0.78, new_threshold=0.62, ambiguity_margin=0.03)
    base = unit(11)
    a, b = mix(base, unit(12), 0.9), mix(base, unit(13), 0.9)
    walk(r, "cam1", 1, 0.0, a, noise=0.01)
    walk(r, "cam1", 2, 0.0, b, visible={1, 2}, noise=0.01)
    r.end_stale_tracks(100.0)
    assert r.unique_count == 2
    assert walk(r, "cam2", 9, 200.0, base, noise=0.01) is None
    assert r.pop_decision("cam2", 9)["result"] == "uncertain"


def test_new_track_number_at_the_same_spot_continues_the_person():
    """ByteTrack sometimes gives one person a new number mid-walk."""
    _, r = make(match_threshold=0.78, new_threshold=0.62)
    frank = unit(14)
    a = walk(r, "cam1", 1, 0.0, frank, box=(0.40, 0.2, 0.50, 0.9), noise=0.05)
    # 0.6 s later, same place, new number; appearance changed a little
    # (turned around), not enough for a confident appearance match.
    turned = mix(frank, unit(15), 0.70)
    b = walk(r, "cam1", 2, 2.4 + 0.6, turned, box=(0.41, 0.2, 0.51, 0.9), noise=0.02)
    assert a == b == "GUEST_001"
    assert r.pop_decision("cam1", 2)["method"] == "continuity"


def test_clearly_different_person_at_the_same_spot_is_new():
    _, r = make()
    walk(r, "cam1", 1, 0.0, unit(16))
    b = walk(r, "cam1", 2, 3.0, unit(17))
    assert b == "GUEST_002"


def test_ids_survive_a_restart():
    store, r = make()
    gina = unit(18)
    pid = walk(r, "cam1", 1, 0.0, gina)
    r2 = IdentityResolver(store)  # power cut: brand-new resolver, same store
    assert r2.unique_count == 1
    assert walk(r2, "cam2", 1, 10.0, gina, seed=5) == pid
    assert store.seq == 1


def test_camera_reconnect_with_new_track_numbers_counts_nobody_again():
    _, r = make()
    people = [unit(30 + i) for i in range(3)]
    first = [walk(r, "cam1", i + 1, 0.0, p, visible={1, 2, 3}, seed=i) for i, p in enumerate(people)]
    r.end_stale_tracks(100.0)
    # Tracker restarted after a reconnect: numbers start again from 1.
    again = [walk(r, "cam1", i + 1, 200.0, p, visible={1, 2, 3}, seed=10 + i) for i, p in enumerate(people)]
    assert first == again and r.unique_count == 3


def test_merge_and_delete_from_the_people_page():
    _, r = make()
    a = walk(r, "cam1", 1, 0.0, unit(40))
    b = walk(r, "cam1", 2, 0.0, unit(41), visible={1, 2})
    c = walk(r, "cam1", 3, 0.0, unit(42), visible={1, 2, 3})
    r.apply_changes(merges=[(b, a)], active={a, c})
    assert r.unique_count == 2 and r.resolve_alias(b) == a
    r.apply_changes(active={a})
    assert r.persons() == {a}
    r.end_stale_tracks(100.0)
    assert walk(r, "cam2", 9, 200.0, unit(41), seed=3) == a  # b's look now belongs to a


def test_decisions_are_reported_once():
    _, r = make()
    walk(r, "cam1", 1, 0.0, unit(50))
    d = r.pop_decision("cam1", 1)
    assert d["result"] == "new" and d["person_id"] == "GUEST_001"
    assert r.pop_decision("cam1", 1) is None
    r.end_stale_tracks(100.0)
    walk(r, "cam2", 4, 200.0, unit(50), seed=2)
    d = r.pop_decision("cam2", 4)
    assert d["result"] == "matched" and d["method"] == "appearance" and d["similarity"] > 0.78


def test_vectors_from_another_matcher_are_ignored_not_a_crash():
    from headcounter.identity import Gallery

    g = Gallery()
    g.add("GUEST_001", unit(1)[:100])  # e.g. older colour vector
    assert g.best(unit(2)) == (None, -1.0) and g.best_for(unit(2), "GUEST_001") == -1.0
    g.add("GUEST_002", unit(2))  # the current matcher's vector replaces it
    assert g.best(unit(2))[0] == "GUEST_002" and g.persons() == {"GUEST_002"}


def test_two_look_alikes_in_one_frame_after_a_restart_are_sorted_out():
    """Two guests in similar dark suits, both known, seen together again by a
    camera whose tracks restarted: each goes to the guest they look most like
    instead of both waiting for review."""
    store, r = make(match_threshold=0.78, new_threshold=0.62, ambiguity_margin=0.03)
    base = unit(60)
    a, b = mix(base, unit(61), 0.99), mix(base, unit(62), 0.99)  # a·b ≈ 0.98
    pa = walk(r, "hall", 1, 0.0, a, noise=0.01, visible={1, 2})
    pb = walk(r, "hall", 2, 0.0, b, noise=0.01, visible={1, 2}, seed=1)
    assert pa != pb
    r2 = IdentityResolver(store, match_threshold=0.78, new_threshold=0.62, ambiguity_margin=0.03)
    got = {}
    for i in range(12):
        for tid, look in ((7, a), (8, b)):
            got[tid] = r2.observe("hall", tid, 100 + i * 0.2, appearance=near(look, 0.01, 50 + tid * 20 + i), visible={7, 8})
    assert (got[7], got[8]) == (pa, pb)


def test_similar_wedding_outfits_keep_separate_ids_or_go_to_review():
    """Suits and sarees that are only alike: distinguishable guests stay
    separate across cameras; a look that sits between them is review, not a merge."""
    _, r = make()
    cream = unit(70)
    ivory = mix(cream, unit(71), 0.50)
    gold = mix(cream, unit(72), 0.55)
    ids = [
        walk(r, "entrance", 1, 0.0, cream, seed=1),
        walk(r, "hall", 2, 40.0, ivory, seed=2),
        walk(r, "buffet", 3, 80.0, gold, seed=3),
    ]
    r.end_stale_tracks(110.0)
    assert len(set(ids)) == 3 and r.unique_count == 3
    again = [
        walk(r, "stage", 11, 130.0, cream, seed=4),
        walk(r, "gate", 12, 160.0, ivory, seed=5),
        walk(r, "porch", 13, 190.0, gold, seed=6),
    ]
    assert again == ids
    r.end_stale_tracks(400.0)
    # Closer than "new", not close enough to trust: review, still three guests.
    lookalike = mix(cream, unit(73), 0.70)
    assert walk(r, "entrance", 20, 420.0, lookalike, noise=0.02) is None
    d = r.pop_decision("entrance", 20)
    assert d["result"] == "uncertain" and d["person_id"] is None
    assert r.unique_count == 3


def test_one_of_a_group_seen_alone_later_matches_their_own_id():
    _, r = make()
    looks = [unit(80 + i) for i in range(4)]
    visible = {1, 2, 3, 4}
    ids = {}
    for i in range(15):
        t = i * 0.2
        for tid, look in zip(visible, looks):
            ids[tid] = r.observe("entrance", tid, t, appearance=near(look, 0.2, tid * 100 + i), visible=visible)
    assert set(ids) == visible and len(set(ids.values())) == 4
    r.end_stale_tracks(100.0)
    alone = walk(r, "hall", 9, 200.0, looks[2], seed=9)
    assert alone == ids[3]
    assert r.unique_count == 4


def test_monitoring_cameras_only_still_give_a_stable_id():
    """Seen in the hall and at the buffet, never at a door: one guest ID.
    Assigning that ID is not an entry."""
    from headcounter.counting import PersonBook

    _, r = make()
    r.set_camera_role("hall", "monitoring")
    r.set_camera_role("buffet", "monitoring")
    look = unit(90)
    a = walk(r, "hall", 1, 0.0, look, seed=1)
    r.end_stale_tracks(30.0)
    b = walk(r, "buffet", 4, 60.0, look, seed=2)
    assert a == b == "GUEST_001" and r.unique_count == 1
    book = PersonBook()
    assert book.entries == 0 and book.inside == 0
    assert book.seen_inside(a, 60.0) is True
    assert book.entries == 0 and book.inside == 1


def test_short_occlusion_on_the_same_or_another_camera_keeps_the_id():
    _, r = make()
    look = unit(91)
    a = walk(r, "entrance", 1, 0.0, look, box=(0.40, 0.20, 0.55, 0.90), seed=1)
    # Track ends; 1.5 s later a new track starts in the same spot.
    b = walk(r, "entrance", 8, 3.7, look, box=(0.42, 0.21, 0.56, 0.91), seed=2)
    assert a == b == "GUEST_001"
    # A few seconds after that, the same clear look on another camera.
    c = walk(r, "hall", 3, 8.5, look, seed=3)
    assert c == a and r.unique_count == 1
