// Browser check of the Events dashboard, the two-step Create Event wizard,
// Banquet Setup, the event workspace, event photos and event deletion, against a running
// dashboard. No camera or camera processor is needed.
//
//   HC_URL=http://localhost:8000 HC_PASSWORD=... node tests/frontend/events_check.js
//   HC_SHOTS=artifacts/ui-screenshots  (optional: save screenshots there)
//
// Needs Node and Playwright (npm i playwright). It creates events whose names
// start with "UI check", a banquet "UI check Hall" (made through the Banquet
// Setup page) with one camera called "UI check camera" (an unreachable link
// with a password, to prove the password never reaches the browser), and
// deletes all of them again at the end. Other events, banquets and cameras
// are left alone. The browser runs in New York time to prove that
// every event time is shown in the venue's time zone, not the browser's.

const { chromium } = require("playwright");
const fs = require("fs");

const URL = process.env.HC_URL || "http://localhost:8000";
const USER = process.env.HC_USER || "admin";
const PASSWORD = process.env.HC_PASSWORD;
const SHOTS = process.env.HC_SHOTS || "";
if (!PASSWORD) { console.error("Set HC_PASSWORD (dashboard password)."); process.exit(2); }
if (SHOTS) fs.mkdirSync(SHOTS, { recursive: true });
const SECRET = "uiCheckS3cret";
const CAM_SOURCE = `rtsp://admin:${SECRET}@127.0.0.1:9/Streaming/Channels/102`;

let failures = 0;
const check = (ok, what, extra = "") => {
  console.log(`${ok ? "PASS" : "FAIL"}  ${what}${extra ? `  (${extra})` : ""}`);
  if (!ok) failures++;
};

/* A test photograph drawn in the browser (no files needed): JPEG/PNG/WEBP bytes. */
async function makeImage(page, type, w = 1800, h = 1200) {
  const b64 = await page.evaluate(async ([type, w, h]) => {
    const c = document.createElement("canvas"); c.width = w; c.height = h;
    const x = c.getContext("2d");
    x.fillStyle = "#d9c7ae"; x.fillRect(0, 0, w, h);
    x.fillStyle = "#b9cfe4"; x.fillRect(0, 0, w, h * 0.55);
    x.fillStyle = "#f4efe6"; for (let i = 0; i < 9; i++) { x.beginPath(); x.arc(w * (0.1 + i * 0.1), h * 0.62, h * 0.08, 0, Math.PI * 2); x.fill(); }
    x.fillStyle = "#6f5a44"; x.fillRect(0, h * 0.8, w, h * 0.2);
    x.fillStyle = "#22252a"; x.font = `${Math.round(h / 9)}px serif`; x.fillText("Test photo", w * 0.06, h * 0.18);
    const blob = await new Promise((r) => c.toBlob(r, type, 0.9));
    const buf = new Uint8Array(await blob.arrayBuffer());
    let s = ""; for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode(...buf.subarray(i, i + 0x8000));
    return btoa(s);
  }, [type, w, h]);
  return Buffer.from(b64, "base64");
}

(async () => {
  const browser = await chromium.launch();
  const make = (viewport) => browser.newContext({ viewport, timezoneId: "America/New_York", locale: "en-GB" });
  const signIn = async (p) => {
    await p.goto(`${URL}/login`);
    await p.fill('input[name="username"]', USER);
    await p.fill('input[name="password"]', PASSWORD);
    await Promise.all([
      p.waitForURL((url) => !url.pathname.endsWith("/login"), { timeout: 15000 }),
      p.click('button[type="submit"]'),
    ]);
  };
  const ctx = await make({ width: 1440, height: 900 });
  const page = await ctx.newPage();
  const errors = [], leaked = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error" && !/Failed to load resource/.test(m.text())) errors.push(m.text()); });
  page.on("response", async (r) => {
    if (!r.url().includes("/api/") || r.url().includes("/cover")) return;
    try { if ((await r.text()).includes(SECRET)) leaked.push(r.url()); } catch { /* binary */ }
  });
  const api = (path, opts = {}) => page.evaluate(async ([path, opts]) => {
    const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
    return { status: r.status, body: r.status === 204 ? null : await r.json().catch(() => null) };
  }, [path, opts]);
  const shot = async (p, name) => { if (SHOTS) await p.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: false }); };

  await signIn(page);
  await page.goto(`${URL}/#/events`);
  await page.waitForSelector("main h1");
  const before = (await api("/api/event-registry")).body;
  if (before.events.some((e) => e.name.startsWith("UI check"))) { console.error("Events named \"UI check…\" already exist; delete them first."); process.exit(2); }
  const tz = before.timezone;
  const venue = (opts) => new Intl.DateTimeFormat("en-CA", { timeZone: tz, ...opts });
  const vToday = venue({ year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  const dayPlus = (n) => { const [y, m, d] = vToday.split("-").map(Number); return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10); };

  // ---- sidebar
  const nav = await page.locator("#nav").innerText();
  check(/Events/.test(nav) && /Create Event/.test(nav) && /Banquet Setup/.test(nav) && /Settings/.test(nav) && !/Camera Setup/.test(nav), "sidebar: Events, Create Event, Banquet Setup, Settings (no global Camera Setup)");
  if ((await api("/api/banquets")).body.banquets.some((b) => b.name.startsWith("UI check"))) { console.error("A banquet named \"UI check…\" already exists; delete it first."); process.exit(2); }

  // ---- Banquet Setup: add a banquet through the page, then its camera
  await page.goto(`${URL}/#/cameras`);
  await page.waitForFunction(() => location.hash === "#/banquets");
  check(true, "the old Camera Setup address opens Banquet Setup");
  await page.waitForSelector("main h1");
  const bqHead = await page.textContent("main .page-head");
  check(/Banquet Setup/.test(bqHead) && /Manage your banquet halls and their permanently assigned CCTV cameras\./.test(bqHead) && /Add Banquet/i.test(bqHead), "Banquet Setup: title, description and Add Banquet button");
  await page.click("main .page-head .btn.primary");
  await page.waitForSelector("#bq-dialog[open]");
  await page.click("#bq-save");
  check(/Enter the banquet name/.test(await page.textContent("#bq-error")), "the banquet name is required");
  if (SHOTS) await shot(page, "1440-banquet-dialog");
  await page.fill("#bq-form [name=name]", "UI check Hall");
  await page.click("#bq-save");
  await page.waitForFunction(() => /^#\/banquets\/.+/.test(location.hash), null, { timeout: 15000 });
  const bq = decodeURIComponent((await page.evaluate(() => location.hash)).split("/")[2]);
  check(/^ui-check-hall-[0-9a-f]{4}$/.test(bq), "the banquet gets a permanent Banquet ID", bq);
  await page.waitForSelector("main .page-head h1");
  check(/UI check Hall/.test(await page.textContent("main .page-head")), "the new banquet opens");
  const dup = await api("/api/banquets", { method: "POST", body: JSON.stringify({ name: "ui check hall" }) });
  check(dup.status === 400, "a second banquet with the same name is refused", dup.body && dup.body.detail);
  const cam = await api(`/api/banquets/${bq}/cameras`, { method: "POST", body: JSON.stringify({ name: "UI check camera", location: "Entry", source: CAM_SOURCE, role: "entry", enabled: true }) });
  check(cam.status === 201 && !JSON.stringify(cam.body).includes(SECRET), "banquet camera added; its password is masked in the response");
  await page.reload();
  await page.waitForSelector(".cam-row");
  check(!(await page.content()).includes(SECRET), "the banquet page never shows the camera password");
  if (SHOTS) await shot(page, "1440-banquet");
  await page.goto(`${URL}/#/banquets`);
  await page.waitForSelector(".bq-card:not(.skel-card)");
  const bqCard = await page.locator(".bq-card", { hasText: "UI check Hall" }).innerText();
  check(/Active/.test(bqCard) && new RegExp(bq).test(bqCard) && /Camera/.test(bqCard), "banquet card: name, Banquet ID, status and cameras");
  if (SHOTS) await shot(page, "1440-banquets");
  await page.goto(`${URL}/#/events`);
  await page.waitForSelector("main h1");
  check(!/People/.test(nav), "no global People section in the sidebar");
  check(await page.locator("#nav a[aria-current=page]").innerText() === "Events", "the current page is highlighted in the sidebar");

  // ---- wizard: step 1 validation
  await page.click("#nav button.create");
  await page.waitForSelector("#wizard[open]");
  check(await page.isVisible("#wz-s1[aria-current=step]"), "wizard opens on 01 Event Details");
  await page.fill("#wz-form-1 [name=name]", "");
  await page.click("#wz-next");
  check(await page.isVisible("#wz-form-1"), "Continue with an empty form stays on step 1");
  check((await page.textContent("#err-name")).length > 0, "missing name is explained", await page.textContent("#err-name"));
  check((await page.textContent("#err-type")).length > 0, "missing event type is explained", await page.textContent("#err-type"));
  check(/banquet/i.test(await page.textContent("#err-banquet")), "missing banquet is explained", await page.textContent("#err-banquet"));
  await page.click("#wz-banquet");
  await page.fill("#wz-banquet", "ui check h");
  await page.waitForSelector("#wz-banquet-list:not([hidden]) [role=option]");
  const opts = await page.$$eval("#wz-banquet-list [role=option] .combo-name", (o) => o.map((x) => x.textContent));
  check(opts.length >= 1 && opts.every((t) => /UI check Hall/i.test(t)), "the banquet list is searchable", opts.join(", "));
  check(/1 camera/.test(await page.textContent("#wz-banquet-list")), "the list shows each banquet's cameras");
  await page.keyboard.press("Enter");
  check(await page.inputValue("#wz-banquet") === "UI check Hall" && await page.textContent("#err-banquet") === "", "Enter picks the banquet and clears the error");
  const types = await page.$$eval("#wz-form-1 [name=event_type] option", (o) => o.map((x) => x.value).filter(Boolean));
  check(types.join("|") === "Wedding|Engagement|Pre-wedding|Baby Shoot|Birthday Party|Communion|Anniversary|Corporate Event|Other", "event types are exactly the nine required", types.join(", "));
  await page.fill("#wz-form-1 [name=name]", "UI check Wedding");
  await page.fill("#wz-form-1 [name=host]", "The Test family");
  await page.fill("#wz-form-1 [name=start_date]", dayPlus(2));
  check(await page.inputValue("#wz-form-1 [name=end_date]") === dayPlus(2), "end date follows the start date");
  await page.fill("#wz-form-1 [name=start_time]", "18:00");
  await page.fill("#wz-form-1 [name=end_time]", "17:00");
  await page.selectOption("#wz-form-1 [name=event_type]", "Other");
  check(await page.isVisible("#wz-other-wrap"), "choosing Other shows a text field");
  await page.click("#wz-next");
  check(/later than the start/.test(await page.textContent("#err-end")), "end before start is refused", await page.textContent("#err-end"));
  check((await page.textContent("#err-other")).length > 0, "Other needs a description");
  await page.fill("#wz-form-1 [name=end_time]", "23:30");
  check(await page.textContent("#err-end") === "", "the error clears once the end is corrected");
  await page.selectOption("#wz-form-1 [name=event_type]", "Wedding");
  check(!(await page.isVisible("#wz-other-wrap")), "the Other field hides again for a listed type");
  const summary = await page.textContent("#wz-summary");
  check(/(6:00\s?pm|18:00)/i.test(summary) && /(11:30\s?pm|23:30)/i.test(summary), "schedule summary uses venue time (browser is in New York)", summary.trim());
  if (SHOTS) await shot(page, "1440-wizard-step1");
  await page.click("#wz-next");
  check(await page.isVisible("#wz-form-2") && await page.isVisible("#wz-s2[aria-current=step]"), "Continue opens 02 Event Photo");
  check(await page.isVisible("#wz-skip") && await page.isVisible("#wz-create") && await page.isVisible("#wz-back"), "step 2 has Back, Skip for Now and Create Event");
  await page.waitForTimeout(350);
  const dropText = await page.textContent("#wz-drop");
  check(/Add a Photo/i.test(dropText) && /Drag and drop your event photo here/.test(dropText) && /Choose Photo/.test(dropText) && /JPG, PNG or WEBP supported/.test(dropText), "drop area shows the required text");
  if (SHOTS) await shot(page, "1440-wizard-step2");

  // ---- Back keeps everything
  await page.click("#wz-back");
  check(await page.inputValue("#wz-form-1 [name=name]") === "UI check Wedding" && await page.inputValue("#wz-form-1 [name=end_time]") === "23:30"
    && await page.inputValue("#wz-form-1 [name=event_type]") === "Wedding" && await page.inputValue("#wz-banquet") === "UI check Hall", "Back to Event Details keeps every value, banquet included");
  await page.click("#wz-next");

  // ---- photo validation
  const errText = async (re) => { await page.waitForFunction((src) => new RegExp(src).test(document.getElementById("wz-upload-error").textContent), re.source, { timeout: 5000 }).catch(() => {}); return page.textContent("#wz-upload-error"); };
  await page.setInputFiles("#wz-file", { name: "notes.jpg", mimeType: "image/jpeg", buffer: Buffer.from("this is not an image at all") });
  check(/isn’t a real JPG, PNG or WEBP/.test(await errText(/real JPG/)), "a renamed non-image is refused", await page.textContent("#wz-upload-error"));
  await page.setInputFiles("#wz-file", { name: "doc.gif", mimeType: "image/gif", buffer: Buffer.from("GIF89a") });
  check(/isn’t a JPG, PNG or WEBP/.test(await errText(/isn’t a JPG/)), "an unsupported type is refused");
  const big = Buffer.alloc(16 * 1024 * 1024, 0); big[0] = 0xff; big[1] = 0xd8; big[2] = 0xff;
  await page.setInputFiles("#wz-file", { name: "huge.jpg", mimeType: "image/jpeg", buffer: big });
  check(/limit is 15 MB/.test(await errText(/limit is/)), "a photo over the size limit is refused", await page.textContent("#wz-upload-error"));
  const tiny = await makeImage(page, "image/png", 120, 80);
  await page.setInputFiles("#wz-file", { name: "tiny.png", mimeType: "image/png", buffer: tiny });
  check(/at least 200 pixels/.test(await errText(/200 pixels/)), "a tiny photo is refused");
  const png = await makeImage(page, "image/png");
  await page.setInputFiles("#wz-file", { name: "first.png", mimeType: "image/png", buffer: png });
  await page.waitForSelector("#wz-preview:not([hidden])");
  check(await page.textContent("#wz-upload-error") === "", "a valid photo clears the error");
  check(await page.evaluate(() => document.getElementById("wz-img").naturalWidth) === 1800, "the preview shows the chosen photo");
  check(/PNG · 1800×1200/.test(await page.textContent("#wz-fmeta")), "file details shown", await page.textContent("#wz-fmeta"));
  // Reposition with the keyboard.
  await page.focus("#wz-frame");
  for (let i = 0; i < 5; i++) await page.keyboard.press("ArrowDown");
  check(/50% 60%/.test(await page.getAttribute("#wz-img", "style")), "arrow keys reposition the photo", await page.getAttribute("#wz-img", "style"));
  if (SHOTS) await shot(page, "1440-wizard-preview");
  await page.click("#wz-remove");
  check(await page.isVisible("#wz-drop") && !(await page.isVisible("#wz-preview")), "Remove Photo returns to the drop area");
  const jpg = await makeImage(page, "image/jpeg");
  await page.setInputFiles("#wz-file", { name: "second.jpg", mimeType: "image/jpeg", buffer: jpg });
  await page.waitForSelector("#wz-preview:not([hidden])");
  const webp = await makeImage(page, "image/webp", 1500, 1000);
  await page.setInputFiles("#wz-file", { name: "replaced.webp", mimeType: "image/webp", buffer: webp });
  await page.waitForFunction(() => document.getElementById("wz-fname").textContent === "replaced.webp");
  check(/WEBP · 1500×1000/.test(await page.textContent("#wz-fmeta")), "Replace Photo swaps the photo");
  await page.focus("#wz-frame");
  for (let i = 0; i < 5; i++) await page.keyboard.press("ArrowDown");

  // ---- close keeps the draft
  await page.click("#wz-close");
  check(!(await page.isVisible("#wizard")), "X closes the wizard");
  check((await api("/api/event-registry")).body.events.every((e) => !e.name.startsWith("UI check")), "nothing is saved before Create Event (no draft record)");
  await page.click("#nav button.create");
  check(await page.isVisible("#wz-form-2") && await page.textContent("#wz-fname") === "replaced.webp", "reopening continues where you left off, photo included");
  await page.click("#wz-back");
  check(await page.isVisible("#wz-draft") && await page.inputValue("#wz-form-1 [name=name]") === "UI check Wedding", "step 1 says you are continuing, with Start over");
  await page.click("#wz-next");

  // ---- create with a photo
  await page.click("#wz-create");
  await page.waitForFunction(() => /#\/e\/[^/]+\/overview/.test(location.hash), null, { timeout: 15000 });
  const slug1 = decodeURIComponent((await page.evaluate(() => location.hash)).split("/")[2]);
  let ev1 = (await api(`/api/event-registry/${slug1}`)).body;
  check(ev1 && ev1.name === "UI check Wedding" && ev1.event_type === "Wedding" && ev1.phase === "scheduled", "event created, scheduled, with its type", ev1 && ev1.phase);
  check(ev1 && ev1.starts_local.date === dayPlus(2) && ev1.starts_local.time === "18:00" && ev1.ends_local.time === "23:30", "start and end saved in venue time");
  check(ev1 && ev1.cover && ev1.cover.y === 60, "the photo was saved with its framing", ev1 && JSON.stringify(ev1.cover));
  check(ev1 && ev1.banquet_id === bq && ev1.banquet_name === "UI check Hall", "the event is in the chosen banquet");
  const cams1 = (await api(`/api/cameras?event=${slug1}`)).body.cameras;
  check(cams1.some((c) => c.name === "UI check camera"), "the banquet's enabled camera was assigned to the event automatically");
  await page.waitForSelector(".event-head .event-title");
  check(await page.textContent(".event-title") === "UI check Wedding", "the new event opens");
  check(await page.isVisible(".toast"), "a success message is shown", await page.textContent(".toast").catch(() => ""));
  const tabs = await page.$$eval(".tabs a", (a) => a.map((x) => x.textContent.trim()));
  check(tabs.join("|") === "Overview|Live Cameras|People|Activity|Event Settings", "event tabs: Overview, Live Cameras, People, Activity, Event Settings", tabs.join(", "));
  const head = await page.textContent(".event-head");
  check(/UI check Hall/.test(head), "header shows the banquet");
  check(/Wedding/.test(head) && /Scheduled/.test(head) && /(6:00\s?pm|18:00)/i.test(head) && /Events/.test(head), "header: back link, type, status and venue-time schedule");
  check(await page.evaluate(() => { const i = document.querySelector(".event-thumb img"); return !!i && i.complete && i.naturalWidth > 0; }), "header shows the cover thumbnail");
  await page.waitForTimeout(400);
  if (SHOTS) await shot(page, "1440-event-overview");

  // ---- create without a photo (Skip for Now), Other type, today
  await page.goto(`${URL}/#/events`);
  await page.waitForSelector(".ev-card");
  await page.click("main .page-head .btn.primary");
  await page.waitForSelector("#wizard[open]");
  check(!(await page.isVisible("#wz-draft")), "after creating, the wizard starts fresh");
  await page.fill("#wz-form-1 [name=name]", "UI check Naming Ceremony");
  await page.fill("#wz-form-1 [name=host]", "The Example family");
  await page.fill("#wz-form-1 [name=start_date]", vToday);
  await page.fill("#wz-form-1 [name=start_time]", "23:50");
  await page.fill("#wz-form-1 [name=end_date]", dayPlus(1));
  await page.fill("#wz-form-1 [name=end_time]", "01:00");
  await page.selectOption("#wz-form-1 [name=event_type]", "Other");
  await page.fill("#wz-form-1 [name=event_type_other]", "Naming ceremony");
  await page.click("#wz-banquet"); await page.fill("#wz-banquet", "UI check Hall"); await page.keyboard.press("Enter");
  await page.click("#wz-next");
  await page.click("#wz-skip");
  await page.waitForFunction(() => /#\/e\/[^/]+\/overview/.test(location.hash), null, { timeout: 15000 });
  const slug2 = decodeURIComponent((await page.evaluate(() => location.hash)).split("/")[2]);
  const ev2 = (await api(`/api/event-registry/${slug2}`)).body;
  check(ev2 && !ev2.cover && ev2.event_type_label === "Naming ceremony", "Skip for Now creates the event without a photo, with its Other type");
  check(!(await page.isVisible(".upload-error:not(:empty)")), "skipping shows no error");

  // Overlapping schedule is refused with a clear message, nothing saved.
  await page.click("#nav button.create");
  await page.fill("#wz-form-1 [name=name]", "UI check Overlap");
  await page.fill("#wz-form-1 [name=host]", "Overlap");
  await page.fill("#wz-form-1 [name=start_date]", dayPlus(2));
  await page.fill("#wz-form-1 [name=start_time]", "20:00");
  await page.fill("#wz-form-1 [name=end_date]", dayPlus(2));
  await page.fill("#wz-form-1 [name=end_time]", "22:00");
  await page.selectOption("#wz-form-1 [name=event_type]", "Birthday Party");
  await page.click("#wz-banquet"); await page.fill("#wz-banquet", "UI check Hall"); await page.keyboard.press("Enter");
  await page.click("#wz-next");
  await page.click("#wz-skip");
  await page.waitForFunction(() => document.getElementById("wz-error").textContent.length > 0);
  check(/wasn’t created/.test(await page.textContent("#wz-error")), "an overlapping schedule is refused in the wizard", await page.textContent("#wz-error"));
  check(await page.isVisible("#wizard"), "the wizard stays open with the details kept");
  await page.click("#wz-back");
  await page.fill("#wz-form-1 [name=start_date]", dayPlus(5));
  await page.fill("#wz-form-1 [name=end_date]", dayPlus(5));
  await page.fill("#wz-form-1 [name=name]", "UI check Birthday");
  await page.click("#wz-next");
  await page.click("#wz-skip");
  await page.waitForFunction((prev) => /#\/e\/[^/]+\/overview/.test(location.hash) && !location.hash.includes(prev), slug2, { timeout: 15000 });
  const slug3 = decodeURIComponent((await page.evaluate(() => location.hash)).split("/")[2]);

  // A past event (made through the API: it ran and ended).
  // Schedules in the past are refused, so this one is dated yesterday without
  // a schedule (like events made before scheduling existed), started and ended.
  const refused = await api("/api/event-registry", { method: "POST", body: JSON.stringify({ name: "UI check Past", host: "Past", request_id: `uicheck-p-${Date.now()}`, banquet_id: bq, event_type: "Anniversary", start_date: dayPlus(-1), start_time: "10:00", end_date: dayPlus(-1), end_time: "11:00" }) });
  check(refused.status === 400, "a schedule that has already ended is refused by the server", refused.body && refused.body.detail);
  const past = await api("/api/event-registry", { method: "POST", body: JSON.stringify({ name: "UI check Anniversary", host: "Past", request_id: `uicheck-${Date.now()}`, banquet_id: bq, event_type: "Anniversary", event_date: dayPlus(-1) }) });
  const slug4 = past.body.slug;
  await api(`/api/event-registry/${slug4}/start`, { method: "POST" });
  await api(`/api/event-registry/${slug4}/stop`, { method: "POST" });
  const noHall = await api("/api/event-registry", { method: "POST", body: JSON.stringify({ name: "UI check No hall", host: "x", request_id: `uicheck-n-${Date.now()}`, event_type: "Other", event_type_other: "x", event_date: dayPlus(3) }) });
  check(noHall.status === 400, "an event without a banquet is refused by the server", noHall.body && noHall.body.detail);

  // ---- Events page: cards, grouping, filters
  await page.goto(`${URL}/#/events`);
  await page.waitForSelector(".ev-card");
  await page.waitForTimeout(500);
  const groups = await page.$$eval(".date-group .date-head .overline", (x) => x.map((e) => e.textContent));
  check(groups[0] === "Today" && groups.includes("Upcoming") && groups.includes("Yesterday"), "groups: Today, Upcoming, Yesterday", groups.join(", "));
  const card1 = page.locator(".ev-card", { hasText: "UI check Wedding" });
  const cardText = await card1.innerText();
  check(/UI check Hall/.test(cardText), "card shows the banquet");
  check(/Wedding/.test(cardText) && /Scheduled/.test(cardText) && /Unique guests/.test(cardText) && /Entries/.test(cardText) && /Camera/.test(cardText), "card: type, status, guests, entries, cameras");
  check(await card1.locator(".ev-cover img").evaluate((i) => i.complete && i.naturalWidth > 0), "card shows the cover photo");
  check(await page.locator(".ev-card", { hasText: "UI check Naming Ceremony" }).locator(".ph").count() === 1, "an event without a photo shows its type placeholder");
  const ratio = await card1.locator(".ev-cover").evaluate((e) => e.clientWidth / e.clientHeight);
  check(Math.abs(ratio - 1.5) < 0.02, "covers use a consistent 3:2 ratio", ratio.toFixed(3));
  if (SHOTS) await shot(page, "1440-events");
  await page.fill(".events-toolbar input[type=search]", "naming");
  await page.waitForTimeout(400);
  check(await page.locator(".ev-card").count() === 1, "search filters by name");
  check(/naming/.test(await page.evaluate(() => location.hash)), "filters are kept in the address");
  await page.fill(".events-toolbar input[type=search]", "");
  await page.selectOption(".events-toolbar select[name=type]", "Anniversary");
  await page.waitForTimeout(200);
  check(await page.locator(".ev-card").count() === 1 && /Anniversary/.test(await page.locator(".ev-card").innerText()), "type filter");
  await page.selectOption(".events-toolbar select[name=type]", "");
  await page.selectOption(".events-toolbar select[name=status]", "scheduled");
  await page.waitForTimeout(200);
  const sched = await page.$$eval(".ev-card .chip", (c) => c.map((x) => x.textContent));
  check(sched.length >= 3 && sched.every((t) => t === "Scheduled"), "status filter", sched.join(", "));
  await page.selectOption(".events-toolbar select[name=status]", "");
  await page.fill(".events-toolbar input[type=date]", dayPlus(5));
  await page.waitForTimeout(200);
  check(await page.locator(".ev-card").count() === 1, "date filter");
  await page.click(".filter-note button");
  await page.selectOption(".events-toolbar select[name=sort]", "oldest");
  await page.waitForTimeout(200);
  const orderOld = await page.$$eval(".date-group .date-head .overline", (x) => x.map((e) => e.textContent));
  check(orderOld[orderOld.length - 1] === "Today", "oldest first reverses the groups", orderOld.join(", "));
  await page.selectOption(".events-toolbar select[name=sort]", "");

  // ---- card menu, start now and end now (manual control next to the schedule)
  await card1.locator(".ev-menu-btn").click();
  const menu = await page.locator(".menu").innerText();
  check(/Open Event/.test(menu) && /Start Event Now/.test(menu) && /Delete Event/.test(menu), "card menu: Open, Start Now, Delete");
  await page.keyboard.press("Escape");

  // ---- Event Settings: cover replace, reposition, remove; schedule edit
  await page.goto(`${URL}/#/e/${slug2}/settings`);
  await page.waitForSelector(".cover-box");
  await page.setInputFiles(".cover-box input[type=file]", { name: "cover.jpg", mimeType: "image/jpeg", buffer: jpg });
  await page.waitForFunction(() => !!document.querySelector(".cover-box .cover-frame img"), null, { timeout: 15000 });
  check(!!(await api(`/api/event-registry/${slug2}`)).body.cover, "Event Settings: upload a photo");
  await page.focus(".cover-box .cover-frame");
  await page.keyboard.press("Shift+ArrowLeft");
  await page.waitForTimeout(1200);
  check((await api(`/api/event-registry/${slug2}`)).body.cover.x === 40, "Event Settings: reposition the photo (saved)");
  if (SHOTS) await shot(page, "1440-event-settings");
  await page.click(".cover-box button.danger-quiet");
  await page.waitForSelector("#confirm-dialog[open]");
  await page.click("#confirm-ok");
  await page.waitForFunction(() => !document.querySelector(".cover-box .cover-frame img"), null, { timeout: 15000 });
  check(!(await api(`/api/event-registry/${slug2}`)).body.cover, "Event Settings: remove the photo");
  await page.fill("form.block [name=end_time]", "02:00");
  await page.click("form.block button[type=submit]");
  await page.waitForTimeout(800);
  check((await api(`/api/event-registry/${slug2}`)).body.ends_local.time === "02:00", "Event Settings: change the end time");

  // ---- Activity shows the schedule history
  await page.goto(`${URL}/#/e/${slug1}/activity`);
  await page.waitForSelector(".schedule-log li");
  await page.waitForTimeout(500);
  check(/Scheduled/.test(await page.textContent(".schedule-log")), "Activity: start and end history lists the scheduling");

  // ---- a banquet with scheduled events can't be deleted; the events are listed
  const busy = await api(`/api/banquets/${bq}`, { method: "DELETE", body: JSON.stringify({ confirm: "UI check Hall" }) });
  check(busy.status === 409 && busy.body.detail.events.some((e) => e.slug === slug1), "deleting a banquet with scheduled events is refused and lists them", busy.body && JSON.stringify(busy.body.detail).slice(0, 120));
  await page.goto(`${URL}/#/banquets`);
  await page.waitForSelector(".bq-card:not(.skel-card)");
  await page.locator(".bq-card", { hasText: "UI check Hall" }).locator(".ev-menu-btn").click();
  await page.locator(".menu .danger").click();
  await page.waitForSelector("#confirm-dialog[open]");
  check(/can’t be deleted while/.test(await page.textContent("#confirm-body")), "the delete dialog says scheduled events block it");
  await page.fill("#confirm-type", "UI check Hall");
  await page.click("#confirm-ok");
  await page.waitForFunction(() => /still in use/.test(document.querySelector("#confirm-dialog[open] h2")?.textContent || ""), null, { timeout: 10000 });
  check(/UI check Wedding/.test(await page.textContent("#confirm-body")), "the blocking events are listed by name");
  if (SHOTS) await shot(page, "1440-banquet-in-use");
  await page.click("#confirm-ok");
  check((await api(`/api/banquets/${bq}`)).status === 200, "the banquet is kept");

  // ---- password never reached the browser
  check(leaked.length === 0, "no API response contained the camera password", leaked.join(", "));

  // ---- phone width
  const phone = await make({ width: 390, height: 844 });
  const p2 = await phone.newPage();
  p2.on("pageerror", (e) => errors.push(e.message));
  await signIn(p2);
  await p2.goto(`${URL}/#/events`);
  await p2.waitForSelector(".ev-card");
  await p2.waitForTimeout(400);
  check(!(await p2.isVisible("#side")) || await p2.evaluate(() => getComputedStyle(document.getElementById("side")).visibility === "hidden" || document.getElementById("side").getBoundingClientRect().right <= 0), "sidebar collapses on a phone");
  check(await p2.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "no sideways scrolling at 390 px");
  if (SHOTS) await shot(p2, "390-events");
  await p2.click("#menu-open");
  await p2.waitForTimeout(300);
  check(await p2.evaluate(() => document.getElementById("side").getBoundingClientRect().left >= 0), "the menu button opens the sidebar");
  if (SHOTS) await shot(p2, "390-menu");
  await p2.keyboard.press("Escape");
  await p2.click("main .page-head .btn.primary");
  await p2.waitForSelector("#wizard[open]");
  await p2.waitForTimeout(400);
  check(await p2.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "wizard fits a phone");
  if (SHOTS) await shot(p2, "390-wizard-step1");
  await p2.fill("#wz-form-1 [name=name]", "UI check Phone");
  await p2.fill("#wz-form-1 [name=host]", "Phone");
  await p2.fill("#wz-form-1 [name=start_date]", dayPlus(9));
  await p2.selectOption("#wz-form-1 [name=event_type]", "Engagement");
  await p2.click("#wz-banquet"); await p2.fill("#wz-banquet", "UI check Hall"); await p2.keyboard.press("Enter");
  await p2.click("#wz-next");
  await p2.waitForTimeout(400);
  check(await p2.isVisible("#wz-choose"), "step 2 shows the Choose Photo button on a phone");
  if (SHOTS) await shot(p2, "390-wizard-step2");
  await p2.click("#wz-close");
  await p2.goto(`${URL}/#/e/${slug1}/overview`);
  await p2.waitForSelector(".event-title");
  await p2.waitForTimeout(400);
  check(await p2.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "event workspace fits a phone");
  if (SHOTS) await shot(p2, "390-event-overview");
  await phone.close();

  // ---- delete: typed name required; other events untouched
  await page.goto(`${URL}/#/events`);
  await page.waitForSelector(".ev-card");
  const c3 = page.locator(".ev-card", { hasText: "UI check Birthday" });
  await c3.locator(".ev-menu-btn").click();
  await page.locator(".menu .danger").click();
  await page.waitForSelector("#confirm-dialog[open]");
  const body = await page.textContent("#confirm-body");
  check(/guest photographs/i.test(body) && /cover photograph/i.test(body) && /Banquet Setup and other events/.test(body), "delete confirmation lists what will be removed");
  check(await page.isDisabled("#confirm-ok"), "Delete stays disabled until the name is typed");
  if (SHOTS) await shot(page, "1440-delete-confirm");
  await page.fill("#confirm-type", "UI check");
  check(await page.isDisabled("#confirm-ok"), "a partial name doesn't enable Delete");
  await page.fill("#confirm-type", "UI check Birthday");
  await page.click("#confirm-ok");
  await page.waitForFunction(() => ![...document.querySelectorAll(".ev-card")].some((c) => c.textContent.includes("UI check Birthday")), null, { timeout: 40000 });
  const gone = await api(`/api/event-registry/${slug3}`);
  check(gone.status === 404, "the event is deleted", `HTTP ${gone.status}`);
  check((await api(`/api/event-registry/${slug1}`)).status === 200 && (await api(`/api/event-registry/${slug2}`)).status === 200, "the other events are untouched");
  check((await api(`/api/banquets/${bq}/cameras`)).body.cameras.some((c) => c.name === "UI check camera"), "the banquet's cameras are untouched");

  check(errors.length === 0, "no JavaScript errors", errors.slice(0, 3).join(" | "));

  // ---- clean up (unless keeping the events for screenshots)
  if (!process.env.HC_KEEP) {
    for (const [s, n] of [[slug1, "UI check Wedding"], [slug2, "UI check Naming Ceremony"], [slug4, "UI check Anniversary"]]) await api(`/api/event-registry/${s}`, { method: "DELETE", body: JSON.stringify({ confirm: n }) });
    const del = await api(`/api/banquets/${bq}`, { method: "DELETE", body: JSON.stringify({ confirm: "UI check Hall" }) });
    if (del.status !== 200) console.log(`note: banquet UI check Hall not removed (HTTP ${del.status})`);
  }
  await browser.close();
  console.log(failures ? `\n${failures} check(s) FAILED` : "\nAll checks passed");
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
