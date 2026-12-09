# How to test Headcounter

Windows steps first. Ubuntu steps are at the end.

## Windows

### 1. Install (one time, 20–40 minutes)

1. Download the code: on https://github.com/niyolalmeida/headcounter click
   **Code → Download ZIP**, and unzip it to `C:\headcounter`.
   (Or with Git: `git clone https://github.com/niyolalmeida/headcounter.git C:\headcounter`.)
2. Update the graphics driver first: AMD cards (e.g. RX 570) from amd.com
   ("AMD Software: Adrenalin Edition"), NVIDIA cards from nvidia.com.
3. Open `C:\headcounter` and double-click **`setup-windows.cmd`**. Click
   **Yes** when Windows asks for permission.
   It asks which graphics card to use: type **2** for AMD (RX 570) or **1**
   for NVIDIA. Your card is detected and suggested, so you can usually just
   press Enter.
   It installs Python, PostgreSQL and the AI models, and sets the app to
   start by itself when the PC boots. The dashboard login is **admin** /
   **admin** (also in `C:\headcounter\.env`).

### 2. Open a command window in the folder

In File Explorer, open `C:\headcounter`, click the address bar, type
`powershell` and press Enter. All the `hc ...` commands below are typed
there as `.\hc ...` (in the older black `cmd` window, just `hc ...`). If a
command opens a second, administrator window, read the result there.

Already installed an earlier version? Download the new ZIP, unzip it over
`C:\headcounter`, and double-click `setup-windows.cmd` again. It keeps your
settings, password, guests and photos, and installs what the new version needs.

### 3. Start Headcounter and open the dashboard

```
.\hc start
```

On the same PC open **http://localhost:8000**. From a phone on the same
Wi-Fi: `http://<PC-IP>:8000` (find the IP with `ipconfig`, the
"IPv4 Address" line). Login: `admin` / `admin`.
Lost the password? See "Forgot the dashboard password" below.

### 4. Create the event and connect your cameras

Everything is done on the website; you never edit a file.

1. Click **Banquet Setup** in the left menu, then **+ Add Banquet** and
   name the hall (e.g. `Grand Ballroom`). Open it and click **Add Camera**.
   You do this once per banquet; every event held there uses these cameras.
   (Upgraded from an older version? Your old Camera Setup cameras are listed
   on Banquet Setup as "not in a banquet yet": move each into its banquet.)
2. **Camera name**: e.g. `Main entrance`. **Zone**: e.g. `Entry`, `Hall`,
   `Buffet`, `Exit` (shown on guest photos: GUEST ENTERED HALL).
3. **Camera link (RTSP)**: paste your link, e.g.
   `rtsp://USER:PASSWORD@CAMERA-IP:554/Streaming/Channels/102`.
   For AMD cards like the RX 570 use the camera's *sub-stream* if it has
   one (`.../102` instead of `.../101` on Hikvision, `subtype=1` on Dahua):
   a smaller picture is plenty for counting and much lighter on the card.
4. Click **Test connection**. You should see
   `Connected: 1280×720, about 17 frames a second` and the camera's picture.
5. **Role** (pick one):
   - **ENTRY** for the door guests come in by. A yellow line appears on the
     picture: drag its two round ends across the doorway where people's
     feet cross. **INSIDE** (green) must be on the venue side; if not,
     click **Swap inside / outside**. Walking from OUTSIDE to INSIDE counts
     one entry.
   - **EXIT** for the way out (same line tool; INSIDE to OUTSIDE counts one exit).
   - **MONITORING** for the hall, buffet or stage: recognises guests,
     never counts entries or exits. To count visits to an area, click
     **Draw area**, click its corners, then **Finish area**.
6. Click **Save camera**. Add the other cameras the same way.
7. Click **Events**, then **Create event**: name (e.g. `Sharma Wedding`),
   host (e.g. `Sharma family`) and date. The event gets a permanent Event ID
   (e.g. `sharma-wedding-3f9a`) and copies the enabled cameras.
8. Click **Start event** at the top of the event. Within a few seconds each
   camera shows **Online** under **Live cameras** with video, the counting
   line and person boxes. **Stop event** at the end of the function. Only
   one event runs at a time; starting another asks before stopping the first.

The link and its password stay on this PC (in the database). The
dashboard only ever shows it as `USER:****@...`; when editing, leave the
`****` to keep the saved password. Don't paste the link into chats.

### 5. Check it works

Walk in front of the camera and check, on **Live cameras**:
- A box follows you. First it says `Confirming…` (about a second: one frame
  is never enough), then `G-0001 · new guest`: your anonymous **guest code**,
  recognised from body and clothing (no face recognition). The second line
  is the camera track number and how sure the AI is it's a person; leave
  and come back and the track changes but it says `G-0001 · recognised`.
- If it isn't sure, it says `Uncertain · not counted` and the case goes to
  **People → Needs review** (see 7).
- Under the video: people in view, guests seen on this camera, video fps
  and AI fps; below that the last frame time and any error.
- **Activity** lists new guests, recognised guests, photos captured,
  entries and exits, uncertain matches and camera connects/disconnects.
- Unplug the camera's network cable: within a few seconds it shows
  **OFFLINE** and "Camera disconnected". Plug it back in: it reconnects by
  itself and logs "Camera reconnected".
- **Grid / One camera** switch views, **Full screen** fills the screen,
  **Person boxes** hides the boxes. **Overview** shows unique guests (or
  total entries), inside now, entries and exits, guests per zone and the
  peak arrival time.

`.\hc logs` shows what the processor is doing (Ctrl+C stops watching).
If a camera stays OFFLINE, its error is shown under the video; use
**Edit → Test connection** to try the link again.

### 6. Forgot the dashboard password

In the PowerShell window in `C:\headcounter`:

```
.\hc reset-password
```

It prints a new password (user name `admin`), stores it for the login page, and restarts Headcounter.
Sign in at http://localhost:8000. To choose your own: `.\hc reset-password MyNewPassword`.
To put the password back to `admin`: `.\hc reset-password --default`.

### 7. People folders and the review queue

Open **People** in the sidebar. It works like a file manager: one folder per
confirmed guest (`GUEST_001`, `GUEST_002`, ...), with the total at the top.

- Search by ID (`GUEST_012`, or just `12`), sort by ID, first seen or last seen, switch grid/list.
- Open a folder: the photos (one per camera, only that person), first and
  last seen, cameras, status (Inside / Exited / Unknown), the entry/exit history and the files.
  **People** in the path at the top goes back.
- **Same person as…** if one guest got two folders (keeps the lower number);
  **Reject: not a real guest** if a folder isn't a real guest (click twice). Both update the
  count, the database and the folders on disk.
- **Review** lists uncertain matches (not counted). For each: **Same as
  GUEST_012**, **Same as another ID**, **New person**, or **Not a person**.

The same folders are on disk at
`C:\headcounter\data\events\<Event ID>\People\GUEST_001\` with
`photos\G-0001_ENTRY_01.jpg` (up to 3 per zone) and `metadata.json`. Unconfirmed detections
never get a folder.

### 8. Cross-camera test: one person on every camera

This checks that the same person seen by ENTRY, HALL, BUFFET and EXIT stays
**one guest**, that photos from every camera land in **his existing People
folder**, and that one entry and one exit are counted. It runs the real
detection and matching on your live cameras and writes a PASS/FAIL report.

1. Set up the cameras on the website as usual (ENTRY camera with its line,
   HALL and BUFFET as MONITORING, EXIT camera with its line).
2. In the PowerShell window in the headcounter folder:
   ```
   .\hc reid-test --steps "Entrance,Hall,Buffet,Exit" --record
   ```
   Use your own camera names, in walking order. Without `--steps` the order
   is ENTRY, then the MONITORING cameras as listed under Live cameras, then EXIT.
   Live counting is paused during the test and started again afterwards.
3. One person (only him in front of the cameras) follows what the window
   says: walk in through the entrance; walk into the hall and stay ~15
   seconds, moving around; the same at the buffet; walk out through the exit.
   Each step starts by itself as soon as the previous one is complete (or
   after 2 minutes).
4. The report opens in your browser: each step with ✓ or ✗, the guest ID,
   the similarity score, and the photos saved. Send Claude the text version,
   `data\reid_tests\<time>\report.txt` (no photos in it).

The test makes its own event ("Re-ID test …", listed as stopped under All
events), so real events are never touched. `--record` also saves what each
camera saw in `data\reid_tests\<time>\clips\`, so the same walk can be
replayed later without walking again:
```
.\hc reid-test --videos entry=data\reid_tests\<time>\clips\1_<id>.mp4 hall=... buffet=... exit=...
```

### 9. Is OSNet running? Two-camera replay check

1. `.\hc logs` right after `.\hc restart`. The first lines say which matcher runs:
   `unique-person matching: OSNet (C:\...\models\osnet_x1_0_msmt17.pth) | same guest >= 0.70 | new guest < 0.55 | ...`
   If it says `color` and `NOT OSNet`, the line before it gives the reason
   (usually: no weights file in the `models` folder). Any `osnet*.pth` file
   there is found; the torchreid package is not needed any more.
2. Every guest decision is in the log, with the score and the thresholds, e.g.
   `re-id hall track #4: MATCHED GUEST_001 | closest GUEST_001 similarity 0.839 | CROSS-CAMERA: closest guest last seen on entrance 17 s earlier, in transit | thresholds same >= 0.7, in transit >= 0.632, new < 0.55`.
   A `NEW` with a cross-camera note and a low score is the case to look at.
3. Two-camera replay: record ~20 seconds of one person on the entrance camera
   and then on the hall camera (or use the clips that `hc reid-test --record`
   saved), then:
   ```
   .\hc reid-test --videos entry=entrance.mp4 hall=hall.mp4
   ```
   PASS means the hall camera recognised the same guest (one guest, photos
   from both cameras in his folder). The report shows the similarity for each
   decision. For a second check, use a clip of a *different* person on the
   hall camera: that must FAIL at the hall step (new guest or review, never
   merged).

### Quick test with a phone video (no camera needed)

1. Record 30–60 seconds on your phone, held still in landscape, pointing
   at a doorway. Have 3–4 people walk through **towards the phone**, one at
   a time, then two together, then one walks back out. Note what happened
   (e.g. "4 in, 1 out").
2. Copy the video to `C:\headcounter\videos\entrance.mp4`.
3. Run:
   ```
   hc stop
   hc replay phone-test
   ```
   It prints each entry/exit and ends with
   `final: unique guests=… inside=… in=… out=…`.
   (A message saying `hall.mp4` was not found is fine.)
4. See the counts and People at **http://localhost:8000/?event=phone-test**
   (replays don't use Banquet Setup) and the folders in
   `C:\headcounter\data\events\phone-test\People\`.
5. Compare with your notes: unique guests = number of different people;
   in = doorway entries; one folder per person, one person per photo.
   The replay camera is an ENTRY camera, so the person walking back out is
   logged as "crossing ignored", not as an exit. To count exits too,
   uncomment the `entrance-exit` camera in `config\cameras.replay.yaml`.

Run again with a new name (`hc replay phone-test-2`) to start from zero.
Then `hc start` to go back to the live cameras.

### Other commands

```
hc status      is everything running?
hc restart     after changing settings in .env (cameras apply by themselves)
hc stop        stop counting
hc backup      back up the database now
hc reset-password   forgot the dashboard password
hc help        list all commands
```

## Is the graphics card being used?

`hc logs` shows `person detector running on DmlExecutionProvider` for AMD
(or the camera FPS on the dashboard is close to the camera's own). If it
says `CPUExecutionProvider`, update the AMD driver and run
`setup-windows.cmd` again.

## If the counts are off

Settings are in `.env` (open with Notepad; run `hc restart` after a change):
- **Same person got two folders** → merge them on the People page; if it
  keeps happening, lower `REID_MATCH_THRESHOLD` a little (OSNet default
  0.70 → 0.66; colour fallback 0.88 → 0.85).
- **Two people got one folder** → raise `REID_MATCH_THRESHOLD` and
  `REID_NEW_THRESHOLD` a little. More cases will go to review instead.
- **Too many reviews** → install OSNet and its weights (see README >
  Models); the colour fallback is much less sure about similar outfits.
- **Entries not counted** → in Banquet Setup (or the event's Event settings), **Edit** the entrance
  camera: check its role is **ENTRY**, drag the line ends to where people's
  feet cross the doorway, and check INSIDE is on the venue side
  (for the video test, edit the `line` in `cameras.replay.yaml`:
  0.0 = top of the picture, 1.0 = bottom).
- **Slow or choppy** → lower *AI frames per second* for that camera (Edit),
  or `DETECTION_FPS` in `.env` for all cameras.

## Testing with recorded wedding footage

Same as the phone test, using CCTV/NVR exports: the entrance camera's
video as `videos\entrance.mp4`, a second camera as `videos\hall.mp4`.
Count guests by hand from the entrance video (or use the caterer's plate
count) and compare with "unique guests". Include a busy arrival rush and an
evening (dim light) stretch; those are the hardest cases.

## Power-cut test

While it's counting, switch the PC off at the wall (no UPS), wait, switch
it on. Within a few minutes of Windows starting, the dashboard should show
the same count, and people seen before keep their old IDs. In the BIOS, set
"Restore on AC power loss" to "Power On" so the PC starts by itself.

## Ubuntu

```bash
git clone https://github.com/niyolalmeida/headcounter.git && cd headcounter
sudo bash scripts/setup_ubuntu.sh
cd /opt/headcounter
sudo systemctl start headcounter-processor
journalctl -u headcounter-processor -f # watch the log
```

Dashboard: http://localhost:8000. Create the event and add cameras on the
website as in Windows steps 4 and 5. People folders: `/var/lib/headcounter/events/`.

Forgot the dashboard password (this updates the login page and `.env`; restart so the camera processor's private link matches):

```bash
sudo -u headcounter /opt/headcounter/.venv/bin/python -m headcounter.admin reset-password --env /opt/headcounter/.env
sudo systemctl restart headcounter-processor headcounter-dashboard
```

Phone-video test: copy the video to `/opt/headcounter/videos/entrance.mp4`, then

```bash
sudo systemctl stop headcounter-processor
cd /opt/headcounter
sudo -u headcounter env EVENT_SLUG=phone-test .venv/bin/python -m headcounter.pipeline --cameras config/cameras.replay.yaml
```

and open http://localhost:8000/?event=phone-test.

## Automated checks (for developers)

```bash
pip install -r requirements-dev.txt && pytest
# With a throwaway PostgreSQL database (runs the database and acceptance tests too):
HEADCOUNTER_TEST_DATABASE_URL=postgresql://user:pw@localhost/testdb pytest

# Whole website journey in a browser (Node + Playwright), against a running
# dashboard AND processor and three camera links. It creates and STARTS a
# test event, which stops the running one: never run it during a function.
HC_PASSWORD=... HC_SOURCES="rtsp://u:p@cam1/...,rtsp://u:p@cam2/...,rtsp://u:p@cam3/..." \
  node tests/frontend/journey_check.js

# Browser check against a running install and a real camera (Node + Playwright):
HC_PASSWORD=... HC_SOURCE="rtsp://user:pass@ip:554/..." node tests/frontend/cameras_check.js
```

The journey check adds its cameras to the test event only (Banquet Setup is
not changed), starts it, and checks live video, counts, People, a guest's
zone photos, Activity and that no camera password reaches the browser.
(It still drives the older one-page Create Event form and needs updating to
the two-step wizard; `events_check.js` covers the wizard without cameras.)
The cameras check adds a "Camera check hall" banquet with a "Camera check"
camera, tests, edits, turns it off and on, and removes both again.

Without cameras, test streams can be served from recorded videos with
[MediaMTX](https://github.com/bluenviron/mediamtx) (an RTSP server) and
ffmpeg, with a user and password set in `mediamtx.yml`, e.g.

```bash
ffmpeg -re -stream_loop -1 -i videos/entrance.mp4 -an -c:v libx264 -preset ultrafast \
  -tune zerolatency -f rtsp rtsp://user:pass@127.0.0.1:8554/entrance
```
