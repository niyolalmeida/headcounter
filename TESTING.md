# How to test Headcounter

## Quick test with a phone video (no CCTV needed)

1. **Record a video** on your phone:
   - Phone held still (on a table or tripod), landscape, at head height or a
     bit higher, pointing at a doorway.
   - 3–4 people walk through the doorway **towards the phone**, one at a
     time, then two together. Then one person walks back out.
   - 30–60 seconds is enough. Write down what happened (e.g. "4 people in,
     1 out").
2. **Install** on the Ubuntu machine (one time, takes 15–30 minutes):
   ```bash
   git clone https://github.com/niyolalmeida/headcounter.git
   cd headcounter
   sudo bash scripts/setup_ubuntu.sh
   ```
   Write down the dashboard password it prints at the end.
3. **Copy the video** to the machine and rename it `entrance.mp4`:
   ```bash
   sudo cp ~/Downloads/your-video.mp4 /opt/headcounter/videos/entrance.mp4
   ```
4. **Name the test event** so its results are kept separate:
   ```bash
   sudo sed -i 's/^EVENT_SLUG=.*/EVENT_SLUG=phone-test/' /opt/headcounter/.env
   sudo systemctl stop headcounter-processor   # pause live cameras during the test
   sudo systemctl restart headcounter-dashboard
   ```
5. **Run the test:**
   ```bash
   cd /opt/headcounter
   sudo -u headcounter bash -c 'set -a; source .env; set +a; .venv/bin/python -m headcounter.pipeline --cameras config/cameras.replay.yaml'
   ```
   It prints a line each time someone enters or leaves, and finishes with
   `final: unique guests=… inside=… in=… out=…`. (The message about
   `hall.mp4` not being found is fine: that's the second camera slot.)
6. **Open the dashboard** in a browser on the same Wi-Fi:
   `http://<machine-ip>:8000` (find the IP with `hostname -I`). Log in as
   `admin` with the password from step 2. You'll see the counts and a card
   for each person with their photo.
7. **Look at the photos** directly:
   ```bash
   ls -R /var/lib/headcounter/photos/phone-test
   ```
   There's one folder per person (`P-0001`, `P-0002`, ...), each with one photo.
8. **Compare** with what you wrote down:
   - "unique guests" should equal the number of different people.
   - "in" and "out" should match the doorway crossings.
   - Each photo folder should show only one person, and no person should
     have two folders.

If the counts are off:
- **The same person got two IDs** → lower `FACE_MATCH_THRESHOLD` (e.g.
  0.42 → 0.38) or `OUTFIT_MATCH_THRESHOLD` (0.80 → 0.75) in
  `/opt/headcounter/.env`.
- **Two people got one ID** → raise them.
- **Entries not counted** → the counting line is at 60% of the picture
  height. Change `line:` in `config/cameras.replay.yaml` so it sits where
  people's feet cross the doorway (0.0 = top, 1.0 = bottom).

To run the test again from zero, use a new event name in step 4
(e.g. `phone-test-2`).

## Testing with recorded wedding footage

Same steps, using CCTV/NVR exports instead of a phone video:
- Entrance camera → `videos/entrance.mp4`, another camera → `videos/hall.mp4`.
- Count the guests by hand from the entrance video (or use the caterer's
  plate count) and compare with "unique guests".
- Try at least one busy stretch (a crowd arriving together) and one dim
  stretch (evening lighting); these are the hardest cases.

## Testing with one live camera

1. Check the link works (saves a picture called `camera_check.jpg`):
   ```bash
   cd /opt/headcounter
   .venv/bin/python scripts/check_camera.py "rtsp://USER:PASSWORD@CAMERA-IP:554/..."
   ```
2. Put the link in `/opt/headcounter/config/cameras.yaml` (`sudo nano` it).
   For a single camera, keep only one entry:
   ```yaml
   cameras:
     - id: entrance
       name: Entrance
       source: rtsp://USER:PASSWORD@CAMERA-IP:554/...
       role: gate
       line: [[0.0, 0.60], [1.0, 0.60]]
       in_side: right
   ```
   This file holds the camera password. It stays on your machine and is
   never added to git. Don't paste the link into chats.
3. Start it and watch the log:
   ```bash
   sudo systemctl restart headcounter-processor headcounter-dashboard
   journalctl -u headcounter-processor -f
   ```
   You should see `camera entrance connected`. Walk past the camera and
   you'll see `P-0001 IN at entrance`.
4. Dashboard: on the same machine open http://localhost:8000, from another
   device http://<machine-ip>:8000.

## Going live

1. Put the camera RTSP addresses in `/opt/headcounter/config/cameras.yaml`.
2. Set the event name: `EVENT_SLUG` and `EVENT_NAME` in `/opt/headcounter/.env`.
3. `sudo systemctl restart headcounter-processor headcounter-dashboard`
4. Watch it: `journalctl -u headcounter-processor -f`

**Power-cut test:** while it's counting, pull the plug (without a UPS) or
run `sudo reboot`. When it's back up, the dashboard should show the same
count, and people seen before get their old IDs.
