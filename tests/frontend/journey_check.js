// Browser check of the whole website journey (acceptance group G):
//   OPEN WEBSITE -> CREATE EVENT -> ADD 3 CAMERAS (RTSP, name, role) -> DRAW LINE
//   -> START EVENT -> LIVE VIDEO + BOXES -> COUNTS -> PEOPLE -> FOLDER -> PHOTOS
//
//   HC_URL=http://localhost:8000 HC_PASSWORD=... \
//   HC_SOURCES="rtsp://u:p@cam1/x,rtsp://u:p@cam2/x,rtsp://u:p@cam3/x" \
//   node tests/frontend/journey_check.js
//
// Needs a running dashboard AND camera processor, plus three camera streams
// (real cameras, or test videos served over RTSP; see TESTING.md). The first
// stream should show people walking across the doorway.
// It STARTS a new test event, which stops whatever event is running: do not
// run it during a real function. Fails if any camera password reaches the browser.

const { chromium } = require("playwright");

const BASE = process.env.HC_URL || "http://localhost:8000";
const USER = process.env.HC_USER || "admin";
const PASSWORD = process.env.HC_PASSWORD;
const SOURCES = (process.env.HC_SOURCES || "").split(",").map((s) => s.trim()).filter(Boolean);
const SHOTS = process.env.HC_SHOTS || "";
const WATCH = Number(process.env.HC_WATCH_SECONDS || 40);
if (!PASSWORD || SOURCES.length < 3) {
  console.error("Set HC_PASSWORD (dashboard) and HC_SOURCES (three camera links, comma separated).");
  process.exit(2);
}
const secrets = SOURCES.map((s) => (s.match(/^[a-z]+:\/\/[^:/@]+:([^@]+)@/i) || [])[1]).filter(Boolean);

let failures = 0;
const check = (ok, what, extra = "") => {
  console.log(`${ok ? "PASS" : "FAIL"}  ${what}${extra ? `  (${extra})` : ""}`);
  if (!ok) failures++;
};
const shot = async (page, name) => { if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png` }); };

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ httpCredentials: { username: USER, password: PASSWORD }, viewport: { width: 1400, height: 950 } });
  const page = await ctx.newPage();
  const errors = [], leaks = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("response", async (r) => {
    if (r.url().includes("/stream")) return;
    try { const t = await r.text(); if (secrets.some((s) => t.includes(s))) leaks.push(r.url()); } catch { /* binary */ }
  });
  page.on("websocket", (ws) => ws.on("framereceived", (f) => { if (secrets.some((s) => String(f.payload).includes(s))) leaks.push(ws.url()); }));

  // 54. Events home page with + CREATE NEW EVENT and the list of events.
  await page.goto(`${BASE}/#events`);
  await page.waitForSelector("#page-events:not([hidden])");
  check(await page.isVisible("text=+ CREATE NEW EVENT"), "54 events home page shows + CREATE NEW EVENT");
  const before = await page.$$eval(".event-card", (c) => c.length);
  await shot(page, "g54-events");

  // 55. The form asks for Event Name and Event Host and checks them.
  await page.click("#new-event-btn");
  await page.click("#event-create");
  check((await page.textContent("#event-error")).includes("name"), "55 empty event name is refused with a clear message");
  const name = `Journey check ${Date.now().toString(36)}`;
  await page.fill("#event-form input[name=name]", name);
  await page.click("#event-create");
  check((await page.textContent("#event-error")).includes("host"), "55 empty event host is refused with a clear message");
  await page.fill("#event-form input[name=host]", "Test host");

  // 56. Double click on CREATE EVENT makes one event and opens camera setup.
  await page.dblclick("#event-create");
  await page.waitForURL(/[?&]event=[a-z0-9-]+#cameras/, { timeout: 15000 });
  const slug = new URL(page.url()).searchParams.get("event");
  const list = await page.evaluate(async () => (await (await fetch("/api/event-registry")).json()).events);
  check(list.filter((e) => e.name === name).length === 1, "56 double click creates exactly one event", slug);
  check(list.length === before + 1, "56 one new event in the list");
  check(await page.isVisible("#cam-banner"), "56 camera setup opens, with a 'not running yet' banner");

  // 57-59. Add three cameras through the form: name, RTSP link, role.
  const plan = [["Main entrance", "entry"], ["Exit door", "exit"], ["Banquet hall", "monitoring"]];
  for (let i = 0; i < 3; i++) {
    const [camName, role] = plan[i];
    await page.click("#add-camera");
    check(await page.isVisible("text=+ ADD CAMERA"), `57 + ADD CAMERA button (camera ${i + 1})`);
    await page.fill("#cam-form input[name=name]", camName);
    if (i === 0) {
      await page.fill("#cam-form input[name=source]", "192.168.1.64/stream");
      await page.click("#save-camera");
      await page.waitForFunction(() => document.getElementById("form-error").textContent.length > 0);
      check(/rtsp/i.test(await page.textContent("#form-error")), "58 a link without rtsp:// is refused with a clear error");
    }
    await page.fill("#cam-form input[name=source]", SOURCES[i]);
    await page.check(`#cam-form input[name=role][value=${role}]`);
    const checked = await page.$$eval("#cam-form input[name=role]:checked", (r) => r.map((x) => x.value));
    check(checked.length === 1 && checked[0] === role, `59 roles are mutually exclusive (${role})`);
    await page.click("#test-btn");
    await page.waitForFunction(() => /Connected|✗/.test(document.getElementById("test-result").textContent), null, { timeout: 40000 });
    check((await page.textContent("#test-result")).includes("Connected"), `58 real connection test passes for ${camName}`);
    if (role === "entry") {
      // 60. Line tool: drag an endpoint, swap the inside side.
      await page.waitForFunction(() => document.getElementById("zone-img").naturalWidth > 0);
      const box = await page.locator("#zone-canvas").boundingBox();
      const [iw, ih] = await page.evaluate(() => { const im = document.getElementById("zone-img"); return [im.naturalWidth, im.naturalHeight]; });
      const s = Math.min(box.width / iw, box.height / ih);
      const ox = box.x + (box.width - iw * s) / 2, oy = box.y + (box.height - ih * s) / 2;
      const P = (x, y) => [ox + x * iw * s, oy + y * ih * s];
      const startLine = await page.evaluate(() => JSON.stringify(editor.line));
      await page.mouse.move(...P(0.9, 0.6)); await page.mouse.down(); await page.mouse.move(...P(0.85, 0.55), { steps: 6 }); await page.mouse.up();
      const moved = await page.evaluate(() => editor.line);
      check(JSON.stringify(moved) !== startLine && Math.abs(moved[1][0] - 0.85) < 0.02, "60 line endpoint can be dragged", JSON.stringify(moved));
      await page.mouse.move(...P(0.85, 0.55)); await page.mouse.down(); await page.mouse.move(...P(0.9, 0.6), { steps: 6 }); await page.mouse.up();
      await page.click("#swap-side");
      check(await page.evaluate(() => editor.in_side) === "left", "60 inside/outside can be swapped");
      await page.click("#swap-side");
      check((await page.textContent("#line-preview")).includes("ENTRY"), "60 line preview explains what is counted");
      await shot(page, "g60-line-editor");
    }
    await page.click("#save-camera");
    await page.waitForFunction(() => !document.getElementById("cam-dialog").open, null, { timeout: 15000 });
  }
  await page.waitForFunction(() => cam.configs.length === 3 && document.querySelectorAll(".tile").length === 3, null, { timeout: 10000 }).catch(() => {});
  const cams = await page.evaluate(() => cam.configs);
  check(cams.length === 3 && cams.every((c) => c.source.includes("****") || !/:\/\/[^/]*:[^@]*@/.test(c.source)), "61 three cameras saved, passwords masked in the page");
  check(cams[0].line && Math.abs(cams[0].line[1][0] - 0.9) < 0.02, "61 the saved line is the one drawn", JSON.stringify(cams[0].line));
  const stopped = await page.$$eval(".tile .badge", (b) => b.map((x) => x.textContent));
  check(stopped.every((s) => s === "EVENT STOPPED"), "61 cameras are not shown as connected before the event starts", stopped.join(","));

  // 62. Start the event: cameras connect, live video with boxes and line.
  await page.click("#cam-banner button");
  // If another event is running, the button asks for a second click first.
  if (/Click again/.test(await page.textContent("#cam-banner button").catch(() => ""))) await page.click("#cam-banner button");
  await page.waitForSelector("#cam-banner", { state: "hidden", timeout: 15000 });
  let online = false;
  try {
    await page.waitForFunction(() => [...document.querySelectorAll(".tile .badge")].every((b) => b.textContent === "ONLINE"), null, { timeout: 60000 });
    online = true;
  } catch { /* reported below */ }
  check(online, "62 after START EVENT all three cameras turn ONLINE");
  await page.waitForTimeout(WATCH * 1000);
  const video = await page.$$eval(".tile .video img", (imgs) => imgs.map((i) => i.naturalWidth));
  check(video.every((w) => w > 0), "62 live video shows on every tile", video.join(","));
  const boxes = await page.evaluate(() => Object.values(cam.dets).reduce((n, d) => n + (d.people || []).length, 0));
  check(boxes > 0, "62 person boxes with track/guest IDs arrive over the WebSocket", `${boxes} people boxes`);
  await shot(page, "g62-cameras-live");

  // 63. Current Event page: name, host, counts, connected cameras, activity.
  await page.click("#nav a[data-page=event]");
  await page.waitForTimeout(3000);
  const head = await page.textContent("#event-meta");
  check((await page.textContent("#event")) === name && head.includes("Test host") && head.includes(slug), "63 Current Event shows name, host and Event ID");
  const n = await page.evaluate(() => Object.fromEntries(["unique", "inside", "in", "out", "unresolved", "detections", "cams-connected"].map((i) => [i, document.getElementById(i).textContent])));
  check(Number(n.unique) >= 1, "63 unique guests counted", JSON.stringify(n));
  check(Number(n.in) >= 1, "63 entry counted on the ENTRY camera");
  check(n["cams-connected"] === "3 / 3", "63 connected cameras shown");
  check(Number(n.detections) >= Number(n.unique), "63 raw detections shown separately from guests");
  check(await page.$$eval("#event-activity li", (l) => l.length) > 0, "63 live activity listed");
  await shot(page, "g63-current-event");

  // 64. People: folders, search, sort, detail with photos, back navigation.
  await page.click("#nav a[data-page=people]");
  await page.waitForSelector("a.folder", { timeout: 10000 }).catch(() => {});
  const folders = await page.$$eval("a.folder .folder-name", (f) => f.map((x) => x.textContent));
  check(folders.length >= 1 && folders.every((f) => /^GUEST_\d{3,}$/.test(f)), "64 People shows GUEST_xxx folders", folders.slice(0, 5).join(","));
  await page.fill("#people-search", "guest 1");
  await page.waitForTimeout(800);
  const found = await page.$$eval("a.folder .folder-name", (f) => f.map((x) => x.textContent));
  check(found.includes("GUEST_001"), "64 search finds GUEST_001 from 'guest 1'");
  await page.fill("#people-search", "");
  await page.selectOption("#people-sort", "last:desc");
  await page.waitForTimeout(800);
  // Open a guest whose folder has a photo (a photo is only saved once the
  // person was seen alone and large enough, so not every folder has one yet).
  const withPhoto = page.locator("a.folder:has(.folder-thumb img)");
  check(await withPhoto.count() >= 1, "64 at least one guest folder has a photo");
  await (await withPhoto.count() ? withPhoto.first() : page.locator("a.folder").first()).click();
  await page.waitForSelector("#person-view:not([hidden]) .person-detail");
  const detail = await page.textContent("#person-view");
  check(/First detected/.test(detail) && /Entry \/ exit history/.test(detail) && /Files in this folder/.test(detail), "64 person detail: dates, history, files");
  const photos = await page.$$eval("#person-view .gallery img", (i) => i.map((x) => x.naturalWidth));
  check(photos.length >= 1, "64 person detail shows photos from the folder", `${photos.length} photo(s)`);
  await shot(page, "g64-person");
  await page.click("#person-view a.btn");  // ← People
  await page.waitForSelector("#people-root:not([hidden])");
  check((await page.evaluate(() => location.hash)) === "#people", "64 back navigation returns to People");

  // 65. Stop the event; reopen from the events list; no errors; no leaks.
  await page.click("#nav a[data-page=event]");
  await page.click("#stop-event");
  await page.waitForSelector("#start-event:not([hidden])", { timeout: 10000 });
  await page.goto(`${BASE}/#events`);
  await page.waitForSelector(`.event-card[data-slug="${slug}"]`);
  check((await page.textContent(`.event-card[data-slug="${slug}"] .ev-status`)) === "STOPPED", "65 stopped event listed and can be reopened");
  check(errors.length === 0, "65 no JavaScript errors", errors.join(" | "));
  check(leaks.length === 0, "65 camera passwords never reached the browser", leaks.join(", "));

  await browser.close();
  console.log(failures ? `\n${failures} check(s) FAILED` : "\nAll checks passed");
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
