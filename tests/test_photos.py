import numpy as np

from headcounter.photos import BestShotKeeper, overlap_fraction, quality_score


def test_overlap_fraction():
    assert overlap_fraction((0, 0, 10, 10), (5, 0, 15, 10)) == 0.5
    assert overlap_fraction((0, 0, 10, 10), (20, 20, 30, 30)) == 0.0


def keeper(tmp_path, **kw):
    from headcounter.storage import EventStorage

    return BestShotKeeper(EventStorage(tmp_path, "ev"), **kw)


def test_keeps_only_best_photo_per_camera_in_the_person_folder(tmp_path, textured_image):
    k = keeper(tmp_path, min_height_px=100)
    small, big = (100, 100, 200, 300), (100, 100, 400, 700)
    first = k.consider("GUEST_001", "cam1", textured_image, small, [])
    assert first and first.path.endswith("ev/People/GUEST_001/photos/GUEST_001_cam1.jpg")
    # Same size again: not better, not saved (no duplicate photos).
    assert k.consider("GUEST_001", "cam1", textured_image, small, []) is None
    better = k.consider("GUEST_001", "cam1", textured_image, big, [])
    assert better and better.score > first.score
    k.consider("GUEST_001", "cam2", textured_image, small, [])
    files = sorted(f.name for f in (tmp_path / "ev" / "People" / "GUEST_001" / "photos").iterdir())
    assert files == ["GUEST_001_cam1.jpg", "GUEST_001_cam2.jpg"]


def test_skips_crop_with_another_person_in_it(tmp_path, textured_image):
    k = keeper(tmp_path, min_height_px=100)
    box, other = (100, 100, 300, 600), (200, 100, 400, 600)
    assert k.consider("GUEST_001", "cam1", textured_image, box, [other]) is None


def test_skips_tiny_people(tmp_path, textured_image):
    k = keeper(tmp_path, min_height_px=160)
    assert k.consider("GUEST_001", "cam1", textured_image, (0, 0, 50, 100), []) is None


def test_no_temp_files_left(tmp_path, textured_image):
    k = keeper(tmp_path, min_height_px=100)
    k.consider("GUEST_001", "cam1", textured_image, (100, 100, 300, 600), [])
    assert not [f for f in (tmp_path / "ev" / "People" / "GUEST_001").iterdir() if f.name.endswith(".tmp")]


def test_quality_prefers_whole_person_in_view():
    img = np.random.default_rng(1).integers(0, 255, (400, 200, 3), dtype=np.uint8)
    assert quality_score(img, True) > quality_score(img, False)
