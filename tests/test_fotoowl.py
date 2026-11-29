import json
import zipfile

from headcounter.fotoowl import FotoOwlExporter, sign, zip_event
from headcounter.storage import EventStorage


def test_manifest_and_zip(tmp_path):
    disk = EventStorage(tmp_path / "events", "ev")
    disk.ensure_person("GUEST_001")
    photo = disk.photo_path("GUEST_001", "cam1")
    photo.write_bytes(b"jpg")
    disk.write_metadata("GUEST_001", {"person_id": "GUEST_001"})
    ex = FotoOwlExporter(str(tmp_path / "export"), "ev")
    ex.on_photo("GUEST_001", "cam1", str(photo), 0.8)
    line = json.loads((tmp_path / "export" / "ev" / "manifest.jsonl").read_text())
    assert line["person_id"] == "GUEST_001" and line["type"] == "photo.updated"
    out = tmp_path / "ev.zip"
    assert zip_event(tmp_path / "events", "ev", str(out)) == 1
    assert zipfile.ZipFile(out).namelist() == ["People/GUEST_001/photos/GUEST_001_cam1.jpg"]


def test_signature_is_stable():
    assert sign("s", b"{}") == sign("s", b"{}")
    assert sign("s", b"{}") != sign("t", b"{}")
