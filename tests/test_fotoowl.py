import json
import zipfile

from headcounter.fotoowl import FotoOwlExporter, sign, zip_event


def test_manifest_and_zip(tmp_path):
    photos = tmp_path / "photos"
    (photos / "ev" / "P-0001").mkdir(parents=True)
    (photos / "ev" / "P-0001" / "cam1.jpg").write_bytes(b"jpg")
    ex = FotoOwlExporter(str(tmp_path / "export"), "ev")
    ex.on_photo("P-0001", "cam1", str(photos / "ev" / "P-0001" / "cam1.jpg"), 0.8)
    line = json.loads((tmp_path / "export" / "ev" / "manifest.jsonl").read_text())
    assert line["person_id"] == "P-0001" and line["type"] == "photo.updated"
    out = tmp_path / "ev.zip"
    assert zip_event(str(photos), "ev", str(out)) == 1
    assert zipfile.ZipFile(out).namelist() == ["ev/P-0001/cam1.jpg"]


def test_signature_is_stable():
    assert sign("s", b"{}") == sign("s", b"{}")
    assert sign("s", b"{}") != sign("t", b"{}")
