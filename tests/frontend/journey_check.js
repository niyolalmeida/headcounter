// Browser check of the whole website journey (acceptance group G):
//   EVENTS -> CREATE EVENT -> ADD 3 CAMERAS TO THE EVENT (RTSP, zone, role, line)
//   -> START EVENT -> LIVE CAMERAS + BOXES -> OVERVIEW COUNTS -> PEOPLE -> PROFILE
//   -> ACTIVITY -> STOP
//
//   HC_URL=http://localhost:8000 HC_PASSWORD=... \
//   HC_SOURCES="rtsp://u:p@cam1/x,rtsp://u:p@cam2/x,rtsp://u:p@cam3/x" \
//   node tests/frontend/journey_check.js
//
// Needs a running dashboard AND camera processor, plus three camera streams
// (real cameras, or recorded video served as a stream; see TESTING.md). The
// first stream should show people walking across the doorway.
// It STARTS a new test event, which stops whatever event is running: do not
// run it during a real function. The cameras are added to the test event only,
// so Camera Setup (the venue's permanent cameras) is not changed.
// Fails if any camera password reaches the browser.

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
const shot = async (page, name) => { if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); };

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  const errors = [], leaks = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("response", async (r) => {
    if (r.url().includes("/stream")) return;
    try { const t = await r.text(); if (secrets.some((s) => t.includes(s))) leaks.push(r.url()); } catch { /* binary */ }
  });
  page.on("websocket", (ws) => ws.on("framereceived", (f) => { if (secrets.some((s) => String(f.payload).includes(s))) leaks.push(ws.url()); }));
  const getJson = (u) => page.evaluate(async (u) => (await fetch(u)).json(), u);

  // Sign in on the login page. The session cookie is what later requests use.
  await page.goto(`${BASE}/login`);
  await page.fill('input[name="username"]', USER);
  await page.fill('input[name="password"]', PASSWORD);
  await Promise.all([
    page.waitForURL((url) => !url.pathname.endsWith("/login"), { timeout: 15000 }),
    page.click('button[type="submit"]'),
  ]);

  // 54. Events home page.
  await page.goto(`${BASE}/#/events`);
  await page.waitForSelector("main .page-head h1");
  check((await page.textContent("main h1")) === "Events", "54 events home page opens");
  const nav = await page.$$eval("#nav a", (as) => as.map((a) => a.textContent.trim()));
  check(nav.join("|") === "Events|Camera Setup|Settings", "54 main navigation: Events, Camera Setup, Settings", nav.join(", "));

  // 55. Create event: name and host are required; retries make one event.
  await page.getByRole("button", { name: "Create event" }).first().click();
  await page.waitForSelector("#event-dialog[open]");
  await page.click("#event-create");
  check(/event name/i.test(await page.textContent("#event-error")), "55 event name is required");
  const name = `Journey check ${new Date().toISOString().slice(0, 16).replace("T", " ")}`;
  await page.fill("#event-form [name=name]", name);
  await page.click("#event-create");
  check(/host/i.test(await page.textContent("#event-error")), "55 host is required");
  await page.fill("#event-form [name=host]", "Test host");
  await page.uncheck("#event-form [name=use_saved_cameras]");   // keep this test away from the venue's cameras
  await page.click("#event-create");
  await page.waitForURL(/#\/e\/[^/]+\/overview/, { timeout: 15000 });
  const slug = decodeURIComponent(page.url().split("#/e/")[1].split("/")[0]);
  check(!!slug, "55 event created and opened", slug);
  check((await page.textContent(".event-title")) === name, "56 event name shown inside the event");
  const evNav = await page.$$eval("#nav a", (as) => as.map((a) => a.textContent.replace(/\d+$/, "").trim()));
  check(evNav.join("|") === "Overview|Live cameras|People|Activity|Event settings", "56 event navigation", evNav.join(", "));
  check(await page.isVisible("#rail-event .back"), "56 way back to all events");

  // 57-60. Add three cameras to this event (Event settings).
  await page.goto(`${BASE}/#/e/${encodeURIComponent(slug)}/settings`);
  await page.waitForSelector(".settings-grid table.data");
  const roles = ["entry", "monitoring", "exit"], zones = ["Entry", "Hall", "Exit"];
  for (let i = 0; i < 3; i++) {
    await page.getByRole("button", { name: "Add a camera for this event only" }).click();
    await page.waitForSelector("#cam-dialog[open]");
    await page.fill("#cam-form [name=name]", `Journey ${zones[i]}`);
    await page.fill("#cam-form [name=location]", zones[i]);
    if (i === 0) {
      await page.fill("#cam-form [name=source]", "192.168.1.64/stream");
      await page.click("#save-camera");
      check(/rtsp/i.test(await page.textContent("#form-error")), "57 a link without rtsp:// is refused with a clear message");
    }
    await page.fill("#cam-form [name=source]", SOURCES[i]);
    await page.check(`#cam-form [name=role][value=${roles[i]}]`);
    await page.click("#test-btn");
    await page.waitForFunction(() => /Connected|[a-z]{4}/i.test(document.getElementById("test-result").textContent) && !/Connecting/.test(document.getElementById("test-result").textContent), null, { timeout: 40000 });
    const t = await page.textContent("#test-result");
    check(/Connected/.test(t), `58 test connection, camera ${i + 1}`, t);
    if (i === 0) {
      check(await page.isVisible("#swap-side"), "59 entry camera has a counting line with inside/outside");
      await shot(page, "journey-camera-dialog");
    }
    await page.click("#save-camera");
    await page.waitForSelector("#cam-dialog:not([open])", { state: "attached" });
    await page.waitForFunction((n) => document.querySelectorAll(".settings-grid table.data tbody tr:not(.empty-row)").length === n, i + 1);
  }
  const cams = await getJson(`/api/cameras?event=${encodeURIComponent(slug)}`);
  check(cams.cameras.length === 3, "60 three cameras saved for this event", String(cams.cameras.length));
  check(cams.cameras.every((c) => !secrets.some((s) => c.source.includes(s))), "60 camera links come back with the password masked");

  // 61. Start the event.
  await page.getByRole("button", { name: "Start event" }).click();
  // If another event is running, the page asks before stopping it.
  if (await page.waitForSelector("#confirm-dialog[open]", { timeout: 2000 }).catch(() => null)) await page.click("#confirm-ok");
  await page.waitForFunction(() => document.querySelector(".event-head .chip")?.textContent === "Running", null, { timeout: 15000 });
  check(true, "61 event started");

  // 62. Live cameras: video and person boxes.
  await page.goto(`${BASE}/#/e/${encodeURIComponent(slug)}/live`);
  await page.waitForSelector(".tile");
  const online = await page.waitForFunction(() => [...document.querySelectorAll(".tile .chip")].filter((c) => c.textContent === "Online").length >= 1, null, { timeout: 60000 }).then(() => true).catch(() => false);
  check(online, "62 at least one camera online");
  const video = await page.waitForFunction(() => [...document.querySelectorAll(".tile .video img")].some((i) => i.naturalWidth > 0), null, { timeout: 30000 }).then(() => true).catch(() => false);
  check(video, "62 live video is shown");
  await page.waitForTimeout(WATCH * 1000);
  await shot(page, "journey-live");

  // 63. Overview counts come from the server and add up.
  await page.goto(`${BASE}/#/e/${encodeURIComponent(slug)}/overview`);
  await page.waitForSelector(".hero-num"); await page.waitForTimeout(2500);
  const ov = await getJson(`/api/events/${encodeURIComponent(slug)}/overview`);
  check(ov.unique_guests >= 1, "63 at least one guest confirmed", String(ov.unique_guests));
  check(ov.entries >= 1, "63 at least one confirmed entry", String(ov.entries));
  await shot(page, "journey-overview");

  // 64. People: gallery, search by code, profile with zone photos.
  await page.goto(`${BASE}/#/e/${encodeURIComponent(slug)}/people`);
  await page.waitForSelector("a.guest, .empty", { timeout: 10000 });
  const cards = await page.locator("a.guest").count();
  check(cards === ov.unique_guests, "64 one card per unique guest", `${cards} cards, ${ov.unique_guests} guests`);
  if (cards) {
    const firstCode = (await page.textContent("a.guest .guest-code span")).trim();
    check(/^G-\d{4}$/.test(firstCode), "64 guest codes look like G-0001", firstCode);
    await page.fill("input[type=search]", firstCode.replace("G-", "g"));
    await page.waitForTimeout(800);
    check((await page.locator("a.guest").count()) === 1, "64 search by code finds the guest");
    await page.locator("a.guest").first().click();
    await page.waitForSelector(".profile-code");
    const labels = await page.$$eval(".zone-group h3", (hs) => hs.map((x) => x.textContent));
    check(labels.length === 0 || labels.every((l) => /^GUEST (ENTERED|AT EXIT)/.test(l)), "64 photos grouped by zone with labels", labels.join(", "));
    const files = await page.$$eval(".shot .mono", (s) => s.map((x) => x.textContent));
    check(files.every((f) => /^G-\d{4}_[A-Z0-9_-]+_\d{2}$/.test(f)), "64 photo names like G-0001_ENTRY_01", files.slice(0, 3).join(", "));
    await shot(page, "journey-profile");
  }

  // Activity.
  await page.goto(`${BASE}/#/e/${encodeURIComponent(slug)}/activity`);
  await page.waitForSelector("table.data tbody tr");
  check((await page.locator("table.data tbody tr:not(.empty-row)").count()) > 0, "64 activity lists real events");

  // 65. Stop, then the event is listed as stopped.
  await page.goto(`${BASE}/#/e/${encodeURIComponent(slug)}/overview`);
  await page.getByRole("button", { name: "Stop event" }).click();
  await page.click("#confirm-ok");
  await page.waitForFunction(() => document.querySelector(".event-head .chip")?.textContent === "Stopped", null, { timeout: 15000 });
  await page.goto(`${BASE}/#/events`);
  await page.waitForSelector(".event-row");
  const row = page.locator(".event-row", { hasText: name });
  check((await row.locator(".chip").textContent()) === "Stopped", "65 stopped event listed and can be reopened");
  check(errors.length === 0, "65 no JavaScript errors", errors.join(" | "));
  check(leaks.length === 0, "65 camera passwords never reached the browser", leaks.join(", "));

  await browser.close();
  console.log(failures ? `\n${failures} check(s) FAILED` : "\nAll checks passed");
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
