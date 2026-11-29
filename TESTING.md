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

In File Explorer, open `C:\headcounter`, click the address bar, type `cmd`
and press Enter. All the `hc ...` commands below are typed there. (If a
command opens a second, administrator window, read the result there.)

### 3. Test your camera

```
hc check-camera "rtsp://USER:PASSWORD@CAMERA-IP:554/..."
```

`OK: 1920x1080, about 15 frames per second` means it works, and
`camera_check.jpg` in the folder shows what the camera sees.

Tip for AMD cards like the RX 570: if the camera has a "sub-stream"
(usually `.../102` instead of `.../101` on Hikvision, `subtype=1` on Dahua),
use it. A smaller picture is plenty for counting and much lighter on the card.

### 4. Add the camera

Open `C:\headcounter\config\cameras.yaml` with Notepad. For one camera,
replace everything with this and paste your link after `source:`:

```yaml
cameras:
  - id: entrance
    name: Entrance
    source: rtsp://USER:PASSWORD@CAMERA-IP:554/...
    role: gate
    line: [[0.0, 0.60], [1.0, 0.60]]
    in_side: right
```

This file holds the camera password. It stays on your PC and is never
uploaded to GitHub. Don't paste the link into chats.

The `line` is the invisible counting line, 60% of the way down the picture.
People walking down the picture across it (towards the camera) count as
entering, people walking up across it count as leaving.

### 5. Start counting

```
hc start
hc logs
```

The log should show `camera entrance connected`. Walk past the camera and
`P-0001 IN at entrance` appears. Press Ctrl+C to stop watching the log
(the app keeps running).

### 6. Open the dashboard

On the same PC: **http://localhost:8000**
From a phone on the same Wi-Fi: `http://<PC-IP>:8000` (find the IP with
`ipconfig`, the "IPv4 Address" line).
Login: `admin` and the password from step 1.

### 7. Find the photos

`C:\headcounter\data\photos\<event name>\` with one folder per person
(`P-0001`, `P-0002`, ...), each holding one photo per camera.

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
4. See it at **http://localhost:8000/?event=phone-test** and the photos in
   `C:\headcounter\data\photos\phone-test\`.
5. Compare with your notes: unique guests = number of different people;
   in/out = doorway crossings; one folder per person, one person per photo.

Run again with a new name (`hc replay phone-test-2`) to start from zero.

### Other commands

```
hc status      is everything running?
hc restart     after changing settings or cameras
hc stop        stop counting
hc backup      back up the database now
hc help        list all commands
```

## Is the graphics card being used?

`hc logs` shows `person detector running on DmlExecutionProvider` for AMD
(or the camera FPS on the dashboard is close to the camera's own). If it
says `CPUExecutionProvider`, update the AMD driver and run
`setup-windows.cmd` again.

## If the counts are off

Settings are in `.env` (open with Notepad; run `hc restart` after a change):
- **Same person got two IDs** → lower `FACE_MATCH_THRESHOLD` (0.42 → 0.38)
  or `OUTFIT_MATCH_THRESHOLD` (0.80 → 0.75).
- **Two people got one ID** → raise them.
- **Entries not counted** → move the `line` in `cameras.yaml` (or
  `cameras.replay.yaml` for the video test) so it sits where people's feet
  cross the doorway (0.0 = top of the picture, 1.0 = bottom).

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
.venv/bin/python scripts/check_camera.py "rtsp://..."
sudo nano config/cameras.yaml          # add the camera as in step 4
sudo systemctl restart headcounter-processor headcounter-dashboard
journalctl -u headcounter-processor -f # watch the log
```

Dashboard: http://localhost:8000. Photos: `/var/lib/headcounter/photos/`.

Phone-video test: copy the video to `/opt/headcounter/videos/entrance.mp4`, then

```bash
sudo systemctl stop headcounter-processor
cd /opt/headcounter
sudo -u headcounter env EVENT_SLUG=phone-test .venv/bin/python -m headcounter.pipeline --cameras config/cameras.replay.yaml
```

and open http://localhost:8000/?event=phone-test.
