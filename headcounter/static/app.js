/* Headcounter dashboard. Plain JavaScript, no build step.
 *
 * Two levels (see docs/design-system.md):
 *   app:   #/events, #/cameras (Camera Setup), #/settings
 *   event: #/e/<event-id>/overview | live | people | people/<GUEST_001> | people/review | activity | settings
 * Live data: /ws/cameras (camera health, person boxes, activity of the running
 * event). Video: /api/cameras/<id>/stream (MJPEG). Everything shown comes from
 * the server; nothing here is simulated.
 */
"use strict";

/* ------------------------------------------------------------------ helpers */
const $ = (id) => document.getElementById(id);
function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") e.className = v;
      else if (k === "text") e.textContent = v;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else if (k === "dataset") Object.assign(e.dataset, v);
      else e.setAttribute(k, v === true ? "" : v);
    }
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined && k !== false) e.append(k.nodeType ? k : String(k));
  return e;
}
const enc = encodeURIComponent;
async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!r.ok) {
    let msg = r.statusText || `Error ${r.status}`;
    try { const d = await r.json(); msg = typeof d.detail === "string" ? d.detail : msg; } catch (e) { /* not json */ }
    const err = new Error(msg); err.status = r.status; throw err;
  }
  return r.status === 204 ? null : r.json();
}
const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body || {}) });
const wsUrl = (path) => (location.protocol === "https:" ? "wss://" : "ws://") + location.host + path;
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
const fmtNum = (n) => (n === null || n === undefined ? "–" : new Intl.NumberFormat().format(n));
const T = {
  time: new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" }),
  timeS: new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" }),
  date: new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" }),
  dateTime: new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }),
};
const fmtTime = (t) => (t ? T.time.format(new Date(t * 1000)) : "–");
const fmtTimeS = (t) => (t ? T.timeS.format(new Date(t * 1000)) : "–");
const fmtDateTime = (t) => (t ? T.dateTime.format(new Date(t * 1000)) : "–");
const fmtDay = (iso) => (iso ? T.date.format(new Date(`${iso}T12:00:00`)) : "No date");
const fmtAgo = (t) => {
  if (!t) return "never";
  const s = Math.max(0, Date.now() / 1000 - t);
  if (s < 5) return "just now";
  if (s < 60) return `${Math.round(s)} s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  return fmtDateTime(t);
};
const todayIso = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
/* GUEST_012 -> G-0012 (display only; the server keeps GUEST_012). */
const code = (pid) => { const m = /^GUEST_0*([0-9]+)$/.exec(pid || ""); return m ? `G-${m[1].padStart(4, "0")}` : pid || ""; };
const codes = (text) => String(text || "").replace(/GUEST_0*([0-9]+)/g, (_, n) => `G-${n.padStart(4, "0")}`);
const pidFrom = (text) => { const m = /([0-9]+)\s*$/.exec(String(text || "").trim()); return m ? `GUEST_${String(Number(m[1])).padStart(3, "0")}` : null; };
const pct = (c) => (c === null || c === undefined ? "" : `${Math.round(c * 100)}%`);

let toastTimer;
function toast(text) {
  document.querySelector(".toast")?.remove();
  const t = h("div", { class: "toast", role: "status" }, text);
  document.body.append(t); clearTimeout(toastTimer); toastTimer = setTimeout(() => t.remove(), 3200);
}
for (const d of document.querySelectorAll("dialog")) {
  d.addEventListener("click", (e) => { if (e.target.closest("[data-close]")) d.close(); });
}

/* Confirmation dialog. typeWord: the user must type it to enable the action. */
function confirmDialog({ title, body, ok, danger = false, typeWord = null, typeLabel = "" }) {
  return new Promise((resolve) => {
    const d = $("confirm-dialog");
    $("confirm-title").textContent = title;
    const b = $("confirm-body"); b.innerHTML = ""; for (const p of [].concat(body)) b.append(typeof p === "string" ? h("p", null, p) : p);
    $("confirm-ok").textContent = ok; $("confirm-ok").className = `btn ${danger ? "danger" : "primary"}`;
    $("confirm-error").textContent = "";
    const input = $("confirm-type");
    $("confirm-type-wrap").hidden = !typeWord; input.value = "";
    $("confirm-type-label").textContent = typeLabel;
    const check = () => { $("confirm-ok").disabled = !!typeWord && input.value.trim().toUpperCase() !== typeWord.toUpperCase(); };
    input.oninput = check; check();
    const form = $("confirm-form");
    form.onsubmit = (e) => { e.preventDefault(); if ($("confirm-ok").disabled) return; d.close("ok"); };
    d.onclose = () => resolve(d.returnValue === "ok");
    d.returnValue = "";
    d.showModal();
    (typeWord ? input : $("confirm-ok")).focus();
  });
}
function promptDialog({ title, body, label, ok, placeholder = "" }) {
  return new Promise((resolve) => {
    const d = $("confirm-dialog");
    $("confirm-title").textContent = title;
    const b = $("confirm-body"); b.innerHTML = ""; if (body) b.append(h("p", null, body));
    $("confirm-ok").textContent = ok; $("confirm-ok").className = "btn primary"; $("confirm-ok").disabled = false;
    $("confirm-error").textContent = "";
    const input = $("confirm-type"); $("confirm-type-wrap").hidden = false; input.value = ""; input.placeholder = placeholder;
    $("confirm-type-label").textContent = label; input.oninput = null;
    $("confirm-form").onsubmit = (e) => { e.preventDefault(); if (!input.value.trim()) return; d.close("ok"); };
    d.onclose = () => { input.placeholder = ""; resolve(d.returnValue === "ok" ? input.value.trim() : null); };
    d.returnValue = ""; d.showModal(); input.focus();
  });
}

/* --------------------------------------------------------------- appearance */
const THEME_KEY = "headcounter-theme";
const THEMES = ["light", "dark", "system"];
function applyTheme(choice) {
  const theme = THEMES.includes(choice) ? choice : "light";
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem(THEME_KEY, theme); } catch (e) { /* private mode: this visit only */ }
}
applyTheme(document.documentElement.dataset.theme);
/* The large figure on the event Overview. Unique guests stays the default. */
const COUNT_KEY = "headcounter-count";
const COUNT_MODES = ["unique", "total"];
function applyCountMode(choice) {
  const mode = COUNT_MODES.includes(choice) ? choice : "unique";
  document.documentElement.dataset.count = mode;
  try { localStorage.setItem(COUNT_KEY, mode); } catch (e) { /* private mode: this visit only */ }
  for (const b of document.querySelectorAll("[data-count-mode]")) b.setAttribute("aria-pressed", String(b.dataset.countMode === mode));
}
applyCountMode(document.documentElement.dataset.count);

/* -------------------------------------------------------------------- state */
const S = {
  events: [], running: null, loaded: false, loadError: "",
  procOnline: false,
  live: {}, dets: {}, feed: [], summary: {},   // the running event's live data (from /ws/cameras)
  ws: null,
  view: null,          // the route being shown
  cleanups: [],        // run when leaving a view
  eventCams: [],       // cameras of the event being shown
};
const evBySlug = (slug) => S.events.find((e) => e.slug === slug) || null;
const isRunning = (slug) => !!slug && S.running === slug;
const ROLE = { entry: "Entry", exit: "Exit", monitoring: "Monitoring" };
const STATUS = {
  running: ["Running", "ok"], setup: ["Setting up", ""], stopped: ["Stopped", ""],
  ONLINE: ["Online", "ok"], CONNECTING: ["Connecting", "warn"], OFFLINE: ["Offline", "bad"], DISABLED: ["Disabled", ""],
  "EVENT STOPPED": ["Not running", ""], TESTED: ["Tested", "ok"], "TEST FAILED": ["Test failed", "bad"], "NOT TESTED": ["Not tested", "warn"],
  inside: ["Inside", "ok"], exited: ["Left", ""], unknown: ["Not sure", "warn"],
};
const chip = (key) => { const [text, cls] = STATUS[key] || [key, ""]; return h("span", { class: `chip ${cls}` }, text); };
const zoneBadge = (z) => h("span", { class: "zone" }, z);
const EVENT_LABELS = {
  guest_new: "New guest", guest_matched: "Guest recognised", guest_merged: "Guests merged", photo_captured: "Photo captured",
  match_uncertain: "Uncertain match", review_queued: "Sent for review", zone_entered: "Entered area",
  entry_confirmed: "Entry confirmed", exit_confirmed: "Exit confirmed", crossing_ignored: "Crossing ignored",
  crossing_unresolved: "Crossing not counted", line_crossed: "Line crossed (raw)",
  track_created: "Camera track started", track_updated: "Camera track updated", track_lost: "Left camera view",
  camera_connecting: "Camera connecting", camera_connected: "Camera connected", camera_reconnected: "Camera reconnected",
  camera_disconnected: "Camera disconnected",
};
const GUEST_TYPES = new Set(["guest_new", "guest_matched", "guest_merged", "photo_captured", "match_uncertain", "review_queued",
  "entry_confirmed", "exit_confirmed", "crossing_unresolved", "zone_entered", "camera_connected", "camera_reconnected", "camera_disconnected"]);

/* -------------------------------------------------------------------- data */
async function loadEvents() {
  try {
    const d = await api("/api/event-registry");
    S.events = d.events; S.running = d.running; S.loaded = true; S.loadError = "";
  } catch (e) { S.loadError = e.message; }
  renderRail();
  return S.events;
}
function setProcessor(online) {
  S.procOnline = !!online;
  $("proc-dot").className = `dot ${online ? "on" : "off"}`;
  $("proc-text").textContent = online ? "Camera processor running" : "Camera processor not running";
}
const camName = (id) => (S.eventCams.find((c) => c.id === id) || {}).name || (S.live[id] || {}).name || id;
const camZone = (id) => { const c = S.eventCams.find((x) => x.id === id); return c ? c.location || c.name || c.id : id; };

/* Live connection (always on: processor status, activity and boxes for the running event). */
const liveListeners = new Set();
function connectCameras() {
  if (S.ws && S.ws.readyState <= 1) return;
  const ws = new WebSocket(wsUrl("/ws/cameras"));
  S.ws = ws;
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.type === "state") {
      setProcessor(m.processor_online);
      S.live = m.cameras || {}; S.dets = m.detections || {};
      for (const d of Object.values(S.dets)) d.rx = Date.now() / 1000;
      S.feed = (m.events || []).slice(-300);
      if (m.summary) S.summary = m.summary;
    } else if (m.type === "update") {
      Object.assign(S.live, m.cameras || {});
      for (const [id, d] of Object.entries(m.detections || {})) { d.rx = Date.now() / 1000; S.dets[id] = d; }
      for (const ev of m.events || []) { S.feed.push(ev); if (S.feed.length > 300) S.feed.shift(); }
      if (m.summary) S.summary = { ...S.summary, ...m.summary };
    } else if (m.type === "processor") {
      setProcessor(m.online);
    }
    for (const fn of liveListeners) { try { fn(m); } catch (err) { console.error(err); } }
  };
  ws.onclose = () => { setProcessor(false); setTimeout(connectCameras, 3000); };
}
function onLive(fn) { liveListeners.add(fn); S.cleanups.push(() => liveListeners.delete(fn)); }
function every(ms, fn) { const t = setInterval(fn, ms); S.cleanups.push(() => clearInterval(t)); }

/* ------------------------------------------------------------------ routing */
function parseRoute() {
  const raw = location.hash.replace(/^#\/?/, "");
  const parts = raw.split("/").filter(Boolean).map(decodeURIComponent);
  if (parts[0] === "e" && parts[1]) {
    const sub = parts[2] || "overview";
    return { level: "event", slug: parts[1], page: ["overview", "live", "people", "activity", "settings"].includes(sub) ? sub : "overview", rest: parts.slice(3) };
  }
  if (["events", "cameras", "settings"].includes(parts[0])) return { level: "app", page: parts[0], rest: parts.slice(1) };
  return null;
}
/* Old links (#event, #people, ?event=...) keep working. */
function legacyRoute() {
  const params = new URLSearchParams(location.search);
  const old = location.hash.replace(/^#/, "").split("/")[0];
  const slug = params.get("event") || S.running;
  const map = { event: "overview", dashboard: "overview", people: "people", logs: "activity", analytics: "overview", cameras: "live" };
  if (slug && map[old]) return `#/e/${enc(slug)}/${map[old]}`;
  if (old === "settings") return "#/settings";
  if (slug && params.get("event")) return `#/e/${enc(slug)}/overview`;
  return "#/events";
}
function route() {
  const r = parseRoute();
  if (!r) { history.replaceState(null, "", location.pathname + legacyRoute()); return route(); }
  for (const fn of S.cleanups.splice(0)) { try { fn(); } catch (e) { /* ignore */ } }
  S.view = r;
  renderRail();
  const main = $("main"); main.innerHTML = "";
  const view = r.level === "event" ? renderEventView : { events: renderEvents, cameras: renderCameraSetup, settings: renderSettings }[r.page];
  view(main, r);
  window.scrollTo(0, 0);
  if (document.activeElement && document.activeElement !== document.body && !main.contains(document.activeElement)) main.focus({ preventScroll: true });
}
window.addEventListener("hashchange", route);

function renderRail() {
  const r = S.view; if (!r) return;
  const nav = $("nav"); nav.innerHTML = "";
  const link = (href, label, current, extra) => nav.append(h("a", { href, "aria-current": current ? "page" : null }, h("span", null, label), extra || null));
  if (r.level === "event") {
    const ev = evBySlug(r.slug);
    $("rail-event").hidden = false;
    $("rail-event-name").textContent = ev ? ev.name : r.slug;
    $("rail-event-meta").textContent = ev ? [ev.event_date ? fmtDay(ev.event_date) : null, (STATUS[ev.status] || [ev.status])[0]].filter(Boolean).join(" · ") : "";
    const base = `#/e/${enc(r.slug)}`;
    link(`${base}/overview`, "Overview", r.page === "overview");
    link(`${base}/live`, "Live cameras", r.page === "live");
    const pending = isRunning(r.slug) ? S.summary.pending_review : null;
    link(`${base}/people`, "People", r.page === "people", pending ? h("span", { class: "count", title: "Waiting for review" }, pending) : null);
    link(`${base}/activity`, "Activity", r.page === "activity");
    link(`${base}/settings`, "Event settings", r.page === "settings");
  } else {
    $("rail-event").hidden = true;
    link("#/events", "Events", r.page === "events");
    link("#/cameras", "Camera Setup", r.page === "cameras");
    link("#/settings", "Settings", r.page === "settings");
  }
}

/* ================================================================ EVENTS */
function renderEvents(main) {
  const page = h("div", { class: "page" });
  const createBtn = h("button", { type: "button", class: "btn primary", onclick: openEventDialog }, "Create event");
  page.append(h("header", { class: "page-head" },
    h("div", null, h("h1", null, "Events"), h("p", { class: "lede" }, "Each wedding or function has its own guests, photos and activity.")),
    h("div", { class: "actions" }, createBtn)));
  const body = h("div", { class: "event-groups" }, skeletonRows(3));
  page.append(body); main.append(page);
  const draw = () => {
    body.innerHTML = "";
    if (S.loadError && !S.loaded) { body.append(h("div", { class: "error-box" }, `Could not load events: ${S.loadError}`)); return; }
    if (!S.events.length) {
      body.append(h("div", { class: "card empty" }, h("h2", null, "No events yet"),
        h("p", null, "Create your first event. It picks up the cameras from Camera Setup, and guests appear here once the event is running."),
        h("button", { type: "button", class: "btn primary", onclick: openEventDialog }, "Create event")));
      return;
    }
    const today = todayIso();
    const rank = (e) => (e.status === "running" ? 0 : e.event_date === today ? 1 : e.event_date && e.event_date > today ? 2 : 3);
    const sorted = S.events.slice().sort((a, b) => rank(a) - rank(b)
      || (rank(a) === 2 ? (a.event_date || "").localeCompare(b.event_date || "") : (b.event_date || "").localeCompare(a.event_date || ""))
      || (b.created_at || 0) - (a.created_at || 0));
    const groups = [["Today", (e) => rank(e) <= 1], ["Upcoming", (e) => rank(e) === 2], ["Earlier", (e) => rank(e) === 3]];
    for (const [title, test] of groups) {
      const list = sorted.filter(test); if (!list.length) continue;
      body.append(h("section", { class: "section" }, h("div", { class: "section-head" }, h("h2", null, title), h("p", null, plural(list.length, "event"))),
        h("div", { class: "event-list" }, list.map(eventRow))));
    }
  };
  if (S.loaded) draw();
  loadEvents().then(draw);
  every(10000, () => loadEvents().then(draw));
}
function skeletonRows(n) { return Array.from({ length: n }, () => h("div", { class: "card skel", style: "height:84px" })); }
function eventRow(ev) {
  const running = ev.status === "running";
  const today = ev.event_date === todayIso();
  let camText;
  if (running) {
    const ids = Object.keys(S.live);
    const online = ids.filter((id) => (S.live[id] || {}).status === "ONLINE").length;
    camText = S.procOnline ? `${online} / ${ev.enabled_cameras}` : `0 / ${ev.enabled_cameras}`;
  } else camText = String(ev.enabled_cameras ?? ev.cameras);
  return h("article", { class: `card event-row${today ? " today" : ""}${running ? " running" : ""}` },
    h("div", null,
      h("h2", null, h("a", { href: `#/e/${enc(ev.slug)}/overview` }, ev.name)),
      h("p", { class: "who" }, h("span", null, ev.host || "No host"), h("span", { class: "muted" }, "·"),
        today ? h("span", { class: "today-tag" }, "Today") : h("span", null, fmtDay(ev.event_date)))),
    h("div", { class: "event-stats" },
      h("div", null, h("b", null, fmtNum(ev.guests)), h("span", null, "Unique guests")),
      h("div", null, h("b", null, fmtNum(ev.entries)), h("span", null, "Confirmed entries")),
      h("div", null, h("b", null, camText), h("span", null, running ? "Cameras online" : "Cameras"))),
    h("div", { class: "row-actions" }, chip(ev.status), startStopButton(ev, true)));
}
function startStopButton(ev, small) {
  const running = ev.status === "running";
  const b = h("button", { type: "button", class: `btn${small ? " small" : ""}${running ? " danger-quiet" : ""}` }, running ? "Stop" : "Start");
  if (!small) b.textContent = running ? "Stop event" : "Start event";
  b.onclick = async () => {
    if (running) {
      const ok = await confirmDialog({ title: `Stop “${ev.name}”?`, body: "Cameras disconnect and counting stops. Guests, photos and totals are kept, and you can start the event again later.", ok: "Stop event", danger: true });
      if (!ok) return;
    } else if (S.running && S.running !== ev.slug) {
      const other = evBySlug(S.running);
      const ok = await confirmDialog({ title: `Start “${ev.name}”?`, body: `Only one event runs at a time, so “${other ? other.name : S.running}” will be stopped first. Its guests and photos are kept.`, ok: "Stop the other and start" });
      if (!ok) return;
    }
    b.disabled = true; b.textContent = running ? "Stopping…" : "Starting…";
    try { await post(`/api/event-registry/${enc(ev.slug)}/${running ? "stop" : "start"}`); toast(running ? "Event stopped" : "Event started: cameras connect within a few seconds"); }
    catch (e) { toast(e.message); }
    await loadEvents(); route();
  };
  return b;
}

/* create event */
let eventRequestId = null;
function newRequestId() { const a = new Uint8Array(16); crypto.getRandomValues(a); return Array.from(a, (x) => x.toString(16).padStart(2, "0")).join(""); }
async function openEventDialog() {
  const f = $("event-form"); f.reset(); eventRequestId = null;
  f.event_date.value = todayIso(); $("event-error").textContent = "";
  $("event-create").disabled = false; $("event-create").textContent = "Create event";
  $("event-cams-note").textContent = "Use the cameras from Camera Setup";
  $("event-dialog").showModal(); f.name.focus();
  try {
    const d = await api("/api/camera-setup");
    const n = d.cameras.filter((c) => c.enabled).length;
    $("event-cams-note").textContent = n ? `Use the ${plural(n, "enabled camera")} from Camera Setup` : "Use the cameras from Camera Setup (none enabled yet)";
  } catch (e) { /* keep the generic text */ }
}
for (const inp of $("event-form").querySelectorAll("input")) inp.addEventListener("input", () => { eventRequestId = null; });
$("event-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = $("event-form"), btn = $("event-create"), err = $("event-error");
  if (btn.disabled) return;
  const body = { name: f.name.value.trim(), host: f.host.value.trim(), event_date: f.event_date.value || null, use_saved_cameras: f.use_saved_cameras.checked };
  err.textContent = "";
  if (!body.name) { err.textContent = "Enter the event name."; f.name.focus(); return; }
  if (!body.host) { err.textContent = "Enter the host."; f.host.focus(); return; }
  eventRequestId = eventRequestId || newRequestId();   // retries never make two events
  body.request_id = eventRequestId;
  btn.disabled = true; btn.textContent = "Creating…";
  try {
    const ev = await post("/api/event-registry", body);
    $("event-dialog").close(); await loadEvents();
    location.hash = `#/e/${enc(ev.slug)}/overview`;
  } catch (x) { err.textContent = x.message; btn.disabled = false; btn.textContent = "Create event"; }
});

/* ========================================================== CAMERA SETUP */
function renderCameraSetup(main) {
  const page = h("div", { class: "page" });
  page.append(h("header", { class: "page-head" },
    h("div", null, h("h1", null, "Camera Setup"),
      h("p", { class: "lede" }, "The venue’s cameras, set up once. Every new event copies the enabled cameras, so changes here never affect an event that already exists or is running.")),
    h("div", { class: "actions" }, h("button", { type: "button", class: "btn primary", onclick: () => openCameraDialog({ mode: "setup", cam: null, onSaved: load }) }, "Add camera"))));
  const body = h("div", { class: "cam-list" }, skeletonRows(3));
  page.append(body); main.append(page);
  async function load() {
    let d;
    try { d = await api("/api/camera-setup"); } catch (e) { body.innerHTML = ""; body.append(h("div", { class: "error-box" }, `Could not load cameras: ${e.message}`)); return; }
    setProcessor(d.processor_online);
    body.innerHTML = "";
    if (!d.cameras.length) {
      body.append(h("div", { class: "card empty" }, h("h2", null, "No cameras yet"),
        h("p", null, "Add each CCTV camera once. You need its RTSP link from the recorder, for example:"),
        h("ol", null,
          h("li", null, "Hikvision sub-stream: ", h("span", { class: "mono" }, "rtsp://user:password@192.168.1.64:554/Streaming/Channels/102")),
          h("li", null, "Dahua sub-stream: ", h("span", { class: "mono" }, "rtsp://user:password@192.168.1.108:554/cam/realmonitor?channel=1&subtype=1")),
          h("li", null, "Choose Entry for the door guests come in by, Exit for the way out, Monitoring for the hall or buffet.")),
        h("button", { type: "button", class: "btn primary", onclick: () => openCameraDialog({ mode: "setup", cam: null, onSaved: load }) }, "Add your first camera")));
      return;
    }
    d.cameras.forEach((c, i) => body.append(setupRow(c, i, d.cameras, load)));
  }
  load();
  every(15000, load);
}
function setupRow(c, i, all, reload) {
  const move = async (delta) => {
    const ids = all.map((x) => x.id); const j = i + delta;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    await post("/api/camera-setup/order", { ids }); reload();
  };
  const tested = c.test && c.test.at ? `${c.test.ok ? "Worked" : "Failed"} ${fmtAgo(c.test.at)}` : "Never tested";
  const usedBy = (c.events || []).length;
  const testBtn = h("button", { type: "button", class: "btn small" }, "Test");
  testBtn.onclick = async () => {
    testBtn.disabled = true; testBtn.textContent = "Testing…";
    try { const r = await post("/api/camera-setup/test", { camera_id: c.id }); toast(r.ok ? `${c.name}: connected, ${r.width}×${r.height}` : `${c.name}: ${r.error}`); }
    catch (e) { toast(e.message); }
    reload();
  };
  const toggle = h("label", { class: "check" }, h("input", { type: "checkbox", checked: c.enabled, "aria-label": `${c.name} enabled` }), h("span", null, "Enabled"));
  toggle.querySelector("input").onchange = async (e) => {
    try { await api(`/api/camera-setup/${enc(c.id)}`, { method: "PUT", body: JSON.stringify({ enabled: e.target.checked }) }); } catch (x) { toast(x.message); }
    reload();
  };
  return h("article", { class: `card cam-row${c.enabled ? "" : " off"}` },
    h("div", { style: "min-width:0" },
      h("h3", null, c.name, c.location ? zoneBadge(c.location) : null, chip(c.status)),
      h("p", { class: "link-text", title: "The password is hidden" }, c.source)),
    h("div", { class: "cam-facts" },
      h("div", null, h("span", null, "Role"), h("b", null, ROLE[c.role] || c.role)),
      h("div", null, h("span", null, "Last test"), h("b", null, tested)),
      h("div", null, h("span", null, "Used by"), h("b", { title: (c.events || []).map((e) => e.name).join(", ") }, usedBy ? plural(usedBy, "event") : "No events yet"))),
    h("div", { class: "row-actions" },
      toggle, testBtn,
      h("button", { type: "button", class: "btn small", onclick: () => openCameraDialog({ mode: "setup", cam: c, onSaved: reload }) }, "Edit"),
      h("span", { class: "order-btns" },
        h("button", { type: "button", "aria-label": `Move ${c.name} up`, disabled: i === 0, onclick: () => move(-1) }, "▲"),
        h("button", { type: "button", "aria-label": `Move ${c.name} down`, disabled: i === all.length - 1, onclick: () => move(1) }, "▼"))));
}

/* ============================================================== SETTINGS */
const SETTING_LABELS = {
  event_slug: "Event shown by default", device: "Graphics (DEVICE)", yolo_model: "Person detector (YOLO_MODEL)",
  yolo_confidence: "Detection confidence", detection_fps: "AI frames per second per camera", stream_fps: "Live video frames per second when AI is off",
  reid_matcher: "Person matching", reid_match_threshold: "Same guest at similarity ≥", reid_new_threshold: "New guest below similarity",
  min_track_frames: "Frames before a person is confirmed", min_track_seconds: "Seconds before a person is confirmed",
  crossing_debounce_seconds: "Repeat crossings ignored within (s)", retention_days: "Keep photos for (days, default)",
  photos_stored: "Photos stored", dashboard_user: "Dashboard user", redis: "Redis in use",
};
function renderSettings(main) {
  const page = h("div", { class: "page" });
  page.append(h("header", { class: "page-head" }, h("div", null, h("h1", null, "Settings"), h("p", { class: "lede" }, "Appearance, privacy and how this computer is set up."))));
  const theme = document.documentElement.dataset.theme;
  const themeSeg = h("div", { class: "seg", role: "group", "aria-label": "Appearance" },
    ["light", "dark", "system"].map((t) => h("button", { type: "button", "aria-pressed": String(theme === t), onclick: (e) => {
      applyTheme(t); for (const b of themeSeg.children) b.setAttribute("aria-pressed", String(b === e.currentTarget));
    } }, t === "system" ? "Match computer" : t[0].toUpperCase() + t.slice(1))));
  const countSeg = h("div", { class: "seg", role: "group", "aria-label": "Large number on the event overview" },
    h("button", { type: "button", "data-count-mode": "unique", onclick: () => applyCountMode("unique") }, "Unique guests"),
    h("button", { type: "button", "data-count-mode": "total", onclick: () => applyCountMode("total") }, "Total entries"));
  const sys = h("dl", { class: "kv" }, h("dt", null, "Loading…"), h("dd", null, ""));
  page.append(h("div", { class: "settings-grid" },
    h("div", { class: "label-col" }, h("h2", null, "Appearance"), h("p", null, "Light suits a bright office; dark suits a dim control room.")),
    h("div", { class: "block" }, themeSeg),
    h("div", { class: "label-col" }, h("h2", null, "Overview number"), h("p", null, "The large figure on each event’s overview.")),
    h("div", { class: "block" }, countSeg, h("p", { class: "hint" }, "Unique guests counts each person once. Total entries counts someone who leaves and comes back again.")),
    h("div", { class: "label-col" }, h("h2", null, "Privacy")),
    h("div", { class: "block prose" },
      h("p", null, "Guests are told apart by body appearance only (clothing, build). There is no face recognition and no names or contact details are stored."),
      h("p", null, "Photos and the appearance data stay on this computer, inside each event. Events never share guests or photos. Each event can set its own consent notice and how long photos are kept (Event settings); after that, photos are deleted automatically."),
      h("p", null, "Camera passwords stay on this computer and are never shown in the dashboard. The dashboard is protected by one password; it is meant for the venue’s own network, not the open internet.")),
    h("div", { class: "label-col" }, h("h2", null, "This computer"), h("p", null, "Read-only. Change these in the .env file, then restart.")),
    h("div", { class: "block" }, sys),
    h("div", { class: "label-col" }, h("h2", null, "Help")),
    h("div", { class: "block help prose" },
      h("p", null, "Change a setting: open the ", h("code", null, ".env"), " file in the Headcounter folder with Notepad, change the value, then run ", h("code", null, ".\\hc restart"), "."),
      h("p", null, "Forgot the dashboard password: in the Headcounter folder run ", h("code", null, ".\\hc reset-password"), ". It prints a new one."))));
  main.append(page);
  applyCountMode(document.documentElement.dataset.count);
  api("/api/settings").then((s) => {
    sys.innerHTML = "";
    for (const [k, v] of Object.entries(s)) sys.append(h("dt", null, SETTING_LABELS[k] || k), h("dd", null, typeof v === "boolean" ? (v ? "Yes" : "No") : String(v)));
  }).catch((e) => { sys.innerHTML = ""; sys.append(h("dt", null, e.message), h("dd", null, "")); });
}

/* =========================================================== EVENT VIEWS */
async function renderEventView(main, r) {
  if (!S.loaded) await loadEvents();
  const ev = evBySlug(r.slug);
  const page = h("div", { class: `page${r.page === "live" ? " full" : ""}` });
  main.append(page);
  if (!ev) {
    page.append(h("div", { class: "card empty" }, h("h2", null, "Event not found"), h("p", null, `There is no event with the ID ${r.slug}.`), h("a", { class: "btn", href: "#/events" }, "All events")));
    return;
  }
  page.append(eventHeader(ev));
  try { const d = await api(`/api/cameras?event=${enc(ev.slug)}`); S.eventCams = d.cameras; setProcessor(d.processor_online || S.procOnline); }
  catch (e) { S.eventCams = []; }
  if (S.view !== r) return;   // navigated away while loading
  const body = h("div", { class: "stack" });
  page.append(body);
  ({ overview: renderOverview, live: renderLive, people: renderPeople, activity: renderActivity, settings: renderEventSettings })[r.page](body, ev, r);
}
function eventHeader(ev) {
  const meta = h("p", { class: "event-meta" },
    h("span", null, ev.host || "No host"), h("span", { class: "sep" }, "·"),
    h("span", null, fmtDay(ev.event_date)), h("span", { class: "sep" }, "·"),
    h("span", null, "Event ID ", h("span", { class: "mono" }, ev.slug)));
  const status = h("div", { class: "actions" }, chip(ev.status), startStopButton(ev, false));
  return h("header", { class: "event-head" },
    h("a", { class: "btn quiet small only-narrow", href: "#/events", style: "justify-self:start;margin-left:-10px" }, "← All events"),
    h("div", { class: "event-head-top" }, h("div", null, h("h1", { class: "event-title" }, ev.name), meta), status));
}
function notRunningBanner(ev, what) {
  if (ev.status === "running") return null;
  return h("div", { class: "banner info" }, h("p", null, ev.status === "stopped"
    ? `This event has stopped. ${what}`
    : `This event hasn’t started yet. Start it when guests arrive; cameras connect within a few seconds.`), startStopButton(ev, true));
}

/* ------------------------------------------------------------- overview */
function renderOverview(body, ev) {
  if (ev.consent_notice) body.append(h("div", { class: "notice" }, h("p", { class: "overline" }, "Consent notice"), h("p", null, ev.consent_notice)));
  const banner = notRunningBanner(ev, "Totals below are final."); if (banner) body.append(banner);
  const N = {};
  const num = (k, cls) => (N[k] = h(cls === "hero" ? "p" : "b", { class: cls === "hero" ? "hero-num" : "stat-num", "aria-live": "polite" }, "–"));
  const hero = h("section", { class: "hero", "aria-label": "Counts" },
    h("div", { class: "card hero-lead" },
      h("div", { class: "seg", role: "group", "aria-label": "Large number" },
        h("button", { type: "button", "data-count-mode": "unique", onclick: () => applyCountMode("unique") }, "Unique guests"),
        h("button", { type: "button", "data-count-mode": "total", onclick: () => applyCountMode("total") }, "Total entries")),
      h("div", { class: "count-figure", "data-mode": "unique" }, num("unique", "hero"), h("p", { class: "hero-note" }, "Confirmed people, counted once each however often they are seen.")),
      h("div", { class: "count-figure", "data-mode": "total" }, h("p", { class: "hero-num", id: "total", "aria-live": "polite" }, "–"), h("p", { class: "hero-note" }, "Every confirmed entry. Someone who leaves and comes back is counted again."))),
    h("div", { class: "card flow" },
      h("div", null, h("span", { class: "overline" }, "Inside now"), num("inside"), h("span", { class: "stat-def" }, "Entered and not yet seen leaving")),
      h("div", null, h("span", { class: "overline" }, "Entries"), num("entries"), h("span", { class: "stat-def" }, "Confirmed crossings in at entry cameras")),
      h("div", null, h("span", { class: "overline" }, "Exits"), num("exits"), h("span", { class: "stat-def" }, "Confirmed crossings out at exit cameras"))));
  N.total = hero.querySelector("#total");
  const base = `#/e/${enc(ev.slug)}`;
  const ledger = h("section", { class: "card ledger", "aria-label": "Not counted and technical figures" },
    h("a", { href: `${base}/people/review`, id: "ov-review" }, h("span", { class: "overline" }, "Needs review"), num("review"), h("span", { class: "stat-def" }, "Unsure matches, not counted")),
    h("div", null, h("span", { class: "overline" }, "Crossings not counted"), num("unresolved"), h("span", { class: "stat-def" }, "By people not yet confirmed")),
    h("div", null, h("span", { class: "overline" }, "Zone observations"), num("observations"), h("span", { class: "stat-def" }, "Times a guest was seen in an area")),
    h("div", null, h("span", { class: "overline" }, "Raw detections"), num("raw"), h("span", { class: "stat-def" }, "Person boxes in frames. Technical only")));
  body.append(hero, ledger);
  applyCountMode(document.documentElement.dataset.count);   // mark the selected option, now it is on the page

  const zonesBody = h("tbody", null, h("tr", { class: "empty-row" }, h("td", { colspan: 4 }, "Loading…")));
  const camList = h("ul", { class: "plain cam-status-list" });
  const feed = h("ol", { class: "plain feed" });
  body.append(h("div", { class: "split" },
    h("section", { class: "section" },
      h("div", { class: "section-head" }, h("h2", null, "Guests by area"), h("p", null, "Different guests seen in each zone")),
      h("div", { class: "card table-wrap" }, h("table", { class: "data" },
        h("thead", null, h("tr", null, h("th", null, "Zone"), h("th", { class: "hide-narrow" }, "Role"), h("th", { class: "n" }, "Guests"), h("th", { class: "n" }, "Observations"))), zonesBody)),
      h("div", { class: "section-head", style: "margin-top:var(--s4)" }, h("h2", null, "Live activity"), h("a", { class: "link", href: `${base}/activity` }, "All activity")),
      h("div", { class: "card", style: "padding:4px var(--s4)" }, feed)),
    h("section", { class: "section" },
      h("div", { class: "section-head" }, h("h2", null, "Cameras"), h("a", { class: "link", href: `${base}/live` }, "Watch live")),
      h("div", { class: "card", style: "padding:4px var(--s4)" }, camList))));

  const peakLine = h("p", { class: "peak-line" }); const peak = h("div", { class: "chart" }); const over = h("div", { class: "chart" });
  body.append(h("section", { class: "section" },
    h("div", { class: "section-head" }, h("h2", null, "Peak arrival"), h("p", { id: "peak-note" }, "Confirmed entries, every 15 minutes")),
    h("div", { class: "card", style: "padding:var(--s5)" }, peakLine, h("div", { id: "peak-chart" }, peak))),
    h("section", { class: "section" },
      h("div", { class: "section-head" }, h("h2", null, "Guests over time"), h("p", null, "Unique guests and people inside, per minute")),
      h("div", { class: "card", style: "padding:var(--s5)" }, over)));

  let data = null;
  const draw = () => {
    if (!data) return;
    const live = isRunning(ev.slug) ? S.summary : {};
    const pick = (k, lk) => (live[lk] !== undefined && live[lk] !== null ? live[lk] : data[k]);
    N.unique.textContent = fmtNum(pick("unique_guests", "unique_guests"));
    N.inside.textContent = fmtNum(pick("inside", "inside"));
    N.entries.textContent = fmtNum(pick("entries", "total_in"));
    N.total.textContent = fmtNum(pick("entries", "total_in"));
    N.exits.textContent = fmtNum(pick("exits", "total_out"));
    const pending = pick("pending_review", "pending_review");
    N.review.textContent = fmtNum(pending);
    $("ov-review")?.classList.toggle("attention", pending > 0);
    N.unresolved.textContent = fmtNum(pick("unresolved_crossings", "unresolved_crossings"));
    N.observations.textContent = fmtNum(data.zone_observations);
    const raw = isRunning(ev.slug) ? live.total_detections ?? data.raw_detections : data.raw_detections;
    N.raw.textContent = raw === null || raw === undefined ? "–" : fmtNum(raw);
    zonesBody.innerHTML = "";
    if (!data.zones.length) zonesBody.append(h("tr", { class: "empty-row" }, h("td", { colspan: 4 }, "No guests seen in any zone yet.")));
    for (const z of data.zones) zonesBody.append(h("tr", null, h("td", null, zoneBadge(z.zone)), h("td", { class: "hide-narrow" }, ROLE[z.role] || z.role), h("td", { class: "n" }, fmtNum(z.guests)), h("td", { class: "n" }, fmtNum(z.observations))));
    camList.innerHTML = "";
    if (!data.cameras.length) camList.append(h("li", null, h("span", { class: "muted" }, "No cameras in this event. Add them in Event settings.")));
    for (const c of data.cameras) {
      const live2 = isRunning(ev.slug) ? S.live[c.id] || {} : {};
      const st = !c.enabled ? "DISABLED" : !isRunning(ev.slug) ? "EVENT STOPPED" : live2.status || (S.procOnline ? "CONNECTING" : "OFFLINE");
      camList.append(h("li", null, h("span", { class: "name" }, c.name), zoneBadge(c.zone), chip(st)));
    }
  };
  const drawFeed = (items) => {
    feed.innerHTML = "";
    const list = items.filter((e) => GUEST_TYPES.has(e.type)).slice(0, 12);
    if (!list.length) feed.append(h("li", null, h("time", null, ""), h("span", { class: "what muted" }, isRunning(ev.slug) ? "New guests, recognised guests, photos, entries and exits appear here." : "No activity recorded for this event.")));
    for (const e of list) feed.append(feedItem(e));
  };
  let dbFeed = [];
  const load = async () => {
    try { data = await api(`/api/events/${enc(ev.slug)}/overview`); draw(); } catch (e) { zonesBody.innerHTML = ""; zonesBody.append(h("tr", { class: "empty-row" }, h("td", { colspan: 4 }, e.message))); }
  };
  const loadCharts = async () => {
    try { const a = await api(`/api/analytics?event=${enc(ev.slug)}`); renderPeak(peak, peakLine, a.arrivals); } catch (e) { peak.textContent = e.message; }
    try { lineChart(over, await api(`/api/history?event=${enc(ev.slug)}`)); } catch (e) { over.textContent = e.message; }
  };
  load(); loadCharts();
  api(`/api/events?event=${enc(ev.slug)}&limit=80`).then((d) => { dbFeed = d.events; drawFeed(isRunning(ev.slug) && S.feed.length ? S.feed.slice().reverse() : dbFeed); }).catch(() => drawFeed([]));
  every(10000, load); every(60000, loadCharts);
  if (isRunning(ev.slug)) {
    let t = null;
    onLive((m) => {
      if (m.type === "state" || (m.events || []).length) drawFeed(S.feed.slice().reverse());
      draw();
      if ((m.events || []).some((e) => ["guest_new", "entry_confirmed", "exit_confirmed", "guest_merged"].includes(e.type))) { clearTimeout(t); t = setTimeout(load, 1500); }
    });
  }
}
function feedItem(e) {
  const zone = e.camera_id ? camZone(e.camera_id) : "";
  const who = e.person_id ? code(e.person_id) : "";
  const title = EVENT_LABELS[e.type] || e.type;
  const detail = [who, zone && !e.type.startsWith("camera_") ? `at ${zone}` : e.camera_name || camName(e.camera_id)].filter(Boolean).join(" ");
  return h("li", { class: `ev-${e.type}` }, h("time", { datetime: new Date(e.at * 1000).toISOString() }, fmtTimeS(e.at)),
    h("span", { class: "what" }, h("b", null, title), detail ? " · " + detail : "", e.type === "match_uncertain" || e.type === "crossing_unresolved" ? h("small", null, "Not counted") : null));
}

/* charts: inline SVG, one series in ink, the peak in brass */
const SVGNS = "http://www.w3.org/2000/svg";
function svgEl(W, H, label) {
  const svg = document.createElementNS(SVGNS, "svg"); svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("role", "img");
  if (label) svg.setAttribute("aria-label", label);
  const add = (tag, attrs, text) => { const n = document.createElementNS(SVGNS, tag); for (const [k, v] of Object.entries(attrs)) if (v !== "") n.setAttribute(k, v); if (text !== undefined) n.textContent = text; svg.append(n); return n; };
  return [svg, add];
}
const clock = (iso) => { const d = new Date(iso); return Number.isNaN(d.getTime()) ? "" : T.time.format(d); };
function renderPeak(container, line, arrivals) {
  container.innerHTML = "";
  const buckets = (arrivals && arrivals.buckets) || [];
  const mins = (arrivals && arrivals.bucket_minutes) || 15;
  const note = $("peak-note"); if (note) note.textContent = `Confirmed entries, every ${mins} minutes`;
  if (!buckets.length) { line.textContent = ""; container.append(h("p", { class: "chart-note" }, "Not enough data yet. The chart fills in while the event runs.")); return; }
  const p = arrivals.peak;
  line.textContent = p && p.entries ? `Busiest: ${clock(p.start)}–${clock(p.end)}, ${plural(p.entries, "entry", "entries")}` : "";
  const W = Math.max(320, Math.min(1000, container.clientWidth || 800)), H = W < 500 ? 160 : 200, L = 30, B = 26;
  const maxY = Math.max(1, ...buckets.map((b) => b.entries));
  const n = buckets.length, inner = W - L;
  const gap = n > 1 ? Math.min(6, (inner / n) * 0.25) : 0;
  const bw = Math.min(56, Math.max(2, (inner - gap * (n - 1)) / n));
  const Y = (v) => H - B - (v / maxY) * (H - B - 8);
  const [svg, add] = svgEl(W, H, line.textContent);
  add("line", { x1: L, y1: H - B, x2: W, y2: H - B, stroke: "currentColor", "stroke-opacity": ".35" });
  add("text", { x: 0, y: Y(maxY) + 4, "font-size": 11, fill: "currentColor" }, String(maxY));
  add("text", { x: 0, y: H - B + 4, "font-size": 11, fill: "currentColor" }, "0");
  buckets.forEach((b, i) => {
    const x = L + i * (bw + gap), y = Y(b.entries), isPeak = p && b.start === p.start;
    if (b.entries) {
      const r = add("rect", { x: x.toFixed(1), y: y.toFixed(1), width: bw.toFixed(1), height: Math.max(2, H - B - y).toFixed(1), rx: 2, fill: isPeak ? "var(--accent)" : "var(--ink)", "fill-opacity": isPeak ? "1" : ".22" });
      const title = document.createElementNS(SVGNS, "title"); title.textContent = `${clock(b.start)}: ${plural(b.entries, "entry", "entries")}`; r.append(title);
    }
    if (n <= 10 || i === 0 || i === n - 1 || (isPeak && i > 1 && i < n - 2)) {
      const anchor = i === n - 1 && i ? "end" : i === 0 ? "start" : "middle";
      add("text", { x: (anchor === "end" ? x + bw : anchor === "start" ? x : x + bw / 2).toFixed(1), y: H - 8, "font-size": 11, fill: "currentColor", "text-anchor": anchor }, clock(b.start));
    }
  });
  container.append(svg);
}
function lineChart(container, points) {
  container.innerHTML = "";
  if (points.length < 2) { container.append(h("p", { class: "chart-note" }, "Not enough data yet. The chart fills in while the event runs.")); return; }
  const W = Math.max(320, Math.min(1000, container.clientWidth || 800)), H = W < 500 ? 160 : 200, L = 30, B = 26, R = 90;
  const xs = points.map((p) => new Date(p.t).getTime());
  const maxY = Math.max(1, ...points.map((p) => Math.max(p.unique_guests || 0, p.inside || 0)));
  const X = (t) => L + ((t - xs[0]) / Math.max(1, xs[xs.length - 1] - xs[0])) * (W - L - R);
  const Y = (v) => H - B - (v / maxY) * (H - B - 8);
  const path = (k) => points.map((p, i) => `${i ? "L" : "M"}${X(xs[i]).toFixed(1)},${Y(p[k] || 0).toFixed(1)}`).join(" ");
  const last = points[points.length - 1];
  const [svg, add] = svgEl(W, H, `Unique guests reached ${last.unique_guests}; ${last.inside} inside at ${clock(last.t)}`);
  add("line", { x1: L, y1: H - B, x2: W - R, y2: H - B, stroke: "currentColor", "stroke-opacity": ".35" });
  add("text", { x: 0, y: Y(maxY) + 4, "font-size": 11, fill: "currentColor" }, String(maxY));
  add("text", { x: 0, y: H - B + 4, "font-size": 11, fill: "currentColor" }, "0");
  add("text", { x: L, y: H - 8, "font-size": 11, fill: "currentColor" }, clock(points[0].t));
  add("text", { x: W - R, y: H - 8, "font-size": 11, fill: "currentColor", "text-anchor": "end" }, clock(last.t));
  add("path", { d: path("unique_guests"), fill: "none", stroke: "var(--ink)", "stroke-width": 2, "stroke-linejoin": "round" });
  add("path", { d: path("inside"), fill: "none", stroke: "var(--accent)", "stroke-width": 2, "stroke-dasharray": "5 4", "stroke-linejoin": "round" });
  add("text", { x: W - R + 8, y: Y(last.unique_guests || 0) + 4, "font-size": 12, fill: "var(--ink)" }, `Guests ${last.unique_guests}`);
  add("text", { x: W - R + 8, y: Y(last.inside || 0) + (Math.abs(Y(last.inside || 0) - Y(last.unique_guests || 0)) < 14 ? 18 : 4), "font-size": 12, fill: "var(--accent)" }, `Inside ${last.inside}`);
  container.append(svg);
}

/* ------------------------------------------------------------ live cameras */
const LIVE_KEY = "headcounter-boxes";
function renderLive(body, ev) {
  const banner = notRunningBanner(ev, "Live video is available only while an event runs."); if (banner) body.append(banner);
  if (ev.status === "running" && !S.procOnline) body.append(h("div", { class: "banner" }, h("p", null, "The camera processor is not running, so there is no video. On the Headcounter computer run "), h("code", { class: "mono" }, ".\\hc start")));
  const cams = S.eventCams;
  let boxes = true; try { boxes = localStorage.getItem(LIVE_KEY) !== "off"; } catch (e) { /* default on */ }
  let view = "grid", single = cams[0] && cams[0].id;
  const grid = h("div", { class: "cam-grid" });
  const seg = h("div", { class: "seg", role: "group", "aria-label": "Layout" },
    h("button", { type: "button", "aria-pressed": "true", onclick: () => setView("grid") }, "Grid"),
    h("button", { type: "button", "aria-pressed": "false", onclick: () => setView("single") }, "One camera"));
  const pickCam = h("select", { "aria-label": "Camera", hidden: true, onchange: (e) => { single = e.target.value; apply(); } }, cams.map((c) => h("option", { value: c.id }, c.name)));
  const boxToggle = h("label", { class: "check" }, h("input", { type: "checkbox", checked: boxes }), h("span", null, "Person boxes"));
  boxToggle.querySelector("input").onchange = (e) => { boxes = e.target.checked; try { localStorage.setItem(LIVE_KEY, boxes ? "on" : "off"); } catch (x) { /* ignore */ } redrawAll(); };
  body.append(h("div", { class: "page-head" },
    h("p", { class: "legend" }, "Boxes show people found in the picture. A guest code appears once the person is confirmed; uncertain matches are marked and never counted. Recognition uses body appearance only."),
    h("div", { class: "live-tools" }, seg, pickCam, boxToggle)));
  if (!cams.length) {
    body.append(h("div", { class: "card empty" }, h("h2", null, "No cameras in this event"), h("p", null, "Add cameras from Camera Setup in Event settings."), h("a", { class: "btn primary", href: `#/e/${enc(ev.slug)}/settings` }, "Event settings")));
    return;
  }
  body.append(grid);
  const tiles = {};
  for (const c of cams) { tiles[c.id] = makeTile(c, ev); grid.append(tiles[c.id].tile); }
  function setView(v) { view = v; seg.children[0].setAttribute("aria-pressed", String(v === "grid")); seg.children[1].setAttribute("aria-pressed", String(v === "single")); apply(); }
  function apply() {
    grid.classList.toggle("single", view === "single"); pickCam.hidden = view !== "single"; pickCam.value = single;
    for (const [id, t] of Object.entries(tiles)) {
      const show = view === "grid" || id === single;
      t.tile.hidden = !show;
      if (show && !t.streaming) startStream(t, ev); if (!show) stopStream(t);
    }
  }
  function redrawAll() { for (const t of Object.values(tiles)) drawOverlay(t, boxes); }
  apply();
  onLive((m) => {
    if (m.type === "processor" && m.online) for (const t of Object.values(tiles)) if (!t.tile.hidden) startStream(t, ev);
    for (const id of Object.keys(m.detections || {})) if (tiles[id]) drawOverlay(tiles[id], boxes);
    for (const id of Object.keys(m.cameras || {})) if (tiles[id]) updateTile(tiles[id], ev);
  });
  every(1000, () => {
    for (const t of Object.values(tiles)) {
      updateTile(t, ev); drawOverlay(t, boxes);
      if (t.streaming && !t.loaded && Date.now() - t.startedAt > 10000 && (S.live[t.cfg.id] || {}).status === "ONLINE") startStream(t, ev);
    }
  });
  const onResize = () => redrawAll();
  window.addEventListener("resize", onResize);
  const onVis = () => { if (document.hidden) Object.values(tiles).forEach(stopStream); else apply(); };
  document.addEventListener("visibilitychange", onVis);
  S.cleanups.push(() => { window.removeEventListener("resize", onResize); document.removeEventListener("visibilitychange", onVis); Object.values(tiles).forEach(stopStream); });
}
function makeTile(c, ev) {
  const zone = c.location || c.name;
  const img = h("img", { alt: `${c.name} live video` });
  const canvas = h("canvas", { "aria-hidden": "true" });
  const msg = h("div", { class: "video-msg" }, "Waiting for video…");
  const tag = h("span", { class: "live-tag", hidden: true }, "LIVE");
  const st = h("span", { class: "chip" }, "–");
  const F = {}; const foot = h("div", { class: "tile-foot" });
  for (const [k, label] of [["people_now", "People in view"], ["unique_guests", "Guests seen here"], ["input_fps", "Video fps"], ["detection_fps", "AI fps"]]) {
    F[k] = h("b", null, "–"); foot.append(h("div", null, F[k], h("span", null, label)));
  }
  const health = h("span", { class: "health" }, "");
  const tile = h("article", { class: "card tile" },
    h("div", { class: "tile-head" }, h("span", { class: "name" }, c.name), zoneBadge(zone), h("span", { class: "muted", style: "font-size:12.5px" }, ROLE[c.role] || c.role), st),
    h("div", { class: "video" }, img, canvas, msg, tag), foot,
    h("div", { class: "tile-bar" }, health,
      h("button", { type: "button", class: "btn small quiet", onclick: () => (document.fullscreenElement ? document.exitFullscreen() : tile.requestFullscreen?.()) }, "Full screen")));
  const t = { tile, img, canvas, msg, tag, st, F, health, cfg: c, streaming: false, loaded: false, retry: null, startedAt: 0 };
  img.onload = () => { t.loaded = true; msg.hidden = true; };
  img.onerror = () => {
    t.streaming = false; t.loaded = false; msg.hidden = false;
    msg.textContent = !isRunning(ev.slug) ? "Start the event to connect this camera." : S.procOnline ? "Reconnecting to video…" : "Camera processor is not running.";
    clearTimeout(t.retry); t.retry = setTimeout(() => startStream(t, ev), 3000);
  };
  updateTile(t, ev);
  return t;
}
function startStream(t, ev) {
  if (!isRunning(ev.slug) || !t.cfg.enabled || t.tile.hidden) { stopStream(t); updateTile(t, ev); return; }
  t.streaming = true; t.loaded = false; t.startedAt = Date.now();
  t.img.src = `/api/cameras/${enc(t.cfg.id)}/stream?event=${enc(ev.slug)}&t=${Date.now()}`;
}
function stopStream(t) { t.img.removeAttribute("src"); t.streaming = false; t.loaded = false; clearTimeout(t.retry); }
function updateTile(t, ev) {
  const running = isRunning(ev.slug);
  const live = running ? S.live[t.cfg.id] || {} : {};
  const status = !t.cfg.enabled ? "DISABLED" : !running ? "EVENT STOPPED" : live.status || (S.procOnline ? "CONNECTING" : "OFFLINE");
  const [text, cls] = STATUS[status] || [status, ""];
  t.st.textContent = text; t.st.className = `chip ${cls}`;
  t.tag.hidden = !(status === "ONLINE" && t.loaded);
  for (const [k, b] of Object.entries(t.F)) b.textContent = live[k] ?? "–";
  const bits = [`Last frame ${fmtAgo(live.last_frame_at)}`];
  if (live.frame_size) bits.push(`${live.frame_size[0]}×${live.frame_size[1]}`);
  if (live.reconnects) bits.push(plural(live.reconnects, "reconnect"));
  if (live.detection === false) bits.push("AI off");
  if (live.error) bits.push(live.error);
  t.health.textContent = running ? bits.join(" · ") : "";
  if (!t.loaded) {
    t.msg.hidden = false;
    t.msg.textContent = status === "EVENT STOPPED" ? "Start the event to connect this camera."
      : status === "DISABLED" ? "This camera is turned off for this event."
      : !S.procOnline ? "Camera processor is not running."
      : status === "CONNECTING" ? "Connecting to the camera…"
      : status === "OFFLINE" ? `Camera offline${live.error ? `: ${live.error}` : ""}. Reconnecting automatically…` : "Waiting for video…";
  }
}
const trackColor = (id) => `hsl(${(id * 67) % 360} 85% 58%)`;
function drawOverlay(t, boxes) {
  const cv = t.canvas; const box = cv.getBoundingClientRect(); if (!box.width) return;
  const dpr = window.devicePixelRatio || 1;
  if (cv.width !== Math.round(box.width * dpr) || cv.height !== Math.round(box.height * dpr)) { cv.width = Math.round(box.width * dpr); cv.height = Math.round(box.height * dpr); }
  const ctx = cv.getContext("2d"); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, cv.width, cv.height);
  if (!t.streaming || !t.loaded) return;
  const meta = S.dets[t.cfg.id];
  const iw = (meta && meta.width) || t.img.naturalWidth, ih = (meta && meta.height) || t.img.naturalHeight;
  if (!iw || !ih) return;
  const s = Math.min(box.width / iw, box.height / ih), dw = iw * s, dh = ih * s, ox = (box.width - dw) / 2, oy = (box.height - dh) / 2;
  ctx.scale(dpr, dpr);
  if ((t.cfg.role === "entry" || t.cfg.role === "exit") && t.cfg.line) drawCountLine(ctx, t.cfg.line, t.cfg.in_side, t.cfg.role, { x: ox, y: oy, w: dw, h: dh }, false);
  if (!meta || !boxes || Date.now() / 1000 - meta.rx > 2.5) return;   // stale boxes are not drawn
  ctx.font = "600 12px \"Geist Mono\", ui-monospace, Consolas, monospace"; ctx.textBaseline = "top";
  for (const p of meta.people) {
    const [x1, y1, x2, y2] = p.box;
    const x = ox + x1 * dw, y = oy + y1 * dh, w = (x2 - x1) * dw, hh = (y2 - y1) * dh;
    const color = trackColor(p.track_id);
    ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.strokeRect(x, y, w, hh);
    const lines = [p.person_id ? `${code(p.person_id)} · ${p.match === "new" ? "new guest" : "recognised"}` : p.match === "uncertain" ? "Uncertain · not counted" : "Confirming…", `track ${p.track_id} · ${pct(p.confidence)}`];
    const lh = 15, pad = 4, tw = Math.max(...lines.map((l) => ctx.measureText(l).width)) + pad * 2, th = lines.length * lh + pad;
    const ty = y - th >= oy ? y - th : y;
    ctx.fillStyle = "rgba(18,17,15,.78)"; ctx.fillRect(x, ty, tw, th);
    ctx.fillStyle = color; ctx.fillRect(x, ty, 3, th);
    ctx.fillStyle = "#fff"; lines.forEach((l, i) => ctx.fillText(l, x + pad + 1, ty + pad / 2 + i * lh));
  }
}
/* The counting line, its two ends, and which side is INSIDE. in_side "right"
 * = right of the direction a->b in image coordinates (y down), the rule the
 * processor's LineCounter uses. */
function drawCountLine(ctx, line, inSide, role, r, handles) {
  const P = (p) => [r.x + p[0] * r.w, r.y + p[1] * r.h];
  const [a, b] = line.map(P);
  ctx.save(); ctx.lineCap = "round";
  ctx.strokeStyle = "rgba(0,0,0,.6)"; ctx.lineWidth = 6; ctx.beginPath(); ctx.moveTo(...a); ctx.lineTo(...b); ctx.stroke();
  ctx.strokeStyle = "#F2B84B"; ctx.lineWidth = 3; ctx.beginPath(); ctx.moveTo(...a); ctx.lineTo(...b); ctx.stroke();
  const dx = b[0] - a[0], dy = b[1] - a[1], len = Math.hypot(dx, dy) || 1, sgn = inSide === "left" ? -1 : 1;
  const nx = (-dy / len) * sgn, ny = (dx / len) * sgn, mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2;
  ctx.font = "650 11px Geist, system-ui, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
  const label = (text, x, y, color) => { const w = ctx.measureText(text).width + 12; ctx.fillStyle = "rgba(18,17,15,.78)"; ctx.fillRect(x - w / 2, y - 9, w, 18); ctx.fillStyle = color; ctx.fillText(text, x, y); };
  label("INSIDE", mx + nx * 34, my + ny * 34, "#7FD69B"); label("OUTSIDE", mx - nx * 34, my - ny * 34, "#FF8F80");
  const dir = role === "exit" ? -1 : 1;
  const sx = mx - nx * 16 * dir, sy = my - ny * 16 * dir, ex = mx + nx * 16 * dir, ey = my + ny * 16 * dir;
  ctx.strokeStyle = "#fff"; ctx.fillStyle = "#fff"; ctx.lineWidth = 2;
  ctx.beginPath(); ctx.moveTo(sx, sy); ctx.lineTo(ex, ey); ctx.stroke();
  const ang = Math.atan2(ey - sy, ex - sx);
  ctx.beginPath(); ctx.moveTo(ex, ey); ctx.lineTo(ex - 8 * Math.cos(ang - 0.5), ey - 8 * Math.sin(ang - 0.5)); ctx.lineTo(ex - 8 * Math.cos(ang + 0.5), ey - 8 * Math.sin(ang + 0.5)); ctx.closePath(); ctx.fill();
  if (handles) for (const [x, y] of [a, b]) { ctx.beginPath(); ctx.arc(x, y, 8, 0, Math.PI * 2); ctx.fillStyle = "#fff"; ctx.fill(); ctx.strokeStyle = "#F2B84B"; ctx.lineWidth = 3; ctx.stroke(); }
  ctx.restore();
}

/* ----------------------------------------------------------------- people */
const PAGE_SIZE = 48;
const peopleState = {};
function renderPeople(body, ev, r) {
  if (r.rest[0] === "review") return renderReview(body, ev);
  if (r.rest[0] && /^GUEST_[0-9]{3,9}$/.test(r.rest[0])) return renderProfile(body, ev, r.rest[0]);
  const st = peopleState[ev.slug] || (peopleState[ev.slug] = { q: "", zone: "", sort: "entry", offset: 0 });
  const search = h("input", { type: "search", placeholder: "Find a guest code, e.g. G-0012…", "aria-label": "Find guest by code", value: st.q, autocomplete: "off", spellcheck: "false" });
  const zoneSel = h("select", { "aria-label": "Zone" }, h("option", { value: "" }, "All zones"));
  const sortSel = h("select", { "aria-label": "Sort" }, h("option", { value: "entry" }, "Sort: entry time"), h("option", { value: "last" }, "Sort: last seen"), h("option", { value: "code" }, "Sort: guest code"));
  sortSel.value = st.sort;
  const reviewLink = h("a", { class: "btn", href: `#/e/${enc(ev.slug)}/people/review` }, "Needs review");
  const line = h("p", { class: "result-line", "aria-live": "polite" }, "");
  const grid = h("div", { class: "guest-grid" }, Array.from({ length: 8 }, () => h("div", { class: "card skel", style: "aspect-ratio:3/4.9" })));
  const pager = h("div", { class: "pager" });
  body.append(h("div", { class: "page-head" }, h("div", { class: "toolbar" }, search, zoneSel, sortSel), h("div", { class: "actions" }, reviewLink)), line, grid, pager);
  let timer = null;
  async function load() {
    const params = new URLSearchParams({ q: st.q, zone: st.zone, sort: st.sort, order: st.sort === "last" ? "desc" : "asc", limit: PAGE_SIZE, offset: st.offset });
    let d;
    try { d = await api(`/api/events/${enc(ev.slug)}/people?${params}`); } catch (e) { grid.innerHTML = ""; grid.append(h("div", { class: "error-box" }, e.message)); return; }
    if (zoneSel.options.length - 1 !== d.zones.length) {
      zoneSel.length = 1; for (const z of d.zones) zoneSel.add(new Option(z, z));
    }
    zoneSel.value = st.zone;
    grid.innerHTML = ""; pager.innerHTML = "";
    const filtered = st.q || st.zone;
    line.textContent = d.total ? `${plural(d.total, "guest")}${filtered ? " match" : " in this event"}` : "";
    if (!d.people.length) {
      grid.append(h("div", { class: "card empty", style: "grid-column:1/-1" },
        h("h2", null, filtered ? "No guests match" : "No confirmed guests yet"),
        h("p", null, filtered ? "Try another code or zone." : "A guest appears here once a camera has seen them clearly for a few seconds. Brief or uncertain detections are never given a profile or counted.")));
      return;
    }
    for (const p of d.people) grid.append(guestCard(ev, p));
    if (d.total > PAGE_SIZE) {
      const from = d.offset + 1, to = d.offset + d.people.length;
      pager.append(h("span", { class: "muted" }, `${from}–${to} of ${fmtNum(d.total)}`),
        h("div", { class: "actions" },
          h("button", { type: "button", class: "btn small", disabled: d.offset === 0, onclick: () => { st.offset = Math.max(0, st.offset - PAGE_SIZE); load(); } }, "Previous"),
          h("button", { type: "button", class: "btn small", disabled: to >= d.total, onclick: () => { st.offset += PAGE_SIZE; load(); } }, "Next")));
    }
  }
  search.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => { st.q = search.value.trim(); st.offset = 0; load(); }, 250); });
  zoneSel.onchange = () => { st.zone = zoneSel.value; st.offset = 0; load(); };
  sortSel.onchange = () => { st.sort = sortSel.value; st.offset = 0; load(); };
  load();
  api(`/api/events/${enc(ev.slug)}/unmatched`).then((u) => { if (u.review.length) reviewLink.textContent = `Needs review (${u.review.length})`; }).catch(() => {});
  if (isRunning(ev.slug)) {
    let t = null;
    onLive((m) => { if ((m.events || []).some((e) => ["guest_new", "photo_captured", "guest_merged"].includes(e.type)) && st.offset === 0) { clearTimeout(t); t = setTimeout(load, 3000); } });
  }
}
function guestCard(ev, p) {
  return h("a", { class: "card guest", href: `#/e/${enc(ev.slug)}/people/${p.person_id}`, "aria-label": `Guest ${p.code}` },
    h("div", { class: "photo" }, p.photo ? h("img", { src: p.photo, alt: "", loading: "lazy", width: 300, height: 400 }) : h("span", { class: "nophoto" }, "No clear photo yet")),
    h("div", { class: "guest-body" },
      h("div", { class: "guest-code" }, h("span", null, p.code), h("span", { class: "muted", style: "font-family:var(--sans);font-size:12px;font-weight:400" }, plural(p.photo_count, "photo"))),
      h("div", { class: "guest-meta" },
        h("span", null, `${p.entered ? "Entered" : "First seen"} ${fmtTime(p.entry_at)}`),
        h("span", null, `Last seen ${fmtTime(p.last_seen)}`)),
      h("div", { class: "zones" }, p.zones.map(zoneBadge))));
}

/* guest profile */
async function renderProfile(body, ev, pid) {
  const back = h("a", { class: "btn quiet small", href: `#/e/${enc(ev.slug)}/people`, style: "justify-self:start;margin-left:-10px" }, "← People");
  body.append(back);
  let p;
  try { p = await api(`/api/events/${enc(ev.slug)}/people/${pid}`); } catch (e) {
    body.append(h("div", { class: "card empty" }, h("h2", null, `Guest ${code(pid)}`), h("p", null, e.status === 404 ? "This guest is not in this event, or their profile was deleted." : e.message)));
    return;
  }
  const first = p.zones.find((g) => g.photos.length);
  const mainPhoto = first ? first.photos[0] : null;
  const dl = h("dl", { class: "facts" });
  const fact = (k, v) => dl.append(h("div", null, h("dt", null, k), h("dd", null, v)));
  fact(p.entry_at ? "Entered" : "First seen", fmtDateTime(p.entry_at || p.first_seen));
  fact("Last seen", fmtDateTime(p.last_seen));
  fact("First seen at", p.first_zone || "–");
  fact("Entries / exits", `${p.entries} / ${p.exits}`);
  fact("Photos", fmtNum(p.total_photos));
  const actions = h("div", { class: "actions", style: "margin-top:var(--s4)" },
    p.total_photos ? h("a", { class: "btn", href: `/api/events/${enc(ev.slug)}/people/${pid}/download`, download: `${p.code}.zip` }, "Download photos") : null,
    h("button", { type: "button", class: "btn", onclick: () => mergeGuest(ev, p) }, "Same person as…"),
    h("button", { type: "button", class: "btn danger-quiet", onclick: () => rejectGuest(ev, p) }, "Not a real guest"),
    h("button", { type: "button", class: "btn danger-quiet", onclick: () => deleteProfile(ev, p) }, "Delete profile"));
  body.append(h("section", { class: "profile-head" },
    h("div", { class: "photo" }, mainPhoto ? h("img", { src: mainPhoto.url, alt: `${p.code}, ${first.label.toLowerCase()}`, width: 300, height: 400 }) : h("span", { class: "nophoto" }, "No clear photo yet")),
    h("div", null,
      h("div", { style: "display:flex;gap:var(--s3);align-items:center;flex-wrap:wrap" }, h("h2", { class: "profile-code" }, p.code), chip(p.status)),
      h("p", { class: "muted", style: "margin-top:4px" }, "Recognised by body appearance only. No face recognition, no name."),
      dl, actions)));

  const photos = h("section", { class: "section" }, h("div", { class: "section-head" }, h("h2", null, "Photos by zone"), h("p", null, "Up to 3 per zone, from separate moments")));
  if (!p.zones.some((g) => g.photos.length)) photos.append(h("p", { class: "muted" }, "No clear photo yet. Photos are taken when the guest is seen whole, alone, sharp and large enough."));
  for (const g of p.zones) {
    if (!g.photos.length) continue;
    photos.append(h("div", { class: "zone-group" },
      h("div", { class: "zone-group-head" }, h("h3", null, g.label), h("span", null, `${g.cameras.join(", ")} · ${fmtTime(g.first_seen)}${g.last_seen && g.last_seen !== g.first_seen ? `–${fmtTime(g.last_seen)}` : ""}`)),
      h("div", { class: "shots" }, g.photos.map((ph) => h("figure", { class: "shot" },
        h("a", { href: ph.url, target: "_blank", rel: "noopener" }, h("div", { class: "photo" }, h("img", { src: ph.url, alt: `${p.code}, ${g.label.toLowerCase()} at ${fmtTime(ph.captured_at)}`, loading: "lazy", width: 300, height: 400 }))),
        h("figcaption", null, h("span", null, fmtTimeS(ph.captured_at)), h("span", { class: "mono", title: ph.file }, ph.file.replace(/\.jpg$/, ""))))))));
  }
  const zoneRows = p.zones.map((g) => h("tr", null, h("td", null, zoneBadge(g.zone)), h("td", null, fmtTimeS(g.first_seen)), h("td", null, fmtTimeS(g.last_seen)), h("td", { class: "n" }, fmtNum(g.sightings)), h("td", { class: "n" }, fmtNum(g.photos.length))));
  const history = h("section", { class: "section" }, h("div", { class: "section-head" }, h("h2", null, "Zone history")),
    h("div", { class: "card table-wrap" }, h("table", { class: "data" },
      h("thead", null, h("tr", null, h("th", null, "Zone"), h("th", null, "First seen"), h("th", null, "Last seen"), h("th", { class: "n" }, "Sightings"), h("th", { class: "n" }, "Photos"))),
      h("tbody", null, zoneRows.length ? zoneRows : h("tr", { class: "empty-row" }, h("td", { colspan: 5 }, "Not seen in any zone yet."))))));
  const tl = h("ol", { class: "plain timeline" });
  // Repeated "matched at the same place" lines say nothing new: keep the first of each run.
  const steps = p.timeline.filter((e, i, all) => !(i && e.type === "guest_matched" && all[i - 1].type === "guest_matched" && all[i - 1].zone === e.zone));
  const LIMIT = 30;
  const more = steps.length > LIMIT ? h("button", { type: "button", class: "btn small quiet", style: "margin-top:var(--s2)", onclick: () => { for (const li of tl.children) li.hidden = false; more.remove(); } }, `Show all ${steps.length} steps`) : null;
  steps.forEach((e, i) => tl.append(h("li", { class: `ev-${e.type}` }, h("time", null, fmtTimeS(e.at)), h("span", { class: "tick" }), h("span", null, codes(e.text), e.camera && !e.text.includes(e.camera) ? h("span", { class: "muted" }, ` · ${e.camera}`) : null))));
  [...tl.children].forEach((li, i) => { li.hidden = i >= LIMIT; });
  if (!p.timeline.length) tl.append(h("li", null, h("span", { class: "muted" }, "No visits recorded.")));
  const timeline = h("section", { class: "section" }, h("div", { class: "section-head" }, h("h2", null, "Visit timeline")), h("div", { class: "card", style: "padding:var(--s4)" }, tl, more));
  body.append(photos, h("div", { class: "split" }, history, timeline));
}
async function mergeGuest(ev, p) {
  const other = await promptDialog({ title: `Is ${p.code} the same person as another guest?`, body: "Their photos and history are combined and the lower code is kept. Totals update within a few seconds.", label: "Other guest’s code", ok: "Combine guests", placeholder: "G-0007" });
  if (!other) return;
  const into = pidFrom(other); if (!into) { toast("Enter a guest code such as G-0007"); return; }
  try { const r = await post(`/api/people/${p.person_id}/merge?event=${enc(ev.slug)}`, { into }); toast(`Combined into ${code(r.kept)}`); location.hash = `#/e/${enc(ev.slug)}/people/${r.kept}`; }
  catch (e) { toast(e.message); }
}
async function rejectGuest(ev, p) {
  const ok = await confirmDialog({ title: `Remove ${p.code} as not a real guest?`, body: ["Use this when the camera mistook something for a person, or counted staff by mistake.", "The guest, their photos and their entries are removed, so the guest count goes down by one."], ok: "Remove from counts", danger: true });
  if (!ok) return;
  try { await api(`/api/people/${p.person_id}?event=${enc(ev.slug)}`, { method: "DELETE" }); toast(`${p.code} removed`); location.hash = `#/e/${enc(ev.slug)}/people`; }
  catch (e) { toast(e.message); }
}
async function deleteProfile(ev, p) {
  const ok = await confirmDialog({
    title: `Delete ${p.code}’s profile and photos?`,
    body: [h("p", null, "For privacy requests. ", h("b", null, `All ${plural(p.total_photos, "photo")}`), " and the appearance data of this guest are deleted from this computer. This cannot be undone."),
      "Entry and exit totals stay as they are, and other events are not touched."],
    ok: "Delete profile", danger: true, typeWord: p.code, typeLabel: `Type ${p.code} to confirm`,
  });
  if (!ok) return;
  try { await api(`/api/events/${enc(ev.slug)}/people/${p.person_id}`, { method: "DELETE", body: JSON.stringify({ confirm: p.code }) }); toast(`${p.code}’s profile deleted`); location.hash = `#/e/${enc(ev.slug)}/people`; }
  catch (e) { toast(e.message); }
}

/* review: uncertain matches, not counted until decided */
async function renderReview(body, ev) {
  body.append(h("a", { class: "btn quiet small", href: `#/e/${enc(ev.slug)}/people`, style: "justify-self:start;margin-left:-10px" }, "← People"),
    h("div", null, h("h2", { style: "font-size:18px;font-weight:600" }, "Needs review"),
      h("p", { class: "muted", style: "margin-top:4px;max-width:70ch" }, "The system wasn’t sure whether these people were a guest it had already seen or a new guest, so they were not counted. Decide for each one; totals update within a few seconds.")));
  const list = h("div", { class: "review-list" }, skeletonRows(2)); body.append(list);
  let d;
  try { d = await api(`/api/review?event=${enc(ev.slug)}`); } catch (e) { list.innerHTML = ""; list.append(h("div", { class: "error-box" }, e.message)); return; }
  list.innerHTML = "";
  if (!d.items.length) { list.append(h("div", { class: "card empty" }, h("h2", null, "Nothing to review"), h("p", null, "Uncertain matches appear here."))); return; }
  const PAGE = 12; let shown = 0;
  const moreBtn = h("button", { type: "button", class: "btn", style: "justify-self:start" });
  const showMore = () => { for (const c of [...list.children].slice(shown, shown + PAGE)) c.hidden = false; shown += PAGE; moreBtn.hidden = shown >= list.children.length; moreBtn.textContent = `Show ${Math.min(PAGE, list.children.length - shown)} more of ${list.children.length - shown}`; };
  moreBtn.onclick = showMore;
  body.append(moreBtn);
  for (const it of d.items) {
    const card = h("article", { class: "card review-item", hidden: true });
    const pic = (src, alt) => h("div", { class: "photo", style: "border-radius:var(--r)" }, src ? h("img", { src, alt, width: 300, height: 400 }) : h("span", { class: "nophoto" }, "No clear photo"));
    const btns = h("div", { class: "actions" });
    const act = async (payload) => {
      btns.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      try { await post(`/api/review/${it.id}?event=${enc(ev.slug)}`, payload); card.remove(); toast("Saved"); }
      catch (e) { toast(e.message); btns.querySelectorAll("button").forEach((b) => { b.disabled = false; }); }
    };
    if (it.candidate) btns.append(h("button", { type: "button", class: "btn primary", onclick: () => act({ action: "same", person_id: it.candidate }) }, `Same as ${code(it.candidate)}`));
    btns.append(h("button", { type: "button", class: "btn", onclick: async () => {
      const v = await promptDialog({ title: "Same as which guest?", label: "Guest code", ok: "Confirm", placeholder: "G-0007" });
      const pid = v && pidFrom(v); if (pid) act({ action: "same", person_id: pid });
    } }, "Another guest…"),
    h("button", { type: "button", class: "btn", onclick: () => act({ action: "new" }) }, "New guest"),
    h("button", { type: "button", class: "btn danger-quiet", onclick: () => act({ action: "dismiss" }) }, "Not a person"));
    card.append(h("div", { class: "review-pics" },
      h("figure", null, pic(it.photo, "Unconfirmed person"), h("figcaption", null, `${camName(it.camera_id)} · ${fmtTimeS(it.at)}`)),
      h("span", { class: "vs" }, "?"),
      h("figure", null, pic(it.candidate_photo, it.candidate ? `Guest ${code(it.candidate)}` : ""), h("figcaption", null, it.candidate ? `Closest: ${code(it.candidate)}${it.similarity != null ? ` (similarity ${it.similarity.toFixed(2)})` : ""}` : "No close guest"))),
    btns);
    list.append(card);
  }
  showMore();
}

/* --------------------------------------------------------------- activity */
function renderActivity(body, ev) {
  const camSel = h("select", { "aria-label": "Camera" }, h("option", { value: "" }, "All cameras"), S.eventCams.map((c) => h("option", { value: c.id }, c.name)));
  const typeSel = h("select", { "aria-label": "Activity type" }, h("option", { value: "" }, "Guest activity"), h("option", { value: "*" }, "Everything (technical)"),
    Object.entries(EVENT_LABELS).map(([k, v]) => h("option", { value: k }, v)));
  const tbody = h("tbody", null, h("tr", { class: "empty-row" }, h("td", { colspan: 4 }, "Loading…")));
  const more = h("button", { type: "button", class: "btn small", hidden: true }, "Load older");
  body.append(h("div", { class: "page-head" }, h("div", { class: "toolbar" }, camSel, typeSel), isRunning(ev.slug) ? h("span", { class: "chip ok" }, "Updating live") : null),
    h("div", { class: "card table-wrap" }, h("table", { class: "data" },
      h("thead", null, h("tr", null, h("th", null, "Time"), h("th", null, "Activity"), h("th", null, "Guest"), h("th", null, "Camera · zone"))), tbody)),
    h("div", { class: "pager" }, h("span", { class: "muted" }, ""), more));
  let oldest = null;
  const matches = (e) => (!camSel.value || e.camera_id === camSel.value)
    && (typeSel.value === "*" || (typeSel.value ? e.type === typeSel.value : GUEST_TYPES.has(e.type)));
  const row = (e) => h("tr", { class: `ev-${e.type}` },
    h("td", { class: "mono", style: "white-space:nowrap" }, fmtDateTime(e.at)),
    h("td", null, h("b", { style: "font-weight:550" }, EVENT_LABELS[e.type] || e.type), h("div", { class: "muted", style: "font-size:12.5px" }, codes(e.message))),
    h("td", { class: "mono" }, e.person_id ? h("a", { class: "link", href: `#/e/${enc(ev.slug)}/people/${e.person_id}` }, code(e.person_id)) : "–"),
    h("td", null, e.camera_id ? `${camName(e.camera_id)} · ${camZone(e.camera_id)}` : "–"));
  async function load(older = false) {
    const params = new URLSearchParams({ event: ev.slug, limit: "100" });
    if (camSel.value) params.set("camera_id", camSel.value);
    if (typeSel.value && typeSel.value !== "*") params.set("type", typeSel.value);
    if (older && oldest) params.set("before_id", oldest);
    let d;
    try { d = await api(`/api/events?${params}`); } catch (e) { tbody.innerHTML = ""; tbody.append(h("tr", { class: "empty-row" }, h("td", { colspan: 4 }, e.message))); return; }
    if (!older) tbody.innerHTML = "";
    const rows = d.events.filter(matches);
    for (const e of rows) tbody.append(row(e));
    if (d.events.length) oldest = d.events[d.events.length - 1].id;
    more.hidden = d.events.length < 100;
    if (!tbody.children.length) tbody.append(h("tr", { class: "empty-row" }, h("td", { colspan: 4 }, isRunning(ev.slug) ? "Nothing yet. Activity appears here as guests are seen." : "No activity recorded for this event.")));
  }
  camSel.onchange = () => load(); typeSel.onchange = () => load(); more.onclick = () => load(true);
  load();
  if (isRunning(ev.slug)) onLive((m) => {
    for (const e of m.type === "update" ? m.events || [] : []) {
      if (!matches(e)) continue;
      tbody.querySelector(".empty-row")?.remove();
      tbody.prepend(row(e)); while (tbody.children.length > 400) tbody.lastChild.remove();
    }
  });
}

/* ---------------------------------------------------------- event settings */
function renderEventSettings(body, ev) {
  const f = h("form", { class: "block", novalidate: true });
  const err = h("p", { class: "form-error", role: "alert" });
  f.append(
    h("label", { class: "field" }, "Event name", h("input", { name: "name", value: ev.name, maxlength: 120, required: true, autocomplete: "off" })),
    h("label", { class: "field" }, "Host", h("input", { name: "host", value: ev.host || "", maxlength: 120, autocomplete: "off" })),
    h("label", { class: "field" }, "Date", h("input", { name: "event_date", type: "date", value: ev.event_date || "" })),
    err, h("div", null, h("button", { type: "submit", class: "btn primary" }, "Save details")));
  f.onsubmit = async (e) => {
    e.preventDefault(); err.textContent = "";
    try { await api(`/api/event-registry/${enc(ev.slug)}`, { method: "PUT", body: JSON.stringify({ name: f.name.value.trim(), host: f.host.value.trim(), event_date: f.event_date.value || null }) }); toast("Details saved"); await loadEvents(); route(); }
    catch (x) { err.textContent = x.message; }
  };
  const pf = h("form", { class: "block", novalidate: true });
  const perr = h("p", { class: "form-error", role: "alert" });
  pf.append(
    h("label", { class: "field" }, "Consent notice", h("textarea", { name: "consent_notice", rows: 4, maxlength: 2000, placeholder: "e.g. This venue uses cameras to count guests. Photos are kept for 30 days and are not shared…" }, ev.consent_notice || ""),
      h("small", null, "Shown at the top of this event’s overview, so staff can read it out or print it.")),
    h("label", { class: "field" }, "Keep photos for (days)", h("input", { name: "retention_days", type: "number", min: 1, max: 365, inputmode: "numeric", value: ev.retention_days ?? "", placeholder: "Default", style: "max-width:160px" }),
      h("small", null, "Photos and appearance data older than this are deleted automatically. Counts are kept. Empty uses the default from Settings.")),
    perr, h("div", null, h("button", { type: "submit", class: "btn primary" }, "Save privacy settings")));
  pf.onsubmit = async (e) => {
    e.preventDefault(); perr.textContent = "";
    const days = pf.retention_days.value.trim();
    try { await api(`/api/event-registry/${enc(ev.slug)}`, { method: "PUT", body: JSON.stringify({ consent_notice: pf.consent_notice.value, retention_days: days ? Number(days) : null }) }); toast("Privacy settings saved"); await loadEvents(); }
    catch (x) { perr.textContent = x.message; }
  };
  const camBox = h("div", { class: "block" });
  const drawCams = async () => {
    try { const d = await api(`/api/cameras?event=${enc(ev.slug)}`); S.eventCams = d.cameras; } catch (e) { camBox.innerHTML = ""; camBox.append(h("div", { class: "error-box" }, e.message)); return; }
    camBox.innerHTML = "";
    const rows = S.eventCams.map((c) => h("tr", null,
      h("td", null, h("b", { style: "font-weight:550" }, c.name), h("div", { class: "mono muted", style: "font-size:11.5px" }, c.source)),
      h("td", null, zoneBadge(c.location || c.name)), h("td", null, ROLE[c.role] || c.role), h("td", null, h("span", { class: `chip ${c.enabled ? "ok" : ""}` }, c.enabled ? "On" : "Off")),
      h("td", { style: "text-align:right;white-space:nowrap" },
        h("button", { type: "button", class: "btn small", onclick: () => openCameraDialog({ mode: "event", slug: ev.slug, cam: c, onSaved: drawCams, running: ev.status === "running" }) }, "Edit"), " ",
        h("button", { type: "button", class: "btn small quiet", onclick: async () => {
          const ok = await confirmDialog({ title: `Reset ${c.name} to Camera Setup?`, body: "This event’s own changes to the camera (name, zone, line) are replaced with the current Camera Setup values.", ok: "Reset camera" });
          if (!ok) return;
          try { await post(`/api/event-registry/${enc(ev.slug)}/cameras/${enc(c.id)}/reset`); toast(`${c.name} matches Camera Setup again`); drawCams(); } catch (x) { toast(x.message); }
        } }, "Reset"))));
    camBox.append(h("div", { class: "card table-wrap" }, h("table", { class: "data" },
      h("thead", null, h("tr", null, h("th", null, "Camera"), h("th", null, "Zone"), h("th", null, "Role"), h("th", null, "Processing"), h("th", null, ""))),
      h("tbody", null, rows.length ? rows : h("tr", { class: "empty-row" }, h("td", { colspan: 5 }, "No cameras in this event yet."))))),
      h("div", { class: "actions" },
        h("button", { type: "button", class: "btn", onclick: async () => {
          try { const r = await post(`/api/event-registry/${enc(ev.slug)}/cameras/from-setup`, {}); toast(r.added && r.added.length ? `Added ${plural(r.added.length, "camera")} from Camera Setup` : "All enabled cameras from Camera Setup are already in this event"); drawCams(); }
          catch (x) { toast(x.message); }
        } }, "Add missing cameras from Camera Setup"),
        h("button", { type: "button", class: "btn", onclick: () => openCameraDialog({ mode: "event", slug: ev.slug, cam: null, onSaved: drawCams, running: ev.status === "running" }) }, "Add a camera for this event only"),
        h("a", { class: "btn quiet", href: "#/cameras" }, "Open Camera Setup")));
  };
  drawCams();
  body.append(h("div", { class: "settings-grid" },
    h("div", { class: "label-col" }, h("h2", null, "Details")), f,
    h("div", { class: "label-col" }, h("h2", null, "Cameras for this event"), h("p", null, "This event’s own copy of the cameras. Changing a camera or a zone name here affects only this event.")), camBox,
    h("div", { class: "label-col" }, h("h2", null, "Privacy")), pf,
    h("div", { class: "label-col" }, h("h2", null, "Export"), h("p", null, "Everything stays on this computer until you download it.")),
    h("div", { class: "block" },
      h("div", { class: "actions" },
        h("a", { class: "btn", href: `/api/events/${enc(ev.slug)}/export`, download: `${ev.slug}-export.zip` }, "Export event (CSV and photos)"),
        h("a", { class: "btn", href: `/api/events/${enc(ev.slug)}/photos/download`, download: `${ev.slug}-photos.zip` }, "Download all photos")),
      h("p", { class: "hint" }, "The export has a guest list, every confirmed entry and exit, the cameras, and the photos. No names, camera passwords or file locations."))));
}

/* ============================================= camera dialog + line editor */
const dlg = $("cam-dialog"), form = $("cam-form");
const editor = { ctx: null, camId: null, zones: {}, line: null, in_side: "right", mode: null, points: [], drag: null };
const DEFAULT_LINE = [[0.1, 0.6], [0.9, 0.6]];
const countsRole = (role) => role === "entry" || role === "exit";
const round4 = (v) => Math.round(Math.min(1, Math.max(0, v)) * 10000) / 10000;
/* ctx: {mode: "setup"|"event", slug?, cam, onSaved, running?} */
function camApi(ctx) {
  if (ctx.mode === "setup") return { list: "/api/camera-setup", one: (id) => `/api/camera-setup/${enc(id)}`, test: "/api/camera-setup/test", snap: (id) => `/api/camera-setup/${enc(id)}/snapshot` };
  const qs = `?event=${enc(ctx.slug)}`;
  return { list: `/api/cameras${qs}`, one: (id) => `/api/cameras/${enc(id)}${qs}`, test: `/api/cameras/test${qs}`, snap: (id) => `/api/cameras/${enc(id)}/snapshot${qs}` };
}
function openCameraDialog(ctx) {
  const c = ctx.cam;
  editor.ctx = ctx; editor.camId = c ? c.id : null; editor.zones = c ? JSON.parse(JSON.stringify(c.zones || {})) : {};
  editor.line = c && c.line ? c.line.map((p) => [...p]) : null; editor.in_side = (c && c.in_side) || "right";
  editor.mode = null; editor.points = []; editor.drag = null;
  $("cam-dialog-title").textContent = c ? `Edit ${c.name}` : "Add camera";
  $("cam-dialog-sub").textContent = ctx.mode === "setup"
    ? (c ? "Changes apply to events created from now on. Existing and running events keep their own copy." : "Added once here; every new event picks it up automatically.")
    : `Changes apply only to this event.${ctx.running ? " It is running, so the camera reconnects with the new settings." : ""}`;
  form.reset();
  form.name.value = c ? c.name : ""; form.location.value = c ? c.location || "" : "";
  form.source.value = c ? c.source : "";
  form.role.value = c && ROLE[c.role] ? c.role : c ? "monitoring" : "entry";
  form.detection_fps.value = c && c.detection_fps ? c.detection_fps : "";
  form.enabled.checked = c ? c.enabled : true; form.detection.checked = c ? c.detection : true;
  $("delete-camera").hidden = !c;
  $("delete-camera").textContent = ctx.mode === "setup" ? "Remove from Camera Setup" : "Remove from this event";
  $("test-result").textContent = ""; $("test-result").className = "test-result"; $("form-error").textContent = "";
  $("save-camera").disabled = false;
  $("zone-img").removeAttribute("src"); $("zone-empty").hidden = false;
  $("zone-empty").textContent = "Test the connection to see the camera picture here.";
  setDrawMode(null); roleChanged();
  dlg.showModal(); form.name.focus();
  if (c) { $("zone-empty").textContent = "Loading a picture from the camera…"; $("zone-img").src = `${camApi(ctx).snap(c.id)}${ctx.mode === "setup" ? "?" : "&"}t=${Date.now()}`; }
  setTimeout(drawZones, 60);
}
$("zone-img").onload = () => { $("zone-empty").hidden = true; drawZones(); };
$("zone-img").onerror = () => { if ($("zone-img").getAttribute("src")) { $("zone-empty").hidden = false; $("zone-empty").textContent = "No picture from this camera right now. Check the link and test the connection."; } };
for (const r of form.querySelectorAll("input[name=role]")) r.addEventListener("change", roleChanged);
function roleChanged() {
  const role = form.role.value;
  if (countsRole(role) && !editor.line) editor.line = DEFAULT_LINE.map((p) => [...p]);
  $("draw-line").hidden = !countsRole(role); $("swap-side").hidden = !countsRole(role);
  if (editor.mode === "line" && !countsRole(role)) setDrawMode(null);
  updateLinePreview(); renderZoneList(); drawZones();
}
function updateLinePreview() {
  const role = form.role.value;
  $("line-preview").textContent = role === "entry"
    ? "Entry: a confirmed person walking from OUTSIDE across the yellow line to INSIDE counts as one entry. Standing on the line or stepping back and forth is not counted again."
    : role === "exit" ? "Exit: a confirmed person walking from INSIDE across the yellow line to OUTSIDE counts as one exit."
      : "Monitoring: recognises guests (hall, buffet, stage) and never counts entries or exits.";
  if (!editor.mode) $("draw-help").textContent = countsRole(role) ? "Drag the round ends across the doorway. Swap inside / outside if the sides are the wrong way round." : "";
}
$("test-btn").onclick = async () => {
  const btn = $("test-btn"), out = $("test-result"); btn.disabled = true;
  out.className = "test-result"; out.textContent = "Connecting… (up to 15 seconds)";
  try {
    const r = await post(camApi(editor.ctx).test, { source: form.source.value, camera_id: editor.camId });
    if (r.ok) { out.className = "test-result ok"; out.textContent = `Connected: ${r.width}×${r.height}, about ${r.fps} frames a second.`; $("zone-img").src = r.snapshot; }
    else { out.className = "test-result bad"; out.textContent = r.error; }
  } catch (e) { out.className = "test-result bad"; out.textContent = e.message; }
  btn.disabled = false;
};
function setDrawMode(mode) {
  editor.mode = mode; editor.points = [];
  $("finish-zone").hidden = mode !== "zone";
  $("draw-zone").classList.toggle("primary", mode === "zone"); $("draw-line").classList.toggle("primary", mode === "line");
  if (mode === "zone") $("draw-help").textContent = "Click the corners of the area on the picture, then Finish area.";
  else if (mode === "line") $("draw-help").textContent = "Click the two ends of the line across the doorway.";
  else updateLinePreview();
  drawZones();
}
$("draw-zone").onclick = () => setDrawMode(editor.mode === "zone" ? null : "zone");
$("draw-line").onclick = () => setDrawMode(editor.mode === "line" ? null : "line");
$("swap-side").onclick = () => { editor.in_side = editor.in_side === "right" ? "left" : "right"; drawZones(); };
$("finish-zone").onclick = async () => {
  if (editor.points.length < 3) { $("draw-help").textContent = "An area needs at least 3 corners."; return; }
  const pts = editor.points.slice();
  const name = await promptDialog({ title: "Name this area", label: "Area name", ok: "Add area", placeholder: "Dance floor" });
  if (!name) return;
  editor.zones[name] = pts.map((p) => [round4(p[0]), round4(p[1])]);
  setDrawMode(null); renderZoneList();
};
function imageRect(box, img) {
  const iw = img.naturalWidth || 16, ih = img.naturalHeight || 9, s = Math.min(box.width / iw, box.height / ih);
  return { x: (box.width - iw * s) / 2, y: (box.height - ih * s) / 2, w: iw * s, h: ih * s };
}
const zcv = $("zone-canvas");
function canvasHit(e) {
  const box = zcv.getBoundingClientRect(), r = imageRect(box, $("zone-img"));
  const px = [e.clientX - box.left, e.clientY - box.top], p = [(px[0] - r.x) / r.w, (px[1] - r.y) / r.h];
  return { p, px, r, inside: p[0] >= 0 && p[0] <= 1 && p[1] >= 0 && p[1] <= 1 };
}
function endpointAt(hit) {
  if (!editor.line || !countsRole(form.role.value)) return -1;
  return editor.line.findIndex((q) => Math.hypot(hit.r.x + q[0] * hit.r.w - hit.px[0], hit.r.y + q[1] * hit.r.h - hit.px[1]) <= 16);
}
zcv.addEventListener("pointerdown", (e) => {
  const hit = canvasHit(e);
  if (!editor.mode) { const i = endpointAt(hit); if (i >= 0) { editor.drag = i; zcv.setPointerCapture(e.pointerId); zcv.style.cursor = "grabbing"; e.preventDefault(); } return; }
  if (!hit.inside) return;
  editor.points.push(hit.p);
  if (editor.mode === "line" && editor.points.length === 2) {
    const [a, b] = editor.points;
    if (Math.hypot(a[0] - b[0], a[1] - b[1]) < 0.05) { editor.points = [b]; $("draw-help").textContent = "Those points are too close. Click the other end further away."; }
    else { editor.line = [[round4(a[0]), round4(a[1])], [round4(b[0]), round4(b[1])]]; setDrawMode(null); }
  }
  drawZones();
});
zcv.addEventListener("pointermove", (e) => {
  const hit = canvasHit(e);
  if (editor.drag !== null) { editor.line[editor.drag] = [round4(hit.p[0]), round4(hit.p[1])]; drawZones(); return; }
  zcv.style.cursor = editor.mode ? "crosshair" : endpointAt(hit) >= 0 ? "grab" : "default";
});
const endDrag = () => { if (editor.drag !== null) { editor.drag = null; zcv.style.cursor = "grab"; drawZones(); } };
zcv.addEventListener("pointerup", endDrag); zcv.addEventListener("pointercancel", endDrag);
function drawZones() {
  const box = zcv.getBoundingClientRect(); if (!box.width) return;
  zcv.width = box.width * devicePixelRatio; zcv.height = box.height * devicePixelRatio;
  const ctx = zcv.getContext("2d"); ctx.scale(devicePixelRatio, devicePixelRatio);
  const r = imageRect(box, $("zone-img")), P = (p) => [r.x + p[0] * r.w, r.y + p[1] * r.h];
  ctx.font = "600 13px Geist, system-ui"; ctx.lineWidth = 2;
  for (const [name, poly] of Object.entries(editor.zones)) {
    ctx.beginPath(); poly.forEach((p, i) => (i ? ctx.lineTo(...P(p)) : ctx.moveTo(...P(p)))); ctx.closePath();
    ctx.fillStyle = "rgba(214,163,94,.18)"; ctx.fill(); ctx.strokeStyle = "#D6A35E"; ctx.stroke();
    const [lx, ly] = P(poly[0]); ctx.fillStyle = "#F2D2A2"; ctx.fillText(name, lx + 4, ly + 14);
  }
  if (editor.line && countsRole(form.role.value) && editor.mode !== "line") drawCountLine(ctx, editor.line, editor.in_side, form.role.value, r, true);
  if (editor.points.length) {
    ctx.strokeStyle = "#fff"; ctx.fillStyle = "#fff"; ctx.lineWidth = 2; ctx.beginPath();
    editor.points.forEach((p, i) => { const [x, y] = P(p); if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y); }); ctx.stroke();
    for (const p of editor.points) { const [x, y] = P(p); ctx.beginPath(); ctx.arc(x, y, 5, 0, 7); ctx.fill(); }
  }
}
function renderZoneList() {
  const ul = $("zone-list"); ul.innerHTML = "";
  for (const name of Object.keys(editor.zones)) ul.append(h("li", null, `Area: ${name}`, h("button", { type: "button", "aria-label": `Remove area ${name}`, onclick: () => { delete editor.zones[name]; renderZoneList(); drawZones(); } }, "✕")));
}
window.addEventListener("resize", () => { if (dlg.open) drawZones(); });
form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("save-camera"); if (btn.disabled) return;
  const err = $("form-error"); err.textContent = "";
  const role = form.role.value;
  const body = {
    name: form.name.value.trim(), location: form.location.value.trim(), source: form.source.value.trim(), role,
    enabled: form.enabled.checked, detection: form.detection.checked,
    detection_fps: form.detection_fps.value ? Number(form.detection_fps.value) : null,
    zones: editor.zones, line: countsRole(role) ? editor.line : null, in_side: editor.in_side,
  };
  if (!body.name) { err.textContent = "Enter a camera name."; form.name.focus(); return; }
  if (!body.source) { err.textContent = "Enter the camera’s RTSP link."; form.source.focus(); return; }
  btn.disabled = true; btn.textContent = "Saving…";
  const a = camApi(editor.ctx);
  try {
    if (editor.camId) await api(a.one(editor.camId), { method: "PUT", body: JSON.stringify(body) });
    else await post(a.list, body);
    dlg.close(); toast("Camera saved"); editor.ctx.onSaved && editor.ctx.onSaved();
  } catch (x) { err.textContent = x.message; }
  btn.disabled = false; btn.textContent = "Save camera";
});
$("delete-camera").onclick = async () => {
  const ctx = editor.ctx, c = ctx.cam;
  dlg.close();
  const ok = await confirmDialog({
    title: ctx.mode === "setup" ? `Remove ${c.name} from Camera Setup?` : `Remove ${c.name} from this event?`,
    body: ctx.mode === "setup" ? "New events won’t include it. Events that already use it keep their own copy, so nothing that is running changes." : "This event stops using the camera. Guests, photos and counts already recorded are kept.",
    ok: "Remove camera", danger: true,
  });
  if (!ok) { dlg.showModal(); return; }
  try { await api(camApi(ctx).one(c.id), { method: "DELETE" }); toast(`${c.name} removed`); ctx.onSaved && ctx.onSaved(); }
  catch (x) { toast(x.message); }
};

/* ------------------------------------------------------------------- start */
document.getElementById("js-warning")?.remove();
(async () => {
  connectCameras();
  await loadEvents();
  route();
  setInterval(() => { if (!S.view || S.view.level === "event") loadEvents(); }, 15000);
})();
