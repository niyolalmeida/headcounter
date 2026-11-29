from conftest import near, unit

from headcounter.identity import IdentityResolver, MemoryStore


def make(**kw):
    store = MemoryStore()
    kw.setdefault("min_track_frames", 1)
    return store, IdentityResolver(store, **kw)


def test_same_face_on_two_cameras_is_one_person():
    _, r = make()
    alice = unit(1)
    a = r.observe("entrance", 1, 0.0, face=near(alice, 0.3, 10), outfit=unit(100))
    b = r.observe("buffet", 5, 60.0, face=near(alice, 0.3, 11), outfit=unit(101))
    assert a == b == "P-0001"
    assert r.unique_count == 1


def test_different_faces_are_different_people():
    _, r = make()
    a = r.observe("entrance", 1, 0.0, face=unit(1), outfit=unit(100))
    b = r.observe("entrance", 2, 10.0, face=unit(2), outfit=unit(101))
    assert a != b
    assert r.unique_count == 2


def test_outfit_match_when_face_not_visible():
    _, r = make()
    outfit = unit(50)
    a = r.observe("entrance", 1, 0.0, outfit=near(outfit, 0.2, 1))
    b = r.observe("hall", 3, 30.0, outfit=near(outfit, 0.2, 2))
    assert a == b


def test_matching_outfits_with_different_faces_are_two_people():
    # Families often wear identical outfits at weddings.
    _, r = make()
    outfit = unit(50)
    a = r.observe("entrance", 1, 0.0, face=unit(1), outfit=near(outfit, 0.1, 1))
    b = r.observe("entrance", 2, 20.0, face=unit(2), outfit=near(outfit, 0.1, 2))
    assert a != b


def test_two_people_in_same_frame_never_share_an_id():
    _, r = make()
    outfit = unit(50)
    a = r.observe("hall", 1, 0.0, outfit=near(outfit, 0.1, 1))
    b = r.observe("hall", 2, 0.1, outfit=near(outfit, 0.1, 2))
    assert a != b


def test_waits_for_min_track_frames_without_face():
    _, r = make(min_track_frames=3)
    assert r.observe("hall", 1, 0.0, outfit=unit(1)) is None
    assert r.observe("hall", 1, 0.1, outfit=unit(1)) is None
    assert r.observe("hall", 1, 0.2, outfit=unit(1)) == "P-0001"


def test_face_assigns_immediately():
    _, r = make(min_track_frames=10)
    assert r.observe("hall", 1, 0.0, face=unit(1)) == "P-0001"


def test_returning_guest_keeps_id_after_leaving():
    _, r = make()
    face = unit(9)
    a = r.observe("entrance", 1, 0.0, face=near(face, 0.3, 1), outfit=unit(70))
    r.end_stale_tracks(100.0)
    b = r.observe("entrance", 44, 3600.0, face=near(face, 0.3, 2), outfit=unit(71))
    assert a == b


def test_outfit_only_person_merged_when_face_matches_known_guest():
    store, r = make()
    bob_face = unit(3)
    first = r.observe("entrance", 1, 0.0, face=bob_face, outfit=unit(200))
    # Later seen from behind on another camera: different-looking outfit crop, new ID.
    second = r.observe("hall", 9, 50.0, outfit=unit(300))
    assert second != first
    assert r.unique_count == 2
    merged = []
    r.on_merge = lambda s, t: merged.append((s, t))
    # Then turns around and the face matches Bob.
    third = r.observe("hall", 9, 51.0, face=near(bob_face, 0.2, 5))
    assert third == first
    assert r.unique_count == 1
    assert merged == [(second, first)]
    assert store.merges == [(second, first)]


def test_state_is_restored_after_restart():
    store, r = make()
    face = unit(4)
    pid = r.observe("entrance", 1, 0.0, face=face, outfit=unit(5))
    # Simulate power cut: brand-new resolver over the same store.
    r2 = IdentityResolver(store, min_track_frames=1)
    assert r2.unique_count == 1
    assert r2.observe("hall", 1, 10.0, face=near(face, 0.3, 3)) == pid
    assert store.seq == 1


def test_people_in_same_frame_excluded_even_if_other_was_seen_long_ago():
    # Processing paused (e.g. model warm-up): the other track's last_seen is
    # old, but it's in this frame, so it must still be excluded.
    _, r = make()
    face = unit(1)
    a = r.observe("entrance", 2, 0.0, face=face, visible={1, 2})
    b = r.observe("entrance", 1, 5.0, face=near(face, 0.2, 1), visible={1, 2})
    assert a != b


def test_decisions_report_new_matched_and_uncertain():
    _, r = make(face_threshold=0.5)
    face = unit(1)
    r.observe("entrance", 1, 0.0, face=face)
    assert r.pop_decision("entrance", 1) == {"result": "new", "person_id": "P-0001"}
    assert r.pop_decision("entrance", 1) is None  # only reported once

    r.observe("hall", 2, 10.0, face=near(face, 0.3, 1))
    d = r.pop_decision("hall", 2)
    assert d["result"] == "matched" and d["person_id"] == "P-0001" and d["method"] == "face"

    # Similar but below the threshold: new guest, flagged uncertain.
    import numpy as np

    other = unit(2)
    mix = face * 0.47 + other * np.sqrt(1 - 0.47 ** 2)
    r.observe("hall", 3, 20.0, face=mix)
    d = r.pop_decision("hall", 3)
    assert d["result"] == "uncertain" and d["candidate"] == "P-0001" and d["person_id"] == "P-0002"
