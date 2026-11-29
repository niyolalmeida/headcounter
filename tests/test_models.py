import numpy as np


def test_colour_body_vector_separates_outfits():
    """Fallback matcher: same outfit = very similar, different outfit = not."""
    from headcounter.models import color_histogram_embedding

    def person(top, bottom, seed):
        rng = np.random.default_rng(seed)
        img = np.zeros((300, 120, 3), np.uint8)
        img[:75] = (60, 80, 120)  # head
        img[75:175] = top
        img[175:] = bottom
        return np.clip(img.astype(int) + rng.integers(-12, 12, img.shape), 0, 255).astype(np.uint8)

    a1, a2 = person((200, 30, 30), (40, 40, 40), 1), person((200, 30, 30), (40, 40, 40), 2)
    b = person((30, 200, 30), (200, 200, 200), 3)
    va, va2, vb = (color_histogram_embedding(x) for x in (a1, a2, b))
    assert float(va @ va2) > 0.9
    assert float(va @ vb) < 0.6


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
