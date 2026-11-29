import numpy as np

from headcounter.photos import BestShotKeeper, overlap_fraction, quality_score


def test_overlap_fraction():
    assert overlap_fraction((0, 0, 10, 10), (5, 0, 15, 10)) == 0.5
    assert overlap_fraction((0, 0, 10, 10), (20, 20, 30, 30)) == 0.0


def test_keeps_only_best_photo_per_camera(tmp_path, textured_image):
    k = BestShotKeeper(tmp_path, "ev", min_height_px=100)
    box = (100, 100, 300, 600)
    first = k.consider("P-0001", "cam1", textured_image, box, [], face_frontal=0.2)
    assert first is not None
    path = tmp_path / "ev" / "P-0001" / "cam1.jpg"
    assert path.exists()
    # Worse shot: ignored.
    assert k.consider("P-0001", "cam1", textured_image, box, [], face_frontal=0.1) is None
    # Better shot: replaces.
    better = k.consider("P-0001", "cam1", textured_image, box, [], face_frontal=0.9)
    assert better is not None and better.score > first.score
    # Second camera gets its own file; folder holds one file per camera only.
    k.consider("P-0001", "cam2", textured_image, box, [], face_frontal=0.5)
    assert sorted(p.name for p in path.parent.iterdir()) == ["cam1.jpg", "cam2.jpg"]


def test_skips_crop_with_another_person_in_it(tmp_path, textured_image):
    k = BestShotKeeper(tmp_path, "ev", min_height_px=100)
    box = (100, 100, 300, 600)
    other = (200, 100, 400, 600)  # covers half the crop
    assert k.consider("P-0001", "cam1", textured_image, box, [other]) is None


def test_skips_tiny_people(tmp_path, textured_image):
    k = BestShotKeeper(tmp_path, "ev", min_height_px=160)
    assert k.consider("P-0001", "cam1", textured_image, (0, 0, 50, 100), []) is None


def test_no_temp_files_left(tmp_path, textured_image):
    k = BestShotKeeper(tmp_path, "ev", min_height_px=100)
    k.consider("P-0001", "cam1", textured_image, (100, 100, 300, 600), [])
    assert not list(tmp_path.rglob("*.tmp"))


def test_merge_moves_better_photos(tmp_path, textured_image):
    k = BestShotKeeper(tmp_path, "ev", min_height_px=100)
    box = (100, 100, 300, 600)
    k.consider("P-0001", "cam1", textured_image, box, [], face_frontal=0.1)
    k.consider("P-0002", "cam1", textured_image, box, [], face_frontal=0.9)
    k.consider("P-0002", "cam2", textured_image, box, [], face_frontal=0.5)
    moved = k.merge("P-0002", "P-0001")
    assert {m.camera_id for m in moved} == {"cam1", "cam2"}
    assert not (tmp_path / "ev" / "P-0002").exists()
    assert sorted(p.name for p in (tmp_path / "ev" / "P-0001").iterdir()) == ["cam1.jpg", "cam2.jpg"]


def test_quality_prefers_frontal_faces():
    img = np.random.default_rng(1).integers(0, 255, (400, 200, 3), dtype=np.uint8)
    assert quality_score(img, 0.9) > quality_score(img, 0.1) > quality_score(img, None)
