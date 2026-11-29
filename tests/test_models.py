from types import SimpleNamespace

import numpy as np

from headcounter.models import frontal_score, pick_own_face


def face(x1, y1, x2, y2):
    return SimpleNamespace(bbox=np.array([x1, y1, x2, y2], float))


def test_picks_centred_face_in_top_of_box():
    own = face(40, 10, 60, 30)
    assert pick_own_face([own], 100, 300) is own


def test_ignores_neighbours_face_at_edge():
    own, neighbour = face(42, 10, 58, 30), face(0, 10, 15, 30)
    assert pick_own_face([neighbour, own], 100, 300) is own


def test_two_equally_central_faces_is_ambiguous():
    assert pick_own_face([face(30, 10, 50, 30), face(50, 10, 70, 30)], 100, 300) is None


def test_face_low_in_box_is_not_this_persons():
    assert pick_own_face([face(40, 250, 60, 270)], 100, 300) is None


def test_frontal_score():
    straight = np.array([[30, 40], [70, 40], [50, 60], [35, 80], [65, 80]], float)
    turned = np.array([[30, 40], [45, 40], [42, 60], [35, 80], [50, 80]], float)
    assert frontal_score(straight) > 0.95
    assert frontal_score(turned) < frontal_score(straight)
