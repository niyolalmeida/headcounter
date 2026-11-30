// End-to-end check of the Cameras page against a running Headcounter
// (dashboard + camera processor) and a REAL camera or network video stream.
//
//   HC_URL=http://localhost:8000 HC_PASSWORD=... \
//   HC_SOURCE="rtsp://user:pass@192.168.1.64:554/Streaming/Channels/102" \
//   node tests/frontend/cameras_check.js
//
// Needs Node and Playwright (npm i playwright). It starts with no cameras,
// adds one through the UI, checks live video, aligned person boxes, stable track
// IDs, WebSocket activity, editing, and removes the camera again.
// It also fails if the camera password ever reaches the browser.

const { chromium } = require("playwright");

const URL = process.env.HC_URL || "http://localhost:8000";
const USER = process.env.HC_USER || "admin";
const PASSWORD = process.env.HC_PASSWORD;
const SOURCE = process.env.HC_SOURCE;
const SHOTS = process.env.HC_SHOTS || ".";
if (!PASSWORD || !SOURCE) {
  console.error("Set HC_PASSWORD (dashboard) and HC_SOURCE (camera link).");
  process.exit(2);
}
const secret = (() => {
  const m = SOURCE.match(/^[a-z]+:\/\/[^:/@]+:([^@]+)@/i);
  return m ? m[1] : null;
})();

let failures = 0;
const check = (ok, what, extra = "") => {
  console.log(`${ok ? "PASS" : "FAIL"}  ${what}${extra ? `  (${extra})` : ""}`);
  if (!ok) failures++;
};

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ httpCredentials: { username: USER, password: PASSWORD }, viewport: { width: 1400, height: 900 } });
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  // Watch everything the browser receives for the camera password.
  let leaked = [];
  page.on("response", async (r) => {
    if (!secret || !r.url().includes("/api/") || r.url().includes("/stream")) return;
    try { if ((await r.text()).includes(secret)) leaked.push(r.url()); } catch {}
  });
  const wsMessages = { cameras: 0 };
  page.on("websocket", (ws) => {
    ws.on("framereceived", (f) => {
      if (ws.url().includes("/ws/cameras")) wsMessages.cameras++;
      if (secret && String(f.payload).includes(secret)) leaked.push(ws.url());
    });
  });

  // Cameras belong to an event: make a test event if there is none yet.
  await page.goto(`${URL}/#cameras`);
  const hasEvent = await page.evaluate(async () => (await (await fetch("/api/event-registry")).json()).events.length > 0);
  if (!hasEvent) {
    await page.evaluate(() => fetch("/api/event-registry", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: "Camera check", host: "Test", request_id: "cameras-check" }) }));
    await page.goto(`${URL}/#cameras`);
  }
  await page.waitForSelector("#page-cameras:not([hidden])");
  await page.waitForTimeout(1000);
  const initial = await page.evaluate(() => cam.configs.length);
  if (initial === 0) {
    check(await page.isVisible("text=No cameras connected yet"), "empty state shown when no camera is set up");
    await page.screenshot({ path: `${SHOTS}/1-empty.png` });
  } else {
    console.log(`note: ${initial} camera(s) already configured; skipping the empty-state check`);
  }

  // Add the camera through the dialog.
  await page.click("#add-camera");
  await page.fill("input[name=name]", "E2E test camera");
  await page.fill("input[name=location]", "Test gate");
  await page.fill("input[name=source]", SOURCE);
  await page.fill("input[name=detection_fps]", "5");
  await page.click("#test-btn");
  await page.waitForFunction(() => /✓|✗/.test(document.getElementById("test-result").textContent), null, { timeout: 30000 });
  const testText = await page.textContent("#test-result");
  check(testText.includes("✓ Connected"), "Test connection", testText.trim());
  await page.waitForTimeout(500);
  check(await page.evaluate(() => document.getElementById("zone-img").naturalWidth > 0), "test snapshot shown for drawing zones");
  await page.screenshot({ path: `${SHOTS}/2-add-dialog.png` });
  await page.click("#save-camera");
  await page.waitForFunction(() => cam.configs.some((c) => c.name === "E2E test camera"));
  const id = await page.evaluate(() => cam.configs.find((c) => c.name === "E2E test camera").id);
  const shownSource = await page.evaluate((i) => cam.configs.find((c) => c.id === i).source, id);
  check(!secret || (shownSource.includes("****") && !shownSource.includes(secret)), "camera link is masked in the browser", shownSource);

  // Live: ONLINE, real video, boxes.
  const t0 = Date.now();
  await page.waitForFunction((i) => (cam.live[i] || {}).status === "ONLINE", id, { timeout: 120000 });
  check(true, "camera status becomes ONLINE", `${((Date.now() - t0) / 1000).toFixed(1)} s`);
  await page.waitForFunction((i) => cam.tiles[i] && cam.tiles[i].img.naturalWidth > 0, id, { timeout: 30000 });
  check(true, "live video is displayed (MJPEG through the dashboard)");
  await page.waitForFunction((i) => cam.dets[i] && cam.dets[i].people.length > 0, id, { timeout: 60000 }).catch(() => {});
  const hasPeople = await page.evaluate((i) => !!(cam.dets[i] && cam.dets[i].people.length), id);
  check(hasPeople, "AI person detections arrive over the WebSocket");

  if (hasPeople) {
    // Box alignment: draw, then read the overlay's pixels exactly where the
    // box edge must be (from the frame size and where the picture is shown).
    const align = await page.evaluate((i) => {
      const t = cam.tiles[i]; const meta = cam.dets[i];
      meta.rx = Date.now() / 1000; drawOverlay(i);
      const r = t.canvas.getBoundingClientRect(); const dpr = window.devicePixelRatio || 1;
      const s = Math.min(r.width / meta.width, r.height / meta.height);
      const dw = meta.width * s, dh = meta.height * s, ox = (r.width - dw) / 2, oy = (r.height - dh) / 2;
      const ctx = t.canvas.getContext("2d");
      const out = [];
      for (const p of meta.people) {
        const [x1, y1, x2, y2] = p.box;
        const left = ox + x1 * dw, bottom = oy + y2 * dh, midY = oy + ((y1 + y2) / 2) * dh, midX = ox + ((x1 + x2) / 2) * dw;
        const px = (x, y) => ctx.getImageData(Math.round(x * dpr), Math.round(y * dpr), 1, 1).data[3];
        out.push({ edge: px(left, midY) > 0 && px(midX, bottom) > 0, inside: px(left + 12, midY) === 0 });
      }
      const ar = t.img.naturalWidth / t.img.naturalHeight, mar = meta.width / meta.height;
      return { out, sameAspect: Math.abs(ar - mar) < 0.01, video: [t.img.naturalWidth, t.img.naturalHeight], frame: [meta.width, meta.height] };
    }, id);
    check(align.sameAspect, "video picture and AI frame have the same shape", `video ${align.video} / frame ${align.frame}`);
    check(align.out.every((o) => o.edge && o.inside), "boxes are drawn exactly on the detected positions", JSON.stringify(align.out));

    // Track ID stability: sample for 6 seconds.
    const samples = await page.evaluate(async (i) => {
      const seen = []; let lastFrame = -1;
      for (let k = 0; k < 60; k++) {
        const m = cam.dets[i];
        if (m && m.frame !== lastFrame) { lastFrame = m.frame; seen.push({ f: m.frame, ids: m.people.map((p) => p.track_id).sort((a, b) => a - b), guests: m.people.map((p) => p.person_id) }); }
        await new Promise((r) => setTimeout(r, 100));
      }
      return seen;
    }, id);
    const allIds = new Set(samples.flatMap((s) => s.ids));
    const maxPeople = Math.max(...samples.map((s) => s.ids.length));
    let changes = 0;
    for (let k = 1; k < samples.length; k++) if (samples[k].ids.join() !== samples[k - 1].ids.join()) changes++;
    console.log(`      ${samples.length} analysed frames, track IDs seen: ${[...allIds].join(", ")}, ID-set changes: ${changes}`);
    check(samples.length >= 10, "metadata keeps updating", `${samples.length} frames in 6 s`);
    check(allIds.size <= maxPeople * 2, "track IDs stay stable between frames (no new ID every frame)", `${allIds.size} IDs for up to ${maxPeople} people`);
    await page.screenshot({ path: `${SHOTS}/3-live-grid.png` });
  }

  // Activity feed (WebSocket).
  const activity = await page.$$eval("#activity-list li", (lis) => lis.map((l) => l.textContent));
  check(activity.length > 0 && wsMessages.cameras > 0, "activity feed fills from the WebSocket", `${activity.length} items, ${wsMessages.cameras} messages`);
  check(activity.some((a) => /camera connected|New person detected/i.test(a)), "activity shows real connection/detection events");

  // Single view.
  await page.click("#view-single");
  await page.waitForTimeout(1500);
  const visibleTiles = await page.$$eval(".tile", (ts) => ts.filter((t) => !t.hidden).length);
  check(visibleTiles === 1, "single camera view");
  await page.screenshot({ path: `${SHOTS}/4-single.png` });
  await page.click("#view-grid");

  // Edit: the masked link comes back, AI off is saved.
  await page.click(`.tile[data-id="${id}"] .tile-foot >> text=Edit`);
  const editSource = await page.inputValue("input[name=source]");
  check(!secret || !editSource.includes(secret), "edit form never contains the camera password");
  await page.uncheck("input[name=detection]");
  await page.click("#save-camera");
  await page.waitForFunction((i) => (cam.live[i] || {}).detection === false, id, { timeout: 15000 }).catch(() => {});
  check(await page.evaluate((i) => (cam.live[i] || {}).detection === false, id), "AI detection can be switched off per camera");
  await page.click(`.tile[data-id="${id}"] .tile-foot >> text=Edit`);
  await page.check("input[name=detection]");
  await page.click("#save-camera");

  // Detection Logs page reads saved events from the database.
  await page.goto(`${URL}/#logs`);
  await page.waitForTimeout(2000);
  const logRows = await page.$$eval("#log-body tr", (r) => r.length);
  check(logRows > 0, "Detection Logs show saved events", `${logRows} rows`);

  if (!process.env.HC_KEEP) {
    await page.goto(`${URL}/#cameras`);
    await page.waitForTimeout(1000);
    await page.click(`.tile[data-id="${id}"] .tile-foot >> text=Edit`);
    await page.click("#delete-camera");
    await page.click("#delete-camera");
    await page.waitForFunction((i) => !cam.configs.some((c) => c.id === i), id);
    check(true, "camera removed");
  }

  check(leaked.length === 0, "camera password never sent to the browser", leaked.join(", "));
  check(errors.length === 0, "no JavaScript errors", errors.join(" | "));
  await browser.close();
  console.log(failures ? `\n${failures} check(s) failed` : "\nAll checks passed");
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
