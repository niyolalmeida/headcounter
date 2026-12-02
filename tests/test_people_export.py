"""People data ZIP ("Download Data" on the People page).

The pure writer is tested without a database (layout, metadata, missing
files, files outside the guest's folder). The database tests run two events
side by side and check that each ZIP holds only its own event's guests and
photos (HEADCOUNTER_TEST_DATABASE_URL, see test_acceptance.py).
"""

from __future__ import annotations

import csv
import io
import json
import os
import threading
import zipfile

from test_acceptance import (  # noqa: F401
    SECRET,
    database,
    db_only,
    new_event,
    web,
)
from test_event_workspace import run_guests

from headcounter.people_export import (
    Guest,
    Photo,
    cleanup_exports,
    exports_dir,
    write_people_zip,
    zip_filename,
)


def jpg(path, tag: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xd8\xff\xe0" + tag * 500 + b"\xff\xd9")
    return path


def test_filename_uses_banquet_then_event_name():
    assert zip_filename("Wedding", "Grand Ballroom") == "Grand_Ballroom_Wedding_People_Data.zip"
    assert zip_filename("Neil's Wedding") == "Neil_s_Wedding_People_Data.zip"
    assert zip_filename("", None, "ev-1") == "ev_1_People_Data.zip"
    assert zip_filename("a/b\\c:*?") == "a_b_c_People_Data.zip"


def test_zip_layout_metadata_and_skipped_files(tmp_path):
    people = tmp_path / "events" / "ev" / "People"
    g1 = people / "GUEST_001" / "photos"
    photos = [
        Photo("GUEST_001", "Entry", jpg(g1 / "G-0001_ENTRY_01.jpg", b"e1"), 100.0, "Main Entrance"),
        Photo("GUEST_001", "Hall", jpg(g1 / "G-0001_HALL_02.jpg", b"h2"), 300.0, "Hall Camera"),
        Photo("GUEST_001", "Hall", jpg(g1 / "G-0001_HALL_01.jpg", b"h1"), 200.0, "Hall Camera"),
        Photo("GUEST_001", "Buffet", g1 / "G-0001_BUFFET_01.jpg", 400.0, "Buffet"),  # file gone
        # A row pointing into another guest's (or event's) folder is never copied.
        Photo("GUEST_002", "Hall", jpg(tmp_path / "events" / "other" / "People" / "GUEST_002" / "photos" / "x.jpg", b"xx"), 50.0),
    ]
    guests = [Guest("GUEST_001", 90.0, 400.0, "inside", 1, 0, "Entry", 95.0, zones_seen=["Entry", "Hall", "Buffet"]),
              Guest("GUEST_002", 40.0, 60.0, zones_seen=["Hall"]),
              Guest("GUEST_003", 70.0, 80.0, deleted=True)]
    out = tmp_path / "x.zip"
    res = write_people_zip(out, event_slug="ev", event_name="Wedding", banquet_name="Grand Ballroom",
                           guests=guests, photos=photos, people_root=people)
    assert (res.guests, res.photos, len(res.skipped)) == (3, 3, 2)
    z = zipfile.ZipFile(out)
    assert z.testzip() is None
    names = set(z.namelist())
    assert names == {
        "People/guest_list.csv", "People/export_report.txt",
        "People/GUEST_001/guest_info.json",
        "People/GUEST_001/ENTRY/photo_001.jpg",
        "People/GUEST_001/HALL/photo_001.jpg", "People/GUEST_001/HALL/photo_002.jpg",
        "People/GUEST_002/guest_info.json",  # no photos: no zone folders
    }
    # Original bytes, in capture order, not recompressed.
    assert z.read("People/GUEST_001/HALL/photo_001.jpg") == (g1 / "G-0001_HALL_01.jpg").read_bytes()
    assert z.read("People/GUEST_001/HALL/photo_002.jpg") == (g1 / "G-0001_HALL_02.jpg").read_bytes()
    assert z.getinfo("People/GUEST_001/ENTRY/photo_001.jpg").compress_type == zipfile.ZIP_STORED
    info = json.loads(z.read("People/GUEST_001/guest_info.json"))
    assert info["guest_id"] == "GUEST_001" and info["event_id"] == "ev" and info["banquet_name"] == "Grand Ballroom"
    assert info["zones_detected"] == ["ENTRY", "HALL", "BUFFET"]
    assert info["photo_count"] == 3 and [p["file"] for p in info["photos"]["HALL"]] == ["HALL/photo_001.jpg", "HALL/photo_002.jpg"]
    assert info["first_seen"].startswith("1970-01-01T00:01:30") and info["entered_at"]
    rows = list(csv.DictReader(io.StringIO(z.read("People/guest_list.csv").decode("utf-8-sig"))))
    assert [r["guest_id"] for r in rows] == ["GUEST_001", "GUEST_002", "GUEST_003"]
    assert rows[0]["zones_visited"] == "ENTRY | HALL | BUFFET" and rows[0]["photos"] == "3"
    assert rows[2]["profile_deleted"] == "yes"
    report = z.read("People/export_report.txt").decode()
    assert "Skipped photos: 2" in report and "GUEST_001/G-0001_BUFFET_01.jpg" in report
    blob = b"".join(z.read(n) for n in names if not n.endswith(".jpg")).decode("utf-8", "replace")
    assert str(tmp_path) not in blob  # no file-system paths


def test_old_exports_are_cleaned_up():
    d = exports_dir() / ("0" * 32)
    d.mkdir(parents=True, exist_ok=True)
    (d / "people.zip").write_bytes(b"x")
    cleanup_exports(max_age=3600)
    assert d.exists()
    cleanup_exports(now=d.stat().st_mtime + 3601, max_age=3600)
    assert not d.exists()


# ======================================================= two events at once (database)
def fetch_zip(web, slug):
    r = web.post(f"/api/events/{slug}/people-export")
    assert r.status_code == 200, r.text
    meta = r.json()
    assert meta["download_url"].startswith(f"/api/events/{slug}/people-export/") and "/" not in meta["filename"]
    got = web.get(meta["download_url"])
    assert got.status_code == 200 and got.headers["content-type"] == "application/zip"
    assert meta["filename"] in got.headers["content-disposition"]
    # One-time link: the file is gone once sent.
    assert web.get(meta["download_url"]).status_code == 404
    return meta, zipfile.ZipFile(io.BytesIO(got.content))


@db_only
def test_each_event_downloads_only_its_own_people(web, database, tmp_path):
    a = new_event(web, name="acc Zip Wedding")
    b = new_event(web, name="acc Zip Birthday")
    run_guests(web, database, a["slug"], (200, 90), tmp_path)
    run_guests(web, database, b["slug"], (150,), tmp_path)
    ma, za = fetch_zip(web, a["slug"])
    mb, zb = fetch_zip(web, b["slug"])
    assert ma["filename"] == "Pytest_banquet_acc_Zip_Wedding_People_Data.zip" and (ma["guests"], mb["guests"]) == (2, 1)
    assert ma["photos"] > 0 and mb["photos"] > 0 and ma["skipped"] == mb["skipped"] == 0
    for z, slug, guests in ((za, a["slug"], {"GUEST_001", "GUEST_002"}), (zb, b["slug"], {"GUEST_001"})):
        names = z.namelist()
        assert all(n.startswith("People/") for n in names)
        assert {n.split("/")[1] for n in names if n.count("/") >= 2} == guests
        for g in guests:
            info = json.loads(z.read(f"People/{g}/guest_info.json"))
            assert info["event_id"] == slug and info["guest_id"] == g
            assert "ENTRY" in info["zones_detected"] and "HALL" in info["zones_detected"]
            for files in info["photos"].values():
                assert all(f"People/{g}/{f['file']}" in names for f in files)
            assert any(n.startswith(f"People/{g}/HALL/photo_") for n in names)
        text = "".join(z.read(n).decode("utf-8-sig") for n in names if not n.endswith(".jpg"))
        assert SECRET not in text and "rtsp" not in text.lower() and str(web.events_root) not in text
    # GUEST_001 exists in both events but the photos are each event's own.
    pa = {za.read(n) for n in za.namelist() if n.endswith(".jpg")}
    pb = {zb.read(n) for n in zb.namelist() if n.endswith(".jpg")}
    assert pa.isdisjoint(pb)
    # A link made for one event never serves from another event.
    r = web.post(f"/api/events/{a['slug']}/people-export").json()
    token = r["download_url"].rsplit("/", 1)[1]
    assert web.get(f"/api/events/{b['slug']}/people-export/{token}").status_code == 404
    assert web.get(f"/api/events/{a['slug']}/people-export/{token}").status_code == 200
    assert web.get(f"/api/events/{a['slug']}/people-export/../../x").status_code == 404


@db_only
def test_export_rules(web, database, tmp_path):
    empty = new_event(web, name="acc Zip Empty")
    assert web.post(f"/api/events/{empty['slug']}/people-export").status_code == 404  # nothing to download
    assert web.post("/api/events/acc-no-such-event/people-export").status_code == 404
    ev = new_event(web, name="acc Zip Rules")
    run_guests(web, database, ev["slug"], (200, 90), tmp_path)
    # Every guest, whatever the People page shows (here: one page of one guest).
    assert web.get(f"/api/events/{ev['slug']}/people?limit=1").json()["total"] == 2
    # A photo that vanished is skipped and reported, the export still works.
    path = database.execute("SELECT path FROM photos ph JOIN events e ON e.id = ph.event_id WHERE e.slug = %s LIMIT 1",
                            (ev["slug"],), fetch="one")[0]
    os.remove(path)
    meta, z = fetch_zip(web, ev["slug"])
    assert meta["skipped"] == 1 and "Skipped photos: 1" in z.read("People/export_report.txt").decode()
    # Two exports at the same time do not disturb each other.
    out = []
    ts = [threading.Thread(target=lambda: out.append(web.post(f"/api/events/{ev['slug']}/people-export").json()))
          for _ in range(3)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len({o["download_url"] for o in out}) == 3
    for o in out:
        z = zipfile.ZipFile(io.BytesIO(web.get(o["download_url"]).content))
        assert z.testzip() is None and o["photos"] == meta["photos"]
    # Login is required. Dropping the session cookie is what logging out does.
    web.cookies.clear()
    assert web.post(f"/api/events/{ev['slug']}/people-export").status_code == 401
