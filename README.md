# Headcounter
// description
Accurate, de-duplicated guest headcounts from venue CCTV, for caterers at
weddings and events.

* **Live count** of people inside, plus the number of **unique guests** (the
  number that matters for catering).
* **Everything from the website**: create an event (name + host), add its
  cameras (name, RTSP link, role ENTRY / EXIT / MONITORING), drag the
  counting line across the doorway, press **Start event**. No Notepad, no
  config files.
* **One real person = one guest ID** (`GUEST_001`, `GUEST_002`, ...) for the whole
  event, recognised by body and clothing appearance (no face recognition,
  no names), so nobody is counted twice: not when they stand in view for an
  hour, walk past again, show up on another camera, or leave and come back.
* **One folder per guest** (`People/GUEST_001/photos/`), with up to 5 photos per
  camera of only that person, plus `metadata.json`. Browse them on the **People** page.
* **Unsure? Not counted.** A match the system isn't sure about goes to a
  review queue instead of changing the count.
* **Survives power cuts**: IDs, counts and photos resume where they stopped.
* **Keeps photos for 21 days** (configurable), then deletes them.
* **Live CCTV monitoring**: every camera's live video with person boxes
  (`PERSON #104 | 96%`), ONLINE/OFFLINE status, FPS, and a live activity
  feed; add, test and edit cameras from the dashboard.
* Runs on **Windows 10/11** or **Ubuntu**, no Docker needed. Docker is optional.

**New here? Follow [TESTING.md](TESTING.md)**: install, connect a camera, and test with a phone video.

---

## How it works

```
 CCTV cameras (RTSP)          recorded videos (testing)
        │                               │
        ▼                               ▼
 ┌─────────────────────────────────────────────┐
 │ ingest.py   one thread per camera,          │
 │             auto-reconnect, newest frame    │
 └─────────────────────────────────────────────┘
        │
        ▼
 ┌─────────────────────────────────────────────┐
 │ models.py   YOLO11 person detection         │
 │             ByteTrack (follows each person  │
 │             within one camera)              │
 │             OSNet body/clothing re-ID       │
 │             (colour fallback), no faces     │
 └─────────────────────────────────────────────┘
        │
        ▼
 ┌─────────────────────────────────────────────┐
 │ identity.py match against known guests  ──► │ unique ID per person
 │ counting.py entry/exit line crossings ──► │ inside now
 │ photos.py   best crop per person/camera ──► │ events/<event>/People/<ID>/
 └─────────────────────────────────────────────┘
        │                         │
        ▼                         ▼
   PostgreSQL                 Redis (optional, live numbers)
   (source of truth)                │
        │                           ▼
        └──────────────► api.py dashboard  http://<machine>:8000
                                    ▲
   processor's private link         │  live boxes, events, camera health
   (127.0.0.1:8001, token) ─────────┘  + MJPEG video of the analysed frames
```

### Events

Each wedding or function is an **event**. On the **Events** page, **Create
Event** opens two short steps:

1. **Event Details**: name, who it's hosted by, start and end date and time,
   and the type (Wedding, Engagement, Pre-wedding, Baby Shoot, Birthday Party,
   Communion, Anniversary, Corporate Event, or Other with your own words).
2. **Event Photo** (optional): drag a JPG, PNG or WEBP photo in (up to
   `COVER_MAX_MB`, 15 MB by default) and drag it to frame the card, or press
   **Skip for Now**.

Step 1 also asks for the **Banquet Name**: a searchable list of the active
banquets from Banquet Setup (with none yet, it says "No banquets have been
created yet." and links there). No event can be created without a banquet.

Nothing is saved until **Create Event**; Back and closing the window keep
what you typed. The event gets a permanent **Event ID** such as
`sharma-wedding-3f9a`, a database row, a copy of the enabled cameras of
its banquet, and its own folder `data/events/<Event ID>/` (`People/` for guest
photos, `Cover/` for the event photo, kept apart). A double click or a retried
request never creates two events (each form sends a request id; the database
has a unique index on it).

The Events page shows a card per event (photo or a drawing for its type,
banquet, status, dates, unique guests, entries, cameras online while live;
several events can be live at once), grouped Today, Upcoming,
Yesterday, then by date, with search and type, status and date filters. All
dates and times use the venue time zone, `VENUE_TIMEZONE` (default
`Asia/Kolkata`), whatever the browser's clock says.

**Scheduling.** Events start and end by themselves. The dashboard runs a
small scheduler (every `SCHEDULER_INTERVAL_SECONDS`, 5 s) that sets an event
running at its start time and stops it at its end time, exactly like the
Start/End buttons; the camera processor then follows as before. Statuses:
Scheduled → Starting → Live → Ending → Completed (or Error if the camera
processor hasn't picked the event up within 2 minutes). The schedule lives in
PostgreSQL, so it survives restarts and power cuts:

* After a restart, an event whose start time has passed and whose end time
  hasn't is started then; one that is already running carries on.
* An event whose **whole** time passed while the computer was off is marked
  **Missed** and is not started late. You can still press Start Event Now.
* Events in **different banquets** can run at the same time; each starts and
  ends on its own schedule, and one ending never stops another. Two events in
  the **same banquet** can't overlap (refused when you save). If an event's
  cameras are still used by another live event at its start time (started by
  hand), the scheduled one waits instead of stopping it.
* **Start Event Now** and **End Event Now** always work. Starting an event
  early keeps its scheduled end; starting it after its end time means it runs
  until you end it.
* Several dashboards or a double start never start an event twice (a
  PostgreSQL advisory lock plus conditional updates). Every change is in the
  event's **Activity → Start and end history** and the dashboard log.

**Deleting an event** (card menu or Event Settings) asks you to type its
name. A live event is ended first; the dashboard waits for the camera
processor's final save, then removes the database rows in one transaction and
the event's folder. Files Windows still has open are removed shortly after
by the scheduler. Banquet Setup and other events are never touched.

* Upgrading from an older version: cameras from `config/cameras.yaml` are
  moved into the database once, under the `EVENT_SLUG` event from `.env`
  (which is started if nothing is running), and the file is renamed
  `cameras.yaml.imported`. Old `000001` guest IDs and folders become
  `GUEST_001`.

### Live camera monitoring

The dashboard has two levels (design notes: [docs/design-system.md](docs/design-system.md)):

* The main menu: **Events** (every event, today's first, with unique guests,
  entries and cameras online), **Banquet Setup** (the venue's banquet halls
  and their cameras, set up once) and **Settings** (appearance, privacy, this computer).
* Inside an event: **Overview** (unique guests, inside now, confirmed
  entries and exits, then what was *not* counted, zone observations and raw
  detections, guests per zone, live activity, camera status, peak arrival),
  **Live cameras**, **People** (this event's guests only, and its review
  queue), **Activity** and **Event settings** (details, this event's own
  copy of the cameras, consent notice, photo retention, export).

Banquet Setup: add each banquet hall once (**+ Add Banquet**, a name such as
Grand Ballroom; it gets a permanent Banquet ID like `grand-ballroom-3f9a`),
then open it and add its cameras once (name, zone, RTSP link, role, counting
line) and test them. One camera belongs to one banquet: the same camera link
in a second banquet is refused. Every new event copies the *enabled* cameras
of its banquet into its own rows. Editing or removing a banquet camera never
changes an event that already exists or is running; an event can change its
own copy (for example a different zone name or line) in Event settings, and
**Reset** copies it from the banquet again. A banquet can be renamed, made
inactive (new events can't choose it) or deleted (type its name): deleting is
refused while a live or scheduled event uses it (those events are listed),
and past events keep all their records and the banquet's name.

Upgrading from a version without banquets: nothing is guessed. Existing
events keep their cameras and records and show "No banquet"; the cameras of
the old Camera Setup are listed on Banquet Setup as "not in a banquet yet"
until you move each into its banquet.

**Several events at once.** Each live event has its own camera workers,
counting, guest IDs (`GUEST_001` in every event), people, photos, activity
and live page; switching between events in the browser never stops any of
them. The camera processor shares one detection model between events but
nothing else, and never opens the same physical camera twice: an event that
would need a camera another live event is using shows it as *In use* (and
Start Event Now asks before ending the other event). If the computer can't
keep up with all live cameras, the event's Live Cameras page and card show a
warning (end an event, disable a camera or lower `DETECTION_FPS`).

* **Live cameras** shows every camera of the event in a grid (or one at a time, or full
  screen) with its live video, status (ONLINE / CONNECTING / OFFLINE /
  DISABLED), FPS, people in view, and an overlay box per person.
* Cameras are added (**Add camera**), tested, edited, switched on/off and
  removed there, per event. They are saved in PostgreSQL (table `cameras`);
  the processor picks up changes within 2 seconds, without a restart. Each
  camera has a name, an RTSP link, a **role**, and can have processing or AI
  switched off, its own AI frames per second, a counting line and zones.
* Roles (one per camera):
  * **ENTRY**: counts confirmed guests crossing the line from OUTSIDE to
    INSIDE. Crossings the other way are logged and ignored.
  * **EXIT**: counts confirmed guests crossing from INSIDE to OUTSIDE.
  * **MONITORING** (hall, buffet, stage): recognises guests and records
    zones, never counts entries or exits.
  If one door is used both ways, either give it two cameras (ENTRY and
  EXIT) or accept that exits through it are not counted.
* The line tool shows the camera's real picture (from **Test connection**):
  drag the two round ends across the doorway, **Swap inside / outside** if
  needed, and save. Coordinates are stored as fractions of the picture
  (0–1), so they work at any resolution. The line is drawn on the live
  video too.
* A camera shows **ONLINE** only after the processor has received frames
  from it. Before the event starts it shows **EVENT STOPPED**.
* Camera passwords never leave the Headcounter computer: the browser only
  ever sees `user:****@`, and errors and logs are scrubbed.
* Video: the processor streams the exact frames it analysed (as MJPEG, only
  while someone is watching) through the dashboard, behind the dashboard
  login. Box positions are sent separately over a WebSocket, as fractions of
  the frame, so they line up with the picture at any size.
* A camera that drops out is retried automatically (1, 2, 4 ... 30 s) and
  never stops the other cameras or the dashboard.

Different numbers, never mixed up:

* **Unique Guests**: confirmed people (one per folder). The catering number.
* **Currently Inside**: confirmed guests whose last confirmed move was in
  (or who were seen on an inside camera since).
* **Unresolved observations**: seen but not counted: crossings by people
  who were never confirmed, plus uncertain matches waiting for review.
* **Entries / Exits**: confirmed crossings of an ENTRY / EXIT line by a confirmed
  guest. One guest can enter several times; that is still one guest.
* **Raw detections** (technical): person boxes found in frames. Every
  frame counts, so this is never a number of people.
* **Camera track** (`PERSON #104`): one person followed by ByteTrack in one
  camera's view. Local to that camera and never used as a guest ID.

### Do I need to train a model?

No. Everything uses pretrained models:

| Job | Model | Training needed |
|---|---|---|
| Find people in a frame | **YOLO11** (Ultralytics, COCO "person" class) | No |
| Follow a person within a camera | **ByteTrack** | No (not a learned model) |
| Recognise the same person again (body and clothing) | **OSNet** person re-ID (MSMT17 weights) | No |

OSNet is built in (`headcounter/osnet.py`, PyTorch): only its weights file
is needed, in the `models` folder (any `osnet*.pth` file there is found, e.g.
the long file name from the torchreid model zoo; MSMT17 `osnet_x1_0` is
preferred). The startup log says which matcher is running.
No face recognition is used. Without the OSNet weights, a colour-histogram
match of head, upper body and lower body is used instead; it works, but it
is noticeably less accurate (people in similar colours are more often sent
to review), so install OSNet and its weights for real events.

Fine-tuning YOLO on footage from your own venues is optional later if you see
missed detections (very crowded halls, unusual camera angles, low light).

### How duplicates are avoided

1. **A camera track is not a person.** A new track must last at least
   `MIN_TRACK_FRAMES` frames and `MIN_TRACK_SECONDS` seconds and give
   `MIN_TRACK_SAMPLES` clean appearance samples before anything is decided.
   A sample is taken only from a clean view of one whole person: tall enough
   for the camera's resolution (`REID_MIN_HEIGHT_PX`, automatic by default),
   shaped like one person, a confident detection, not overlapped by anyone,
   not cut off at the left, right or top of the picture, and not blurred. Brief false detections never become
   guests.
2. The decision uses the average of up to 12 samples, never one frame.
3. That average is compared with every known guest:
   * similarity ≥ `REID_MATCH_THRESHOLD`: the same guest (same ID, same folder);
   * below `REID_NEW_THRESHOLD`: a new guest (next number), **but only for
     someone who has just walked in across an ENTRY camera's line**. On the
     ENTRY camera nothing is decided until the person crosses the line
     inwards, and guests who are already inside (when an EXIT camera counts
     people out) are left out of that comparison: the person walking in
     can't be one of them. On HALL, BUFFET and EXIT cameras someone who
     matches nobody is **unmatched**: not counted, no new guest, sent to the
     review queue. (An event with no ENTRY camera keeps the old rule: any
     camera may confirm a new guest.)
   * in between, or two guests almost equally close: **uncertain**. Not
     counted, not given a folder, and put in the **review queue** on the
     People page with its photo and the closest guest.
4. People visible in the same camera at the same time can never be the same
   guest, even in matching outfits.
5. When ByteTrack gives one person a new number mid-walk (same camera, same
   spot, within 3 s), the person continues.
6. **Same colours on every camera**: each camera's colour cast and
   brightness (warm hall lights, daylight at the door, a camera that runs
   blue or dark) are measured from its whole picture, averaged over time,
   and person crops are corrected before they are compared. Saved photos are
   not changed. `COLOUR_CORRECTION=off` switches it off.
7. **Venue layout and walking time**: a guest who left one camera's view a
   short while ago (`TRANSITION_SECONDS`, default 180) and is not in view
   anywhere now is "in transit". When someone appears on another camera,
   these guests are looked at first: the closest one is accepted below
   `REID_MATCH_THRESHOLD` (down to 40% of the way to `REID_NEW_THRESHOLD`,
   e.g. 0.716 for 0.78 / 0.62) if it is clearly closer than every other
   guest, in transit or not (`appearance+transition`). Camera roles give
   the layout: after an EXIT camera, the next camera a guest can appear on
   is an ENTRY camera. Someone walking in through the ENTRY door is never
   matched this way (nor by rule 5). The same look after a long gap, a lookalike further
   below, or two guests in transit who both fit still go to review.
8. **Many views per guest**: each guest keeps up to 8 distinct appearance
   views from every camera (48 in total), so a guest first seen for a long
   time at the entrance still has room for views from the hall and buffet.
9. Two cameras seeing a new person at once: the second waits for the first
   decision and matches it, so one ID and one folder.
10. Duplicate boxes on one person (overlap ≥ 70%) count once.
11. Numbers come from a locked counter row in PostgreSQL, with a unique
   (event, number) constraint, so two cameras can never get the same number.

The thresholds default per matcher (OSNet 0.70 / 0.55, colour 0.84 / 0.72);
set `REID_MATCH_THRESHOLD` / `REID_NEW_THRESHOLD` in `.env` to override.
Higher means stricter: fewer wrong merges, more reviews.

### Entries and exits

* An ENTRY or EXIT camera has a line; crossing it counts only after the person's feet
  are clearly on the other side for `CROSSING_CONFIRM_FRAMES` frames in a
  row. Jitter near the line, or a box jumping when legs are hidden, does
  not count.
* Every crossing goes into the attendance ledger (`crossings`) with a
  unique key (session, camera, track, direction, time), so the same crossing
  is never written twice, even after a retry.
* Crossings belong to the **guest**, not the track: a guest repeating
  their last move (in again with no out in between) within
  `CROSSING_DEBOUNCE_SECONDS` is the same walk seen twice and is ignored.
* A crossing by a track that isn't confirmed yet waits. If the track is
  confirmed it is counted; if not (or it is uncertain) it is saved as
  *unresolved* and not counted. Accepting a review counts it then.
* Appearing on a camera is not an entry. Being seen on an inside camera
  marks a guest as inside, but adds no entry.

### People folders

```
data/events/<Event ID>/People/GUEST_001/photos/G-0001_ENTRY_01.jpg
                                              /G-0001_ENTRY_02.jpg  G-0001_HALL_01.jpg ...
                                       /metadata.json
                     /People/GUEST_002/...
                          /Review/review_<n>.jpg   (uncertain, waiting for review)
```

* A folder is created only when a person is confirmed. Guests are shown as
  codes like `G-0001` (the database keeps `GUEST_001`); codes start again at
  G-0001 in every event.
* Up to `PHOTOS_PER_CAMERA` (default 3) photos per zone (the camera's zone
  name, e.g. ENTRY, HALL, BUFFET), each a crop of only that person (sharp,
  large, not overlapped, not cut off), from moments at least
  `PHOTO_MIN_GAP_SECONDS` (default 2) apart; the best crop of each moment is
  kept. The People page labels them GUEST ENTERED, GUEST ENTERED HALL,
  GUEST ENTERED BUFFET, GUEST AT EXIT.
* Photos are saved by a background worker with a bounded queue, never in
  the camera loop: if the disk is slow, photos are skipped, cameras keep
  running. A saved photo is never overwritten; numbering continues after a
  restart.
* `metadata.json` holds the ID, event, first/last detected, cameras, status
  (Inside/Exited/Unknown), entries and exits, the entry/exit history, and
  for each photo its camera, time saved, quality score and size. PostgreSQL is the source of
  truth; the file is a copy next to the photos.
* Merging two guests or deleting one on the People page updates the
  database and the folders together. Numbers are never reused.
* `EVENTS_ROOT` sets the folder (default: `events` next to `PHOTO_ROOT`).
  Photos from older versions are moved into this layout automatically.

---

## Hardware

* A PC with a graphics card. Rough guide (estimates, check with your own
  cameras):
  * **NVIDIA** (fastest, `DEVICE=cuda:0`): RTX 3060 12 GB handles about 4–6
    cameras at ~10 fps; RTX 4070/4080 for 8–16 cameras.
  * **AMD Radeon / Intel Arc on Windows** (`DEVICE=directml`): the models run
    through DirectML. An older card such as the **RX 570** suits about 2–4
    cameras with the small `yolo11n` model; newer RX 6000/7000 cards handle
    more.
  * CPU only (`DEVICE=cpu`): fine for testing with a video, too slow for
    several live cameras.
* Windows 10/11, or Ubuntu 22.04/24.04.
* A **UPS** powering the PC, the PoE switch for the cameras, and the router.
  Even 10–15 minutes of backup covers most cuts and lets the machine shut
  down cleanly in a long one.
* SSD storage: budget roughly 50–100 KB per photo × guests × cameras. 1,000
  guests × 4 cameras ≈ 400 MB per event.

---

## Install on Windows

1. Update the graphics driver (NVIDIA from nvidia.com, AMD from amd.com:
   "AMD Software: Adrenalin Edition").
2. Put the code in `C:\headcounter` (Code → Download ZIP on GitHub, or `git clone`).
3. Double-click **`setup-windows.cmd`**. It asks which graphics card to use
   (NVIDIA, AMD/Intel, or CPU only, with yours detected as the default), installs Python 3.11 and
   PostgreSQL 16 (via winget), the Python packages and AI models, creates
   the database and `.env`, and registers scheduled tasks that start the
   app at boot and restart it if it stops. The dashboard login is `admin` / `admin`.
4. In a command window in that folder, use the `hc` commands:
   `hc check-camera "rtsp://..."`, `hc start`, `hc logs`, `hc stop`, `hc help`.
5. Dashboard: http://localhost:8000

Logs are in `data\logs`, photos in `data\photos`, backups in `data\backups`.
Redis isn't used on Windows: the dashboard reads the live numbers from
PostgreSQL (updated every few seconds).

## Install on Ubuntu (without Docker)

1. **Install the NVIDIA driver** (skip on CPU-only test machines):
   ```bash
   sudo ubuntu-drivers install
   sudo reboot
   nvidia-smi          # should list your GPU
   ```
2. **Get the code and run the setup script:**
   ```bash
   git clone https://github.com/niyolalmeida/headcounter.git
   cd headcounter
   sudo bash scripts/setup_ubuntu.sh
   ```
   This installs PostgreSQL 16, Redis, Python packages and the
   pretrained models, creates the database, copies the app to
   `/opt/headcounter`, and installs services that start at boot. The
   dashboard login is `admin` / `admin` (saved in `/opt/headcounter/.env`).
3. **Download the OSNet outfit weights** (one time; the torchreid package is not needed). Open the
   [torchreid model zoo](https://kaiyangzhou.github.io/deep-person-reid/MODEL_ZOO),
   under "Same-domain ReID" / MSMT17 download **osnet_x1_0**, and save it as
   `/opt/headcounter/models/osnet_x1_0_msmt17.pth`. Without it, a simpler
   colour-based outfit match is used.
4. **For each event**, open the dashboard, click **All events** →
   **Create new event**, enter the name and host, then **Add camera**
   for each camera (name, RTSP link, role, **Test connection**, drag the line
   for ENTRY/EXIT, Save) and press **Start event**. Nothing to edit in
   `.env` and no restart.
5. Open the dashboard: `http://<machine-ip>:8000` and sign in on the login
   page (`admin` / `admin`). The first start stores that password as a hash;
   later sign-ins use the database, not the file. An existing `.env` password
   is left as it is. To set the password back to `admin`, run
   `sudo -u headcounter /opt/headcounter/.venv/bin/python -m headcounter.admin reset-password --default --env /opt/headcounter/.env`
   (updates the login and `.env`) and restart both services so the camera
   processor's private link matches.

Useful commands:

```bash
journalctl -u headcounter-processor -f      # live logs
sudo systemctl status headcounter-processor
sudo systemctl stop headcounter-processor   # stop counting after the event
```

### Running from a terminal (development)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install torch torchvision          # pick the right command at pytorch.org
pip install -r requirements-ml.txt
cp .env.example .env                   # then edit: localhost for DB/Redis, DEVICE
set -a; source .env; set +a
python -m headcounter.pipeline          # follows the event started on the website
uvicorn headcounter.api:app --port 8000
```

---

## Testing with recorded video

**Step-by-step guide, including a quick test with a phone video: [TESTING.md](TESTING.md).**

Before a real event, replay footage from a past wedding:

1. Put the videos in `videos/`, e.g. `videos/entrance.mp4` and `videos/hall.mp4`.
2. Edit `config/cameras.replay.yaml` to match (it processes every frame;
   set `realtime: true` to replay at recorded speed like a live camera).
3. Run without touching the database, saving photos only:
   ```bash
   EVENT_SLUG=replay-test PHOTO_ROOT=data/photos \
     python -m headcounter.pipeline --cameras config/cameras.replay.yaml --dry-run
   ```
   Or without `--dry-run` to see results in the dashboard.
4. Compare the final "unique guests" in the log with a manual count of the
   same footage, look through `data/photos/replay-test/` for people split
   across two IDs or two people sharing one, and adjust the thresholds.

**Cross-camera re-ID test** (one person walks ENTRY -> HALL -> BUFFET -> EXIT,
PASS/FAIL report per step): `hc reid-test` on Windows, or
`python -m headcounter.reid_test [--event SLUG] [--steps "Entrance,Hall,Buffet,Exit"] [--record]`
on live cameras, or `--videos entry=a.mp4 hall=b.mp4 buffet=c.mp4 exit=d.mp4`
on recorded clips. See TESTING.md, section 8.

Unit tests (no GPU needed):

```bash
pip install -r requirements-dev.txt
pytest
# Database tests too, against a throwaway database:
HEADCOUNTER_TEST_DATABASE_URL=postgresql://user:pw@localhost/testdb pytest
```

`tests/test_acceptance.py` follows the specification's acceptance groups
(events, cameras, entry/exit, identity, folders, reliability). The website
journey is checked in a real browser by `tests/frontend/journey_check.js`
(see TESTING.md).

---

## Photos

See "People folders" above for the layout. In short:

* One folder per confirmed guest, containing only that guest.
* Up to 3 photos per zone (`photos/G-0001_ENTRY_01.jpg`, `_02.jpg` ...),
  from separate moments a few seconds apart.
* Crops where another person overlaps the guest are skipped, so photos never
  show two people.
* Each event's People page shows only that event's guests: search by code,
  filter by zone, sort by entry or last seen. A guest's page groups the
  photos by zone with times, the zone history and the visit timeline, and
  can download the photos. **Delete profile** (type the code to confirm)
  removes a guest's photos and appearance data for a privacy request, and
  keeps entry/exit totals. **Event settings → Export** downloads a guest
  list, all crossings, the cameras and the photos (no paths, no passwords). To pack an
  event for upload elsewhere: `python -m headcounter.fotoowl zip --event <slug>`.

---

## Database

Plain PostgreSQL, no extensions. Body-appearance vectors are stored as
`REAL[]` and matched in memory (fast enough for thousands of guests). Schema: [`db/init/001_schema.sql`](db/init/001_schema.sql).

| Table | What it holds |
|---|---|
| `events` | One row per wedding/function: Event ID, name, host, status (setup/running/stopped), the last guest number issued |
| `cameras` | Each event's cameras: name, RTSP link (never sent to the browser), role, line, inside side, zones, on/off |
| `persons` | One row per confirmed guest: ID (`GUEST_001`), number (unique per event), first/last seen, status, entries/exits, merged duplicates |
| `embeddings` | Body-appearance vectors used for re-identification (which matcher made them is recorded) |
| `camera_tracks` | Every camera track (ByteTrack number on one camera) and the guest it was linked to, or uncertain/unconfirmed |
| `identity_matches` | Every identity decision (matched/new/uncertain, similarity), and the review queue (`status = 'pending'`) |
| `sightings` | Where/when each guest was seen, with zone (e.g. `buffet`) |
| `photos` | Best photo per guest per camera, with quality score |
| `crossings` | Attendance ledger: every in/out crossing at an ENTRY/EXIT line: confirmed, ignored (debounce) or unresolved (not counted), with a unique key against duplicates |
| `counts` | Count snapshots every few seconds (charts and crash recovery) |
| `detection_events` | Activity feed history: tracks, guest matches, zones, camera connects/disconnects |

Example: how many different guests went to the buffet?

```sql
SELECT count(DISTINCT person_id) FROM sightings s JOIN events e ON e.id = s.event_id
WHERE e.slug = 'sharma-wedding-2026-12-05' AND zone = 'buffet';
```

---

## Keeping photos for 2–3 weeks

`RETENTION_DAYS=21` in `.env` (change to 14–30 as you like). Every night at
03:30 a scheduled job (`Headcounter-nightly` task on Windows, `headcounter-retention.timer` on Ubuntu) deletes guests not seen for that long:
their People folders, appearance vectors, sightings, photo records and old review items. If
the machine was off at 03:30 it runs when it's back on.

Preview without deleting: `python -m headcounter.retention --dry-run`.

---

## Power cuts and fault tolerance

| Risk | What protects you |
|---|---|
| Power cut | UPS on PC + PoE switch + router (hardware, strongly recommended) |
| Machine restarts | Windows: PostgreSQL is a Windows service and Task Scheduler starts the processor and dashboard at boot. Ubuntu: systemd does the same |
| A service crashes | It's restarted within seconds (a restart loop in `scripts/windows/run.ps1`, or systemd `Restart=always`) |
| Camera drops / reboots | Each camera reconnects on its own with backoff; other cameras keep working |
| Losing guest IDs | Every new guest and their appearance vectors are committed to PostgreSQL immediately; on restart all known guests are reloaded, so returning guests keep their IDs and numbering continues (`GUEST_143` → `GUEST_144`). IDs are never regenerated or reused |
| Losing the count | Every crossing is a committed database row; on restart the in/out totals are rebuilt from them. Snapshots every `CHECKPOINT_SECONDS` (5 s) also go to the `counts` table |
| Half-written photos | Photos are written to a temp file, flushed to disk, then renamed in one step |
| Redis lost | Redis is optional and only a cache; the dashboard falls back to PostgreSQL |
| Disk failure / theft | Nightly `pg_dump` (`data\backups` on Windows, `/var/backups/headcounter` on Ubuntu), kept 7 days. Copy it to an external drive or cloud too |
| Footage during the outage | If cameras record to SD card or an NVR, export that footage afterwards and replay it (see "Testing with recorded video") to fill the gap |

Also worth doing in the BIOS: set **"Restore on AC power loss" = Power On**,
so the PC boots by itself when power returns.

### Backup and restore

* **Back up now**: `hc backup` (Windows) or `python scripts/backup.py`. It
  writes a `pg_dump` file to `data\backups` (Windows) or `BACKUP_DIR`. The
  nightly job does the same and keeps `BACKUP_KEEP_DAYS` (7) days.
* **Also copy** the `data\events` folder (People folders and photos) and
  `.env` to an external drive. The database holds the events, cameras
  (including RTSP passwords: keep backups private), guests and counts.
* **Restore** on the same or a new PC (stop the processor and dashboard first):
  ```
  pg_restore --clean --if-exists -d "<DATABASE_URL>" data/backups/<file>.dump
  ```
  then copy `data\events` back and start the services. Guest numbering
  continues from the restored database.
* Upgrades never delete data: the schema file only adds tables, columns
  and indexes (`IF NOT EXISTS`), and renames old IDs (`000001` →
  `GUEST_001`) in place.

---

## Foto Owl

We couldn't find a public Foto Owl API, so ask Foto Owl support whether they
offer API access or partner integrations for your account. Until then there
are three ways to connect, in `headcounter/fotoowl.py`:

1. **Export folder**: every new/improved photo is logged in
   `FOTOOWL_EXPORT_DIR/<event>/manifest.jsonl`, and
   `python -m headcounter.fotoowl zip` packs an event's photos for manual
   upload.
2. **Webhook**: set `FOTOOWL_WEBHOOK_URL` and each photo is POSTed as JSON,
   signed with HMAC-SHA256 (`X-Headcounter-Signature` header, secret
   `FOTOOWL_WEBHOOK_SECRET`). Works with Zapier/Make/n8n too.
3. **API**: once Foto Owl provides an API key and documentation, implement
   `FotoOwlClient.upload_photo()` and set `FOTOOWL_API_KEY`.

---

## Privacy and the law (India, DPDP Act 2023)

This system does not use face recognition and stores no names or contact
details: guests get anonymous, event-only numbers. Photo crops of people are
still personal data, so before using it:

* **Put up clear signage at every entrance** saying that CCTV is used for
  guest counting, who runs it, how long photos are
  kept, and who to contact to have their photos deleted.
* **Agree it with your client** (the host) in writing, and with the venue.
* **Store nothing extra**: the system keeps only photo crops and body-appearance
  vectors. No names, phone numbers or other details.
* **Limit access**: the dashboard and photos require a login. Change the
  generated password, don't expose port 8000 to the internet, and share
  photos only with people who need them.
* **Delete on time**: keep `RETENTION_DAYS` as short as you need. To delete
  one guest on request, open their folder on the People page and press
  **Delete** (removes their folder, vectors, sightings and photo records).
* **Children**: the DPDP Act has stricter rules for children's data. Get
  the host's consent covering children at the event.

This is not legal advice; check with a lawyer for your situation.

---

## Optional: Docker

If you'd rather use Docker later, `docker-compose.yml` runs the same
services (PostgreSQL, Redis, processor, dashboard, nightly cleanup/backup)
with `restart: always`. Needs the NVIDIA Container Toolkit for the GPU.
The dashboard reaches the processor's live video at `http://processor:8001`
inside the Docker network (not published to the host).

```bash
cp .env.example .env    # edit passwords
docker compose up -d --build
```

---

## Project layout

```
headcounter/
  config.py      settings (.env), camera roles and line checks, replay YAML
  event_registry.py  events: create (idempotent), list, start/stop, delete
  event_schedule.py  automatic start/end (scheduler thread in the dashboard)
  event_cover.py     event photo: checks, re-encoding, framing
  events_api.py  Events page API
  ingest.py      camera threads, reconnects, video replay
  models.py      YOLO11 + ByteTrack, OSNet body re-ID (pretrained), weights lookup
  osnet.py       OSNet network (plain PyTorch, adapted from torchreid, MIT)
  identity.py    unique IDs, duplicate avoidance, merges
  counting.py    line crossings (ENTRY/EXIT), per-guest debounce, zones
  photos.py      best photo per guest per camera
  storage.py     People folders on disk (atomic writes)
  people_api.py  People page and review queue API
  event_people_api.py  one event's overview, guests, profiles, photos, export
  banquets.py          banquet halls (Banquet Setup): create, rename, safe delete
  camera_setup.py      each banquet's permanent cameras; copies them into new events
  camera_setup_api.py  Banquet Setup API (banquets and their cameras)
  pipeline.py    main loop, camera workers, health, checkpoints
  camera_manager.py  add/edit/remove cameras (database; YAML for replays), link checks and masking
  events.py      live hub and activity events
  live_server.py processor's private live link (video + updates)
  cameras_api.py live cameras API, WebSocket, video proxy, logs, analytics
  admin.py       reset-password
  db.py          PostgreSQL storage
  live.py        live numbers in Redis
  api.py         dashboard + API  (static/index.html, app.js, app.css)
  retention.py   delete data after RETENTION_DAYS
  fotoowl.py     export, webhook, API stub
db/init/         database schema
deploy/systemd/  services and timers (Ubuntu)
scripts/windows/ Windows setup, hc commands, service runner
deploy/docker/   optional Dockerfile
scripts/         setup, backup, model download
tests/           unit tests; tests/frontend/ browser check (Playwright)
```
