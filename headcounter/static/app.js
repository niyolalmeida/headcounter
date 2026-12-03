/* Headcounter dashboard. Plain JavaScript, no build step.
 *
 * Two levels (see docs/design-system.md):
 *   app:   #/events, #/banquets (Banquet Setup), #/banquets/<banquet-id> (its cameras), #/settings
 *   event: #/e/<event-id>/overview | live | people | people/<GUEST_001> | people/review | activity | settings
 * Several events can be live at once (one per banquet). Live data:
 * /ws/cameras?event=<event-id> (camera health, person boxes and activity of
 * the event being viewed; each live event has its own feed). Video:
 * /api/cameras/<id>/stream?event=<event-id> (MJPEG). Everything shown comes
 * from the server; nothing here is simulated.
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
function goLogin() {
  if (!location.pathname.endsWith("/login")) location.assign("/login");
}
async function logout() {
  try { await fetch("/logout", { method: "POST" }); } catch (e) { /* still leave the page */ }
  location.assign("/login");
}
async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (r.status === 401) { goLogin(); throw new Error("Login required"); }
  if (!r.ok) {
    let msg = r.statusText || `Error ${r.status}`;
    let detail = null;
    try { const d = await r.json(); detail = d.detail; msg = typeof d.detail === "string" ? d.detail : (d.detail && d.detail.message) || msg; } catch (e) { /* not json */ }
    const err = new Error(msg); err.status = r.status; err.detail = detail; throw err;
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
  document.body.append(t); clearTimeout(toastTimer); toastTimer = setTimeout(() => t.remove(), Math.min(9000, 2600 + text.length * 45));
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
  events: [], running: null, runningSet: new Set(), loaded: false, loadError: "",
  tz: "Asia/Kolkata",  // the venue time zone (from the server): all event dates and times use it
  procOnline: false,
  live: {}, dets: {}, feed: [], summary: {},   // live data of the event being viewed (from /ws/cameras?event=)
  ws: null, wsEvent: null,
  view: null,          // the route being shown
  cleanups: [],        // run when leaving a view
  eventCams: [],       // cameras of the event being shown
  banquets: null,      // Banquet Setup (for Create Event and the Events page)
};
const evBySlug = (slug) => S.events.find((e) => e.slug === slug) || null;
const isRunning = (slug) => !!slug && S.runningSet.has(slug);
const ROLE = { entry: "Entry", exit: "Exit", monitoring: "Monitoring" };
const STATUS = {
  running: ["Running", "ok"], setup: ["Not started", ""], stopped: ["Stopped", ""],
  ONLINE: ["Online", "ok"], CONNECTING: ["Connecting", "warn"], OFFLINE: ["Offline", "bad"], DISABLED: ["Disabled", ""],
  "EVENT STOPPED": ["Not running", ""], "IN USE": ["In use by another event", "warn"], TESTED: ["Tested", "ok"], "TEST FAILED": ["Test failed", "bad"], "NOT TESTED": ["Not tested", "warn"],
  inside: ["Inside", "ok"], exited: ["Left", ""], unknown: ["Not sure", "warn"],
};
/* Event lifecycle (events.phase from the server). */
const PHASE = {
  draft: ["Not scheduled", ""], scheduled: ["Scheduled", "sky"], starting: ["Starting", "sky pulse"], live: ["Live", "ok pulse"],
  ending: ["Ending", "warn"], completed: ["Completed", ""], missed: ["Missed", "bad"], error: ["Error", "bad"],
};
const chip = (key) => { const [text, cls] = STATUS[key] || [key, ""]; return h("span", { class: `chip ${cls}` }, text); };
const phaseChip = (ev) => { const [text, cls] = PHASE[ev.phase] || PHASE.draft; return h("span", { class: `chip ${cls}`, title: ev.phase_note || null }, text); };
const zoneBadge = (z) => h("span", { class: "zone" }, z);
/* G-0012 as a badge; a link to the profile when an event is given. */
const guestCode = (pid, slug = null, cls = "") => (slug
  ? h("a", { class: `gcode ${cls}`, href: `#/e/${enc(slug)}/people/${pid}` }, code(pid))
  : h("span", { class: `gcode ${cls}` }, code(pid)));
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
const EVENT_TYPES = ["Wedding", "Engagement", "Pre-wedding", "Baby Shoot", "Birthday Party", "Communion", "Anniversary", "Corporate Event", "Other"];

/* ------------------------------------------------------------------- icons */
const ICON_PATHS = {
  events: "M4 7.5A2.5 2.5 0 0 1 6.5 5h11A2.5 2.5 0 0 1 20 7.5v10a2.5 2.5 0 0 1-2.5 2.5h-11A2.5 2.5 0 0 1 4 17.5zM4 10h16M8.5 3v4M15.5 3v4",
  plus: "M12 5v14M5 12h14",
  camera: "M3.5 8.5A2.5 2.5 0 0 1 6 6h7a2.5 2.5 0 0 1 2.5 2.5v7A2.5 2.5 0 0 1 13 18H6a2.5 2.5 0 0 1-2.5-2.5zM15.5 10.5l5-3v9l-5-3",
  settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 13.5a7.6 7.6 0 0 0 0-3l2-1.6-2-3.4-2.4 1a7.5 7.5 0 0 0-2.6-1.5L14 2.5h-4l-.4 2.5A7.5 7.5 0 0 0 7 6.5l-2.4-1-2 3.4 2 1.6a7.6 7.6 0 0 0 0 3l-2 1.6 2 3.4 2.4-1a7.5 7.5 0 0 0 2.6 1.5l.4 2.5h4l.4-2.5a7.5 7.5 0 0 0 2.6-1.5l2.4 1 2-3.4z",
  search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-4-4",
  more: "M5 12h.01M12 12h.01M19 12h.01",
  open: "M14 4h6v6M20 4l-9 9M18 14v4.5A1.5 1.5 0 0 1 16.5 20h-11A1.5 1.5 0 0 1 4 18.5v-11A1.5 1.5 0 0 1 5.5 6H10",
  trash: "M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4.5A1.5 1.5 0 0 1 10.5 3h3A1.5 1.5 0 0 1 15 4.5V7",
  play: "M8 5.5v13l11-6.5z",
  stop: "M7 7h10v10H7z",
  back: "M15 6l-6 6 6 6",
  clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2",
  users: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM2.5 20c.6-3.6 3.2-5.8 6.5-5.8s5.9 2.2 6.5 5.8M16 4.2a3.5 3.5 0 0 1 0 6.6M18.5 14.5c1.7.8 2.8 2.6 3.1 5.5",
  pin: "M12 21s-6.5-5.6-6.5-11a6.5 6.5 0 0 1 13 0c0 5.4-6.5 11-6.5 11zM12 12.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z",
  up: "M6 15l6-6 6 6",
  down: "M6 9l6 6 6-6",
  hall: "M3 20h18M5 20V10l7-5 7 5v10M9 20v-5h6v5M9 11h.01M15 11h.01",
  edit: "M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4",
  warn: "M12 4l9 16H3zM12 10v4M12 17h.01",
};
function icon(name, cls = "i") {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("class", cls); svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path"); p.setAttribute("d", ICON_PATHS[name] || ""); svg.append(p);
  return svg;
}

/* Cover placeholders: a line illustration per event type (no fake photos). */
const PH = {
  Wedding: ["wedding", '<circle cx="47" cy="68" r="22" stroke="#22252A" stroke-width="2.4"/><circle cx="73" cy="68" r="22" stroke="#245A85" stroke-width="2.4"/><path d="M73 46l-5-7h10z" stroke="#245A85" stroke-width="2"/>'],
  Engagement: ["engagement", '<circle cx="60" cy="74" r="24" stroke="#22252A" stroke-width="2.4"/><path d="M48 40l6-9h12l6 9-12 12z" stroke="#245A85" stroke-width="2.2"/><path d="M48 40h24M54 31l6 21 6-21" stroke="#245A85" stroke-width="1.4"/>'],
  "Pre-wedding": ["prewedding", '<rect x="24" y="40" width="72" height="50" rx="9" stroke="#22252A" stroke-width="2.4"/><path d="M46 40l5-8h18l5 8" stroke="#22252A" stroke-width="2.4"/><circle cx="60" cy="65" r="15" stroke="#245A85" stroke-width="2.4"/><path d="M60 72c-6-4-8-7-8-10a4 4 0 0 1 8-1 4 4 0 0 1 8 1c0 3-2 6-8 10z" stroke="#245A85" stroke-width="1.6"/>'],
  "Baby Shoot": ["baby", '<path d="M70 30a30 30 0 1 0 22 46A26 26 0 0 1 70 30z" stroke="#22252A" stroke-width="2.4"/><path d="M84 34l2 5 5 2-5 2-2 5-2-5-5-2 5-2zM98 56l1.5 3.5L103 61l-3.5 1.5L98 66l-1.5-3.5L93 61l3.5-1.5z" stroke="#245A85" stroke-width="1.8"/>'],
  "Birthday Party": ["birthday", '<ellipse cx="46" cy="48" rx="15" ry="18" stroke="#245A85" stroke-width="2.4"/><ellipse cx="74" cy="42" rx="15" ry="18" stroke="#22252A" stroke-width="2.4"/><path d="M46 66l-3 4h6zM74 60l-3 4h6z" stroke-width="1.8" stroke="#22252A"/><path d="M46 70c4 10-6 16 2 30M74 64c-6 12 6 20-2 36" stroke="#22252A" stroke-width="1.6"/>'],
  Communion: ["communion", '<rect x="52" y="52" width="16" height="44" rx="3" stroke="#22252A" stroke-width="2.4"/><path d="M60 52v-6" stroke="#22252A" stroke-width="2"/><path d="M60 26c6 7 6 12 0 16-6-4-6-9 0-16z" stroke="#245A85" stroke-width="2.2"/><circle cx="60" cy="36" r="17" stroke="#245A85" stroke-width="1.2" stroke-dasharray="2 5"/>'],
  Anniversary: ["anniversary", '<g transform="rotate(-14 46 60)"><path d="M34 34h24l-2 18a10 10 0 0 1-20 0zM46 62v26M38 88h16" stroke="#22252A" stroke-width="2.4"/></g><g transform="rotate(14 74 60)"><path d="M62 34h24l-2 18a10 10 0 0 1-20 0zM74 62v26M66 88h16" stroke="#245A85" stroke-width="2.4"/></g><path d="M60 22v8M52 26l3 5M68 26l-3 5" stroke="#245A85" stroke-width="1.8"/>'],
  "Corporate Event": ["corporate", '<rect x="26" y="30" width="68" height="44" rx="5" stroke="#22252A" stroke-width="2.4"/><path d="M60 74v12M46 96l14-10 14 10" stroke="#22252A" stroke-width="2.4"/><path d="M40 62v-8M52 62V46M64 62V50M76 62V40" stroke="#245A85" stroke-width="3"/>'],
  Other: ["other", '<path d="M60 26l6 22 22 6-22 6-6 22-6-22-22-6 22-6z" stroke="#22252A" stroke-width="2.4"/><path d="M88 80l2.5 6 6 2.5-6 2.5-2.5 6-2.5-6-6-2.5 6-2.5z" stroke="#245A85" stroke-width="2"/>'],
};
function placeholder(ev, small = false) {
  const [cls, art] = PH[ev.event_type] || PH.Other;
  const label = ev.event_type_label || ev.event_type || "Event";
  const wrap = h("div", { class: `ph ph-${cls}${small ? " sm" : ""}`, role: "img", "aria-label": `${label} (no photo yet)` });
  const inner = h("div", { class: "ph-art" });
  inner.innerHTML = `<svg viewBox="0 0 120 120" aria-hidden="true">${art}</svg>`;
  inner.append(h("span", { class: "ph-label" }, label));
  wrap.append(inner);
  return wrap;
}
function coverImg(ev, size = "card", attrs = {}) {
  const c = ev.cover;
  return h("img", { src: size === "card" ? c.card_url : c.url, alt: "", width: 1200, height: 800, decoding: "async",
    style: `object-position:${c.x}% ${c.y}%`, ...attrs });
}

/* ------------------------------------------------------------- venue time */
const TZF = {};
function tzFmt(key, opts) { const k = `${S.tz}|${key}`; return TZF[k] || (TZF[k] = new Intl.DateTimeFormat(undefined, { timeZone: S.tz, ...opts })); }
const dayKey = (t) => new Intl.DateTimeFormat("en-CA", { timeZone: S.tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(t * 1000));
const venueToday = () => dayKey(Date.now() / 1000);
const venueDay = (offset) => { const [y, m, d] = venueToday().split("-").map(Number); const t = new Date(Date.UTC(y, m - 1, d + offset)); return t.toISOString().slice(0, 10); };
const fmtVTime = (t) => (t ? tzFmt("t", { hour: "numeric", minute: "2-digit" }).format(new Date(t * 1000)) : "–");
const fmtVDay = (t) => (t ? tzFmt("d", { weekday: "short", day: "numeric", month: "short" }).format(new Date(t * 1000)) : "–");
const fmtVDayLong = (iso) => new Intl.DateTimeFormat(undefined, { timeZone: "UTC", weekday: "long", day: "numeric", month: "long", year: "numeric" }).format(new Date(`${iso}T12:00:00Z`));
const fmtVWeekday = (iso) => new Intl.DateTimeFormat(undefined, { timeZone: "UTC", weekday: "long" }).format(new Date(`${iso}T12:00:00Z`));
const fmtVMonthYear = (iso) => new Intl.DateTimeFormat(undefined, { timeZone: "UTC", month: "long", year: "numeric" }).format(new Date(`${iso}T12:00:00Z`));
const fmtVDate = (iso) => new Intl.DateTimeFormat(undefined, { timeZone: "UTC", day: "numeric", month: "long", year: "numeric" }).format(new Date(`${iso}T12:00:00Z`));
const tzShort = () => { try { return tzFmt("z", { timeZoneName: "short" }).formatToParts(new Date()).find((p) => p.type === "timeZoneName").value; } catch (e) { return S.tz; } };
/* "Sat, 5 Dec · 6:00 pm – 11:30 pm" (end date added when it differs). */
function whenText(ev) {
  if (!ev.starts_at) return ev.event_date ? fmtDay(ev.event_date) : "No schedule yet";
  const sameDay = ev.ends_at && dayKey(ev.starts_at) === dayKey(ev.ends_at);
  const end = ev.ends_at ? (sameDay ? fmtVTime(ev.ends_at) : `${fmtVDay(ev.ends_at)}, ${fmtVTime(ev.ends_at)}`) : "";
  return `${fmtVDay(ev.starts_at)} · ${fmtVTime(ev.starts_at)}${end ? ` – ${end}` : ""}`;
}
const evDayKey = (ev) => (ev.starts_local ? ev.starts_local.date : ev.event_date || (ev.created_at ? dayKey(ev.created_at) : venueToday()));
const evSortTime = (ev) => ev.starts_at || (ev.event_date ? Date.parse(`${ev.event_date}T12:00:00Z`) / 1000 : ev.created_at || 0);
function tickClock() {
  const el = $("venue-clock"); if (!el) return;
  el.textContent = `Venue time ${tzFmt("clock", { hour: "numeric", minute: "2-digit" }).format(new Date())} · ${S.tz.replace("_", " ")}`;
}

/* -------------------------------------------------------------------- data */
async function loadEvents() {
  try {
    const d = await api("/api/event-registry");
    S.events = d.events; S.running = d.running; S.runningSet = new Set(d.running_events || (d.running ? [d.running] : []));
    S.loaded = true; S.loadError = "";
    if (d.timezone && d.timezone !== S.tz) { S.tz = d.timezone; tickClock(); }
  } catch (e) { S.loadError = e.message; }
  renderNav();
  return S.events;
}
function setProcessor(online) {
  S.procOnline = !!online;
  $("proc-dot").className = `dot ${online ? "on" : "off"}`;
  $("proc-text").textContent = online ? "Camera processor running" : "Camera processor not running";
}
const camName = (id) => (S.eventCams.find((c) => c.id === id) || {}).name || (S.live[id] || {}).name || id;
const camZone = (id) => { const c = S.eventCams.find((x) => x.id === id); return c ? c.location || c.name || c.id : id; };

/* Live connection (always on: processor status, plus activity and boxes of
 * the event being viewed). Each live event has its own feed, so opening one
 * event never mixes in another's cameras, and never affects its processing. */
const liveListeners = new Set();
function connectCameras(event = S.wsEvent || "") {
  if (S.ws && S.ws.readyState <= 1 && S.wsEvent === event) return;
  if (S.ws) { const old = S.ws; S.ws = null; old.onclose = null; old.onmessage = null; try { old.close(); } catch (e) { /* closed */ } }
  if (S.wsEvent !== event) { S.live = {}; S.dets = {}; S.feed = []; S.summary = {}; }
  S.wsEvent = event;
  const ws = new WebSocket(wsUrl(event ? `/ws/cameras?event=${enc(event)}` : "/ws/cameras"));
  S.ws = ws;
  ws.onmessage = (e) => {
    if (S.ws !== ws) return;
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
  ws.onclose = (ev) => {
    if (S.ws !== ws) return;
    if (ev.code === 4401) { goLogin(); return; }
    setProcessor(false);
    setTimeout(() => { if (S.ws === ws) { S.ws = null; connectCameras(); } }, 3000);
  };
}
function onLive(fn) { liveListeners.add(fn); S.cleanups.push(() => liveListeners.delete(fn)); }
function every(ms, fn) { const t = setInterval(fn, ms); S.cleanups.push(() => clearInterval(t)); }

/* ------------------------------------------------------------------ routing */
function parseRoute() {
  const [path, query] = location.hash.replace(/^#\/?/, "").split("?");
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  const q = new URLSearchParams(query || "");
  if (parts[0] === "e" && parts[1]) {
    const sub = parts[2] || "overview";
    return { level: "event", slug: parts[1], page: ["overview", "live", "people", "activity", "settings"].includes(sub) ? sub : "overview", rest: parts.slice(3), q };
  }
  if (parts[0] === "cameras") return { level: "app", page: "banquets", rest: [], q, redirect: "#/banquets" };  // old Camera Setup link
  if (["events", "banquets", "settings"].includes(parts[0])) return { level: "app", page: parts[0], rest: parts.slice(1), q };
  if (parts[0] === "create") return { level: "app", page: "events", rest: [], q, create: true };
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
let lastRouteKey = "";
function route() {
  const r = parseRoute();
  if (!r) { history.replaceState(null, "", location.pathname + legacyRoute()); return route(); }
  setDrawer(false);
  if (r.redirect) { history.replaceState(null, "", location.pathname + r.redirect); return route(); }
  connectCameras(r.level === "event" ? r.slug : "");
  if (r.create) { history.replaceState(null, "", location.pathname + "#/events"); openWizard(); if (S.view && S.view.page === "events" && S.view.level === "app") return; return route(); }
  const key = r.level === "event" ? `e/${r.slug}/${r.page}/${r.rest.join("/")}` : `${r.page}/${r.rest.join("/")}`;
  if (S.view && key === lastRouteKey && r.page === "events" && r.level === "app") { S.view.q = r.q; return; }  // only filters changed
  lastRouteKey = key;
  for (const fn of S.cleanups.splice(0)) { try { fn(); } catch (e) { /* ignore */ } }
  S.view = r;
  renderNav();
  const main = $("main"); main.innerHTML = "";
  const view = r.level === "event" ? renderEventView : { events: renderEvents, banquets: renderBanquets, settings: renderSettings }[r.page];
  view(main, r);
  window.scrollTo(0, 0);
  if (document.activeElement && document.activeElement !== document.body && !main.contains(document.activeElement)
      && !$("wizard").open) main.focus({ preventScroll: true });
}
window.addEventListener("hashchange", route);

/* ---------------------------------------------------------------- sidebar */
function renderNav() {
  const r = S.view; if (!r) return;
  const nav = $("nav"); nav.innerHTML = "";
  const current = r.level === "event" ? "events" : r.page;
  const link = (href, label, ic, key) => nav.append(h("a", { href, "aria-current": current === key ? "page" : null }, icon(ic), h("span", null, label)));
  link("#/events", "Events", "events", "events");
  nav.append(h("button", { type: "button", class: "create", onclick: () => { setDrawer(false); openWizard(); } },
    icon("plus"), h("span", null, "Create Event"), h("span", { class: "plus", "aria-hidden": "true" }, icon("plus"))));
  link("#/banquets", "Banquet Setup", "hall", "banquets");
  link("#/settings", "Settings", "settings", "settings");
}
function setDrawer(open) {
  $("side").classList.toggle("open", open); $("scrim").classList.toggle("open", open);
  $("menu-open").setAttribute("aria-expanded", String(open));
  if (open) $("menu-close").focus();
}
$("logout").onclick = logout;
$("menu-open").onclick = () => setDrawer(true);
$("menu-close").onclick = () => { setDrawer(false); $("menu-open").focus(); };
$("scrim").onclick = () => setDrawer(false);
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && $("side").classList.contains("open")) { setDrawer(false); $("menu-open").focus(); } });

/* ------------------------------------------------------------------ menus */
let openMenuEl = null;
function closeMenu() { if (!openMenuEl) return; openMenuEl.btn.setAttribute("aria-expanded", "false"); openMenuEl.el.remove(); openMenuEl = null; }
function showMenu(btn, items) {
  if (openMenuEl && openMenuEl.btn === btn) { closeMenu(); return; }
  closeMenu();
  const el = h("div", { class: "menu", role: "menu" });
  for (const it of items) {
    if (it === "-") { el.append(h("hr")); continue; }
    const node = it.href ? h("a", { href: it.href, role: "menuitem", class: it.danger ? "danger" : null }, icon(it.icon), it.label)
      : h("button", { type: "button", role: "menuitem", class: it.danger ? "danger" : null }, icon(it.icon), it.label);
    node.addEventListener("click", () => { closeMenu(); if (it.run) it.run(); });
    el.append(node);
  }
  document.body.append(el);
  const r = btn.getBoundingClientRect();
  const w = el.offsetWidth, top = Math.min(r.bottom + 6, window.innerHeight - el.offsetHeight - 8);
  el.style.top = `${Math.max(8, top)}px`; el.style.left = `${Math.max(8, Math.min(r.right - w, window.innerWidth - w - 8))}px`;
  btn.setAttribute("aria-expanded", "true");
  openMenuEl = { el, btn, y: window.scrollY };
  el.querySelector("[role=menuitem]")?.focus({ preventScroll: true });
  el.addEventListener("keydown", (e) => {
    const items2 = [...el.querySelectorAll("[role=menuitem]")]; const i = items2.indexOf(document.activeElement);
    if (e.key === "ArrowDown") { e.preventDefault(); items2[(i + 1) % items2.length].focus(); }
    if (e.key === "ArrowUp") { e.preventDefault(); items2[(i - 1 + items2.length) % items2.length].focus(); }
    if (e.key === "Escape" || e.key === "Tab") { e.preventDefault(); closeMenu(); btn.focus(); }
  });
}
document.addEventListener("pointerdown", (e) => { if (openMenuEl && !openMenuEl.el.contains(e.target) && !openMenuEl.btn.contains(e.target)) closeMenu(); });
window.addEventListener("scroll", () => { if (openMenuEl && Math.abs(window.scrollY - openMenuEl.y) > 48) closeMenu(); }, { passive: true });
window.addEventListener("resize", closeMenu);

/* ================================================================ EVENTS */
const FILTER_KEYS = ["q", "type", "status", "date", "sort"];
function readFilters() { const q = (S.view && S.view.q) || new URLSearchParams(); const f = {}; for (const k of FILTER_KEYS) f[k] = q.get(k) || ""; return f; }
function writeFilters(f) {
  const q = new URLSearchParams(); for (const k of FILTER_KEYS) if (f[k]) q.set(k, f[k]);
  const hash = `#/events${q.toString() ? `?${q}` : ""}`;
  history.replaceState(null, "", location.pathname + hash);
  S.view.q = q;
}
const STATUS_FILTERS = [["", "All statuses"], ["live", "Live now"], ["scheduled", "Scheduled"], ["completed", "Completed"], ["missed", "Missed"], ["error", "Error"], ["draft", "Not scheduled"]];
function renderEvents(main) {
  const page = h("div", { class: "page" });
  page.append(h("header", { class: "page-head" },
    h("div", null, h("h1", null, "Events"), h("p", { class: "lede" }, "Every wedding and function, with its own guests, photos and activity. Events start and end on their schedule.")),
    h("div", { class: "actions" }, h("button", { type: "button", class: "btn primary large", onclick: () => openWizard() }, icon("plus"), "Create Event"))));
  const f = readFilters();
  const search = h("input", { type: "search", name: "q", placeholder: "Search events or banquets…", "aria-label": "Search events by name or banquet", value: f.q, autocomplete: "off", spellcheck: "false" });
  const typeSel = h("select", { name: "type", "aria-label": "Event type" }, h("option", { value: "" }, "All event types"), EVENT_TYPES.map((t) => h("option", { value: t }, t)));
  const statusSel = h("select", { name: "status", "aria-label": "Status" }, STATUS_FILTERS.map(([v, l]) => h("option", { value: v }, l)));
  const dateIn = h("input", { type: "date", name: "date", "aria-label": "Show events on this date", value: f.date });
  const sortSel = h("select", { name: "sort", "aria-label": "Sort" }, h("option", { value: "" }, "Newest first"), h("option", { value: "oldest" }, "Oldest first"));
  typeSel.value = f.type; statusSel.value = f.status; sortSel.value = f.sort;
  const toolbar = h("div", { class: "events-toolbar", role: "search" }, h("div", { class: "search" }, icon("search"), search), typeSel, statusSel, dateIn, sortSel);
  const note = h("div", { class: "filter-note", "aria-live": "polite" });
  const body = h("div", { class: "event-groups" }, h("div", { class: "event-grid" }, Array.from({ length: 3 }, skeletonCard)));
  page.append(toolbar, note, body); main.append(page);
  const current = () => ({ q: search.value.trim(), type: typeSel.value, status: statusSel.value, date: dateIn.value, sort: sortSel.value });
  const changed = () => { writeFilters(current()); draw(); };
  let t = null;
  search.addEventListener("input", () => { clearTimeout(t); t = setTimeout(changed, 180); });
  for (const el of [typeSel, statusSel, dateIn, sortSel]) el.addEventListener("change", changed);

  function draw() {
    const fl = current();
    body.innerHTML = ""; note.innerHTML = "";
    if (S.loadError && !S.loaded) {
      body.append(h("div", { class: "error-box", role: "alert" }, h("span", null, `Couldn’t load events: ${S.loadError}. Check that the dashboard can reach PostgreSQL.`),
        h("button", { type: "button", class: "btn small", onclick: () => loadEvents().then(draw) }, "Try Again")));
      return;
    }
    if (!S.events.length) {
      const n = S.banquets === null ? null : S.banquets.length;
      body.append(h("div", { class: "card empty" }, h("h2", null, n === 0 ? "Start by adding your banquets" : "Create your first event"),
        h("p", null, n === 0 ? "Add each banquet hall of the venue in Banquet Setup and its CCTV cameras, once. Then create events: each one uses its banquet’s cameras automatically."
          : "Give it a name, choose its banquet, a start and end time, and a photo if you like. It starts by itself and uses that banquet’s cameras."),
        h("div", { class: "actions", style: "justify-content:center" },
          n === 0 ? h("a", { class: "btn primary large", href: "#/banquets" }, icon("hall"), "Open Banquet Setup")
            : h("button", { type: "button", class: "btn primary large", onclick: () => openWizard() }, icon("plus"), "Create Event"))));
      return;
    }
    const live = S.events.filter((e) => e.status === "running");
    if (live.length > 1) note.append(h("span", null, `${live.length} events are live now, each with its own cameras and guests.`));
    const q = fl.q.toLowerCase();
    let list = S.events.filter((e) => (!q || e.name.toLowerCase().includes(q) || (e.host || "").toLowerCase().includes(q) || (e.banquet_name || "").toLowerCase().includes(q))
      && (!fl.type || e.event_type === fl.type)
      && (!fl.status || e.phase === fl.status || (fl.status === "live" && ["starting", "ending"].includes(e.phase)))
      && (!fl.date || evDayKey(e) === fl.date));
    const filtered = fl.q || fl.type || fl.status || fl.date;
    if (filtered) {
      note.innerHTML = "";
      note.append(h("span", null, list.length ? `${plural(list.length, "event")} found` : "No events match these filters."),
        h("button", { type: "button", class: "btn small quiet", onclick: () => { search.value = ""; typeSel.value = ""; statusSel.value = ""; dateIn.value = ""; changed(); } }, "Clear Filters"));
      if (!list.length) return;
    }
    const oldest = fl.sort === "oldest";
    const today = venueToday(), yesterday = venueDay(-1);
    const groups = new Map();
    const put = (key, ev) => { if (!groups.has(key)) groups.set(key, []); groups.get(key).push(ev); };
    for (const e of list) {
      const k = evDayKey(e);
      if (e.phase === "live" || e.phase === "starting" || k === today) put("today", e);
      else if (k > today) put("upcoming", e);
      else put(k, e);
    }
    const dated = [...groups.keys()].filter((k) => k !== "today" && k !== "upcoming").sort().reverse();
    let order = [groups.has("today") ? "today" : null, groups.has("upcoming") ? "upcoming" : null, ...dated].filter(Boolean);
    if (oldest) order = order.reverse();
    for (const key of order) {
      const evs = groups.get(key).slice().sort((a, b) => (key === "upcoming" ? evSortTime(a) - evSortTime(b) : evSortTime(b) - evSortTime(a)) * (oldest ? -1 : 1));
      if (key === "today") evs.sort((a, b) => (["live", "starting"].includes(b.phase) ? 1 : 0) - (["live", "starting"].includes(a.phase) ? 1 : 0));
      let over, title, big;
      const dayIso = key === "today" ? today : key;
      if (key === "upcoming") { over = "Upcoming"; title = "Scheduled to start by themselves"; }
      else {
        over = key === "today" ? "Today" : key === yesterday ? "Yesterday" : fmtVWeekday(dayIso);
        big = String(Number(dayIso.slice(8, 10))).padStart(2, "0");
        title = key === "today" || key === yesterday ? fmtVDayLong(dayIso).replace(/,? \d{4}$/, "") : fmtVMonthYear(dayIso);
      }
      // The live event (or the first event today) gets the whole row; with
      // several live events at once (one per banquet) they all share the grid.
      const liveToday = evs.filter((e) => ["live", "starting"].includes(e.phase)).length;
      const feature = key === "today" && evs.length && liveToday <= 1 ? evs[0] : null;
      body.append(h("section", { class: `date-group${key === "today" ? " is-today" : ""}`, "aria-label": `${over}, ${key === "upcoming" ? title : fmtVDayLong(dayIso)}` },
        h("div", { class: `date-head${key === "upcoming" ? " no-num" : ""}` }, key === "upcoming" ? null : h("p", { class: "date-num", "aria-hidden": "true" }, big),
          h("p", { class: "overline" }, over), h("h2", null, title), h("span", { class: "count" }, plural(evs.length, "event"))),
        h("div", { class: "event-grid" }, evs.map((e) => eventCard(e, e === feature)))));
    }
  }
  if (S.loaded) draw();
  loadEvents().then(draw);
  if (S.banquets === null) loadBanquets().then(() => { if (!S.events.length) draw(); }).catch(() => {});
  every(10000, () => { if (!openMenuEl) loadEvents().then(draw); });
}
function skeletonCard() {
  return h("div", { class: "ev-card skel-card", "aria-hidden": "true" }, h("div", { class: "ev-cover" }),
    h("div", { class: "ev-body" }, h("div", { class: "skel-line", style: "width:30%" }), h("div", { class: "skel-line", style: "width:75%;height:26px;margin:6px 0" }), h("div", { class: "skel-line", style: "width:55%" })),
    h("div", { class: "ev-stats" }, h("div", null, h("div", { class: "skel-line", style: "width:50%" })), h("div", null, h("div", { class: "skel-line", style: "width:50%" })), h("div", null, h("div", { class: "skel-line", style: "width:50%" }))));
}
function cameraFigure(ev) {
  if (ev.status === "running") {
    // Each live event's own cameras, from its latest checkpoint (several events can be live).
    const fresh = ev.last_checkpoint && Date.now() / 1000 - ev.last_checkpoint < 60;
    const lc = ev.live_cameras;
    const n = ev.enabled_cameras, online = fresh && lc ? Math.min(lc.online, n) : 0;
    return [h("b", null, h("span", { class: `dot ${online ? "on" : "off"}`, "aria-hidden": "true" }), `${online}/${n}`), "Cameras online"];
  }
  return [h("b", null, String(ev.enabled_cameras ?? ev.cameras)), ev.enabled_cameras === 1 ? "Camera" : "Cameras"];
}
function eventCard(ev, feature = false) {
  const href = `#/e/${enc(ev.slug)}/overview`;
  const menuBtn = h("button", { type: "button", class: "ev-menu-btn", "aria-label": `More actions for ${ev.name}`, "aria-haspopup": "menu", "aria-expanded": "false" }, icon("more"));
  menuBtn.onclick = (e) => { e.preventDefault(); e.stopPropagation(); showMenu(menuBtn, eventMenuItems(ev)); };
  const [camB, camLabel] = cameraFigure(ev);
  let note = null;
  if (ev.phase === "scheduled" && ev.starts_at) note = ev.phase_note || `Starts automatically ${fmtAgoUntil(ev.starts_at)}`;
  else if (ev.phase === "missed") note = "Didn’t run: the computer was off during the scheduled time";
  else if (ev.phase === "error") note = ev.phase_note;
  if (ev.status === "running" && ev.resource_warning) note = "This computer can’t keep up with all live cameras; open the event for details";
  const bodyEl = h("div", { class: "ev-body" },
    h("p", { class: "ev-banquet" }, icon("hall"), ev.banquet_name ? ev.banquet_name : "No banquet"),
    h("h3", { class: "ev-name" }, h("a", { href }, ev.name)),
    h("p", { class: "ev-when" }, h("span", { class: "ev-type" }, ev.event_type_label || "Event"), h("span", { class: "sep", "aria-hidden": "true" }, "·"), h("span", null, whenText(ev))),
    feature && ev.host ? h("p", { class: "ev-note" }, `Hosted by ${ev.host}`) : null,
    note ? h("p", { class: "ev-note" }, note) : null);
  // Nothing has been counted before an event first runs: a dash, not a zero that reads as a result.
  const notYet = ["draft", "scheduled", "missed"].includes(ev.phase) && !ev.guests && !ev.entries;
  const stats = h("div", { class: "ev-stats" },
    h("div", null, h("b", { class: notYet ? "pending" : null }, notYet ? (feature ? "Not started" : "–") : fmtNum(ev.guests)), h("span", null, "Unique guests")),
    h("div", null, h("b", null, notYet ? "–" : fmtNum(ev.entries)), h("span", null, "Entries")),
    h("div", null, camB, h("span", null, camLabel)));
  const cover = h("div", { class: "ev-cover" }, ev.cover ? coverImg(ev, feature ? "full" : "card", { loading: feature ? "eager" : "lazy" }) : placeholder(ev), phaseChip(ev), menuBtn);
  return feature
    ? h("article", { class: "ev-card feature" }, cover, h("div", { class: "ev-right" }, bodyEl, stats))
    : h("article", { class: "ev-card" }, cover, bodyEl, stats);
}
function fmtAgoUntil(t) {
  const s = t - Date.now() / 1000;
  if (s <= 60) return "any moment now";
  if (s < 3600) return `in ${Math.round(s / 60)} min`;
  if (s < 86400 && dayKey(t) === venueToday()) return `today at ${fmtVTime(t)}`;
  return `on ${fmtVDay(t)} at ${fmtVTime(t)}`;
}
function eventMenuItems(ev) {
  const base = `#/e/${enc(ev.slug)}`;
  const running = ev.status === "running";
  return [
    { label: "Open Event", icon: "open", href: `${base}/overview` },
    { label: "Event Settings", icon: "settings", href: `${base}/settings` },
    running ? { label: "End Event Now", icon: "stop", run: () => startStop(ev) } : { label: "Start Event Now", icon: "play", run: () => startStop(ev) },
    "-",
    { label: "Delete Event…", icon: "trash", danger: true, run: () => deleteEvent(ev) },
  ];
}
async function startStop(ev, btn) {
  const running = ev.status === "running";
  if (running) {
    const ok = await confirmDialog({ title: `End “${ev.name}” now?`, body: [ev.ends_at && ev.ends_at > Date.now() / 1000 ? `It is scheduled to end at ${fmtVTime(ev.ends_at)}. Ending it now stops the cameras and counting.` : "The cameras disconnect and counting stops.", "Guests, photos and totals are kept."], ok: "End Event", danger: true });
    if (!ok) return;
  } else {
    const body = [];
    const others = S.events.filter((e) => e.status === "running" && e.slug !== ev.slug);
    if (others.length) body.push(`${others.length === 1 ? `“${others[0].name}” is` : `${others.length} other events are`} live too and keep running: each event has its own cameras, guests and counts.`);
    if (ev.phase === "scheduled" && ev.starts_at > Date.now() / 1000) body.push(`It is scheduled to start ${fmtAgoUntil(ev.starts_at)}. Starting now begins counting straight away${ev.ends_at ? `; it still ends at ${fmtVTime(ev.ends_at)}` : ""}.`);
    else if (ev.ends_at && ev.ends_at <= Date.now() / 1000) body.push("Its scheduled end time has passed, so it will keep running until you end it.");
    else body.push("The event’s cameras connect within a few seconds.");
    const ok = await confirmDialog({ title: `Start “${ev.name}” now?`, body, ok: "Start Event" });
    if (!ok) return;
  }
  if (btn) { btn.disabled = true; btn.textContent = running ? "Ending…" : "Starting…"; }
  try { await post(`/api/event-registry/${enc(ev.slug)}/${running ? "stop" : "start"}`); toast(running ? "Event ended. Totals are kept." : "Event starting: cameras connect within a few seconds"); }
  catch (e) {
    const conflicts = e.status === 409 && e.detail && e.detail.conflicts;
    if (conflicts && conflicts.length) {
      // A camera can serve one live event at a time (same banquet, or a shared camera).
      const names = conflicts.map((c) => `“${c.name}”`).join(", ");
      const go = await confirmDialog({ title: `${ev.name} needs cameras that are in use`,
        body: [h("p", null, e.message), h("p", null, `End ${names} and start “${ev.name}”? Guests, photos and totals of ${conflicts.length === 1 ? "that event" : "those events"} are kept.`)],
        ok: `End ${conflicts.length === 1 ? "It" : "Them"} and Start`, danger: true });
      if (go) {
        try { await post(`/api/event-registry/${enc(ev.slug)}/start`, { end_conflicting: true }); toast("Event starting: cameras connect within a few seconds"); }
        catch (x) { toast(x.message); }
      }
    } else toast(e.message);
  }
  await loadEvents(); lastRouteKey = ""; route();
}
async function deleteEvent(ev) {
  const items = ["Event details and schedule", "The event cover photograph", "The event’s camera assignments", "All guest profiles (People)", "All guest photographs",
    "Zone visit history and entries/exits", "Unmatched observations and review items", "Activity and schedule records", "Event settings and exports"];
  const ok = await confirmDialog({
    title: "Delete Event?",
    body: [h("p", null, h("b", null, ev.name), ev.status === "running" ? " is live now. It will be ended first, then deleted." : " will be deleted permanently. This can’t be undone."),
      h("p", { style: "margin-top:12px" }, "This permanently deletes:"), h("ul", null, items.map((t) => h("li", null, t))),
      h("p", { style: "margin-top:12px" }, "Banquet Setup and other events, including events that are live now, are not affected.")],
    ok: "Delete Event", danger: true, typeWord: ev.name, typeLabel: "Type the event name to confirm",
  });
  if (!ok) return;
  toast(`Deleting “${ev.name}”…`);
  try {
    const r = await api(`/api/event-registry/${enc(ev.slug)}`, { method: "DELETE", body: JSON.stringify({ confirm: ev.name }) });
    toast(r.files_pending ? `“${ev.name}” deleted. A few files were in use and will be removed shortly.` : `“${ev.name}” deleted`);
  } catch (e) { toast(`Not deleted: ${e.message}`); return; }
  await loadEvents();
  if (S.view && S.view.level === "event") location.hash = "#/events"; else { lastRouteKey = ""; route(); }
}

function skeletonRows(n) { return Array.from({ length: n }, () => h("div", { class: "card skel", style: "height:84px" })); }

/* ==================================================== CREATE EVENT WIZARD */
/* Two steps: 01 Event Details, 02 Event Photo (optional). Nothing is saved
 * until Create Event; the details stay in memory while the dialog is closed
 * (X or Esc), so Back, closing and reopening never lose anything. */
const COVER_MAX_MB = 15;
const COVER_TYPES = { "image/jpeg": "JPG", "image/png": "PNG", "image/webp": "WEBP" };
const WZ = { step: 1, file: null, url: null, x: 50, y: 50, w: 0, h: 0, busy: false, requestId: null, prevStart: "", touched: false, banquet: null };
const wz = $("wizard"), wf1 = $("wz-form-1"), wf2 = $("wz-form-2");
function newRequestId() { const a = new Uint8Array(16); crypto.getRandomValues(a); return Array.from(a, (x) => x.toString(16).padStart(2, "0")).join(""); }
wf1.event_type.append(...EVENT_TYPES.map((t) => h("option", { value: t }, t)));
$("wz-types").textContent = `JPG, PNG or WEBP supported · up to ${COVER_MAX_MB} MB`;

/* Venue wall-clock date/time <-> epoch seconds (works for any IANA zone). */
function tzOffsetMin(t) {
  const p = Object.fromEntries(tzFmt("parts", { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" })
    .formatToParts(new Date(t * 1000)).map((x) => [x.type, x.value]));
  return (Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second) / 1000 - Math.floor(t)) / 60;
}
function venueEpoch(day, clock) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day || "") || !/^\d{2}:\d{2}/.test(clock || "")) return null;
  const [y, m, d] = day.split("-").map(Number), [hh, mm] = clock.split(":").map(Number);
  const wall = Date.UTC(y, m - 1, d, hh, mm) / 1000;
  let t = wall - tzOffsetMin(wall) * 60;
  t = wall - tzOffsetMin(t) * 60;
  return t;
}
const venueClock = (t) => tzFmt("hm", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(t * 1000));
function fmtDuration(s) {
  const m = Math.round(s / 60), d = Math.floor(m / 1440), hr = Math.floor((m % 1440) / 60), mi = m % 60;
  return [d ? plural(d, "day") : "", hr ? `${hr} h` : "", mi ? `${mi} min` : ""].filter(Boolean).join(" ") || "0 min";
}

function wzDefaults() {
  const now = Date.now() / 1000;
  // This evening at 6 pm, or tomorrow evening once 6 pm has passed (venue time).
  let day = venueToday();
  if (venueClock(now) >= "17:00") day = venueDay(1);
  wf1.start_date.value = day; wf1.start_time.value = "18:00";
  wf1.end_date.value = day; wf1.end_time.value = "23:30";
  WZ.prevStart = day;
}
function wzDirty() {
  return !!(wf1.name.value.trim() || wf1.host.value.trim() || wf1.event_type.value || WZ.file || WZ.touched || WZ.banquet);
}
function wzReset() {
  wf1.reset(); wf2.reset(); clearPhoto();
  for (const el of wf1.querySelectorAll(".err")) el.textContent = "";
  for (const el of wf1.querySelectorAll("[aria-invalid]")) el.removeAttribute("aria-invalid");
  $("wz-other-wrap").hidden = true; $("wz-error").textContent = "";
  WZ.requestId = null; WZ.touched = false; WZ.banquet = null; bqClose();
  wzDefaults(); wzSummary(); wzStep(1, false);
}
function openWizard() {
  closeMenu();
  if (wz.open) return;
  const resume = wzDirty();
  if (!resume) wzReset();
  $("wz-draft").hidden = !resume;
  wz.showModal();
  wzStep(WZ.step, false);
  (WZ.step === 1 ? wf1.name : $("wz-title-2")).focus();
  loadBanquets().then(() => { bqReady(); wzSummary(); }).catch(() => bqReady());
  bqReady();
}
function wzStep(n, animate = true) {
  const back = n < WZ.step;
  WZ.step = n;
  wf1.hidden = n !== 1; wf2.hidden = n !== 2;
  const shown = n === 1 ? wf1 : wf2;
  shown.classList.remove("in", "back");
  if (animate) { void shown.offsetWidth; shown.classList.add(back ? "back" : "in"); }
  $("wz-s1").toggleAttribute("aria-current", n === 1); if (n === 1) $("wz-s1").setAttribute("aria-current", "step");
  $("wz-s2").toggleAttribute("aria-current", n === 2); if (n === 2) $("wz-s2").setAttribute("aria-current", "step");
  $("wz-s1").classList.toggle("done", n === 2);
  $("wz-bar").classList.toggle("on", n === 2);
  $("wz-cancel").hidden = n !== 1; $("wz-next").hidden = n !== 1;
  $("wz-back").hidden = n !== 2; $("wz-skip").hidden = n !== 2; $("wz-create").hidden = n !== 2;
  wz.setAttribute("aria-labelledby", n === 1 ? "wz-title" : "wz-title-2");
  $("wz-error").textContent = "";
  $("wz-body").scrollTop = 0;
}

/* ---- step 1: details */
function wzValues() {
  const v = {};
  for (const k of ["name", "host", "start_date", "start_time", "end_date", "end_time", "event_type", "event_type_other"]) v[k] = (wf1[k].value || "").trim();
  v.name = v.name.replace(/\s+/g, " "); v.host = v.host.replace(/\s+/g, " ");
  v.banquet_id = WZ.banquet;
  if (v.event_type !== "Other") v.event_type_other = "";
  return v;
}
function wzCheck(v) {
  const e = {};
  if (!v.name) e.name = "Give the event a name.";
  else if (v.name.length < 2) e.name = "The name needs at least 2 characters.";
  if (!v.host) e.host = "Add who the event is for, for example the family’s name.";
  if (!v.banquet_id) e.banquet = S.banquets && !S.banquets.some((b) => b.selectable) ? "Add a banquet in Banquet Setup first." : "Choose the banquet where the event takes place.";
  const s = venueEpoch(v.start_date, v.start_time), t = venueEpoch(v.end_date, v.end_time);
  if (s === null) e.start = "Choose the start date and time.";
  if (t === null) e.end = "Choose the end date and time.";
  if (s !== null && t !== null) {
    if (t <= s) e.end = "The end must be later than the start.";
    else if (t - s > 14 * 86400) e.end = "An event can last at most 14 days.";
    else if (t <= Date.now() / 1000) e.end = "This end time has already passed. Choose a later end.";
  }
  if (!v.event_type) e.type = "Choose the type of event.";
  else if (v.event_type === "Other" && !v.event_type_other) e.other = "Describe the event in a few words.";
  return { errors: e, start: s, end: t };
}
const ERR_FIELDS = { name: ["name"], host: ["host"], banquet: ["banquet"], start: ["start_date", "start_time"], end: ["end_date", "end_time"], type: ["event_type"], other: ["event_type_other"] };
function wzShowErrors(errors, only = null) {
  for (const [key, fields] of Object.entries(ERR_FIELDS)) {
    if (only && !only.includes(key)) continue;
    $(`err-${key}`).textContent = errors[key] || "";
    for (const f of fields) { if (errors[key]) wf1[f].setAttribute("aria-invalid", "true"); else wf1[f].removeAttribute("aria-invalid"); }
  }
}
function wzSummary() {
  const box = $("wz-summary");
  const { start, end } = wzCheck(wzValues());
  if (start === null || end === null || end <= start) { box.hidden = true; return; }
  const now = Date.now() / 1000;
  const sameDay = dayKey(start) === dayKey(end);
  const b = (S.banquets || []).find((x) => x.banquet_id === WZ.banquet);
  const cams = !b ? "the cameras of the banquet you choose" : b.enabled_cameras ? `${b.name}’s ${plural(b.enabled_cameras, "enabled camera")}`
    : `${b.name}, which has no enabled cameras yet (add them in Banquet Setup before it starts)`;
  box.hidden = false; box.innerHTML = "";
  box.append(icon("clock"), h("p", null,
    start <= now && end > now ? h("b", null, "Starts as soon as it’s created") : h("b", null, `Starts ${fmtVDay(start)} at ${fmtVTime(start)}`),
    `, ends ${sameDay ? "" : `${fmtVDay(end)} `}at ${fmtVTime(end)} (${fmtDuration(end - start)}, ${tzShort()}). It uses ${cams}.`));
}
wf1.addEventListener("input", (e) => {
  WZ.touched = true;
  const name = e.target.name;
  if (name === "start_date") {   // the end date follows the start date
    const sd = wf1.start_date.value;
    if (sd && (!wf1.end_date.value || wf1.end_date.value === WZ.prevStart || wf1.end_date.value < sd)) wf1.end_date.value = sd;
    WZ.prevStart = sd;
  }
  if (name === "event_type") {
    const other = wf1.event_type.value === "Other";
    $("wz-other-wrap").hidden = !other;
    if (other) setTimeout(() => wf1.event_type_other.focus(), 0);
  }
  // Clear an error as soon as the field is corrected.
  const key = Object.keys(ERR_FIELDS).find((k) => ERR_FIELDS[k].includes(name));
  if (key && $(`err-${key}`).textContent) {
    const { errors } = wzCheck(wzValues());
    wzShowErrors(errors, key === "start" || key === "end" ? ["start", "end"] : [key]);
  }
  wzSummary();
});
wf1.addEventListener("change", (e) => { if (e.target.name === "event_type") wf1.dispatchEvent(new Event("input")); });
wf1.addEventListener("submit", (e) => { e.preventDefault(); wzContinue(); });
function wzContinue() {
  const { errors } = wzCheck(wzValues());
  wzShowErrors(errors);
  const first = Object.keys(ERR_FIELDS).find((k) => errors[k]);
  if (first) { wf1[ERR_FIELDS[first][0]].focus(); return; }
  wzStep(2);
  $("wz-title-2").focus();
}
$("wz-next").onclick = wzContinue;
$("wz-back").onclick = () => { wzStep(1); wf1.name.focus(); };
$("wz-close").onclick = () => wz.close();
$("wz-reset").onclick = () => { wzReset(); $("wz-draft").hidden = true; wf1.name.focus(); };
$("wz-cancel").onclick = async () => {
  if (wzDirty()) {
    wz.close();
    const ok = await confirmDialog({ title: "Discard this event?", body: "The details you entered will be cleared. Nothing has been saved yet.", ok: "Discard", danger: true });
    if (!ok) { openWizard(); return; }
  } else wz.close();
  wzReset();
};
wz.addEventListener("close", () => { if (!WZ.busy) $("wz-error").textContent = ""; });
wz.addEventListener("cancel", (e) => { if (WZ.busy) e.preventDefault(); });

/* ---- banquet: a searchable list of the banquets from Banquet Setup */
async function loadBanquets() {
  const d = await api("/api/banquets");
  S.banquets = d.banquets; S.unassignedCams = d.unassigned_cameras || [];
  return S.banquets;
}
const bqInput = $("wz-banquet"), bqList = $("wz-banquet-list");
let bqActive = -1, bqShown = [];
function bqReady() {
  const choices = (S.banquets || []).filter((b) => b.selectable);
  const none = S.banquets !== null && !choices.length;
  $("wz-banquet-empty").hidden = !none;
  bqInput.closest(".combo-box").hidden = none; $("wz-banquet-hint").hidden = none;
  if (none) $("wz-banquet-empty").firstChild.textContent = S.banquets.length ? "No active banquets. Activate one, or add a banquet, in Banquet Setup." : "No banquets have been created yet.";
  if (WZ.banquet && !choices.some((b) => b.banquet_id === WZ.banquet)) { WZ.banquet = null; bqInput.value = ""; }
  const chosen = choices.find((b) => b.banquet_id === WZ.banquet);
  if (chosen && document.activeElement !== bqInput) bqInput.value = chosen.name;
  bqInput.placeholder = S.banquets === null ? "Loading banquets…" : "Search your banquets…";
}
function bqClose() { bqList.hidden = true; bqInput.setAttribute("aria-expanded", "false"); bqInput.removeAttribute("aria-activedescendant"); bqActive = -1; }
function bqOpen() {
  const q = bqInput.value.trim().toLowerCase();
  const chosen = (S.banquets || []).find((b) => b.banquet_id === WZ.banquet);
  const all = (S.banquets || []).filter((b) => b.selectable);
  bqShown = chosen && chosen.name.toLowerCase() === q ? all : all.filter((b) => !q || b.name.toLowerCase().includes(q));
  bqList.innerHTML = "";
  if (!bqShown.length) bqList.append(h("li", { class: "combo-none", role: "presentation" }, S.banquets === null ? "Loading…" : `No banquet called “${bqInput.value.trim()}”`));
  bqShown.forEach((b, i) => {
    const li = h("li", { id: `wz-bq-${i}`, role: "option", "aria-selected": String(b.banquet_id === WZ.banquet) },
      h("span", { class: "combo-name" }, b.name),
      h("span", { class: "combo-meta" }, b.enabled_cameras ? plural(b.enabled_cameras, "camera") : "No cameras yet", b.live_events ? ` · ${b.live_events} live now` : ""));
    li.addEventListener("pointerdown", (e) => { e.preventDefault(); bqPick(b); });
    bqList.append(li);
  });
  bqList.hidden = false; bqInput.setAttribute("aria-expanded", "true");
  bqMove(Math.max(0, bqShown.findIndex((b) => b.banquet_id === WZ.banquet)), false);
}
function bqMove(i, scroll = true) {
  if (!bqShown.length) return;
  bqActive = (i + bqShown.length) % bqShown.length;
  bqList.querySelectorAll("[role=option]").forEach((li, j) => li.classList.toggle("active", j === bqActive));
  bqInput.setAttribute("aria-activedescendant", `wz-bq-${bqActive}`);
  if (scroll) $(`wz-bq-${bqActive}`).scrollIntoView({ block: "nearest" });
}
function bqPick(b) {
  WZ.banquet = b.banquet_id; WZ.touched = true; bqInput.value = b.name; bqClose();
  if ($("err-banquet").textContent) wzShowErrors(wzCheck(wzValues()).errors, ["banquet"]);
  wzSummary();
}
bqInput.addEventListener("focus", () => { if (S.banquets) bqOpen(); });
bqInput.addEventListener("click", () => { if (bqList.hidden) bqOpen(); });
bqInput.addEventListener("input", () => {
  const exact = (S.banquets || []).find((b) => b.selectable && b.name.toLowerCase() === bqInput.value.trim().toLowerCase());
  WZ.banquet = exact ? exact.banquet_id : null;
  bqOpen();
});
bqInput.addEventListener("blur", () => { bqClose(); bqReady(); });
bqInput.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown") { e.preventDefault(); if (bqList.hidden) bqOpen(); else bqMove(bqActive + 1); }
  else if (e.key === "ArrowUp") { e.preventDefault(); if (bqList.hidden) bqOpen(); else bqMove(bqActive - 1); }
  else if (e.key === "Enter" && !bqList.hidden) { e.preventDefault(); if (bqShown[bqActive]) bqPick(bqShown[bqActive]); }
  else if (e.key === "Escape" && !bqList.hidden) { e.preventDefault(); e.stopPropagation(); bqClose(); }
});
$("wz-open-banquets").addEventListener("click", () => wz.close());  // the details are kept for when the host comes back

/* ---- step 2: photo */
const drop = $("wz-drop"), fileIn = $("wz-file");
function uploadError(text) { $("wz-upload-error").textContent = text || ""; drop.classList.toggle("bad", !!text); }
async function sniffType(file) {
  const b = new Uint8Array(await file.slice(0, 12).arrayBuffer());
  if (b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff) return "image/jpeg";
  if (b[0] === 0x89 && b[1] === 0x50 && b[2] === 0x4e && b[3] === 0x47) return "image/png";
  if (String.fromCharCode(...b.slice(0, 4)) === "RIFF" && String.fromCharCode(...b.slice(8, 12)) === "WEBP") return "image/webp";
  return null;
}
function decodeSize(url) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve([img.naturalWidth, img.naturalHeight]);
    img.onerror = () => reject(new Error("decode"));
    img.src = url;
  });
}
async function takeFile(file) {
  uploadError("");
  if (!file) return;
  const ext = (file.name.split(".").pop() || "").toLowerCase();
  if (!["jpg", "jpeg", "png", "webp"].includes(ext) && !COVER_TYPES[file.type]) { uploadError(`“${file.name}” isn’t a JPG, PNG or WEBP photo. Choose a different file.`); return; }
  if (file.size === 0) { uploadError("This file is empty. Choose a different photo."); return; }
  if (file.size > COVER_MAX_MB * 1024 * 1024) { uploadError(`This photo is ${(file.size / 1048576).toFixed(1)} MB. The limit is ${COVER_MAX_MB} MB; export a smaller copy and try again.`); return; }
  const real = await sniffType(file);
  if (!real) { uploadError(`“${file.name}” isn’t a real JPG, PNG or WEBP image (the file’s contents don’t match). Choose a different photo.`); return; }
  const url = URL.createObjectURL(file);
  let w, hgt;
  try { [w, hgt] = await decodeSize(url); } catch (e) { URL.revokeObjectURL(url); uploadError("This photo couldn’t be opened. It may be damaged; choose a different one."); return; }
  if (Math.min(w, hgt) < 200) { URL.revokeObjectURL(url); uploadError(`This photo is only ${w}×${hgt} pixels. Choose one at least 200 pixels on each side.`); return; }
  clearPhoto();
  Object.assign(WZ, { file, url, w, h: hgt, x: 50, y: 50, mime: real });
  $("wz-img").src = url; placeFocus();
  $("wz-fname").textContent = file.name;
  $("wz-fmeta").textContent = `${COVER_TYPES[real]} · ${w}×${hgt} · ${file.size < 1048576 ? `${Math.max(1, Math.round(file.size / 1024))} KB` : `${(file.size / 1048576).toFixed(1)} MB`}`;
  drop.hidden = true; $("wz-preview").hidden = false;
  $("wz-frame").focus();
}
function clearPhoto() {
  if (WZ.url) URL.revokeObjectURL(WZ.url);
  Object.assign(WZ, { file: null, url: null, x: 50, y: 50, w: 0, h: 0 });
  $("wz-img").removeAttribute("src");
  $("wz-preview").hidden = true; drop.hidden = false; fileIn.value = ""; uploadError("");
}
function placeFocus() { $("wz-img").style.objectPosition = `${WZ.x}% ${WZ.y}%`; }
fileIn.addEventListener("change", () => takeFile(fileIn.files[0]));
$("wz-choose").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fileIn.click(); } });
$("wz-choose").addEventListener("click", (e) => { e.preventDefault(); fileIn.click(); });
for (const t of ["dragenter", "dragover"]) drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); });
for (const t of ["dragleave", "dragend"]) drop.addEventListener(t, (e) => { if (!drop.contains(e.relatedTarget)) drop.classList.remove("over"); });
drop.addEventListener("drop", (e) => {
  e.preventDefault(); drop.classList.remove("over");
  const files = [...(e.dataTransfer?.files || [])];
  if (files.length > 1) { uploadError("Drop one photo at a time."); return; }
  takeFile(files[0]);
});
// A photo dropped anywhere else in the dialog must not open in the browser tab.
wz.addEventListener("dragover", (e) => e.preventDefault());
wz.addEventListener("drop", (e) => { e.preventDefault(); if (WZ.step === 2 && !drop.contains(e.target)) takeFile((e.dataTransfer?.files || [])[0]); });
$("wz-replace").onclick = () => fileIn.click();
$("wz-remove").onclick = () => { clearPhoto(); $("wz-choose").focus(); };
/* Framing: drag the photo (or use the arrow keys) to choose what the 3:2 card shows. */
function framer(frame, get, set, done) {
  let drag = null;
  frame.addEventListener("pointerdown", (e) => {
    const img = frame.querySelector("img"); if (!img || !img.getAttribute("src")) return;
    e.preventDefault(); frame.setPointerCapture(e.pointerId);
    const r = frame.getBoundingClientRect(), [x, y] = get();
    // How far the image overflows the frame (object-fit: cover), in pixels.
    const iw = img.naturalWidth || 3, ih = img.naturalHeight || 2;
    const scale = Math.max(r.width / iw, r.height / ih);
    drag = { sx: e.clientX, sy: e.clientY, x, y, ox: Math.max(1, iw * scale - r.width), oy: Math.max(1, ih * scale - r.height) };
    frame.classList.add("dragging");
  });
  frame.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const clamp = (v) => Math.round(Math.min(100, Math.max(0, v)));
    set(clamp(drag.x - ((e.clientX - drag.sx) / drag.ox) * 100), clamp(drag.y - ((e.clientY - drag.sy) / drag.oy) * 100));
  });
  const end = () => { if (!drag) return; drag = null; frame.classList.remove("dragging"); done && done(); };
  frame.addEventListener("pointerup", end); frame.addEventListener("pointercancel", end);
  frame.addEventListener("keydown", (e) => {
    const step = e.shiftKey ? 10 : 2, [x, y] = get();
    const d = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key];
    if (!d) return;
    e.preventDefault();
    set(Math.min(100, Math.max(0, x + d[0])), Math.min(100, Math.max(0, y + d[1])));
    clearTimeout(frame._t); frame._t = setTimeout(() => done && done(), 500);
  });
}
framer($("wz-frame"), () => [WZ.x, WZ.y], (x, y) => { WZ.x = x; WZ.y = y; placeFocus(); });
wf2.addEventListener("submit", (e) => e.preventDefault());

/* ---- create */
async function uploadCover(slug, file, x, y) {
  const r = await fetch(`/api/events/${enc(slug)}/cover?x=${x}&y=${y}`, { method: "PUT", headers: { "Content-Type": file.type || "application/octet-stream" }, body: file });
  if (!r.ok) {
    let msg = r.status === 413 ? `The photo is larger than ${COVER_MAX_MB} MB` : r.statusText || `Error ${r.status}`;
    try { const d = await r.json(); if (typeof d.detail === "string") msg = d.detail; } catch (e) { /* not json */ }
    throw new Error(msg);
  }
  return r.json();
}
async function wzCreate(withPhoto) {
  if (WZ.busy) return;
  const v = wzValues();
  const { errors } = wzCheck(v);
  if (Object.keys(errors).length) { wzStep(1); wzShowErrors(errors); const k = Object.keys(ERR_FIELDS).find((x) => errors[x]); wf1[ERR_FIELDS[k][0]].focus(); return; }
  const btn = withPhoto ? $("wz-create") : $("wz-skip");
  const label = btn.textContent;
  WZ.busy = true; wz.classList.add("busy");
  for (const b of ["wz-create", "wz-skip", "wz-back"]) $(b).disabled = true;
  btn.textContent = "Creating…"; $("wz-error").textContent = "";
  WZ.requestId = WZ.requestId || newRequestId();
  let ev;
  try {
    ev = await post("/api/event-registry", { ...v, event_type_other: v.event_type_other || null, event_date: v.start_date, request_id: WZ.requestId });
  } catch (e) {
    $("wz-error").textContent = `The event wasn’t created: ${e.message}`;
    WZ.busy = false; wz.classList.remove("busy");
    for (const b of ["wz-create", "wz-skip", "wz-back"]) $(b).disabled = false;
    btn.textContent = label;
    return;
  }
  let photoNote = "";
  if (withPhoto && WZ.file) {
    btn.textContent = "Saving photo…";
    try { await uploadCover(ev.slug, WZ.file, WZ.x, WZ.y); }
    catch (e) { photoNote = ` The photo wasn’t saved (${e.message}); add it again in Event Settings.`; }
  }
  WZ.busy = false; wz.classList.remove("busy");
  for (const b of ["wz-create", "wz-skip", "wz-back"]) $(b).disabled = false;
  btn.textContent = label;
  wz.close(); wzReset();
  await loadEvents();
  const fresh = evBySlug(ev.slug) || ev;
  const when = fresh.phase === "scheduled" && fresh.starts_at ? `Starts automatically ${fmtAgoUntil(fresh.starts_at)}.` : "It starts within a few seconds.";
  toast(`“${fresh.name}” created. ${when}${photoNote}`);
  location.hash = `#/e/${enc(ev.slug)}/overview`;
}
$("wz-create").onclick = () => wzCreate(true);
$("wz-skip").onclick = () => wzCreate(false);

/* ========================================================= BANQUET SETUP */
/* Banquets are the venue's halls. Each has its own permanent cameras, set up
 * once; every event held in a banquet copies its enabled cameras. */
function renderBanquets(main, r) {
  if (r.rest[0]) return renderBanquet(main, r.rest[0]);
  const page = h("div", { class: "page" });
  page.append(h("header", { class: "page-head" },
    h("div", null, h("h1", null, "Banquet Setup"),
      h("p", { class: "lede" }, "Manage your banquet halls and their permanently assigned CCTV cameras.")),
    h("div", { class: "actions" }, h("button", { type: "button", class: "btn primary large", onclick: () => openBanquetDialog(null, load) }, icon("plus"), "Add Banquet"))));
  const loose = h("div");
  const body = h("div", { class: "bq-grid" }, Array.from({ length: 3 }, () => h("div", { class: "bq-card skel-card", "aria-hidden": "true" }, h("div", { class: "bq-top" }), h("div", { class: "bq-body" }, h("div", { class: "skel-line", style: "width:60%;height:24px" }), h("div", { class: "skel-line", style: "width:40%" })))));
  page.append(loose, body); main.append(page);
  async function load() {
    try { await loadBanquets(); } catch (e) { body.innerHTML = ""; body.append(h("div", { class: "error-box" }, `Could not load banquets: ${e.message}`)); return; }
    body.innerHTML = ""; loose.innerHTML = "";
    if (S.unassignedCams && S.unassignedCams.length) loose.append(unassignedCard(S.unassignedCams, load));
    if (!S.banquets.length) {
      body.append(h("div", { class: "card empty bq-empty" }, h("h2", null, "Add your first banquet"),
        h("p", null, "Create one banquet for each hall of the venue, for example Grand Ballroom or Banquet 1. Then add its cameras once: every event in that banquet uses them automatically."),
        h("button", { type: "button", class: "btn primary large", onclick: () => openBanquetDialog(null, load) }, icon("plus"), "Add Banquet")));
      return;
    }
    for (const b of S.banquets) body.append(banquetCard(b, load));
  }
  load();
  every(15000, () => { if (!openMenuEl && !$("bq-dialog").open) load(); });
}
function banquetCard(b, reload) {
  const href = `#/banquets/${enc(b.banquet_id)}`;
  const menuBtn = h("button", { type: "button", class: "ev-menu-btn", "aria-label": `More actions for ${b.name}`, "aria-haspopup": "menu", "aria-expanded": "false" }, icon("more"));
  menuBtn.onclick = (e) => { e.preventDefault(); e.stopPropagation(); showMenu(menuBtn, banquetMenuItems(b, reload)); };
  const status = b.live_events ? h("span", { class: "chip ok pulse" }, b.live_events === 1 ? "Event live" : `${b.live_events} events live`)
    : b.status === "inactive" ? h("span", { class: "chip" }, "Inactive") : h("span", { class: "chip sky" }, "Active");
  return h("article", { class: `bq-card${b.status === "inactive" ? " off" : ""}` },
    h("div", { class: "bq-top" }, h("span", { class: "bq-mark", "aria-hidden": "true" }, icon("hall")), status, menuBtn),
    h("div", { class: "bq-body" },
      h("h3", { class: "bq-name" }, h("a", { href }, b.name)),
      h("p", { class: "bq-id mono", title: "Permanent Banquet ID" }, b.banquet_id)),
    h("div", { class: "ev-stats bq-stats" },
      h("div", null, h("b", null, `${b.enabled_cameras}${b.cameras !== b.enabled_cameras ? `/${b.cameras}` : ""}`), h("span", null, b.cameras !== b.enabled_cameras ? "Cameras enabled" : b.cameras === 1 ? "Camera" : "Cameras")),
      h("div", null, h("b", null, String(b.upcoming_events)), h("span", null, "Live or upcoming")),
      h("div", null, h("b", null, String(b.events)), h("span", null, b.events === 1 ? "Event in total" : "Events in total"))));
}
function banquetMenuItems(b, reload) {
  return [
    { label: "Open Banquet", icon: "open", href: `#/banquets/${enc(b.banquet_id)}` },
    { label: "Rename…", icon: "edit", run: () => openBanquetDialog(b, reload) },
    b.status === "inactive"
      ? { label: "Make Active", icon: "play", run: () => setBanquetStatus(b, "active", reload) }
      : { label: "Make Inactive", icon: "stop", run: () => setBanquetStatus(b, "inactive", reload) },
    "-",
    { label: "Delete Banquet…", icon: "trash", danger: true, run: () => deleteBanquet(b, () => { if (S.view && S.view.rest && S.view.rest[0]) location.hash = "#/banquets"; else reload(); }) },
  ];
}
async function setBanquetStatus(b, status, reload) {
  try { await api(`/api/banquets/${enc(b.banquet_id)}`, { method: "PUT", body: JSON.stringify({ status }) });
    toast(status === "active" ? `${b.name} can be chosen for new events again` : `${b.name} is inactive: new events can’t choose it`); }
  catch (e) { toast(e.message); }
  reload();
}
function openBanquetDialog(b, onSaved) {
  const d = $("bq-dialog"), f = $("bq-form");
  $("bq-title").textContent = b ? `Rename ${b.name}` : "Add a banquet";
  $("bq-sub").textContent = b ? "The Banquet ID stays the same, and events keep their records. Past events show the new name too."
    : "A banquet hall of your venue. You add its CCTV cameras once, and every event held there uses them automatically.";
  $("bq-save").textContent = b ? "Save Name" : "Create Banquet";
  $("bq-error").textContent = "";
  f.name.value = b ? b.name : "";
  const requestId = newRequestId();
  f.onsubmit = async (e) => {
    e.preventDefault();
    const name = f.name.value.trim().replace(/\s+/g, " ");
    if (!name) { $("bq-error").textContent = "Enter the banquet name."; f.name.focus(); return; }
    $("bq-save").disabled = true;
    try {
      const saved = b ? await api(`/api/banquets/${enc(b.banquet_id)}`, { method: "PUT", body: JSON.stringify({ name }) })
        : await post("/api/banquets", { name, request_id: requestId });
      d.close();
      toast(b ? `Renamed to ${saved.name}` : `${saved.name} created. Add its cameras next.`);
      if (!b) location.hash = `#/banquets/${enc(saved.banquet_id)}`; else onSaved && onSaved();
      loadEvents();
    } catch (x) { $("bq-error").textContent = x.message; }
    finally { $("bq-save").disabled = false; }
  };
  d.showModal(); f.name.focus(); f.name.select();
}
async function deleteBanquet(b, done) {
  const ok = await confirmDialog({
    title: `Delete ${b.name}?`,
    body: [h("p", null, "Its permanent cameras are removed from Banquet Setup."),
      h("p", { style: "margin-top:8px" }, b.events ? `Its ${plural(b.events, "past event")} keep${b.events === 1 ? "s" : ""} everything: guests, photos, counts and their own copy of the cameras.` : "No event has used it yet."),
      b.upcoming_events ? h("p", { style: "margin-top:8px" }, h("b", null, `It can’t be deleted while ${plural(b.upcoming_events, "event")} ${b.upcoming_events === 1 ? "is" : "are"} live or scheduled in it.`)) : null],
    ok: "Delete Banquet", danger: true, typeWord: b.name, typeLabel: "Type the banquet name to confirm",
  });
  if (!ok) return;
  try {
    await api(`/api/banquets/${enc(b.banquet_id)}`, { method: "DELETE", body: JSON.stringify({ confirm: b.name }) });
    toast(`${b.name} deleted`);
  } catch (e) {
    const evs = e.detail && e.detail.events;
    if (evs && evs.length) {
      await confirmDialog({ title: `${b.name} is still in use`, body: [h("p", null, "End or reschedule these events first:"),
        h("ul", null, evs.map((x) => h("li", null, h("a", { href: `#/e/${enc(x.slug)}/overview`, onclick: () => $("confirm-dialog").close() }, x.name), ` (${(PHASE[x.phase] || [x.phase])[0]})`)))], ok: "OK" });
    } else toast(`Not deleted: ${e.message}`);
    return;
  }
  done && done();
}
function unassignedCard(cams, reload) {
  const choices = (S.banquets || []).filter((b) => b.status !== "deleted");
  return h("section", { class: "card notice bq-loose", "aria-label": "Cameras not in a banquet yet" },
    h("div", null, h("p", { class: "overline" }, "From the old Camera Setup"),
      h("h2", null, `${plural(cams.length, "camera")} not in a banquet yet`),
      h("p", { class: "muted" }, "Move each camera into the banquet it belongs to. Nothing is guessed, and events that already used these cameras keep their own copy.")),
    h("ul", { class: "loose-list" }, cams.map((c) => {
      const sel = h("select", { "aria-label": `Banquet for ${c.name}` }, h("option", { value: "" }, choices.length ? "Choose a banquet…" : "Add a banquet first"), choices.map((b) => h("option", { value: b.banquet_id }, b.name)));
      const btn = h("button", { type: "button", class: "btn small", disabled: true }, "Move");
      sel.onchange = () => { btn.disabled = !sel.value; };
      btn.onclick = async () => {
        btn.disabled = true;
        try { await post(`/api/banquets/${enc(sel.value)}/adopt`, { ids: [c.id] }); toast(`${c.name} moved to ${sel.selectedOptions[0].textContent}`); }
        catch (e) { toast(e.message); }
        reload();
      };
      return h("li", null, h("span", { class: "loose-name" }, h("b", null, c.name), c.location ? zoneBadge(c.location) : null, h("span", { class: "muted" }, ROLE[c.role] || c.role)), h("span", { class: "loose-move" }, sel, btn));
    })));
}
async function renderBanquet(main, slug) {
  const page = h("div", { class: "page" });
  main.append(page);
  const head = h("header", { class: "page-head" });
  const body = h("div", { class: "cam-list" }, skeletonRows(3));
  page.append(h("a", { class: "back-link", href: "#/banquets" }, icon("back"), "Banquet Setup"), head, body);
  let b = null;
  const ctx = (cam) => ({ mode: "banquet", banquet: slug, banquetName: b ? b.name : "", cam, onSaved: load });
  async function load() {
    let d;
    try { d = await api(`/api/banquets/${enc(slug)}/cameras`); }
    catch (e) {
      head.innerHTML = ""; body.innerHTML = "";
      body.append(h("div", { class: "card empty" }, h("h2", null, e.status === 404 ? "Banquet not found" : "Couldn’t load this banquet"), h("p", null, e.status === 404 ? "It doesn’t exist or was deleted." : e.message), h("a", { class: "btn", href: "#/banquets" }, "Back to Banquet Setup")));
      return;
    }
    if (S.view && S.view.rest && S.view.rest[0] !== slug) return;
    b = d.banquet;
    setProcessor(d.processor_online || S.procOnline);
    head.innerHTML = "";
    head.append(h("div", null, h("p", { class: "overline" }, "Banquet"), h("h1", null, b.name),
      h("p", { class: "lede" }, "The cameras permanently assigned to this banquet. Every new event in ", h("b", null, b.name), " uses the enabled ones automatically; events that already exist keep their own copy.")),
    h("div", { class: "actions" },
      h("button", { type: "button", class: "btn", onclick: () => openBanquetDialog(b, load) }, icon("edit"), "Rename"),
      (() => { const m = h("button", { type: "button", class: "btn", "aria-label": `More actions for ${b.name}`, "aria-haspopup": "menu", "aria-expanded": "false" }, icon("more")); m.onclick = () => showMenu(m, banquetMenuItems(b, load).slice(2)); return m; })(),
      h("button", { type: "button", class: "btn primary", onclick: () => openCameraDialog(ctx(null)) }, icon("plus"), "Add Camera")));
    body.innerHTML = "";
    if (b.status === "inactive") body.append(h("div", { class: "banner" }, h("p", null, `${b.name} is inactive, so new events can’t choose it. Its cameras and past events are kept.`),
      h("button", { type: "button", class: "btn small", onclick: () => setBanquetStatus(b, "active", load) }, "Make Active")));
    if (!d.cameras.length) {
      body.append(h("div", { class: "card empty" }, h("h2", null, `No cameras in ${b.name} yet`),
        h("p", null, "Add each CCTV camera of this banquet once. You need its RTSP link from the recorder, for example:"),
        h("ol", null,
          h("li", null, "Hikvision sub-stream: ", h("span", { class: "mono" }, "rtsp://user:password@192.168.1.64:554/Streaming/Channels/102")),
          h("li", null, "Dahua sub-stream: ", h("span", { class: "mono" }, "rtsp://user:password@192.168.1.108:554/cam/realmonitor?channel=1&subtype=1")),
          h("li", null, "Choose Entry for the door guests come in by, Exit for the way out, Monitoring for the hall or buffet.")),
        h("button", { type: "button", class: "btn primary", onclick: () => openCameraDialog(ctx(null)) }, icon("plus"), "Add Camera")));
      return;
    }
    const base = `/api/banquets/${enc(slug)}/cameras`;
    d.cameras.forEach((c, i) => body.append(setupRow(c, i, d.cameras, load, base, () => openCameraDialog(ctx(c)), b.name)));
  }
  load();
  every(15000, () => { if (!openMenuEl && !dlg.open) load(); });
}
function setupRow(c, i, all, reload, base, edit, banquetName) {
  const move = async (delta) => {
    const ids = all.map((x) => x.id); const j = i + delta;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    await post(`${base}/order`, { ids }); reload();
  };
  const tested = c.test && c.test.at ? `${c.test.ok ? "Worked" : "Failed"} ${fmtAgo(c.test.at)}` : "Never tested";
  const usedBy = (c.events || []).length;
  const testBtn = h("button", { type: "button", class: "btn small" }, "Test");
  testBtn.onclick = async () => {
    testBtn.disabled = true; testBtn.textContent = "Testing…";
    try { const r = await post(`${base}/test`, { camera_id: c.id }); toast(r.ok ? `${c.name}: connected, ${r.width}×${r.height}` : `${c.name}: ${r.error}`); }
    catch (e) { toast(e.message); }
    reload();
  };
  const toggle = h("label", { class: "check" }, h("input", { type: "checkbox", checked: c.enabled, "aria-label": `${c.name} enabled` }), h("span", null, "Enabled"));
  toggle.querySelector("input").onchange = async (e) => {
    try { await api(`${base}/${enc(c.id)}`, { method: "PUT", body: JSON.stringify({ enabled: e.target.checked }) }); } catch (x) { toast(x.message); }
    reload();
  };
  const connection = c.live_event ? `Live in “${c.live_event.name}”` : tested;
  return h("article", { class: `card cam-row${c.enabled ? "" : " off"}` },
    h("div", { style: "min-width:0" },
      h("h3", null, c.name, c.location ? zoneBadge(c.location) : null, chip(c.status)),
      h("p", { class: "link-text", title: "The password is hidden" }, c.source)),
    h("div", { class: "cam-facts" },
      h("div", null, h("span", null, "Role"), h("b", null, ROLE[c.role] || c.role)),
      h("div", null, h("span", null, c.live_event ? "Connection" : "Last test"), h("b", null, connection)),
      h("div", null, h("span", null, "Used by"), h("b", { title: (c.events || []).map((e) => e.name).join(", ") }, usedBy ? plural(usedBy, "event") : "No events yet"))),
    h("div", { class: "row-actions" },
      toggle, testBtn,
      h("button", { type: "button", class: "btn small", onclick: edit }, "Edit"),
      h("button", { type: "button", class: "btn small danger-quiet", onclick: async () => {
        const ok = await confirmDialog({ title: `Delete ${c.name}?`, body: [`It is removed from ${banquetName}, so new events there won’t use it.`,
          usedBy ? `The ${plural(usedBy, "event")} that already use it keep their own copy, including any event that is live now.` : "No event uses it yet."], ok: "Delete Camera", danger: true });
        if (!ok) return;
        try { await api(`${base}/${enc(c.id)}`, { method: "DELETE" }); toast(`${c.name} deleted from ${banquetName}`); } catch (x) { toast(x.message); }
        reload();
      } }, "Delete"),
      h("span", { class: "order-btns" },
        h("button", { type: "button", "aria-label": `Move ${c.name} up`, disabled: i === 0, onclick: () => move(-1) }, icon("up")),
        h("button", { type: "button", "aria-label": `Move ${c.name} down`, disabled: i === all.length - 1, onclick: () => move(1) }, icon("down")))));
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
    h("div", { class: "label-col" }, h("h2", null, "Venue time"), h("p", null, "Event schedules and dates use this time zone.")),
    h("div", { class: "block" }, h("p", { style: "font-size:17px" }, h("b", { style: "font-weight:600" }, S.tz.replace("_", " ")), ` (${tzShort()}), now ${fmtVTime(Date.now() / 1000)}`),
      h("p", { class: "hint" }, "Change it with VENUE_TIMEZONE in the .env file, then restart. Events keep the time zone they were created with.")),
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
      h("p", null, "Forgot the dashboard password: in the Headcounter folder run ", h("code", null, ".\\hc reset-password"), ". It prints a new one.")),
    h("div", { class: "label-col" }, h("h2", null, "Account"), h("p", null, "Ends the session on this browser. The account stays.")),
    h("div", { class: "block" }, h("button", { type: "button", class: "btn", id: "settings-logout", onclick: logout }, "Log out"))));
  main.append(page);
  applyCountMode(document.documentElement.dataset.count);
  api("/api/settings").then((s) => {
    sys.innerHTML = "";
    for (const [k, v] of Object.entries(s)) sys.append(h("dt", null, SETTING_LABELS[k] || k), h("dd", null, typeof v === "boolean" ? (v ? "Yes" : "No") : String(v)));
  }).catch((e) => { sys.innerHTML = ""; sys.append(h("dt", null, e.message), h("dd", null, "")); });
}

/* =========================================================== EVENT VIEWS */
const EVENT_TABS = [["overview", "Overview"], ["live", "Live Cameras"], ["people", "People"], ["activity", "Activity"], ["settings", "Event Settings"]];
async function renderEventView(main, r) {
  if (!S.loaded) await loadEvents();
  const ev = evBySlug(r.slug);
  const page = h("div", { class: `page${r.page === "live" ? " full" : ""}` });
  main.append(page);
  if (!ev) {
    page.append(h("a", { class: "back-link", href: "#/events" }, icon("back"), "Events"),
      h("div", { class: "card empty" }, h("h2", null, "Event not found"), h("p", null, "This event doesn’t exist or was deleted."), h("a", { class: "btn", href: "#/events" }, "Back to Events")));
    return;
  }
  page.append(eventHeader(ev, r));
  try { const d = await api(`/api/cameras?event=${enc(ev.slug)}`); S.eventCams = d.cameras; setProcessor(d.processor_online || S.procOnline); }
  catch (e) { S.eventCams = []; }
  if (S.view !== r) return;   // navigated away while loading
  const body = h("div", { class: "stack", id: "event-body", role: "tabpanel", "aria-label": (EVENT_TABS.find((t) => t[0] === r.page) || [])[1] });
  page.append(body);
  ({ overview: renderOverview, live: renderLive, people: renderPeople, activity: renderActivity, settings: renderEventSettings })[r.page](body, ev, r);
}
function eventHeader(ev, r) {
  const base = `#/e/${enc(ev.slug)}`;
  const running = ev.status === "running";
  const act = h("button", { type: "button", class: `btn${running ? " danger-quiet" : " primary"}` }, icon(running ? "stop" : "play"), running ? "End Event Now" : "Start Event Now");
  act.onclick = () => startStop(ev, act);
  const pending = isRunning(ev.slug) ? S.summary.pending_review : null;
  const tabs = h("nav", { class: "tabs", "aria-label": "Event sections" }, EVENT_TABS.map(([key, label]) =>
    h("a", { href: `${base}/${key}`, "aria-current": r.page === key ? "page" : null }, label,
      key === "people" && pending ? h("span", { class: "count", title: "Waiting for review" }, pending) : null)));
  let note = null;
  if (ev.phase === "scheduled" && ev.starts_at) note = `Starts automatically ${fmtAgoUntil(ev.starts_at)}`;
  else if (running && ev.ends_at && ev.auto_end) note = ev.ends_at > Date.now() / 1000 ? `Ends automatically ${fmtAgoUntil(ev.ends_at)}` : "Ending now";
  else if (running && !ev.auto_end) note = "Runs until you end it";
  else if (ev.phase === "missed") note = "Didn’t run: the computer was off during the scheduled time. You can still start it now.";
  else if (ev.phase === "error") note = ev.phase_note || "Something went wrong starting this event";
  return h("header", { class: "event-head" },
    h("a", { class: "back-link", href: "#/events" }, icon("back"), "Events"),
    h("div", { class: "event-head-main" },
      h("a", { class: "event-thumb", href: `${base}/settings`, title: ev.cover ? "Change the event photo" : "Add an event photo", "aria-label": ev.cover ? "Change the event photo" : "Add an event photo" },
        ev.cover ? coverImg(ev, "card") : placeholder(ev, true)),
      h("div", { style: "min-width:0" },
        h("h1", { class: "event-title" }, ev.name),
        h("div", { class: "event-kicker" }, phaseChip(ev), h("span", { class: "ev-type" }, ev.event_type_label || "Event"),
          note ? h("span", { class: ev.phase === "error" || ev.phase === "missed" ? "bad-text" : "muted" }, note) : null),
        h("p", { class: "event-meta" },
          h("span", null, icon("hall"), ev.banquet_name || "No banquet"),
          h("span", null, icon("clock"), ev.starts_at ? `${whenText(ev)} (${tzShort()})` : whenText(ev)),
          ev.host ? h("span", null, icon("users"), ev.host) : null)),
      h("div", { class: "actions" }, act)),
    tabs);
}
function notRunningBanner(ev, what) {
  if (ev.status === "running") return null;
  let text;
  if (ev.status === "stopped") text = `This event has ended. ${what}`;
  else if (ev.phase === "scheduled" && ev.starts_at) text = `This event starts automatically ${fmtAgoUntil(ev.starts_at)} and the cameras connect by themselves. You can also start it now.`;
  else if (ev.phase === "missed") text = "This event didn’t run because the computer was off during its scheduled time. Start it now if guests are still arriving.";
  else text = "This event hasn’t started yet. Start it when guests arrive; cameras connect within a few seconds.";
  // Start Event Now is in the event header right above, so the banner only explains.
  return h("div", { class: "banner info" }, h("p", null, text));
}

/* ------------------------------------------------------------- overview */
function renderOverview(body, ev) {
  if (ev.consent_notice) body.append(h("div", { class: "notice" }, h("p", { class: "overline" }, "Consent notice"), h("p", null, ev.consent_notice)));
  const banner = notRunningBanner(ev, "Totals below are final."); if (banner) body.append(banner);
  const N = {};
  const num = (k, cls) => (N[k] = h(cls === "hero" ? "p" : "b", { class: cls === "hero" ? "hero-num" : "stat-num", "aria-live": "polite" }, "–"));
  const trend = h("div", { class: "hero-trend" });
  const hero = h("section", { class: "hero", "aria-label": "Counts" },
    h("div", { class: "hero-lead" },
      h("div", { class: "hero-top" }, h("h2", { class: "hero-title" }, isRunning(ev.slug) ? "Guest count, live" : "Guest count"),
        h("div", { class: "seg", role: "group", "aria-label": "Large number" },
          h("button", { type: "button", "data-count-mode": "unique", onclick: () => applyCountMode("unique") }, "Unique guests"),
          h("button", { type: "button", "data-count-mode": "total", onclick: () => applyCountMode("total") }, "Total entries"))),
      h("div", { class: "count-figure", "data-mode": "unique" }, num("unique", "hero"), h("p", { class: "hero-note" }, "Confirmed people, counted once each however often they are seen.")),
      h("div", { class: "count-figure", "data-mode": "total" }, h("p", { class: "hero-num", id: "total", "aria-live": "polite" }, "–"), h("p", { class: "hero-note" }, "Every confirmed entry. Someone who leaves and comes back is counted again.")),
      trend),
    h("div", { class: "flow" },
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
      h("div", { class: "section-head", style: "margin-top:var(--s5)" }, h("h2", null, isRunning(ev.slug) ? "Live activity" : "Recent activity"), h("a", { class: "link", href: `${base}/activity` }, "All activity")),
      h("div", { class: "card", style: "padding:4px var(--s4)" }, feed)),
    h("section", { class: "section" },
      h("div", { class: "section-head" }, h("h2", null, "Cameras"), h("a", { class: "link", href: `${base}/live` }, "Watch live")),
      h("div", { class: "card", style: "padding:4px var(--s4)" }, camList))));

  const peakLine = h("p", { class: "peak-line" }); const peak = h("div", { class: "chart" }); const over = h("div", { class: "chart" });
  body.append(h("div", { class: "charts" }, h("section", { class: "section" },
    h("div", { class: "section-head" }, h("h2", null, "Peak arrival"), h("p", { id: "peak-note" }, "Confirmed entries, every 15 minutes")),
    h("div", { class: "card panel" }, peakLine, h("div", { id: "peak-chart" }, peak))),
    h("section", { class: "section" },
      h("div", { class: "section-head" }, h("h2", null, "Guests over time"), h("p", null, "Unique guests and people inside, per minute")),
      h("div", { class: "card panel" }, over))));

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
  let seen = new Set();
  const drawFeed = (items) => {
    feed.innerHTML = "";
    const list = items.filter((e) => GUEST_TYPES.has(e.type)).slice(0, 12);
    if (!list.length) feed.append(h("li", null, h("time", null, ""), h("span", { class: "what muted" }, isRunning(ev.slug) ? "New guests, recognised guests, photos, entries and exits appear here." : "No activity recorded for this event.")));
    for (const e of list) feed.append(feedItem(e, ev.slug, seen.size > 0 && !seen.has(e.id ?? `${e.at}${e.type}`)));
    seen = new Set(list.map((e) => e.id ?? `${e.at}${e.type}`));
  };
  let dbFeed = [];
  const load = async () => {
    try { data = await api(`/api/events/${enc(ev.slug)}/overview`); draw(); } catch (e) { zonesBody.innerHTML = ""; zonesBody.append(h("tr", { class: "empty-row" }, h("td", { colspan: 4 }, e.message))); }
  };
  const loadCharts = async () => {
    try { const a = await api(`/api/analytics?event=${enc(ev.slug)}`); renderPeak(peak, peakLine, a.arrivals); } catch (e) { peak.textContent = e.message; }
    try { const pts = await api(`/api/history?event=${enc(ev.slug)}`); lineChart(over, pts); trendChart(trend, pts); } catch (e) { over.textContent = e.message; }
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
function feedItem(e, slug = null, fresh = false) {
  const zone = e.camera_id ? camZone(e.camera_id) : "";
  const title = EVENT_LABELS[e.type] || e.type;
  const where = zone && !e.type.startsWith("camera_") ? `at ${zone}` : e.camera_name || (e.camera_id ? camName(e.camera_id) : "");
  return h("li", { class: `ev-${e.type}${fresh ? " fresh" : ""}` }, h("time", { datetime: new Date(e.at * 1000).toISOString() }, fmtTimeS(e.at)),
    h("span", { class: "what" }, h("b", null, title), e.person_id ? guestCode(e.person_id, slug, "sm") : null, where ? h("span", { class: "where" }, where) : null,
      e.type === "match_uncertain" || e.type === "crossing_unresolved" ? h("small", null, "Not counted") : null));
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

/* The headline figure's recent history: unique guests per minute, one line. */
function trendChart(container, points) {
  container.innerHTML = "";
  if (points.length < 2) { container.append(h("p", { class: "chart-note" }, "The line of arrivals appears here once the event has run for a few minutes.")); return; }
  const W = Math.max(280, Math.min(900, container.clientWidth || 600)), H = 64, T = 8;
  const xs = points.map((p) => new Date(p.t).getTime());
  const maxY = Math.max(1, ...points.map((p) => p.unique_guests || 0));
  const X = (t) => ((t - xs[0]) / Math.max(1, xs[xs.length - 1] - xs[0])) * W;
  const Y = (v) => H - 18 - (v / maxY) * (H - 18 - T);
  const line = points.map((p, i) => `${i ? "L" : "M"}${X(xs[i]).toFixed(1)},${Y(p.unique_guests || 0).toFixed(1)}`).join(" ");
  const last = points[points.length - 1];
  const [svg, add] = svgEl(W, H, `Unique guests from ${points[0].unique_guests || 0} at ${clock(points[0].t)} to ${last.unique_guests || 0} at ${clock(last.t)}`);
  svg.setAttribute("preserveAspectRatio", "none");
  add("path", { d: `${line} L${W},${H - 18} L0,${H - 18} Z`, fill: "var(--sky)", "fill-opacity": ".22", stroke: "none" });
  add("path", { d: line, fill: "none", stroke: "var(--sky-ink)", "stroke-width": 2, "stroke-linejoin": "round", "vector-effect": "non-scaling-stroke" });
  container.append(svg, h("div", { class: "trend-axis" }, h("span", null, clock(points[0].t)), h("span", null, `${clock(last.t)} · ${fmtNum(last.unique_guests || 0)} guests`)));
}

/* ------------------------------------------------------------ live cameras */
const LIVE_KEY = "headcounter-boxes";
function renderLive(body, ev) {
  const banner = notRunningBanner(ev, "Live video is available only while an event runs."); if (banner) body.append(banner);
  if (ev.status === "running" && !S.procOnline) body.append(h("div", { class: "banner" }, h("p", null, "The camera processor is not running, so there is no video. On the Headcounter computer run "), h("code", { class: "mono" }, ".\\hc start")));
  const warnBox = h("div");
  body.append(warnBox);
  const drawWarn = () => {
    const w = isRunning(ev.slug) ? S.summary.resource_warning || ev.resource_warning : null;
    warnBox.innerHTML = "";
    if (w) warnBox.append(h("div", { class: "banner bad", role: "status" }, icon("warn"), h("p", null, w)));
  };
  drawWarn(); onLive((m) => { if (m.summary || m.type === "state") drawWarn(); });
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
    body.append(h("div", { class: "card empty" }, h("h2", null, "No cameras in this event"), h("p", null, ev.banquet_name ? `Add cameras to ${ev.banquet_name} in Banquet Setup, then add them to this event in Event settings.` : "Add cameras in Event settings."), h("a", { class: "btn primary", href: `#/e/${enc(ev.slug)}/settings` }, "Event settings")));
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
    const lines = [p.person_id ? `${code(p.person_id)} · ${p.match === "new" ? "new guest" : "recognised"}` : p.match === "uncertain" ? "Uncertain · not counted" : p.match === "unmatched" ? "Unmatched · not counted" : "Confirming…", `track ${p.track_id} · ${pct(p.confidence)}`];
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
  const dl = downloadDataButton(ev);
  body.append(h("div", { class: "page-head" }, h("div", { class: "toolbar" }, search, zoneSel, sortSel), h("div", { class: "actions" }, reviewLink, dl.button)), line, grid, pager);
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
    if (!filtered) dl.setTotal(d.total);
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
/* "Download Data": the server builds one ZIP of every guest of this event
   (not just the visible page or filter), then the browser downloads it. */
function downloadDataButton(ev) {
  const label = h("span", null, "Download Data");
  const button = h("button", { type: "button", class: "btn", disabled: true, title: "Checking guests…" }, label);
  let busy = false, total = null;
  const setTotal = (n) => { total = n; if (!busy) { button.disabled = !n; button.title = n ? `ZIP of all ${plural(n, "guest")} with their photos` : "No people recorded yet"; } };
  api(`/api/events/${enc(ev.slug)}/people?limit=1`).then((d) => setTotal(d.total)).catch(() => setTotal(null));
  button.onclick = async () => {
    if (busy) return;
    busy = true; button.disabled = true; button.setAttribute("aria-busy", "true"); button.classList.add("is-busy");
    label.textContent = "Preparing ZIP…";
    try {
      const r = await api(`/api/events/${enc(ev.slug)}/people-export`, { method: "POST" });
      const a = h("a", { href: r.download_url, download: r.filename, hidden: true });
      document.body.append(a); a.click(); a.remove();
      toast(`Downloading ${r.filename}: ${plural(r.guests, "guest")}, ${plural(r.photos, "photo")}` +
        (r.skipped ? `. ${plural(r.skipped, "photo")} could not be read and ${r.skipped === 1 ? "is" : "are"} listed in export_report.txt.` : "."));
    } catch (e) {
      toast(`The download could not be prepared: ${e.message}`);
    } finally {
      busy = false; button.removeAttribute("aria-busy"); button.classList.remove("is-busy");
      label.textContent = "Download Data"; setTotal(total);
    }
  };
  return { button, setTotal };
}
function guestCard(ev, p) {
  return h("a", { class: "card guest", href: `#/e/${enc(ev.slug)}/people/${p.person_id}`, "aria-label": `Guest ${p.code}` },
    h("div", { class: "photo" }, p.photo ? h("img", { src: p.photo, alt: "", loading: "lazy", width: 300, height: 400 }) : h("span", { class: "nophoto" }, "No clear photo yet"),
      h("span", { class: "gcode" }, p.code)),
    h("div", { class: "guest-body" },
      h("div", { class: "guest-meta" },
        h("span", null, `${p.entered ? "Entered" : "First seen"} `, h("b", null, fmtTime(p.entry_at))),
        h("span", null, `Last seen ${fmtTime(p.last_seen)} · ${plural(p.photo_count, "photo")}`)),
      h("div", { class: "zones" }, p.zones.map(zoneBadge))));
}

/* guest profile */
async function renderProfile(body, ev, pid) {
  const back = h("a", { class: "back-link", href: `#/e/${enc(ev.slug)}/people` }, icon("back"), "People");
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
      h("div", { class: "profile-id" }, h("h2", { class: "profile-code" }, p.code), chip(p.status)),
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
  body.append(h("a", { class: "back-link", href: `#/e/${enc(ev.slug)}/people` }, icon("back"), "People"),
    h("div", { class: "section-head", style: "display:block" }, h("h2", null, "Needs review"),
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
    h("td", { class: "mono muted", style: "white-space:nowrap" }, fmtDateTime(e.at)),
    h("td", null, h("b", { style: "font-weight:560" }, EVENT_LABELS[e.type] || e.type), h("div", { class: "muted", style: "font-size:13px" }, codes(e.message))),
    h("td", null, e.person_id ? guestCode(e.person_id, ev.slug, "sm") : h("span", { class: "muted" }, "–")),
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
  body.append(scheduleHistory(ev));
  if (isRunning(ev.slug)) onLive((m) => {
    for (const e of m.type === "update" ? m.events || [] : []) {
      if (!matches(e)) continue;
      tbody.querySelector(".empty-row")?.remove();
      tbody.prepend(row(e)); while (tbody.children.length > 400) tbody.lastChild.remove();
    }
  });
}

/* Start/end history (event_schedule_log): who changed the event's phase and why. */
const SCHEDULE_ACTIONS = { scheduled: "Scheduled", rescheduled: "Schedule changed", start: "Started", live: "Cameras processing", end: "Ended",
  completed: "Completed", missed: "Missed", error: "Error", waiting: "Waiting" };
function scheduleHistory(ev) {
  const list = h("ol", { class: "plain schedule-log" }, h("li", null, h("time", null, ""), h("span", { class: "muted" }, "Loading…")));
  api(`/api/event-registry/${enc(ev.slug)}/schedule-log`).then((d) => {
    list.innerHTML = "";
    if (!d.log.length) list.append(h("li", null, h("time", null, ""), h("span", { class: "muted" }, "No start or end recorded yet.")));
    for (const x of d.log) {
      const who = x.actor === "scheduler" ? "automatically" : x.actor === "host" ? "" : "by hand";
      list.append(h("li", null, h("time", { datetime: new Date(x.at * 1000).toISOString() }, `${fmtVDay(x.at)}, ${fmtVTime(x.at)}`),
        h("span", null, h("b", { style: "font-weight:600" }, SCHEDULE_ACTIONS[x.action] || x.action), who ? ` ${who}` : "", x.note ? h("span", { class: "muted" }, ` · ${x.note}`) : null)));
    }
  }).catch((e) => { list.innerHTML = ""; list.append(h("li", null, h("time", null, ""), h("span", { class: "bad-text" }, e.message))); });
  return h("section", { class: "section" },
    h("div", { class: "section-head" }, h("h2", null, "Start and end history"), h("p", null, `Venue time, ${tzShort()}`)),
    h("div", { class: "card", style: "padding:4px var(--s5)" }, list));
}

/* ---------------------------------------------------------- event settings */
function detailsForm(ev) {
  const running = ev.status === "running";
  const f = h("form", { class: "block", novalidate: true });
  const err = h("p", { class: "form-error", role: "alert" });
  const sl = ev.starts_local || {}, el = ev.ends_local || {};
  const typeSel = h("select", { name: "event_type" }, h("option", { value: "" }, "Choose a type…"), EVENT_TYPES.map((t) => h("option", { value: t }, t)));
  typeSel.value = ev.event_type || "";
  const otherWrap = h("label", { class: "field", hidden: ev.event_type !== "Other" }, "Describe the event",
    h("input", { name: "event_type_other", value: ev.event_type_other || "", maxlength: 60, autocomplete: "off", placeholder: "e.g. Naming ceremony…" }));
  typeSel.onchange = () => { otherWrap.hidden = typeSel.value !== "Other"; };
  const dis = running ? true : null;
  f.append(
    h("label", { class: "field" }, "Event name", h("input", { name: "name", value: ev.name, maxlength: 120, required: true, autocomplete: "off" })),
    h("label", { class: "field" }, "Hosted by", h("input", { name: "host", value: ev.host || "", maxlength: 120, autocomplete: "off" })),
    h("div", { class: "wizard-grid" }, h("label", { class: "field" }, "Event type", typeSel), otherWrap),
    h("div", { class: "wizard-grid" },
      h("fieldset", { class: "field" }, h("legend", null, "Starts"),
        h("div", { class: "when" }, h("input", { type: "date", name: "start_date", value: sl.date || ev.event_date || "", "aria-label": "Start date", disabled: dis }),
          h("input", { type: "time", name: "start_time", value: sl.time || "", step: 300, "aria-label": "Start time", disabled: dis }))),
      h("fieldset", { class: "field" }, h("legend", null, "Ends"),
        h("div", { class: "when" }, h("input", { type: "date", name: "end_date", value: el.date || "", "aria-label": "End date" }),
          h("input", { type: "time", name: "end_time", value: el.time || "", step: 300, "aria-label": "End time" })))),
    h("p", { class: "hint" }, running
      ? "The event is live, so only the end time can change. It ends automatically then."
      : `Times are venue time (${S.tz.replace("_", " ")}). The event starts and ends by itself at these times.`),
    err, h("div", null, h("button", { type: "submit", class: "btn primary" }, "Save Details")));
  f.onsubmit = async (e) => {
    e.preventDefault(); err.textContent = "";
    const body = { name: f.name.value.trim(), host: f.host.value.trim(), event_type: typeSel.value || null, event_type_other: typeSel.value === "Other" ? f.event_type_other.value.trim() : null };
    if (!body.name) { err.textContent = "The event needs a name."; f.name.focus(); return; }
    if (!body.event_type) { delete body.event_type; delete body.event_type_other; }
    const sched = { start_date: f.start_date.value, start_time: f.start_time.value, end_date: f.end_date.value, end_time: f.end_time.value };
    if (Object.values(sched).some(Boolean)) {
      const s = venueEpoch(sched.start_date, sched.start_time), t = venueEpoch(sched.end_date, sched.end_time);
      if (s === null || t === null) { err.textContent = "Fill in both the start and the end date and time."; return; }
      if (t <= s) { err.textContent = "The end must be later than the start."; return; }
      Object.assign(body, sched, { event_date: sched.start_date });
    }
    try { await api(`/api/event-registry/${enc(ev.slug)}`, { method: "PUT", body: JSON.stringify(body) }); toast("Details saved"); await loadEvents(); lastRouteKey = ""; route(); }
    catch (x) { err.textContent = x.message; }
  };
  return f;
}
function coverBox(ev) {
  const box = h("div", { class: "block" });
  const st = { x: ev.cover ? ev.cover.x : 50, y: ev.cover ? ev.cover.y : 50 };
  const file = h("input", { type: "file", accept: "image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp", hidden: true });
  const err = h("p", { class: "upload-error", role: "alert" });
  const frame = h("div", { class: `cover-frame${ev.cover ? " draggable" : ""}`, tabindex: ev.cover ? 0 : null, role: "img",
    "aria-label": ev.cover ? "Event photo. Drag, or use the arrow keys, to choose what shows on the event card." : "No event photo yet" },
  ev.cover ? coverImg(ev, "full") : placeholder(ev),
  ev.cover ? h("span", { class: "drag-hint" }, "Drag to reposition") : null);
  const busy = (b, text) => { for (const x of box.querySelectorAll("button")) x.disabled = b; if (text) toast(text); };
  const pick = h("button", { type: "button", class: "btn primary" }, ev.cover ? "Replace Photo" : "Upload Photo");
  pick.onclick = () => file.click();
  file.onchange = async () => {
    const f = file.files[0]; file.value = ""; err.textContent = "";
    if (!f) return;
    if (f.size > COVER_MAX_MB * 1024 * 1024) { err.textContent = `This photo is ${(f.size / 1048576).toFixed(1)} MB. The limit is ${COVER_MAX_MB} MB.`; return; }
    if (!(await sniffType(f))) { err.textContent = `“${f.name}” isn’t a real JPG, PNG or WEBP image. Choose a different photo.`; return; }
    busy(true);
    try { await uploadCover(ev.slug, f, 50, 50); toast(ev.cover ? "Photo replaced" : "Photo added"); await loadEvents(); lastRouteKey = ""; route(); }
    catch (x) { err.textContent = `The photo wasn’t saved: ${x.message}`; busy(false); }
  };
  const remove = ev.cover ? h("button", { type: "button", class: "btn danger-quiet" }, "Remove Photo") : null;
  if (remove) remove.onclick = async () => {
    const ok = await confirmDialog({ title: "Remove the event photo?", body: "The event card shows the illustration for its type instead. Guest photos are not affected.", ok: "Remove Photo", danger: true });
    if (!ok) return;
    busy(true);
    try { await api(`/api/events/${enc(ev.slug)}/cover`, { method: "DELETE" }); toast("Photo removed"); await loadEvents(); lastRouteKey = ""; route(); }
    catch (x) { err.textContent = x.message; busy(false); }
  };
  if (ev.cover) {
    const img = frame.querySelector("img");
    framer(frame, () => [st.x, st.y], (x, y) => { st.x = x; st.y = y; img.style.objectPosition = `${x}% ${y}%`; }, async () => {
      try { await api(`/api/events/${enc(ev.slug)}/cover`, { method: "PATCH", body: JSON.stringify({ x: st.x, y: st.y }) }); toast("Card framing saved"); loadEvents(); }
      catch (x) { err.textContent = x.message; }
    });
  }
  box.append(h("div", { class: "cover-box" }, frame,
    h("div", { class: "stack", style: "gap:var(--s3)" },
      h("p", null, ev.cover ? "This photo appears on the event card and at the top of the event." : "Add a photograph to make the event easy to recognise on the Events page."),
      h("p", { class: "hint" }, `JPG, PNG or WEBP, up to ${COVER_MAX_MB} MB. Stored only with this event, never with guest photos.`),
      h("div", { class: "actions" }, pick, remove), file)), err);
  return box;
}
function dangerZone(ev) {
  const b = h("button", { type: "button", class: "btn danger" }, icon("trash"), "Delete Event…");
  b.onclick = () => deleteEvent(ev);
  return h("div", { class: "block" }, h("div", { class: "danger-zone" },
    h("p", null, "Permanently delete this event with its guests, photos, activity and cover photo. Banquet Setup and other events are kept."), b));
}
function renderEventSettings(body, ev) {
  const f = detailsForm(ev);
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
  const bqName = ev.banquet_name || "its saved camera";
  const drawCams = async () => {
    try { const d = await api(`/api/cameras?event=${enc(ev.slug)}`); S.eventCams = d.cameras; } catch (e) { camBox.innerHTML = ""; camBox.append(h("div", { class: "error-box" }, e.message)); return; }
    camBox.innerHTML = "";
    const rows = S.eventCams.map((c) => h("tr", null,
      h("td", null, h("b", { style: "font-weight:550" }, c.name), h("div", { class: "mono muted", style: "font-size:11.5px" }, c.source)),
      h("td", null, zoneBadge(c.location || c.name)), h("td", null, ROLE[c.role] || c.role), h("td", null, h("span", { class: `chip ${c.enabled ? "ok" : ""}` }, c.enabled ? "On" : "Off")),
      h("td", { style: "text-align:right;white-space:nowrap" },
        h("button", { type: "button", class: "btn small", onclick: () => openCameraDialog({ mode: "event", slug: ev.slug, cam: c, onSaved: drawCams, running: ev.status === "running" }) }, "Edit"), " ",
        h("button", { type: "button", class: "btn small quiet", onclick: async () => {
          const ok = await confirmDialog({ title: `Reset ${c.name} to ${bqName}?`, body: `This event’s own changes to the camera (name, zone, line) are replaced with the current values from ${bqName} in Banquet Setup.`, ok: "Reset camera" });
          if (!ok) return;
          try { await post(`/api/event-registry/${enc(ev.slug)}/cameras/${enc(c.id)}/reset`); toast(`${c.name} matches ${bqName} again`); drawCams(); } catch (x) { toast(x.message); }
        } }, "Reset"))));
    camBox.append(h("div", { class: "card table-wrap" }, h("table", { class: "data" },
      h("thead", null, h("tr", null, h("th", null, "Camera"), h("th", null, "Zone"), h("th", null, "Role"), h("th", null, "Processing"), h("th", null, ""))),
      h("tbody", null, rows.length ? rows : h("tr", { class: "empty-row" }, h("td", { colspan: 5 }, "No cameras in this event yet."))))),
      h("div", { class: "actions" },
        h("button", { type: "button", class: "btn", onclick: async () => {
          try { const r = await post(`/api/event-registry/${enc(ev.slug)}/cameras/from-setup`, {}); toast(r.added && r.added.length ? `Added ${plural(r.added.length, "camera")} from ${bqName}` : `All enabled cameras of ${bqName} are already in this event`); drawCams(); }
          catch (x) { toast(x.message); }
        } }, `Add missing cameras from ${bqName}`),
        h("button", { type: "button", class: "btn", onclick: () => openCameraDialog({ mode: "event", slug: ev.slug, cam: null, onSaved: drawCams, running: ev.status === "running" }) }, "Add a camera for this event only"),
        h("a", { class: "btn quiet", href: ev.banquet_id ? `#/banquets/${enc(ev.banquet_id)}` : "#/banquets" }, ev.banquet_id ? `Open ${bqName} in Banquet Setup` : "Open Banquet Setup")));
  };
  drawCams();
  body.append(h("div", { class: "settings-grid" },
    h("div", { class: "label-col" }, h("h2", null, "Event details"), h("p", null, "Name, type and when the event runs.")), f,
    h("div", { class: "label-col" }, h("h2", null, "Event photo"), h("p", null, "The cover on the Events page. Optional.")), coverBox(ev),
    h("div", { class: "label-col" }, h("h2", null, "Cameras for this event"), h("p", null, ev.banquet_name ? `Copied from ${ev.banquet_name} when the event was created. Changing a camera or a zone name here affects only this event.` : "This event’s own copy of the cameras. Changing a camera or a zone name here affects only this event.")), camBox,
    h("div", { class: "label-col" }, h("h2", null, "Privacy")), pf,
    h("div", { class: "label-col" }, h("h2", null, "Export"), h("p", null, "Everything stays on this computer until you download it.")),
    h("div", { class: "block" },
      h("div", { class: "actions" },
        h("a", { class: "btn", href: `/api/events/${enc(ev.slug)}/export`, download: `${ev.slug}-export.zip` }, "Export event (CSV and photos)"),
        h("a", { class: "btn", href: `/api/events/${enc(ev.slug)}/photos/download`, download: `${ev.slug}-photos.zip` }, "Download all photos")),
      h("p", { class: "hint" }, "The export has a guest list, every confirmed entry and exit, the cameras, and the photos. No names, camera passwords or file locations.")),
    h("div", { class: "label-col" }, h("h2", null, "Delete event")), dangerZone(ev)));
}

/* ============================================= camera dialog + line editor */
const dlg = $("cam-dialog"), form = $("cam-form");
const editor = { ctx: null, camId: null, zones: {}, line: null, in_side: "right", mode: null, points: [], drag: null };
const DEFAULT_LINE = [[0.1, 0.6], [0.9, 0.6]];
const countsRole = (role) => role === "entry" || role === "exit";
const round4 = (v) => Math.round(Math.min(1, Math.max(0, v)) * 10000) / 10000;
/* ctx: {mode: "banquet"|"event", banquet?, banquetName?, slug?, cam, onSaved, running?} */
function camApi(ctx) {
  if (ctx.mode === "banquet") {
    const base = `/api/banquets/${enc(ctx.banquet)}/cameras`;
    return { list: base, one: (id) => `${base}/${enc(id)}`, test: `${base}/test`, snap: (id) => `${base}/${enc(id)}/snapshot` };
  }
  const qs = `?event=${enc(ctx.slug)}`;
  return { list: `/api/cameras${qs}`, one: (id) => `/api/cameras/${enc(id)}${qs}`, test: `/api/cameras/test${qs}`, snap: (id) => `/api/cameras/${enc(id)}/snapshot${qs}` };
}
function openCameraDialog(ctx) {
  const c = ctx.cam;
  editor.ctx = ctx; editor.camId = c ? c.id : null; editor.zones = c ? JSON.parse(JSON.stringify(c.zones || {})) : {};
  editor.line = c && c.line ? c.line.map((p) => [...p]) : null; editor.in_side = (c && c.in_side) || "right";
  editor.mode = null; editor.points = []; editor.drag = null;
  $("cam-dialog-title").textContent = c ? `Edit ${c.name}` : "Add camera";
  $("cam-dialog-sub").textContent = ctx.mode === "banquet"
    ? (c ? `Changes apply to ${ctx.banquetName} events created from now on. Existing and running events keep their own copy.` : `Added once to ${ctx.banquetName}; every new event in this banquet picks it up automatically.`)
    : `Changes apply only to this event.${ctx.running ? " It is running, so the camera reconnects with the new settings." : ""}`;
  form.reset();
  form.name.value = c ? c.name : ""; form.location.value = c ? c.location || "" : "";
  form.source.value = c ? c.source : "";
  form.role.value = c && ROLE[c.role] ? c.role : c ? "monitoring" : "entry";
  form.detection_fps.value = c && c.detection_fps ? c.detection_fps : "";
  form.enabled.checked = c ? c.enabled : true; form.detection.checked = c ? c.detection : true;
  $("delete-camera").hidden = !c;
  $("delete-camera").textContent = ctx.mode === "banquet" ? `Remove from ${ctx.banquetName}` : "Remove from this event";
  $("test-result").textContent = ""; $("test-result").className = "test-result"; $("form-error").textContent = "";
  $("save-camera").disabled = false;
  $("zone-img").removeAttribute("src"); $("zone-empty").hidden = false;
  $("zone-empty").textContent = "Test the connection to see the camera picture here.";
  setDrawMode(null); roleChanged();
  dlg.showModal(); form.name.focus();
  if (c) { $("zone-empty").textContent = "Loading a picture from the camera…"; $("zone-img").src = `${camApi(ctx).snap(c.id)}${ctx.mode === "banquet" ? "?" : "&"}t=${Date.now()}`; }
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
    title: ctx.mode === "banquet" ? `Remove ${c.name} from ${ctx.banquetName}?` : `Remove ${c.name} from this event?`,
    body: ctx.mode === "banquet" ? "New events in this banquet won’t include it. Events that already use it keep their own copy, so nothing that is running changes." : "This event stops using the camera. Guests, photos and counts already recorded are kept.",
    ok: "Remove camera", danger: true,
  });
  if (!ok) { dlg.showModal(); return; }
  try { await api(camApi(ctx).one(c.id), { method: "DELETE" }); toast(`${c.name} removed`); ctx.onSaved && ctx.onSaved(); }
  catch (x) { toast(x.message); }
};

/* ------------------------------------------------------------------- start */
document.getElementById("js-warning")?.remove();
(async () => {
  tickClock(); setInterval(tickClock, 20000);
  await loadEvents();
  route();
  setInterval(() => { if (!S.view || S.view.level === "event") loadEvents(); }, 15000);
})();
