// Browser check of Camera Setup (the venue's permanent cameras) against a
// running dashboard and a REAL camera or network video stream.
//
//   HC_URL=http://localhost:8000 HC_PASSWORD=... \
//   HC_SOURCE="rtsp://user:pass@192.168.1.64:554/Streaming/Channels/102" \
//   node tests/frontend/cameras_check.js
//
// Needs Node and Playwright (npm i playwright). It adds a camera called
// "Camera check" through the page, tests it, edits it, turns it off and on,
// and removes it again. Other cameras and all events are left alone.
// Fails if the camera password ever reaches the browser.

const { chromium } = require("playwright");

const URL = process.env.HC_URL || "http://localhost:8000";
const USER = process.env.HC_USER || "admin";
const PASSWORD = process.env.HC_PASSWORD;
const SOURCE = process.env.HC_SOURCE;
const SHOTS = process.env.HC_SHOTS || "";
if (!PASSWORD || !SOURCE) {
  console.error("Set HC_PASSWORD (dashboard) and HC_SOURCE (camera link).");
  process.exit(2);
}
const secret = (SOURCE.match(/^[a-z]+:\/\/[^:/@]+:([^@]+)@/i) || [])[1] || null;
const NAME = "Camera check";

let failures = 0;
const check = (ok, what, extra = "") => {
  console.log(`${ok ? "PASS" : "FAIL"}  ${what}${extra ? `  (${extra})` : ""}`);
  if (!ok) failures++;
};

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ httpCredentials: { username: USER, password: PASSWORD }, viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  const errors = [], leaked = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("response", async (r) => {
    if (!secret || !r.url().includes("/api/") || r.url().includes("/stream")) return;
    try { if ((await r.text()).includes(secret)) leaked.push(r.url()); } catch { /* binary */ }
  });
  page.on("websocket", (ws) => ws.on("framereceived", (f) => { if (secret && String(f.payload).includes(secret)) leaked.push(ws.url()); }));
  const setup = () => page.evaluate(async () => (await (await fetch("/api/camera-setup")).json()).cameras);
  const row = () => page.locator(".cam-row", { hasText: NAME });

  await page.goto(`${URL}/#/cameras`);
  await page.waitForSelector("main h1");
  check((await page.textContent("main h1")) === "Camera Setup", "Camera Setup page opens");
  if ((await setup()).some((c) => c.name === NAME)) { console.error(`A camera called "${NAME}" already exists; remove it first.`); process.exit(2); }

  // Add.
  await page.getByRole("button", { name: /^Add (camera|your first camera)$/ }).first().click();
  await page.waitForSelector("#cam-dialog[open]");
  await page.fill("#cam-form [name=name]", NAME);
  await page.fill("#cam-form [name=location]", "Check");
  await page.fill("#cam-form [name=source]", SOURCE);
  await page.check("#cam-form [name=role][value=entry]");
  await page.click("#test-btn");
  await page.waitForFunction(() => !/Connecting/.test(document.getElementById("test-result").textContent) && document.getElementById("test-result").textContent.length > 3, null, { timeout: 40000 });
  const t = await page.textContent("#test-result");
  check(/Connected/.test(t), "test connection shows a picture", t);
  check(await page.evaluate(() => document.getElementById("zone-img").naturalWidth > 0), "camera picture shown for the counting line");
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/cameras-dialog.png` });
  await page.click("#save-camera");
  await page.waitForSelector("#cam-dialog:not([open])", { state: "attached" });
  await row().waitFor();
  const cam = (await setup()).find((c) => c.name === NAME);
  check(!!cam && cam.role === "entry" && cam.location === "Check", "camera saved with its zone and role");
  check(!!cam && (!secret || cam.source.includes("****")), "saved link comes back with the password masked", cam && cam.source);

  // Test from the list: the result is remembered.
  await row().getByRole("button", { name: "Test", exact: true }).click();
  await page.waitForFunction((n) => [...document.querySelectorAll(".cam-row")].some((r) => r.textContent.includes(n) && /Worked|Failed/.test(r.textContent)), NAME, { timeout: 40000 });
  check(/Tested/.test(await row().textContent()), "test result shown in the list");

  // Edit, keeping the saved password (the link still shows ****).
  await row().getByRole("button", { name: "Edit" }).click();
  await page.waitForSelector("#cam-dialog[open]");
  check(!secret || !(await page.inputValue("#cam-form [name=source]")).includes(secret), "edit form never shows the password");
  await page.fill("#cam-form [name=location]", "Check 2");
  await page.click("#save-camera");
  await page.waitForSelector("#cam-dialog:not([open])", { state: "attached" });
  await page.waitForTimeout(800);
  const edited = (await setup()).find((c) => c.name === NAME);
  check(edited && edited.location === "Check 2", "edit saved");

  // Off and on.
  await row().locator("input[type=checkbox]").uncheck();
  await page.waitForTimeout(800);
  check((await setup()).find((c) => c.name === NAME).enabled === false, "camera can be turned off");
  await row().locator("input[type=checkbox]").check();
  await page.waitForTimeout(800);

  // Remove (asks first).
  await row().getByRole("button", { name: "Edit" }).click();
  await page.click("#delete-camera");
  await page.waitForSelector("#confirm-dialog[open]");
  await page.click("#confirm-ok");
  await page.waitForTimeout(1200);
  check(!(await setup()).some((c) => c.name === NAME), "camera removed after confirming");

  check(errors.length === 0, "no JavaScript errors", errors.join(" | "));
  check(leaked.length === 0, "camera password never reached the browser", leaked.join(", "));
  await browser.close();
  console.log(failures ? `\n${failures} check(s) FAILED` : "\nAll checks passed");
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
