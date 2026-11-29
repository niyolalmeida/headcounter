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
   start by itself when the PC boots. At the end it prints the **dashboard
   password**: write it down (it's also in `C:\headcounter\.env`).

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
"IPv4 Address" line). Login: `admin` and the password from step 1.
Lost the password? See "Forgot the dashboard password" below.

### 4. Connect your first CCTV camera

1. Click **Cameras** in the left menu. With no cameras it says
   "No cameras connected yet". If you see cameras called *hall* or
   *buffet*, those are old examples: click **Edit → Remove camera**
   (click twice) on each.
2. Click **+ Add camera**.
3. **Camera name**: e.g. `Main entrance`. **Location / zone**: e.g. `Gate 1`.
4. **Camera link (RTSP)**: paste your link, e.g.
   `rtsp://USER:PASSWORD@CAMERA-IP:554/Streaming/Channels/102`.
   For AMD cards like the RX 570 use the camera's *sub-stream* if it has
   one (`.../102` instead of `.../101` on Hikvision, `subtype=1` on Dahua):
   a smaller picture is plenty for counting and much lighter on the card.
5. Click **Test connection**. You should see
   `✓ Connected: 1280×720, about 17 frames per second` and a picture.
6. **Camera role**: *Entrance (also count in/out)* for the door camera.
   Click **Set entry line**, click two points across the doorway where
   people's feet cross, then click once on the **inside** (venue) side.
   For other cameras keep *Roaming*. To count visits to an area (e.g. the
   buffet), click **Draw zone**, click its corners, then **Finish zone**.
7. Click **Save**. Within a few seconds the camera shows **ONLINE**, live
   video, and the number of frames per second.

The link and its password stay on this PC (in `config\cameras.yaml`). The
dashboard only ever shows it as `USER:****@...`; when editing, leave the
`****` to keep the saved password. Don't paste the link into chats.

### 5. Check it works

Walk in front of the camera and check, on the Cameras page:
- A box follows you labelled `PERSON #12 | 91%`: the **camera track**
  number and how sure the AI is that it's a person. The number stays the
  same while you stay in view; leave and come back and you get a new one.
- First the second line says `confirming…` (about a second: one frame is
  never enough). Then it shows `GUEST 000001 · new guest`: your permanent,
  anonymous **guest ID**, recognised from body and clothing (no face
  recognition). Walk out and back in: the track number changes, but it
  says `GUEST 000001 · recognised`.
- If it isn't sure, it says `UNCERTAIN · not counted` and the case goes to
  the review queue on the **People** page (see 7).
- **Live activity** on the right lists, with time, camera and confidence:
  new person detected, new guest / recognised guest / uncertain (sent to
  review), entered zone, entry/exit confirmed or ignored, person left the view, camera connected.
- Under the video: **Detections** (boxes found, all frames), **Active
  tracks** (people in view now), **Guests seen** (different guest IDs on
  this camera), **Uncertain** (close calls waiting for review), AI fps.
- Unplug the camera's network cable: within a few seconds it shows
  **OFFLINE** and "Camera disconnected". Plug it back in: it reconnects by
  itself and logs "Camera reconnected".
- **Grid / Single** switch views, **Full screen** fills the screen,
  **AI boxes** hides the boxes. **Current Event** shows the guest count,
  **Detection Logs** keeps every event, **Analytics** shows totals.

`.\hc logs` shows what the processor is doing (Ctrl+C stops watching).
If a camera stays OFFLINE, its error is shown under the video; use
**Edit → Test connection** to try the link again.

### 6. Forgot the dashboard password

In the PowerShell window in `C:\headcounter`:

```
.\hc reset-password
```

It prints a new password (user name `admin`) and restarts Headcounter.
To choose your own: `.\hc reset-password MyNewPassword`.

### 7. People folders and the review queue

Open **People** in the sidebar. It works like a file manager: one folder per
confirmed guest (`000001`, `000002`, ...), with the total at the top.

- Search by number, sort by ID, first seen or last seen, switch grid/list.
- Open a folder: the photos (one per camera, only that person), first and
  last seen, cameras, status (Inside / Exited / Unknown) and entries.
  **People** in the path at the top goes back.
- **Merge into…** if one guest got two folders (keeps the lower number);
  **Delete** if a folder isn't a real guest (click twice). Both update the
  count, the database and the folders on disk.
- **Review** lists uncertain matches (not counted). For each: **Same as
  000012**, **Same as another ID**, **New person**, or **Not a person**.

The same folders are on disk at
`C:\headcounter\data\events\<event name>\People\000001\` with
`person_000001_<camera>.jpg` and `metadata.json`. Unconfirmed detections
never get a folder.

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
4. See it at **http://localhost:8000/?event=phone-test** and the folders in
   `C:\headcounter\data\events\phone-test\People\`.
5. Compare with your notes: unique guests = number of different people;
   in/out = doorway crossings; one folder per person, one person per photo.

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
- **Entries not counted** → on the Cameras page, **Edit** the entrance
  camera and **Set entry line** again where people's feet cross the doorway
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

Dashboard: http://localhost:8000. Add cameras on the **Cameras** page as in
Windows steps 4 and 5. Photos: `/var/lib/headcounter/photos/`.

Forgot the dashboard password:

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
# Browser check against a running install and a real camera (Node + Playwright):
HC_PASSWORD=... HC_SOURCE="rtsp://user:pass@ip:554/..." node tests/frontend/cameras_check.js
```

The browser check adds the camera through the page, then checks live
video, box alignment, stable track IDs, the WebSocket activity feed,
editing, and that the camera password never reaches the browser. Then it
removes the camera.
