/* Headcounter dashboard. Plain JavaScript, no build step.
 *
 * Pages: Events (home), Current Event, People, Cameras, Detection Logs, Analytics, Settings.
 * Live data: /ws/live (dashboard counts) and /ws/cameras (camera health,
 * detection boxes, activity events). Video: /api/cameras/<id>/stream (MJPEG).
 * Everything shown comes from the server; nothing here is simulated.
 */
"use strict";

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = text;
  return e;
};
// ?event=<Event ID> picks the event; without it the running (else newest)
// event is shown, and pinned once known so every request agrees.
let EVENT = new URLSearchParams(location.search).get("event");
const q = (path, extra = "") => {
  const params = new URLSearchParams(extra);
  if (EVENT) params.set("event", EVENT);
  const s = params.toString();
  return s ? `${path}?${s}` : path;
};
const wsUrl = (path) => (location.protocol === "https:" ? "wss://" : "ws://") + location.host + q(path);
async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch (e) { /* not json */ }
    throw new Error(msg);
  }
  return r.status === 204 ? null : r.json();
}
const fmtTime = (t) => (t ? new Date(t * 1000).toLocaleTimeString() : "–");
const fmtAgo = (t) => {
  if (!t) return "never";
  const s = Math.max(0, Date.now() / 1000 - t);
  if (s < 2) return "just now";
  if (s < 60) return `${Math.round(s)} s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  return fmtTime(t);
};
const pct = (c) => (c === null || c === undefined ? "" : `${Math.round(c * 100)}%`);

/* --------------------------------------------------------------- appearance */
const THEME_KEY = "headcounter-theme";
const THEMES = ["light", "dark", "system"];
function applyTheme(choice) {
  const theme = THEMES.includes(choice) ? choice : "system";
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem(THEME_KEY, theme); } catch (e) { /* private mode: this visit only */ }
  for (const input of document.querySelectorAll('input[name="theme"]')) input.checked = input.value === theme;
}
function savedTheme() {
  try {
    const saved = localStorage.getItem(THEME_KEY);
    if (THEMES.includes(saved)) return saved;
  } catch (e) { /* keep System */ }
  return document.documentElement.dataset.theme || "system";
}
applyTheme(savedTheme());
for (const input of document.querySelectorAll('input[name="theme"]')) {
  input.addEventListener("change", () => { if (input.checked) applyTheme(input.value); });
}

/* The large figure on Current Event. Unique guests stays the default. */
const COUNT_KEY = "headcounter-count";
const COUNT_MODES = ["unique", "total"];
function applyCountMode(choice) {
  const mode = COUNT_MODES.includes(choice) ? choice : "unique";
  document.documentElement.dataset.count = mode;
  try { localStorage.setItem(COUNT_KEY, mode); } catch (e) { /* private mode: this visit only */ }
  for (const input of document.querySelectorAll('input[name="count-mode"]')) input.checked = input.value === mode;
}
function savedCountMode() {
  try {
    const saved = localStorage.getItem(COUNT_KEY);
    if (COUNT_MODES.includes(saved)) return saved;
  } catch (e) { /* keep Unique guests */ }
  return document.documentElement.dataset.count || "unique";
}
applyCountMode(savedCountMode());
for (const input of document.querySelectorAll('input[name="count-mode"]')) {
  input.addEventListener("change", () => { if (input.checked) applyCountMode(input.value); });
}

/* ------------------------------------------------------------------ routing */
const pages = ["events", "event", "people", "cameras", "logs", "analytics", "settings"];
const onShow = {};
function route() {
  let [page, ...rest] = location.hash.slice(1).split("/");
  if (page === "dashboard" || !pages.includes(page)) page = "event";
  for (const p of pages) $(`page-${p}`).hidden = p !== page;
  for (const a of document.querySelectorAll("#nav a")) a.classList.toggle("active", a.dataset.page === page);
  if (onShow[page]) onShow[page](rest.join("/"));
}
window.addEventListener("hashchange", route);

/* ------------------------------------------------------------------- events */
const evs = { list: [], running: null, current: null, loaded: false, requestId: null, startArmed: null };
const viewingRunning = () => !!(evs.current && evs.running === evs.current.slug);
const eventUrl = (slug, page) => `/?event=${encodeURIComponent(slug)}#${page}`;
function newRequestId() {
  const a = new Uint8Array(16); crypto.getRandomValues(a);  // works on plain http too
  return Array.from(a, (b) => b.toString(16).padStart(2, "0")).join("");
}
async function loadEvents() {
  const before = evs.running;
  try {
    const d = await api("/api/event-registry");
    evs.list = d.events; evs.running = d.running; evs.loaded = true;
    const slug = EVENT || d.running || (d.events[0] && d.events[0].slug);
    evs.current = d.events.find((e) => e.slug === slug) || null;
  } catch (e) { evs.error = e.message; }
  renderSideEvent(); renderEventHeader();
  if (!$("page-events").hidden) renderEventList();
  if (evs.loaded && before !== evs.running && cam.loadedOnce) loadCameras();
  return evs;
}
function renderSideEvent() {
  const c = evs.current;
  $("side-event-name").textContent = c ? c.name : "No event yet";
  $("side-event-status").textContent = c ? (c.status === "running" ? "● Running" : c.status === "setup" ? "Setting up" : "Stopped") : "";
}
function renderEventList() {
  const box = $("event-list"); box.innerHTML = "";
  if (!evs.list.length) {
    const e = el("div", "empty");
    e.append(el("h2", null, "No events yet"), el("p", null, "Click “Create new event”, enter the event name and host, then add the cameras."));
    box.append(e); $("event-form").hidden = false; return;
  }
  for (const ev of evs.list) {
    const card = el("div", "card event-card"); card.dataset.slug = ev.slug;
    const top = el("div", "row"); top.append(el("h2", null, ev.name), el("span", `ev-status ${ev.status}`, ev.status.toUpperCase()));
    const meta = el("div", "muted"); meta.append(`Host: ${ev.host || "–"}`);
    const id = el("div", "muted"); id.append("Event ID: ", el("span", "mono", ev.slug));
    const nums = el("div", "muted", `${ev.guests} guest${ev.guests === 1 ? "" : "s"} · ${ev.cameras} camera${ev.cameras === 1 ? "" : "s"} · created ${ev.created_at ? new Date(ev.created_at * 1000).toLocaleString() : "–"}`);
    const actions = el("div", "row actions");
    const open = el("a", "btn primary", "Open"); open.href = eventUrl(ev.slug, "event");
    const cams = el("a", "btn", "Cameras"); cams.href = eventUrl(ev.slug, "cameras");
    actions.append(open, cams, el("span", "spacer"), startStopButton(ev));
    card.append(top, meta, id, nums, actions); box.append(card);
  }
}
function startStopButton(ev) {
  const b = el("button", ev.status === "running" ? "btn danger" : "btn", ev.status === "running" ? "Stop event" : "Start event"); b.type = "button";
  b.onclick = () => (ev.status === "running" ? stopEvent(ev.slug, b) : startEvent(ev.slug, b));
  return b;
}
async function startEvent(slug, btn) {
  const other = evs.running && evs.running !== slug ? evs.list.find((e) => e.slug === evs.running) : null;
  if (other && evs.startArmed !== slug) {
    evs.startArmed = slug;
    btn.textContent = `Click again: stops “${other.name}”`;
    return;
  }
  evs.startArmed = null; btn.disabled = true;
  try { await api(`/api/event-registry/${encodeURIComponent(slug)}/start`, { method: "POST" }); }
  catch (e) { alert(e.message); }
  btn.disabled = false;
  await loadEvents(); loadCameras(); pollLive();
}
async function stopEvent(slug, btn) {
  btn.disabled = true;
  try { await api(`/api/event-registry/${encodeURIComponent(slug)}/stop`, { method: "POST" }); }
  catch (e) { alert(e.message); }
  btn.disabled = false;
  await loadEvents(); loadCameras(); pollLive();
}
onShow.events = () => { renderEventList(); loadEvents(); };
$("new-event-btn").onclick = () => { $("event-form").hidden = false; $("event-form").name.focus(); };
$("event-cancel").onclick = () => { $("event-form").hidden = true; $("event-error").textContent = ""; };
for (const inp of $("event-form").querySelectorAll("input")) inp.addEventListener("input", () => { evs.requestId = null; });
$("event-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = $("event-form"); const btn = $("event-create");
  if (btn.disabled) return;  // already sending
  const name = f.name.value.trim(), host = f.host.value.trim();
  $("event-error").textContent = "";
  if (!name) { $("event-error").textContent = "Enter the event name."; f.name.focus(); return; }
  if (!host) { $("event-error").textContent = "Enter the event host."; f.host.focus(); return; }
  // Same id for retries of the same form: the server never makes two events.
  evs.requestId = evs.requestId || newRequestId();
  btn.disabled = true; btn.textContent = "Creating…";
  try {
    const ev = await api("/api/event-registry", { method: "POST", body: JSON.stringify({ name, host, request_id: evs.requestId }) });
    location.href = eventUrl(ev.slug, "cameras");
  } catch (err) {
    $("event-error").textContent = err.message;
    btn.disabled = false; btn.textContent = "Create event";
  }
});
function renderEventHeader() {
  const c = evs.current;
  if (c) {
    $("event").textContent = c.name;
    $("event-meta").textContent = `Host: ${c.host || "–"} · Event ID: ${c.slug}`;
  } else if (evs.loaded) {
    $("event").textContent = "No event yet";
    $("event-meta").textContent = "Create one on the Events page.";
  }
  $("start-event").hidden = !c || c.status === "running";
  $("stop-event").hidden = !c || c.status !== "running";
  $("start-event").textContent = "Start event";
  renderEventStatus();
  renderCamBanner();
}
$("start-event").onclick = () => evs.current && startEvent(evs.current.slug, $("start-event"));
$("stop-event").onclick = () => evs.current && stopEvent(evs.current.slug, $("stop-event"));

/* ------------------------------------------------------------ current event */
const STATUS_TEXT = { inside: "Inside", exited: "Exited", unknown: "Unknown (not sure)" };
const ROLE_TEXT = { entry: "ENTRY", exit: "EXIT", monitoring: "MONITORING" };
let lastSnap = {};
function renderDashboard(s) {
  lastSnap = { ...lastSnap, ...s };
  s = lastSnap;
  if (!evs.current) $("event").textContent = s.event_name || s.event || "Current event";
  $("unique").textContent = s.unique_guests ?? "–"; $("inside").textContent = s.inside ?? "–";
  $("total").textContent = s.total_in ?? "–";
  $("in").textContent = s.total_in ?? "–"; $("out").textContent = s.total_out ?? "–";
  $("detections").textContent = s.total_detections ?? "–";
  const pending = s.pending_review ?? 0;
  $("pending").textContent = pending;
  $("unresolved-crossings").textContent = s.unresolved_crossings ?? 0;
  $("unresolved").textContent = s.unresolved_observations ?? pending + (s.unresolved_crossings ?? 0);
  $("pending").closest(".review-card").classList.toggle("has-items", pending > 0);
  $("review-btn").textContent = `Needs review (${pending})`;
  $("review-btn").classList.toggle("warn", pending > 0);
  $("updated").textContent = s.updated_at ? "Updated " + fmtTime(s.updated_at) : "";
  if (s.cameras) {
    const cams = $("cams"); cams.innerHTML = "";
    for (const [id, c] of Object.entries(s.cameras)) {
      const p = el("span", "pill");
      const live = viewingRunning() ? cam.live[id] || {} : {};
      const on = live.status ? live.status === "ONLINE" : viewingRunning() ? c.connected : false;
      p.append(el("span", `dot ${on === false ? "off" : on ? "on" : ""}`), `${c.name || id} · ${ROLE_TEXT[c.role] || c.role}`);
      cams.append(p);
    }
    if (!Object.keys(s.cameras).length) cams.append(el("span", "muted", "No cameras yet"));
  }
  renderEventStatus();
}
function renderEventStatus() {
  const total = cam.configs.filter((c) => c.enabled).length;
  const online = viewingRunning() ? cam.configs.filter((c) => (cam.live[c.id] || {}).status === "ONLINE").length : 0;
  $("cams-connected").textContent = total ? `${online} / ${total}` : "0";
  const st = $("event-status");
  let text, cls;
  if (evs.loaded && !evs.current) { text = "No event"; cls = "warn"; }
  else if (evs.current && evs.current.status !== "running") { text = evs.current.status === "setup" ? "Not started yet" : "Event stopped"; cls = "warn"; }
  else if (!cam.processorOnline) { text = "Camera processor not running"; cls = "off"; }
  else if (!total) { text = "No cameras set up"; cls = "warn"; }
  else if (!online) { text = "Waiting for cameras"; cls = "warn"; }
  else { text = "Live: counting"; cls = "on"; }
  st.textContent = text; st.className = `event-status ${cls}`;
}
let liveWs, pollTimer;
function pollLive() { fetch(q("/api/live")).then((r) => r.json()).then(renderDashboard).catch(() => {}); }
function connectLive() {
  liveWs = new WebSocket(wsUrl("/ws/live"));
  liveWs.onmessage = (e) => renderDashboard(JSON.parse(e.data));
  liveWs.onopen = () => { clearInterval(pollTimer); pollTimer = null; };
  liveWs.onclose = () => { if (!pollTimer) pollTimer = setInterval(pollLive, 2000); setTimeout(connectLive, 5000); };
}
async function loadZones() {
  try {
    const z = await (await fetch(q("/api/zones"))).json();
    const zones = $("zones");
    if (Object.keys(z).length) {
      zones.innerHTML = "";
      for (const [k, v] of Object.entries(z)) zones.append(el("span", "pill", `${k}: ${v} guests`));
    }
  } catch (e) { /* database not ready */ }
}

/* ------------------------------------------------------------------- people */
const people = { list: [], total: 0, folder: "", view: "grid", timer: null };
const fmtDateTime = (t) => (t ? new Date(t * 1000).toLocaleString() : "–");
function crumbs(parts) {
  const c = $("crumbs"); c.innerHTML = "";
  parts.forEach(([label, href], i) => {
    if (i) c.append(el("span", "sep", "/"));
    if (href && i < parts.length - 1) { const a = el("a", null, label); a.href = href; c.append(a); }
    else c.append(el("h1", null, label));
  });
}
function showPeoplePart(part) {
  for (const id of ["people-root", "person-view", "review-view"]) $(id).hidden = id !== part;
  const tools = part === "people-root";
  for (const id of ["people-search", "people-sort"]) $(id).hidden = !tools;
  $("pv-grid").parentElement.hidden = !tools;
}
onShow.people = (sub) => {
  if (sub === "review") return showReview();
  if (/^GUEST_[0-9]{3,9}$/.test(sub)) return showPerson(sub);
  return showPeopleRoot();
};
async function showPeopleRoot() {
  crumbs([["People", "#people"]]); showPeoplePart("people-root");
  const [sort, order] = $("people-sort").value.split(":");
  try {
    const d = await api(q("/api/people", `q=${encodeURIComponent($("people-search").value)}&sort=${sort}&order=${order}`));
    people.list = d.people; people.total = d.total; people.folder = d.folder;
    renderDashboard({ pending_review: d.pending_review });
    const sum = $("people-summary"); sum.innerHTML = "";
    const big = el("div", "people-total"); big.append(el("b", null, d.total), ` confirmed unique ${d.total === 1 ? "person" : "people"}`);
    sum.append(big, el("div", "muted", `Folder on the Headcounter computer: ${d.folder}`));
    renderFolders();
  } catch (e) {
    $("people-root").innerHTML = ""; const box = el("div", "empty"); box.append(el("h2", null, "Could not load people"), el("p", null, e.message)); $("people-root").append(box);
  }
}
function renderFolders() {
  const root = $("people-root"); root.innerHTML = "";
  if (!people.list.length) {
    const box = el("div", "empty");
    box.append(el("h2", null, $("people-search").value ? "No guest with that ID" : "No confirmed guests yet"));
    box.append(el("p", null, "A folder appears here when a camera has seen a person clearly enough to confirm them as a new guest. Brief or uncertain detections are not given a folder."));
    root.append(box); return;
  }
  if (people.view === "list") {
    const t = el("table", "log-table people-table");
    const h = el("tr"); for (const x of ["", "Guest ID", "First detected", "Last detected", "Status", "Entries", "Photos"]) h.append(el("th", null, x));
    t.append(h);
    for (const p of people.list) {
      const r = el("tr", "clickable"); r.onclick = () => { location.hash = `people/${p.person_id}`; };
      const th = el("td"); if (p.thumbnail) { const i = el("img", "mini"); i.src = p.thumbnail; i.alt = ""; i.loading = "lazy"; th.append(i); } else th.append(el("span", "folder-icon small"));
      r.append(th, el("td", "mono", p.person_id), el("td", null, fmtDateTime(p.first_seen)), el("td", null, fmtDateTime(p.last_seen)),
        statusCell(p.status), el("td", null, p.entries), el("td", null, p.photo_count));
      t.append(r);
    }
    const wrap = el("div", "card table-wrap"); wrap.append(t); root.append(wrap); return;
  }
  const grid = el("div", "folders");
  for (const p of people.list) {
    const a = el("a", "folder"); a.href = `#people/${p.person_id}`; a.title = `Open folder ${p.person_id}`;
    const thumb = el("div", "folder-thumb");
    if (p.thumbnail) { const i = el("img"); i.src = p.thumbnail; i.alt = `Guest ${p.person_id}`; i.loading = "lazy"; thumb.append(i); }
    else thumb.append(el("span", "nophoto muted", "No clear photo yet"));
    const tab = el("div", "folder-tab");
    a.append(tab, thumb, el("div", "folder-name mono", p.person_id),
      el("div", "folder-meta", `${p.photo_count} photo${p.photo_count === 1 ? "" : "s"} · ${STATUS_TEXT[p.status] || p.status}`));
    grid.append(a);
  }
  root.append(grid);
}
function statusCell(status) { const td = el("td"); td.append(el("span", `status ${status}`, STATUS_TEXT[status] || status)); return td; }
$("people-search").addEventListener("input", () => { clearTimeout(people.timer); people.timer = setTimeout(showPeopleRoot, 250); });
$("people-sort").onchange = showPeopleRoot;
$("pv-grid").onclick = () => { people.view = "grid"; $("pv-grid").classList.add("active"); $("pv-list").classList.remove("active"); renderFolders(); };
$("pv-list").onclick = () => { people.view = "list"; $("pv-list").classList.add("active"); $("pv-grid").classList.remove("active"); renderFolders(); };

async function showPerson(pid) {
  crumbs([["People", "#people"], [pid, null]]); showPeoplePart("person-view");
  const v = $("person-view"); v.innerHTML = "";
  let p;
  try { p = await api(q(`/api/people/${pid}`)); } catch (e) {
    const box = el("div", "empty"); box.append(el("h2", null, `Folder ${pid}`), el("p", null, e.message));
    const back = el("a", "btn", "← Back to People"); back.href = "#people"; box.append(back); v.append(box); return;
  }
  const head = el("div", "card person-detail");
  const kv = el("table", "kv");
  const rows = [
    ["Guest ID", p.person_id], ["Identity", "CONFIRMED (one real person, body appearance only)"], ["First detected", fmtDateTime(p.first_seen)], ["Last detected", fmtDateTime(p.last_seen)],
    ["Cameras", (p.cameras || []).map(camName).join(", ") || "–"], ["Status", null],
    ["Confirmed entries / exits", `${p.entries} / ${p.exits}`], ["Folder", p.folder],
  ];
  for (const [k, val] of rows) {
    const r = el("tr"); r.append(el("td", null, k));
    if (k === "Status") r.append(statusCell(p.status)); else r.append(el("td", k === "Guest ID" || k === "Folder" ? "mono" : null, val));
    kv.append(r);
  }
  const actions = el("div", "person-actions");
  const back = el("a", "btn", "← People"); back.href = "#people";
  const mergeBtn = el("button", "btn", "Same person as…"); mergeBtn.type = "button";
  mergeBtn.onclick = async () => {
    const other = prompt(`${pid} is the same guest as which guest ID (e.g. GUEST_007)? Their folders will be combined (the lower number is kept).`);
    if (!other) return;
    try { const r = await api(q(`/api/people/${pid}/merge`), { method: "POST", body: JSON.stringify({ into: other }) }); location.hash = `people/${r.kept}`; }
    catch (e) { alert(e.message); }
  };
  const del = el("button", "btn danger", "Reject: not a real guest"); del.type = "button"; let armed = false;
  del.onclick = async () => {
    if (!armed) { armed = true; del.textContent = "Click again: not a real guest, delete"; return; }
    try { await api(q(`/api/people/${pid}`), { method: "DELETE" }); location.hash = "people"; } catch (e) { alert(e.message); }
  };
  actions.append(back, el("span", "spacer"), mergeBtn, del);
  head.append(actions, kv);
  v.append(head);
  v.append(el("h2", null, `Photos (${p.photos.length})`));
  const gal = el("div", "gallery");
  if (!p.photos.length) gal.append(el("p", "muted", "No clear photo of this person yet. Up to 5 per camera are saved when the person is seen whole, alone, sharp and large enough."));
  for (const ph of p.photos) {
    const fig = el("figure", "shot");
    const a = el("a"); a.href = ph.url; a.target = "_blank"; a.rel = "noopener";
    const img = el("img"); img.src = ph.url; img.alt = `${p.person_id} on ${camName(ph.camera)}`; img.loading = "lazy"; a.append(img);
    const cap = el("figcaption");
    const q2 = ph.score != null ? ` · quality ${Math.round(ph.score * 100) / 100}` : "";
    const size = ph.width ? ` · ${ph.width}×${ph.height}` : "";
    cap.append(el("b", null, camName(ph.camera)), el("span", "muted", `${ph.updated_at ? fmtDateTime(ph.updated_at) : ""}${size}${q2}`), el("span", "muted mono", ph.file));
    const rm = el("button", "link-btn", "Remove photo"); rm.type = "button"; let rmArmed = false;
    rm.onclick = async () => {
      if (!rmArmed) { rmArmed = true; rm.textContent = "Click again to remove"; return; }
      try { await api(q(`/api/people/${pid}/files/${encodeURIComponent(ph.file)}`), { method: "DELETE" }); showPerson(pid); } catch (e) { alert(e.message); }
    };
    cap.append(rm); fig.append(a, cap); gal.append(fig);
  }
  v.append(gal);
  v.append(el("h2", null, "Entry / exit history"));
  const at = el("table", "log-table");
  const ah = el("tr"); for (const x of ["Time", "Camera", "Direction"]) ah.append(el("th", null, x)); at.append(ah);
  for (const a of p.attendance || []) {
    const r = el("tr"); r.append(el("td", null, fmtDateTime(a.at)), el("td", null, camName(a.camera)), el("td", null, a.direction === "in" ? "Entry (in)" : "Exit (out)")); at.append(r);
  }
  if (!(p.attendance || []).length) { const r = el("tr"); const td = el("td", "muted", "No confirmed entries or exits."); td.colSpan = 3; r.append(td); at.append(r); }
  const aw = el("div", "card table-wrap"); aw.append(at); v.append(aw);
  v.append(el("h2", null, "Files in this folder"));
  const ft = el("table", "log-table files");
  const fh = el("tr"); for (const x of ["Name", "Size", "Modified"]) fh.append(el("th", null, x)); ft.append(fh);
  for (const f of p.files) {
    const r = el("tr"); const td = el("td", "mono"); const a = el("a", null, f.path || f.name); a.href = f.url; a.target = "_blank"; a.rel = "noopener"; td.append(a);
    r.append(td, el("td", null, `${Math.max(1, Math.round(f.size / 1024))} KB`), el("td", null, fmtDateTime(f.modified))); ft.append(r);
  }
  const fw = el("div", "card table-wrap"); fw.append(ft); v.append(fw);
}

async function showReview() {
  crumbs([["People", "#people"], ["Unresolved: needs review", null]]); showPeoplePart("review-view");
  const v = $("review-view"); v.innerHTML = "";
  v.append(el("p", "muted", "The system wasn't sure whether these camera tracks were a guest it had already seen or a new guest, so they were NOT counted. Decide for each one; the counts update within a few seconds."));
  let d;
  try { d = await api(q("/api/review")); } catch (e) { v.append(el("p", "error", e.message)); return; }
  renderDashboard({ pending_review: d.items.length });
  if (!d.items.length) { const box = el("div", "empty"); box.append(el("h2", null, "Nothing to review"), el("p", null, "Uncertain matches appear here.")); v.append(box); return; }
  const list = el("div", "review-list");
  for (const it of d.items) {
    const card = el("div", "card review-item");
    const pics = el("div", "review-pics");
    const left = el("figure"); left.append(it.photo ? Object.assign(el("img"), { src: it.photo, alt: "Unconfirmed person" }) : el("div", "nophoto muted", "No clear photo"), el("figcaption", null, `${camName(it.camera_id)} · track #${it.track_id} · ${fmtTime(it.at)}`));
    const right = el("figure"); right.append(it.candidate_photo ? Object.assign(el("img"), { src: it.candidate_photo, alt: `Guest ${it.candidate}` }) : el("div", "nophoto muted", "No photo"), el("figcaption", null, `Closest guest: ${it.candidate || "–"}${it.similarity != null ? ` (similarity ${it.similarity.toFixed(2)})` : ""}`));
    pics.append(left, el("div", "vs", "?"), right);
    const btns = el("div", "review-actions");
    const act = async (body) => {
      btns.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      try { await api(q(`/api/review/${it.id}`), { method: "POST", body: JSON.stringify(body) }); card.remove(); renderDashboard({ pending_review: Math.max(0, (lastSnap.pending_review || 1) - 1) }); }
      catch (e) { alert(e.message); btns.querySelectorAll("button").forEach((b) => { b.disabled = false; }); }
    };
    if (it.candidate) { const same = el("button", "btn primary", `Same person as ${it.candidate}`); same.type = "button"; same.onclick = () => act({ action: "same", person_id: it.candidate }); btns.append(same); }
    const other = el("button", "btn", "Same as another guest…"); other.type = "button";
    other.onclick = () => { const id = prompt("Same guest as which guest ID (e.g. GUEST_007)?"); if (id) act({ action: "same", person_id: id }); };
    const nw = el("button", "btn", "New person"); nw.type = "button"; nw.onclick = () => act({ action: "new" });
    const dis = el("button", "btn", "Reject: not a person"); dis.type = "button"; dis.onclick = () => act({ action: "dismiss" });
    btns.append(other, nw, dis);
    card.append(pics, btns); list.append(card);
  }
  v.append(list);
}

/* ------------------------------------------------------------------ cameras */
const cam = {
  configs: [],          // from /api/cameras (masked links)
  live: {},             // camera id -> health/stats from the processor
  dets: {},             // camera id -> latest detection metadata
  asked: new Set(),     // live camera ids we already reloaded the list for
  tiles: {},            // camera id -> DOM refs
  events: [],
  view: "grid",
  single: null,
  processorOnline: false,
  eventRunning: false,  // is the event shown here the one the processor is running?
  loadedOnce: false,
  ws: null,
};
const EVENT_LABELS = {
  track_created: "New track", track_updated: "Track updated", track_lost: "Left view",
  guest_new: "New guest confirmed", guest_matched: "Guest recognised", guest_merged: "Guests merged",
  match_uncertain: "Uncertain match", review_queued: "Sent for review", zone_entered: "Zone", line_crossed: "Line crossed (raw)",
  entry_confirmed: "Entry confirmed", exit_confirmed: "Exit confirmed", crossing_ignored: "Crossing ignored",
  crossing_unresolved: "Crossing not counted",
  camera_connecting: "Connecting", camera_connected: "Connected", camera_reconnected: "Reconnected",
  camera_disconnected: "Disconnected",
};
const statusDot = (s) => (s === "ONLINE" ? "on" : s === "CONNECTING" ? "wait" : s === "OFFLINE" ? "off" : "");
const camName = (id) => (cam.configs.find((c) => c.id === id) || {}).name || (cam.live[id] || {}).name || id;

function setProcessor(online) {
  cam.processorOnline = online;
  $("proc-dot").className = `dot ${online ? "on" : "off"}`;
  $("proc-text").textContent = online ? "Camera processor: running" : "Camera processor: not running";
  renderEventStatus();
}

function renderCamBanner() {
  const b = $("cam-banner"); b.innerHTML = "";
  const c = evs.current;
  if (evs.loaded && !c) {
    b.append(el("span", null, "There is no event yet. Create one first, then add its cameras."));
    const a = el("a", "btn primary", "Create event"); a.href = "#events"; b.append(a);
    b.hidden = false; return;
  }
  if (!c || c.status === "running") { b.hidden = true; return; }
  b.append(el("span", null, `“${c.name}” is not running, so its cameras are not connected and nothing is counted. Add and set up cameras now, then start the event.`));
  b.append(startStopButton(c));
  b.hidden = false;
}

async function loadCameras() {
  if (evs.loaded && !evs.current) { cam.configs = []; cam.loadedOnce = true; renderCamBanner(); buildTiles(); return; }
  try {
    const d = await api(q("/api/cameras"));
    cam.configs = d.cameras; cam.loadedOnce = true;
    cam.eventRunning = !!d.event_running;
    setProcessor(d.processor_online || cam.processorOnline);
    renderCamBanner();
  } catch (e) {
    cam.configs = [];
    $("cam-grid").innerHTML = "";
    const box = el("div", "empty"); box.append(el("h2", null, "Could not load cameras"), el("p", null, e.message));
    $("cam-grid").append(box);
    return;
  }
  buildTiles();
  fillCameraSelects();
}

function fillCameraSelects() {
  for (const id of ["activity-filter", "log-camera"]) {
    const s = $(id); const keep = s.value;
    s.length = 1;
    for (const c of cam.configs) s.add(new Option(c.name || c.id, c.id));
    s.value = keep;
  }
  const s = $("single-select"); s.length = 0;
  for (const c of cam.configs) s.add(new Option(c.name || c.id, c.id));
  if (!cam.single && cam.configs.length) cam.single = cam.configs[0].id;
  if (cam.single) s.value = cam.single;
}

function buildTiles() {
  const grid = $("cam-grid");
  // Stop old video streams before rebuilding.
  for (const t of Object.values(cam.tiles)) { t.img.src = ""; clearTimeout(t.retry); }
  cam.tiles = {}; grid.innerHTML = "";
  if (!cam.configs.length) {
    const box = el("div", "empty");
    box.append(el("h2", null, "No cameras connected yet"));
    const p = el("p", null, "Connect your first CCTV camera:"); box.append(p);
    const ol = el("ol");
    for (const step of [
      "Click “Add camera”.",
      "Give it a name (e.g. Main entrance) and paste the camera's RTSP link, e.g. rtsp://user:password@192.168.1.64:554/Streaming/Channels/102 (Hikvision sub-stream) or rtsp://user:password@192.168.1.108:554/cam/realmonitor?channel=1&subtype=1 (Dahua).",
      "Click “Test connection”. You should see a picture from the camera.",
      "Choose the role: ENTRY for the door people come in by, EXIT for the way out, MONITORING for the hall, buffet or stage.",
      "For ENTRY and EXIT, drag the ends of the yellow line across the doorway and check which side is INSIDE. Save.",
      "Start the event. Cameras connect within a few seconds and show live person boxes while the camera processor runs (hc start).",
    ]) ol.append(el("li", null, step));
    box.append(ol);
    const b = el("button", "btn primary big-btn", "Add camera"); b.type = "button"; b.onclick = () => openCameraDialog(null);
    box.append(b); grid.append(box);
    return;
  }
  for (const c of cam.configs) grid.append(makeTile(c));
  applyView();
}

function makeTile(c) {
  const tile = el("div", "tile"); tile.dataset.id = c.id;
  const head = el("div", "tile-head");
  const dot = el("span", "dot"); const name = el("span", "name", c.name || c.id);
  const loc = el("span", "loc", c.location ? `· ${c.location}` : "");
  loc.append(el("span", "role-tag", ROLE_TEXT[c.role] || c.role));
  const badge = el("span", "badge", c.status || "OFFLINE");
  head.append(dot, name, loc, badge);
  const video = el("div", "video");
  const img = el("img"); img.alt = `${c.name || c.id} live video`;
  const canvas = el("canvas"); const msg = el("div", "video-msg", "Waiting for video…");
  const hud = el("div", "hud"); const hudRec = el("span", "rec", "● LIVE"); const hudFps = el("span", null, "– fps"); const hudPeople = el("span", null, "0 people");
  hud.append(hudRec, hudFps, hudPeople);
  video.append(img, canvas, msg, hud);
  const stats = el("div", "tile-stats");
  const statDefs = [
    ["people_now", "People now"], ["total_detections", "Detections"], ["active_tracks", "Active tracks"], ["tracks_created", "Tracks started"],
    ["unique_guests", "Guests seen"], ["guest_matches", "Guest matches"], ["uncertain_matches", "Uncertain"], ["detection_fps", "AI fps"],
  ];
  const statEls = {};
  for (const [key, label] of statDefs) {
    const d = el("div"); const b = el("b", null, "–"); d.append(b, el("small", null, label)); stats.append(d); statEls[key] = b;
  }
  const foot = el("div", "tile-foot");
  const health = el("span", null, "");
  const spacer = el("span", "spacer");
  const bSingle = el("button", "btn", "Single view"); bSingle.type = "button";
  bSingle.onclick = () => { cam.single = c.id; setView("single"); };
  const bFull = el("button", "btn", "Full screen"); bFull.type = "button";
  bFull.onclick = () => { if (document.fullscreenElement) document.exitFullscreen(); else tile.requestFullscreen && tile.requestFullscreen(); };
  const bEdit = el("button", "btn", "Edit"); bEdit.type = "button"; bEdit.onclick = () => openCameraDialog(c.id);
  foot.append(health, spacer, bSingle, bFull, bEdit);
  tile.append(head, video, stats, foot);
  const t = { tile, dot, badge, img, canvas, msg, hudFps, hudPeople, hudRec, statEls, health, retry: null, streaming: false, cfg: c };
  img.onload = () => { t.loaded = true; t.msg.hidden = true; drawOverlay(c.id); };
  img.onerror = () => {
    t.streaming = false; t.msg.hidden = false;
    t.msg.textContent = !cam.eventRunning ? "Event not running: start the event to connect this camera."
      : cam.processorOnline ? "Reconnecting to video…" : "Camera processor is not running. Start it with: hc start";
    clearTimeout(t.retry); t.retry = setTimeout(() => startStream(c.id), 3000);
  };
  cam.tiles[c.id] = t;
  updateTile(c.id);
  return tile;
}

function startStream(id) {
  const t = cam.tiles[id];
  if (!t || $("page-cameras").hidden) return;
  const c = t.cfg;
  if (!cam.eventRunning) { t.msg.hidden = false; t.msg.textContent = "Event not running: start the event to connect this camera."; t.img.removeAttribute("src"); return; }
  if (!c.enabled) { t.msg.hidden = false; t.msg.textContent = "Camera processing is switched off (Edit to turn it on)."; t.img.removeAttribute("src"); return; }
  if (t.tile.hidden) return;
  t.streaming = true; t.loaded = false; t.startedAt = Date.now();
  t.img.src = q(`/api/cameras/${encodeURIComponent(id)}/stream`, `t=${Date.now()}`);
}
function stopStreams() { for (const t of Object.values(cam.tiles)) { t.img.removeAttribute("src"); t.streaming = false; clearTimeout(t.retry); } }

function updateTile(id) {
  const t = cam.tiles[id]; if (!t) return;
  const live = cam.eventRunning ? cam.live[id] || {} : {};
  const status = !t.cfg.enabled ? "DISABLED" : !cam.eventRunning ? "EVENT STOPPED"
    : live.status || (cam.processorOnline ? "CONNECTING" : "OFFLINE");
  t.badge.textContent = status; t.badge.className = `badge ${status}`;
  t.dot.className = `dot ${statusDot(status)}`;
  t.hudFps.textContent = `${live.input_fps ?? 0} fps`;
  t.hudPeople.textContent = `${live.people_now ?? 0} ${live.people_now === 1 ? "person" : "people"}`;
  t.hudRec.hidden = status !== "ONLINE";
  for (const [k, b] of Object.entries(t.statEls)) b.textContent = live[k] ?? "–";
  const size = live.frame_size ? `${live.frame_size[0]}×${live.frame_size[1]}` : "";
  let healthText = `Last frame: ${fmtAgo(live.last_frame_at)}`;
  if (size) healthText += ` · ${size}`;
  if (live.reconnects) healthText += ` · ${live.reconnects} reconnects`;
  if (live.detection === false) healthText += " · AI off";
  if (live.error) healthText += ` · ${live.error}`;
  t.health.textContent = healthText;
  if (status !== "ONLINE" && !t.streaming) {
    t.msg.hidden = false;
    t.msg.textContent = status === "EVENT STOPPED" ? "Event not running: start the event to connect this camera."
      : !cam.processorOnline ? "Camera processor is not running. Start it with: hc start"
      : status === "DISABLED" ? "Camera processing is switched off (Edit to turn it on)."
      : status === "CONNECTING" ? "Connecting to camera…"
      : `Camera offline${live.error ? `: ${live.error}` : ""}. Reconnecting automatically…`;
  }
}

function colorFor(trackId) { return `hsl(${(trackId * 67) % 360} 90% 55%)`; }

function drawOverlay(id) {
  const t = cam.tiles[id]; if (!t) return;
  const cv = t.canvas; const box = cv.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  if (cv.width !== Math.round(box.width * dpr) || cv.height !== Math.round(box.height * dpr)) {
    cv.width = Math.round(box.width * dpr); cv.height = Math.round(box.height * dpr);
  }
  const ctx = cv.getContext("2d");
  ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, cv.width, cv.height);
  const meta = cam.dets[id];
  if (!t.streaming || !t.loaded) return;
  // Where the picture is drawn inside the panel (object-fit: contain).
  const iw = (meta && meta.width) || t.img.naturalWidth, ih = (meta && meta.height) || t.img.naturalHeight;
  if (!iw || !ih) return;
  const scale = Math.min(box.width / iw, box.height / ih);
  const dw = iw * scale, dh = ih * scale, ox = (box.width - dw) / 2, oy = (box.height - dh) / 2;
  ctx.scale(dpr, dpr);
  if ((t.cfg.role === "entry" || t.cfg.role === "exit") && t.cfg.line) {
    drawCountLine(ctx, t.cfg.line, t.cfg.in_side, t.cfg.role, { x: ox, y: oy, w: dw, h: dh }, false);
  }
  if (!meta || !$("show-boxes").checked) return;
  if (Date.now() / 1000 - meta.rx > 2.5) return;  // stale: no fresh boxes (camera stalled)
  ctx.font = "600 12px \"IBM Plex Mono\", ui-monospace, Consolas, monospace"; ctx.textBaseline = "top";
  for (const p of meta.people) {
    const [x1, y1, x2, y2] = p.box;
    const x = ox + x1 * dw, y = oy + y1 * dh, w = (x2 - x1) * dw, h = (y2 - y1) * dh;
    const color = colorFor(p.track_id);
    ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.strokeRect(x, y, w, h);
    const lines = [`PERSON #${p.track_id} | ${pct(p.confidence)}`];
    if (p.person_id) {
      const tag = p.match === "new" ? "new guest" : "recognised";
      lines.push(`GUEST ${p.person_id} · ${tag}`);
    } else {
      lines.push(p.match === "uncertain" ? "UNCERTAIN · not counted" : "confirming…");
    }
    const lh = 15, pad = 4;
    const tw = Math.max(...lines.map((s) => ctx.measureText(s).width)) + pad * 2;
    const th = lines.length * lh + pad;
    const ty = y - th >= oy ? y - th : y;  // above the box, or inside if at the top edge
    ctx.fillStyle = "rgba(0,0,0,.72)"; ctx.fillRect(x, ty, tw, th);
    ctx.fillStyle = color; ctx.fillRect(x, ty, 3, th);
    ctx.fillStyle = "#fff";
    lines.forEach((s, i) => ctx.fillText(s, x + pad + 1, ty + pad / 2 + i * lh));
  }
}
window.addEventListener("resize", () => Object.keys(cam.tiles).forEach(drawOverlay));
document.addEventListener("fullscreenchange", () => setTimeout(() => Object.keys(cam.tiles).forEach(drawOverlay), 100));
$("show-boxes").addEventListener("change", () => Object.keys(cam.tiles).forEach(drawOverlay));
setInterval(() => {
  if ($("page-cameras").hidden) return;
  for (const [id, t] of Object.entries(cam.tiles)) {
    updateTile(id); drawOverlay(id);
    // Watchdog: a stream that has shown no picture for 10 s is restarted.
    if (t.streaming && !t.loaded && Date.now() - t.startedAt > 10000 && (cam.live[id] || {}).status === "ONLINE") startStream(id);
  }
}, 1000);

function setView(v) {
  cam.view = v;
  $("view-grid").classList.toggle("active", v === "grid");
  $("view-single").classList.toggle("active", v === "single");
  applyView();
}
function applyView() {
  const single = cam.view === "single";
  $("cam-grid").classList.toggle("single", single);
  $("single-select").hidden = !single || !cam.configs.length;
  if (single && !cam.single && cam.configs.length) cam.single = cam.configs[0].id;
  if (single) $("single-select").value = cam.single;
  for (const [id, t] of Object.entries(cam.tiles)) {
    const show = !single || id === cam.single;
    t.tile.hidden = !show;
    if (show && !t.streaming) startStream(id);
    if (!show && t.streaming) { t.img.removeAttribute("src"); t.streaming = false; }
  }
}
$("view-grid").onclick = () => setView("grid");
$("view-single").onclick = () => setView("single");
$("single-select").onchange = (e) => { cam.single = e.target.value; applyView(); };

function addActivity(ev, prepend = true) {
  cam.events.push(ev);
  if (cam.events.length > 400) cam.events.shift();
  const filter = $("activity-filter").value;
  if (filter && ev.camera_id !== filter) return;
  const list = $("activity-list");
  const li = el("li", `ev-${ev.type}${ev.type.startsWith("camera_") ? " ev-camera" : ""}`);
  const meta = el("div", "meta");
  meta.append(el("span", null, fmtTime(ev.at)), el("span", null, ev.camera_name || camName(ev.camera_id)));
  const ids = [];
  if (ev.track_id !== null && ev.track_id !== undefined) ids.push(`#${ev.track_id}`);
  if (ev.person_id) ids.push(ev.person_id);
  if (ids.length) meta.append(el("span", "ids", ids.join(" → ")));
  if (ev.confidence !== null && ev.confidence !== undefined) meta.append(el("span", null, pct(ev.confidence)));
  li.append(meta, el("div", null, ev.message));
  if (prepend) list.prepend(li); else list.append(li);
  while (list.children.length > 200) list.lastChild.remove();
  if (!$("page-logs").hidden && logMatches(ev)) prependLog(ev);
  addEventActivity(ev, prepend);
}
const EVENT_PAGE_TYPES = new Set(["guest_new", "guest_matched", "guest_merged", "match_uncertain", "review_queued", "entry_confirmed",
  "exit_confirmed", "crossing_ignored", "crossing_unresolved", "zone_entered", "camera_connected", "camera_reconnected", "camera_disconnected"]);
function addEventActivity(ev, prepend = true) {
  if (!EVENT_PAGE_TYPES.has(ev.type)) return;
  const list = $("event-activity");
  list.querySelector(".empty-li")?.remove();
  const li = el("li", `ev-${ev.type}${ev.type.startsWith("camera_") ? " ev-camera" : ""}`);
  const meta = el("div", "meta");
  meta.append(el("span", null, fmtTime(ev.at)), el("span", null, ev.camera_name || camName(ev.camera_id)));
  if (ev.person_id) meta.append(el("span", "ids", ev.person_id));
  li.append(meta, el("div", null, ev.message));
  if (prepend) list.prepend(li); else list.append(li);
  while (list.children.length > 60) list.lastChild.remove();
}
function renderEventActivity() {
  const list = $("event-activity"); list.innerHTML = "";
  for (const ev of cam.events) addEventActivity(ev);
  if (!list.children.length) list.append(el("li", "muted empty-li", "Guest activity appears here: new guests, recognised guests, entries and exits."));
}
function renderActivity() {
  $("activity-list").innerHTML = "";
  const all = cam.events.slice(); cam.events = [];
  for (const ev of all) addActivity(ev);
  renderEventActivity();
}
$("activity-filter").onchange = renderActivity;

function connectCameras() {
  if (cam.ws && cam.ws.readyState <= 1) return;
  const ws = new WebSocket(wsUrl("/ws/cameras"));
  cam.ws = ws;
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.type === "state") {
      setProcessor(m.processor_online);
      // Live data is always the running event's; ignore it while showing another event.
      if (!viewingRunning()) { cam.live = {}; cam.dets = {}; cam.events = []; renderEventActivity(); return; }
      cam.live = m.cameras || {}; cam.dets = m.detections || {};
      for (const d of Object.values(cam.dets)) d.rx = Date.now() / 1000;
      cam.events = []; $("activity-list").innerHTML = ""; $("event-activity").innerHTML = "";
      for (const ev of m.events || []) addActivity(ev);
      Object.keys(cam.tiles).forEach((id) => { updateTile(id); if (cam.processorOnline && !cam.tiles[id].streaming) startStream(id); });
      renderEventStatus();
    } else if (m.type === "update") {
      if (!viewingRunning()) return;
      Object.assign(cam.live, m.cameras || {});
      // Boxes are timed by when they arrived, so a PC clock difference
      // between this browser and the Headcounter computer doesn't matter.
      for (const [id, d] of Object.entries(m.detections || {})) { d.rx = Date.now() / 1000; cam.dets[id] = d; drawOverlay(id); }
      for (const id of Object.keys(m.cameras || {})) updateTile(id);
      // A camera added elsewhere (another browser, or the file): show it.
      const unknown = Object.keys(m.cameras || {}).filter((id) => !cam.tiles[id] && !cam.asked.has(id));
      if (unknown.length) { unknown.forEach((id) => cam.asked.add(id)); loadCameras(); }
      for (const ev of m.events || []) addActivity(ev);
      if ((m.removed || []).length) loadCameras();
      if (m.summary) renderDashboard(m.summary);
      if (Object.keys(m.cameras || {}).length) renderEventStatus();
    } else if (m.type === "processor") {
      setProcessor(m.online);
      if (m.online) Object.keys(cam.tiles).forEach(startStream);
    }
  };
  ws.onclose = () => { setProcessor(false); setTimeout(connectCameras, 3000); };
}
onShow.cameras = async () => { await loadCameras(); connectCameras(); applyView(); };
document.addEventListener("visibilitychange", () => {
  if (document.hidden) stopStreams(); else if (!$("page-cameras").hidden) applyView();
});
window.addEventListener("hashchange", () => { if ($("page-cameras").hidden) stopStreams(); });

/* ------------------------------------------------------ add / edit camera */
const dlg = $("cam-dialog");
const form = $("cam-form");
const editor = { camId: null, zones: {}, line: null, in_side: "right", mode: null, points: [], drag: null, deleteArmed: false };
const DEFAULT_LINE = [[0.1, 0.6], [0.9, 0.6]];
const countsRole = (role) => role === "entry" || role === "exit";
const round4 = (v) => Math.round(Math.min(1, Math.max(0, v)) * 10000) / 10000;

// The counting line, its two draggable ends, and which side is INSIDE.
// in_side "right" = right of the direction a->b in image coordinates (y down),
// the same rule the processor's LineCounter uses.
function drawCountLine(ctx, line, inSide, role, r, handles) {
  const P = (p) => [r.x + p[0] * r.w, r.y + p[1] * r.h];
  const [a, b] = line.map(P);
  ctx.save();
  ctx.lineCap = "round";
  ctx.strokeStyle = "rgba(0,0,0,.6)"; ctx.lineWidth = 6; ctx.beginPath(); ctx.moveTo(...a); ctx.lineTo(...b); ctx.stroke();
  ctx.strokeStyle = "#f5b041"; ctx.lineWidth = 3; ctx.beginPath(); ctx.moveTo(...a); ctx.lineTo(...b); ctx.stroke();
  const dx = b[0] - a[0], dy = b[1] - a[1], len = Math.hypot(dx, dy) || 1;
  const sgn = inSide === "left" ? -1 : 1;
  const nx = (-dy / len) * sgn, ny = (dx / len) * sgn;  // unit normal pointing INSIDE
  const mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2;
  ctx.font = "700 12px system-ui, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
  const label = (text, x, y, color) => {
    const w = ctx.measureText(text).width + 10;
    ctx.fillStyle = "rgba(0,0,0,.7)"; ctx.fillRect(x - w / 2, y - 9, w, 18);
    ctx.fillStyle = color; ctx.fillText(text, x, y);
  };
  label("INSIDE", mx + nx * 34, my + ny * 34, "#2ecc71");
  label("OUTSIDE", mx - nx * 34, my - ny * 34, "#ff6b6b");
  // Arrow: the direction that is counted on this camera.
  const dir = role === "exit" ? -1 : 1;
  const sx = mx - nx * 16 * dir, sy = my - ny * 16 * dir, ex = mx + nx * 16 * dir, ey = my + ny * 16 * dir;
  ctx.strokeStyle = "#fff"; ctx.fillStyle = "#fff"; ctx.lineWidth = 2;
  ctx.beginPath(); ctx.moveTo(sx, sy); ctx.lineTo(ex, ey); ctx.stroke();
  const ang = Math.atan2(ey - sy, ex - sx);
  ctx.beginPath(); ctx.moveTo(ex, ey);
  ctx.lineTo(ex - 8 * Math.cos(ang - 0.5), ey - 8 * Math.sin(ang - 0.5));
  ctx.lineTo(ex - 8 * Math.cos(ang + 0.5), ey - 8 * Math.sin(ang + 0.5)); ctx.closePath(); ctx.fill();
  if (handles) {
    for (const [x, y] of [a, b]) {
      ctx.beginPath(); ctx.arc(x, y, 8, 0, Math.PI * 2);
      ctx.fillStyle = "#fff"; ctx.fill(); ctx.strokeStyle = "#f5b041"; ctx.lineWidth = 3; ctx.stroke();
    }
  }
  ctx.restore();
}

function openCameraDialog(id) {
  const c = id ? cam.configs.find((x) => x.id === id) : null;
  if (!evs.current) { location.hash = "events"; return; }
  editor.camId = id; editor.zones = c ? JSON.parse(JSON.stringify(c.zones || {})) : {};
  editor.line = c && c.line ? c.line.map((p) => [...p]) : null; editor.in_side = c && c.in_side ? c.in_side : "right";
  editor.mode = null; editor.points = []; editor.drag = null; editor.deleteArmed = false;
  $("cam-dialog-title").textContent = c ? `Edit camera: ${c.name || c.id}` : `Add camera to “${evs.current.name}”`;
  form.name.value = c ? c.name : ""; form.location.value = c ? c.location || "" : "";
  form.source.value = c ? c.source : "";
  form.role.value = c && ROLE_TEXT[c.role] ? c.role : c ? "monitoring" : "entry";
  form.detection_fps.value = c && c.detection_fps ? c.detection_fps : "";
  form.enabled.checked = c ? c.enabled : true; form.detection.checked = c ? c.detection : true;
  $("delete-camera").hidden = !c; $("delete-camera").textContent = "Remove camera";
  $("test-result").textContent = ""; $("form-error").textContent = "";
  $("zone-img").removeAttribute("src"); $("zone-empty").hidden = false;
  $("zone-empty").textContent = "Click “Test connection” to see the camera picture here.";
  setDrawMode(null); roleChanged();
  dlg.showModal();
  if (c) {
    $("zone-empty").textContent = "Loading a picture from the camera…";
    $("zone-img").src = q(`/api/cameras/${encodeURIComponent(c.id)}/snapshot`, `t=${Date.now()}`);
  }
  setTimeout(drawZones, 50);
}
$("add-camera").onclick = () => openCameraDialog(null);
$("cancel-camera").onclick = () => dlg.close();
$("zone-img").onload = () => { $("zone-empty").hidden = true; drawZones(); };
$("zone-img").onerror = () => {
  if ($("zone-img").getAttribute("src")) { $("zone-empty").hidden = false; $("zone-empty").textContent = "No picture from this camera right now. Check the link and click “Test connection”."; }
};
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
    ? "ENTRY: a confirmed person walking from OUTSIDE (red) across the yellow line to INSIDE (green) counts as one entry. Drag the round ends to move the line. Appearing in view, standing on the line or stepping back and forth is not counted again."
    : role === "exit"
      ? "EXIT: a confirmed person walking from INSIDE (green) across the yellow line to OUTSIDE (red) counts as one exit. Drag the round ends to move the line."
      : "MONITORING: recognises guests (hall, buffet, stage) and never counts entries or exits. You can draw zones such as “buffet” to see how many different guests visited.";
  $("draw-help").textContent = editor.mode ? $("draw-help").textContent
    : countsRole(role) ? "Drag the line ends across the doorway, or click “Redraw line”. Use “Swap inside / outside” if the sides are the wrong way round."
      : "";
}
$("test-btn").onclick = async () => {
  const btn = $("test-btn"); btn.disabled = true;
  $("test-result").textContent = "Connecting… (up to 15 seconds)";
  try {
    const r = await api(q("/api/cameras/test"), { method: "POST", body: JSON.stringify({ source: form.source.value, camera_id: editor.camId }) });
    if (r.ok) {
      $("test-result").textContent = `✓ Connected: ${r.width}×${r.height}, about ${r.fps} frames per second.`;
      $("zone-img").src = r.snapshot;
    } else $("test-result").textContent = `✗ ${r.error}`;
  } catch (e) { $("test-result").textContent = `✗ ${e.message}`; }
  btn.disabled = false;
};

function setDrawMode(mode) {
  editor.mode = mode; editor.points = [];
  $("finish-zone").hidden = mode !== "zone";
  $("draw-zone").classList.toggle("primary", mode === "zone");
  $("draw-line").classList.toggle("primary", mode === "line");
  if (mode === "zone") $("draw-help").textContent = "Click the corners of the zone on the picture, then “Finish zone”.";
  else if (mode === "line") $("draw-help").textContent = "Click the two ends of the line across the doorway.";
  else updateLinePreview();
  drawZones();
}
$("draw-zone").onclick = () => setDrawMode(editor.mode === "zone" ? null : "zone");
$("draw-line").onclick = () => setDrawMode(editor.mode === "line" ? null : "line");
$("swap-side").onclick = () => { editor.in_side = editor.in_side === "right" ? "left" : "right"; drawZones(); };
$("finish-zone").onclick = () => {
  if (editor.points.length < 3) { $("draw-help").textContent = "A zone needs at least 3 corners."; return; }
  const name = (prompt("Zone name (e.g. buffet, stage, dance floor)") || "").trim();
  if (!name) return;
  editor.zones[name] = editor.points.map((p) => [round4(p[0]), round4(p[1])]);
  setDrawMode(null); renderZoneList();
};

function imageRect(canvasBox, img) {
  const iw = img.naturalWidth || 16, ih = img.naturalHeight || 9;
  const s = Math.min(canvasBox.width / iw, canvasBox.height / ih);
  return { x: (canvasBox.width - iw * s) / 2, y: (canvasBox.height - ih * s) / 2, w: iw * s, h: ih * s };
}
const zcv = $("zone-canvas");
function canvasHit(e) {
  const box = zcv.getBoundingClientRect(); const r = imageRect(box, $("zone-img"));
  const px = [e.clientX - box.left, e.clientY - box.top];
  const p = [(px[0] - r.x) / r.w, (px[1] - r.y) / r.h];
  return { p, px, r, inside: p[0] >= 0 && p[0] <= 1 && p[1] >= 0 && p[1] <= 1 };
}
function endpointAt(hit) {
  if (!editor.line || !countsRole(form.role.value)) return -1;
  return editor.line.findIndex((q2) => Math.hypot(hit.r.x + q2[0] * hit.r.w - hit.px[0], hit.r.y + q2[1] * hit.r.h - hit.px[1]) <= 14);
}
zcv.addEventListener("pointerdown", (e) => {
  const hit = canvasHit(e);
  if (!editor.mode) {
    const i = endpointAt(hit);
    if (i >= 0) { editor.drag = i; zcv.setPointerCapture(e.pointerId); zcv.style.cursor = "grabbing"; e.preventDefault(); }
    return;
  }
  if (!hit.inside) return;
  editor.points.push(hit.p);
  if (editor.mode === "line" && editor.points.length === 2) {
    const [a, b] = editor.points;
    if (Math.hypot(a[0] - b[0], a[1] - b[1]) < 0.05) {
      editor.points = [b]; $("draw-help").textContent = "Those points are too close. Click the other end further away.";
    } else {
      editor.line = [[round4(a[0]), round4(a[1])], [round4(b[0]), round4(b[1])]];
      setDrawMode(null);
    }
  }
  drawZones();
});
zcv.addEventListener("pointermove", (e) => {
  const hit = canvasHit(e);
  if (editor.drag !== null) {
    editor.line[editor.drag] = [round4(hit.p[0]), round4(hit.p[1])];
    drawZones(); return;
  }
  zcv.style.cursor = editor.mode ? "crosshair" : endpointAt(hit) >= 0 ? "grab" : "default";
});
const endDrag = () => { if (editor.drag !== null) { editor.drag = null; zcv.style.cursor = "grab"; drawZones(); } };
zcv.addEventListener("pointerup", endDrag);
zcv.addEventListener("pointercancel", endDrag);

function drawZones() {
  const box = zcv.getBoundingClientRect(); if (!box.width) return;
  zcv.width = box.width * devicePixelRatio; zcv.height = box.height * devicePixelRatio;
  const ctx = zcv.getContext("2d"); ctx.scale(devicePixelRatio, devicePixelRatio);
  const r = imageRect(box, $("zone-img"));
  const P = (p) => [r.x + p[0] * r.w, r.y + p[1] * r.h];
  ctx.font = "600 13px system-ui"; ctx.lineWidth = 2;
  for (const [name, poly] of Object.entries(editor.zones)) {
    ctx.beginPath(); poly.forEach((p, i) => (i ? ctx.lineTo(...P(p)) : ctx.moveTo(...P(p)))); ctx.closePath();
    ctx.fillStyle = "rgba(20,184,166,.18)"; ctx.fill(); ctx.strokeStyle = "#14b8a6"; ctx.stroke();
    const [lx, ly] = P(poly[0]); ctx.fillStyle = "#14b8a6"; ctx.fillText(name, lx + 4, ly + 14);
  }
  if (editor.line && countsRole(form.role.value) && editor.mode !== "line") {
    drawCountLine(ctx, editor.line, editor.in_side, form.role.value, r, true);
  }
  if (editor.points.length) {
    ctx.strokeStyle = "#fff"; ctx.fillStyle = "#fff"; ctx.lineWidth = 2; ctx.beginPath();
    editor.points.forEach((p, i) => { const [x, y] = P(p); if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y); });
    ctx.stroke();
    for (const p of editor.points) { const [x, y] = P(p); ctx.beginPath(); ctx.arc(x, y, 5, 0, 7); ctx.fill(); }
  }
}
function renderZoneList() {
  const ul = $("zone-list"); ul.innerHTML = "";
  for (const name of Object.keys(editor.zones)) {
    const li = el("li", null, `Zone: ${name}`); const x = el("button", null, "✕"); x.type = "button"; x.title = `Remove zone ${name}`;
    x.onclick = () => { delete editor.zones[name]; renderZoneList(); drawZones(); };
    li.append(x); ul.append(li);
  }
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("save-camera");
  if (btn.disabled) return;
  $("form-error").textContent = "";
  const role = form.role.value;
  const body = {
    name: form.name.value.trim(), location: form.location.value.trim(), source: form.source.value.trim(),
    role, enabled: form.enabled.checked, detection: form.detection.checked,
    detection_fps: form.detection_fps.value ? Number(form.detection_fps.value) : null,
    zones: editor.zones, line: countsRole(role) ? editor.line : null, in_side: editor.in_side,
  };
  if (!body.name) { $("form-error").textContent = "Enter a camera name."; return; }
  if (!body.source) { $("form-error").textContent = "Enter the camera's RTSP link."; return; }
  btn.disabled = true;
  try {
    if (editor.camId) await api(q(`/api/cameras/${encodeURIComponent(editor.camId)}`), { method: "PUT", body: JSON.stringify(body) });
    else await api(q("/api/cameras"), { method: "POST", body: JSON.stringify(body) });
    dlg.close(); await loadCameras(); loadEvents();
  } catch (err) { $("form-error").textContent = err.message; }
  btn.disabled = false;
});
$("delete-camera").onclick = async () => {
  if (!editor.deleteArmed) { editor.deleteArmed = true; $("delete-camera").textContent = "Click again to remove"; return; }
  try { await api(q(`/api/cameras/${encodeURIComponent(editor.camId)}`), { method: "DELETE" }); dlg.close(); await loadCameras(); loadEvents(); }
  catch (err) { $("form-error").textContent = err.message; }
};

/* ------------------------------------------------------------ detection logs */
let logOldest = null;
for (const [k, v] of Object.entries(EVENT_LABELS)) $("log-type").add(new Option(v, k));
function logMatches(ev) {
  const c = $("log-camera").value, t = $("log-type").value;
  return (!c || ev.camera_id === c) && (!t || ev.type === t);
}
function logRow(ev) {
  const tr = el("tr");
  const ids = [];
  if (ev.track_id !== null && ev.track_id !== undefined) ids.push(`track #${ev.track_id}`);
  if (ev.person_id) ids.push(ev.person_id);
  tr.append(el("td", null, new Date(ev.at * 1000).toLocaleString()), el("td", null, camName(ev.camera_id)),
    el("td", null, ids.join(" → ") || "–"), el("td", null, ev.message), el("td", null, pct(ev.confidence) || "–"));
  return tr;
}
function prependLog(ev) { $("log-body").prepend(logRow(ev)); }
async function loadLogs(more = false) {
  const params = new URLSearchParams({ limit: "100" });
  if ($("log-camera").value) params.set("camera_id", $("log-camera").value);
  if ($("log-type").value) params.set("type", $("log-type").value);
  if (more && logOldest) params.set("before_id", logOldest);
  try {
    const d = await api(q("/api/events", params.toString()));
    if (!more) $("log-body").innerHTML = "";
    for (const ev of d.events) $("log-body").append(logRow(ev));
    if (d.events.length) logOldest = d.events[d.events.length - 1].id;
    $("log-more").hidden = d.events.length < 100;
    $("log-note").textContent = !more && !d.events.length ? "No activity recorded yet for this event." : "";
  } catch (e) { $("log-note").textContent = e.message; }
}
$("log-refresh").onclick = () => loadLogs();
$("log-more").onclick = () => loadLogs(true);
$("log-camera").onchange = () => loadLogs();
$("log-type").onchange = () => loadLogs();
onShow.logs = async () => { if (!cam.configs.length) await loadCameras(); connectCameras(); loadLogs(); };

/* ------------------------------------------------------------------ analytics */
function lineChart(container, points) {
  container.innerHTML = "";
  if (points.length < 2) { container.append(el("p", "muted", "Not enough data yet. The chart fills in while the event runs.")); return; }
  const W = 800, H = 240, P = 32;
  const xs = points.map((p) => new Date(p.t).getTime());
  const maxY = Math.max(1, ...points.map((p) => Math.max(p.unique_guests, p.inside)));
  const X = (t) => P + ((t - xs[0]) / Math.max(1, xs[xs.length - 1] - xs[0])) * (W - P * 2);
  const Y = (v) => H - P - (v / maxY) * (H - P * 2);
  const path = (key) => points.map((p, i) => `${i ? "L" : "M"}${X(xs[i]).toFixed(1)},${Y(p[key]).toFixed(1)}`).join(" ");
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg"); svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const add = (tag, attrs, text) => { const n = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); if (text) n.textContent = text; svg.append(n); };
  add("line", { x1: P, y1: H - P, x2: W - P, y2: H - P, stroke: "currentColor", "stroke-opacity": ".2" });
  add("text", { x: 4, y: Y(maxY) + 4, "font-size": 11, fill: "currentColor", "fill-opacity": ".6" }, String(maxY));
  add("text", { x: 4, y: H - P + 4, "font-size": 11, fill: "currentColor", "fill-opacity": ".6" }, "0");
  add("text", { x: P, y: H - 8, "font-size": 11, fill: "currentColor", "fill-opacity": ".6" }, new Date(xs[0]).toLocaleTimeString());
  add("text", { x: W - P, y: H - 8, "font-size": 11, fill: "currentColor", "fill-opacity": ".6", "text-anchor": "end" }, new Date(xs[xs.length - 1]).toLocaleTimeString());
  add("path", { d: path("unique_guests"), fill: "none", stroke: "#0a7d55", "stroke-width": 2.5 });
  add("path", { d: path("inside"), fill: "none", stroke: "#3b82f6", "stroke-width": 2 });
  add("text", { x: W - P, y: 16, "font-size": 12, fill: "#0a7d55", "text-anchor": "end" }, "Unique guests");
  add("text", { x: W - P - 110, y: 16, "font-size": 12, fill: "#3b82f6", "text-anchor": "end" }, "Inside now");
  container.append(svg);
}
function clock(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
}
function peakSentence(peak) {
  if (!peak || !peak.entries) return "";
  const n = peak.entries;
  return `Peak: ${clock(peak.start)}–${clock(peak.end)}, ${n} ${n === 1 ? "entry" : "entries"}`;
}
function peakEmptyText() {
  if (evs.loaded && !evs.list.length) return "No event yet.";
  return "Not enough data yet. The chart fills in while the event runs.";
}
function peakChart(container, arrivals) {
  container.innerHTML = "";
  const buckets = (arrivals && arrivals.buckets) || [];
  if (!buckets.length) { container.append(el("p", "muted", peakEmptyText())); return; }
  const W = 800, H = 240, P = 36;
  const maxY = Math.max(1, ...buckets.map((b) => b.entries));
  const n = buckets.length;
  const inner = W - P * 2;
  const gap = n > 1 ? Math.min(8, (inner / n) * 0.28) : 0;
  const bw = Math.max(2, (inner - gap * Math.max(0, n - 1)) / n);
  const Y = (v) => H - P - (v / maxY) * (H - P * 2);
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("role", "img");
  const sentence = peakSentence(arrivals.peak);
  if (sentence) svg.setAttribute("aria-label", sentence);
  const add = (tag, attrs, text) => { const node = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) if (v !== "") node.setAttribute(k, v); if (text) node.textContent = text; svg.append(node); };
  add("line", { x1: P, y1: H - P, x2: W - P, y2: H - P, stroke: "currentColor", "stroke-opacity": ".25" });
  add("text", { x: 4, y: Y(maxY) + 4, "font-size": 11, fill: "currentColor", "fill-opacity": ".6" }, String(maxY));
  add("text", { x: 4, y: H - P + 4, "font-size": 11, fill: "currentColor", "fill-opacity": ".6" }, "0");
  const peakStart = arrivals.peak && arrivals.peak.start;
  buckets.forEach((b, i) => {
    const x = P + i * (bw + gap);
    const y = Y(b.entries);
    const h = b.entries ? Math.max(2, (H - P) - y) : 0;
    const isPeak = b.start === peakStart;
    if (h > 0) add("rect", { x: x.toFixed(1), y: y.toFixed(1), width: bw.toFixed(1), height: h.toFixed(1), rx: "2", fill: "var(--accent)", "fill-opacity": isPeak ? "1" : ".38", class: isPeak ? "is-peak" : "" });
    const nearEnd = i <= 1 || i >= n - 2;
    if (n <= 8 || i === 0 || i === n - 1 || (isPeak && !nearEnd)) {
      const anchor = i === n - 1 && i !== 0 ? "end" : "middle";
      add("text", { x: (anchor === "end" ? x + bw : x + bw / 2).toFixed(1), y: H - 10, "font-size": 11, fill: "currentColor", "fill-opacity": ".65", "text-anchor": anchor }, clock(b.start));
    }
  });
  container.append(svg);
}
function renderPeak(arrivals) {
  const data = arrivals || {};
  const noEvent = evs.loaded && !evs.list.length;
  const mins = data.bucket_minutes || 15;
  $("peak-note").textContent = `Confirmed entries, every ${mins} minutes.`;
  const summary = $("peak-summary");
  summary.innerHTML = "";
  const windowText = !noEvent && data.peak ? `${clock(data.peak.start)}–${clock(data.peak.end)}` : "–";
  const exits = noEvent ? "–" : (!data.has_exit_camera && !(data.exits > 0) ? "no exit camera" : String(data.exits ?? 0));
  const rows = [
    ["Peak arrival window", windowText],
    ["Total unique guests", noEvent ? "–" : String(data.unique_guests ?? 0)],
    ["Total confirmed entries", noEvent ? "–" : String(data.entries ?? 0)],
    ["Confirmed exits", exits],
  ];
  for (const [k, v] of rows) {
    const item = el("div");
    item.append(el("span", "peak-k", k), el("b", "peak-v", v));
    summary.append(item);
  }
  $("peak-label").textContent = noEvent ? "" : peakSentence(data.peak);
  peakChart($("peak-chart"), noEvent ? { buckets: [] } : data);
}
function bars(container, obj, labels = {}) {
  container.innerHTML = "";
  const entries = Object.entries(obj); if (!entries.length) { container.append(el("p", "muted", "Nothing yet.")); return; }
  const max = Math.max(...entries.map(([, v]) => v));
  for (const [k, v] of entries.sort((a, b) => b[1] - a[1])) {
    const row = el("div", "bar-row"); const bar = el("div", "bar"); bar.style.width = `${(v / max) * 100}%`;
    const wrap = el("div"); wrap.append(bar);
    row.append(el("span", null, labels[k] || k), wrap, el("b", null, String(v))); container.append(row);
  }
}
async function loadAnalytics() {
  try {
    lineChart($("chart"), await api(q("/api/history")));
    const a = await api(q("/api/analytics"));
    const t = $("an-cams"); t.innerHTML = "";
    const head = el("tr"); for (const h of ["Camera", "Guests seen", "Entries", "Exits", "Tracks started", "Guest matches", "Uncertain"]) head.append(el("th", null, h));
    t.append(head);
    for (const c of a.cameras) {
      const r = el("tr");
      for (const v of [c.name, c.unique_guests, c.entries, c.exits, c.track_created, c.guest_matched, c.match_uncertain]) r.append(el("td", null, v ?? 0));
      t.append(r);
    }
    if (!a.cameras.length) { const r = el("tr"); const td = el("td", "muted", "No camera data yet."); td.colSpan = 7; r.append(td); t.append(r); }
    bars($("an-zones"), a.zones);
    bars($("an-types"), a.events_by_type, EVENT_LABELS);
    renderPeak(a.arrivals);
  } catch (e) {
    $("chart").textContent = e.message;
    $("peak-chart").textContent = e.message;
  }
}
$("an-refresh").onclick = loadAnalytics;
onShow.analytics = loadAnalytics;

/* ------------------------------------------------------------------- settings */
const SETTING_LABELS = {
  event_name: "Event name", event_slug: "Event ID shown", device: "Graphics card (DEVICE)", yolo_model: "Person detector (YOLO_MODEL)",
  yolo_confidence: "Detection confidence (YOLO_CONFIDENCE)", detection_fps: "AI frames per second per camera (DETECTION_FPS)",
  stream_fps: "Live video FPS when AI is off (STREAM_FPS)", reid_matcher: "Person matching (no face recognition)",
  reid_match_threshold: "Same guest at similarity ≥ (REID_MATCH_THRESHOLD)", reid_new_threshold: "New guest below similarity (REID_NEW_THRESHOLD)",
  min_track_frames: "Frames before a person can be confirmed (MIN_TRACK_FRAMES)", min_track_seconds: "Seconds before a person can be confirmed (MIN_TRACK_SECONDS)",
  crossing_debounce_seconds: "Repeat crossings ignored within (s)", retention_days: "Keep photos for (days)", people_folder: "People folders",
  cameras_file: "Camera settings file", dashboard_user: "Dashboard user", redis: "Redis in use",
  events_folder: "Events folder (one folder per event)", transition_seconds: "Camera-to-camera walk time allowed (TRANSITION_SECONDS)",
};
onShow.settings = async () => {
  try {
    const s = await api("/api/settings"); const t = $("settings-table"); t.innerHTML = "";
    for (const [k, v] of Object.entries(s)) { const r = el("tr"); r.append(el("td", null, SETTING_LABELS[k] || k), el("td", null, String(v))); t.append(r); }
  } catch (e) { $("settings-table").textContent = e.message; }
};

/* ---------------------------------------------------------------------- start */
document.getElementById('js-warning')?.remove();
onShow.event = async () => { pollLive(); loadZones(); if (!cam.loadedOnce) await loadCameras(); renderEventStatus(); renderEventActivity(); };
(async () => {
  await loadEvents();
  if (!EVENT && evs.current) EVENT = evs.current.slug;  // keep showing this event even if another starts
  if (evs.loaded && !evs.list.length && !location.hash) history.replaceState(null, "", "#events");
  pollLive(); connectLive(); loadZones(); setInterval(loadZones, 30000);
  setInterval(loadEvents, 10000);
  connectCameras();  // processor status in the sidebar, live activity everywhere
  route();
  if (!cam.loadedOnce) loadCameras();
})();
