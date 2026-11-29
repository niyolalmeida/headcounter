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


def test_onnx_detector_decodes_person_boxes():
    """YOLO11 ONNX output (84 x N) is mapped back to image pixels."""
    from headcounter.models import OnnxPersonTracker

    class FakeSession:
        def run(self, _, feeds):
            blob = feeds["images"]
            assert blob.shape == (1, 3, 640, 640)
            out = np.zeros((1, 84, 3), np.float32)
            # Person at the centre of the 640x640 letterboxed input: 100x200 px.
            out[0, :4, 0] = [320, 320, 100, 200]
            out[0, 4, 0] = 0.9
            out[0, :4, 1] = [100, 100, 50, 50]
            out[0, 5, 1] = 0.9  # a bicycle: ignored
            out[0, :4, 2] = [500, 320, 50, 100]
            out[0, 4, 2] = 0.1  # low confidence: ignored
            return [out]

    t = OnnxPersonTracker.__new__(OnnxPersonTracker)
    t.session, t.input_name, t.imgsz, t.confidence = FakeSession(), "images", 640, 0.45
    img = np.zeros((720, 1280, 3), np.uint8)  # scale 0.5, letterbox top padding 140
    boxes, conf = t._detect(img)
    assert len(boxes) == 1 and conf[0] == np.float32(0.9)
    x1, y1, x2, y2 = boxes[0]
    assert (round(x1), round(y1), round(x2), round(y2)) == (540, 160, 740, 560)
