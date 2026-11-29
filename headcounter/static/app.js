/* Headcounter dashboard. Plain JavaScript, no build step.
 *
 * Pages: Dashboard, Cameras, Guest Directory, Detection Logs, Analytics, Settings.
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
// Optional ?event=<slug> shows another event (e.g. a replay test).
const EVENT = new URLSearchParams(location.search).get("event");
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

/* ------------------------------------------------------------------ routing */
const pages = ["event", "people", "cameras", "logs", "analytics", "settings"];
const onShow = {};
function route() {
  let [page, ...rest] = location.hash.slice(1).split("/");
  if (page === "dashboard" || !pages.includes(page)) page = "event";
  for (const p of pages) $(`page-${p}`).hidden = p !== page;
  for (const a of document.querySelectorAll("#nav a")) a.classList.toggle("active", a.dataset.page === page);
  if (onShow[page]) onShow[page](rest.join("/"));
}
window.addEventListener("hashchange", route);

/* ------------------------------------------------------------ current event */
const STATUS_TEXT = { inside: "Inside", exited: "Exited", unknown: "Unknown" };
let lastSnap = {};
function renderDashboard(s) {
  lastSnap = { ...lastSnap, ...s };
  s = lastSnap;
  $("event").textContent = s.event_name || s.event || "Current event";
  $("unique").textContent = s.unique_guests ?? "–"; $("inside").textContent = s.inside ?? "–";
  $("in").textContent = s.total_in ?? "–"; $("out").textContent = s.total_out ?? "–";
  $("detections").textContent = s.total_detections ?? "–";
  const pending = s.pending_review ?? 0;
  $("pending").textContent = pending;
  $("pending").closest(".review-card").classList.toggle("has-items", pending > 0);
  $("review-btn").textContent = `Needs review (${pending})`;
  $("review-btn").classList.toggle("warn", pending > 0);
  $("updated").textContent = s.updated_at ? "Updated " + fmtTime(s.updated_at) : "";
  if (s.cameras) {
    const cams = $("cams"); cams.innerHTML = "";
    for (const [id, c] of Object.entries(s.cameras)) {
      const p = el("span", "pill");
      const live = cam.live[id] || {};
      const on = live.status ? live.status === "ONLINE" : c.connected;
      p.append(el("span", `dot ${on === false ? "off" : on ? "on" : ""}`), `${c.name || id} · ${c.role === "gate" ? "entrance" : "inside"}`);
      cams.append(p);
    }
    if (!Object.keys(s.cameras).length) cams.append(el("span", "muted", "No cameras yet"));
  }
  renderEventStatus();
}
function renderEventStatus() {
  const total = cam.configs.filter((c) => c.enabled).length || Object.keys(cam.live).length;
  const online = Object.values(cam.live).filter((c) => c.status === "ONLINE").length;
  $("cams-connected").textContent = total ? `${online} / ${total}` : "0";
  const st = $("event-status");
  let text, cls;
  if (!cam.processorOnline) { text = "Camera processor not running"; cls = "off"; }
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
  if (/^[0-9]{6,9}$/.test(sub)) return showPerson(sub);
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
    box.append(el("h2", null, $("people-search").value ? "No person with that ID" : "No confirmed people yet"));
    box.append(el("p", null, "A folder appears here when a camera has seen a person clearly enough to confirm them as a new guest. Brief or uncertain detections are not given a folder."));
    root.append(box); return;
  }
  if (people.view === "list") {
    const t = el("table", "log-table people-table");
    const h = el("tr"); for (const x of ["", "Person ID", "First detected", "Last detected", "Status", "Entries", "Photos"]) h.append(el("th", null, x));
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
    if (p.thumbnail) { const i = el("img"); i.src = p.thumbnail; i.alt = `Person ${p.person_id}`; i.loading = "lazy"; thumb.append(i); }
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
    ["Person ID", p.person_id], ["First detected", fmtDateTime(p.first_seen)], ["Last detected", fmtDateTime(p.last_seen)],
    ["Cameras", (p.cameras || []).map(camName).join(", ") || "–"], ["Status", null],
    ["Confirmed entries / exits", `${p.entries} / ${p.exits}`], ["Folder", p.folder],
  ];
  for (const [k, val] of rows) {
    const r = el("tr"); r.append(el("td", null, k));
    if (k === "Status") r.append(statusCell(p.status)); else r.append(el("td", k === "Person ID" || k === "Folder" ? "mono" : null, val));
    kv.append(r);
  }
  const actions = el("div", "person-actions");
  const back = el("a", "btn", "← People"); back.href = "#people";
  const mergeBtn = el("button", "btn", "Same person as…"); mergeBtn.type = "button";
  mergeBtn.onclick = async () => {
    const other = prompt(`Person ${pid} is the same guest as which person ID? Their folders will be combined (the lower number is kept).`);
    if (!other) return;
    try { const r = await api(q(`/api/people/${pid}/merge`), { method: "POST", body: JSON.stringify({ into: other }) }); location.hash = `people/${r.kept}`; }
    catch (e) { alert(e.message); }
  };
  const del = el("button", "btn danger", "Delete person"); del.type = "button"; let armed = false;
  del.onclick = async () => {
    if (!armed) { armed = true; del.textContent = "Click again: not a real guest, delete"; return; }
    try { await api(q(`/api/people/${pid}`), { method: "DELETE" }); location.hash = "people"; } catch (e) { alert(e.message); }
  };
  actions.append(back, el("span", "spacer"), mergeBtn, del);
  head.append(actions, kv);
  v.append(head);
  v.append(el("h2", null, `Photos (${p.photos.length})`));
  const gal = el("div", "gallery");
  if (!p.photos.length) gal.append(el("p", "muted", "No clear photo of this person yet. One is saved per camera when the person is seen alone and large enough."));
  for (const ph of p.photos) {
    const fig = el("figure", "shot");
    const a = el("a"); a.href = ph.url; a.target = "_blank"; a.rel = "noopener";
    const img = el("img"); img.src = ph.url; img.alt = `${p.person_id} on ${camName(ph.camera)}`; img.loading = "lazy"; a.append(img);
    const cap = el("figcaption");
    cap.append(el("b", null, camName(ph.camera)), el("span", "muted", ph.file));
    const rm = el("button", "link-btn", "Remove photo"); rm.type = "button"; let rmArmed = false;
    rm.onclick = async () => {
      if (!rmArmed) { rmArmed = true; rm.textContent = "Click again to remove"; return; }
      try { await api(q(`/api/people/${pid}/files/${encodeURIComponent(ph.file)}`), { method: "DELETE" }); showPerson(pid); } catch (e) { alert(e.message); }
    };
    cap.append(rm); fig.append(a, cap); gal.append(fig);
  }
  v.append(gal);
  v.append(el("h2", null, "Files in this folder"));
  const ft = el("table", "log-table files");
  const fh = el("tr"); for (const x of ["Name", "Size", "Modified"]) fh.append(el("th", null, x)); ft.append(fh);
  for (const f of p.files) {
    const r = el("tr"); const td = el("td", "mono"); const a = el("a", null, f.name); a.href = f.url; a.target = "_blank"; a.rel = "noopener"; td.append(a);
    r.append(td, el("td", null, `${Math.max(1, Math.round(f.size / 1024))} KB`), el("td", null, fmtDateTime(f.modified))); ft.append(r);
  }
  const fw = el("div", "card table-wrap"); fw.append(ft); v.append(fw);
}

async function showReview() {
  crumbs([["People", "#people"], ["Needs review", null]]); showPeoplePart("review-view");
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
    const right = el("figure"); right.append(it.candidate_photo ? Object.assign(el("img"), { src: it.candidate_photo, alt: `Person ${it.candidate}` }) : el("div", "nophoto muted", "No photo"), el("figcaption", null, `Closest guest: ${it.candidate || "–"}${it.similarity != null ? ` (similarity ${it.similarity.toFixed(2)})` : ""}`));
    pics.append(left, el("div", "vs", "?"), right);
    const btns = el("div", "review-actions");
    const act = async (body) => {
      btns.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      try { await api(q(`/api/review/${it.id}`), { method: "POST", body: JSON.stringify(body) }); card.remove(); renderDashboard({ pending_review: Math.max(0, (lastSnap.pending_review || 1) - 1) }); }
      catch (e) { alert(e.message); btns.querySelectorAll("button").forEach((b) => { b.disabled = false; }); }
    };
    if (it.candidate) { const same = el("button", "btn primary", `Same person as ${it.candidate}`); same.type = "button"; same.onclick = () => act({ action: "same", person_id: it.candidate }); btns.append(same); }
    const other = el("button", "btn", "Same as another ID…"); other.type = "button";
    other.onclick = () => { const id = prompt("Same guest as which person ID?"); if (id) act({ action: "same", person_id: id }); };
    const nw = el("button", "btn", "New person"); nw.type = "button"; nw.onclick = () => act({ action: "new" });
    const dis = el("button", "btn", "Not a person / ignore"); dis.type = "button"; dis.onclick = () => act({ action: "dismiss" });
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
  ws: null,
};
const EVENT_LABELS = {
  track_created: "New track", track_updated: "Track updated", track_lost: "Left view",
  guest_new: "New guest confirmed", guest_matched: "Guest recognised", guest_merged: "Guests merged",
  match_uncertain: "Uncertain match", review_queued: "Sent for review", zone_entered: "Zone", line_crossed: "Line crossed (raw)",
  entry_confirmed: "Entry confirmed", exit_confirmed: "Exit confirmed", crossing_ignored: "Repeat crossing ignored",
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

async function loadCameras() {
  try {
    const d = await api("/api/cameras");
    cam.configs = d.cameras;
    setProcessor(d.processor_online || cam.processorOnline);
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
      "Click “+ Add camera” at the top right.",
      "Give it a name (e.g. Main entrance) and paste the camera's RTSP link, e.g. rtsp://user:password@192.168.1.64:554/Streaming/Channels/102 (Hikvision sub-stream) or rtsp://user:password@192.168.1.108:554/cam/realmonitor?channel=1&subtype=1 (Dahua).",
      "Click “Test connection”. You should see a picture from the camera.",
      "Choose “Entrance” as the role for the door camera, draw the entry line, and save.",
      "The camera appears here within a few seconds, with live AI boxes once the camera processor is running (hc start).",
    ]) ol.append(el("li", null, step));
    box.append(ol);
    const b = el("button", "btn primary", "+ Add camera"); b.type = "button"; b.onclick = () => openCameraDialog(null);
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
    t.msg.textContent = cam.processorOnline ? "Reconnecting to video…" : "Camera processor is not running. Start it with: hc start";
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
  if (!c.enabled) { t.msg.hidden = false; t.msg.textContent = "Camera processing is switched off (Edit to turn it on)."; t.img.removeAttribute("src"); return; }
  if (t.tile.hidden) return;
  t.streaming = true; t.loaded = false; t.startedAt = Date.now();
  t.img.src = `/api/cameras/${encodeURIComponent(id)}/stream?t=${Date.now()}`;
}
function stopStreams() { for (const t of Object.values(cam.tiles)) { t.img.removeAttribute("src"); t.streaming = false; clearTimeout(t.retry); } }

function updateTile(id) {
  const t = cam.tiles[id]; if (!t) return;
  const live = cam.live[id] || {};
  const status = t.cfg.enabled ? (live.status || (cam.processorOnline ? "CONNECTING" : "OFFLINE")) : "DISABLED";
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
    t.msg.textContent = !cam.processorOnline ? "Camera processor is not running. Start it with: hc start"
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
  if (!meta || !$("show-boxes").checked || !t.streaming) return;
  if (Date.now() / 1000 - meta.rx > 2.5) return;  // stale: no fresh boxes (camera stalled)
  // Where the picture is drawn inside the panel (object-fit: contain).
  const iw = meta.width, ih = meta.height;
  const scale = Math.min(box.width / iw, box.height / ih);
  const dw = iw * scale, dh = ih * scale, ox = (box.width - dw) / 2, oy = (box.height - dh) / 2;
  ctx.scale(dpr, dpr);
  ctx.font = "600 12px ui-monospace, Consolas, monospace"; ctx.textBaseline = "top";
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
      cam.live = m.cameras || {}; cam.dets = m.detections || {};
      for (const d of Object.values(cam.dets)) d.rx = Date.now() / 1000;
      cam.events = []; $("activity-list").innerHTML = ""; $("event-activity").innerHTML = "";
      for (const ev of m.events || []) addActivity(ev);
      Object.keys(cam.tiles).forEach((id) => { updateTile(id); if (cam.processorOnline && !cam.tiles[id].streaming) startStream(id); });
    } else if (m.type === "update") {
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
const editor = { camId: null, zones: {}, line: null, in_side: "right", mode: null, points: [], deleteArmed: false };

function openCameraDialog(id) {
  const c = id ? cam.configs.find((x) => x.id === id) : null;
  editor.camId = id; editor.zones = c ? JSON.parse(JSON.stringify(c.zones || {})) : {};
  editor.line = c && c.line ? c.line : null; editor.in_side = c ? c.in_side : "right";
  editor.mode = null; editor.points = []; editor.deleteArmed = false;
  $("cam-dialog-title").textContent = c ? `Edit camera: ${c.name || c.id}` : "Add camera";
  form.name.value = c ? c.name : ""; form.location.value = c ? c.location : "";
  form.source.value = c ? c.source : ""; form.role.value = c ? c.role : "roaming";
  form.detection_fps.value = c && c.detection_fps ? c.detection_fps : "";
  form.enabled.checked = c ? c.enabled : true; form.detection.checked = c ? c.detection : true;
  $("delete-camera").hidden = !c; $("delete-camera").textContent = "Remove camera";
  $("test-result").textContent = ""; $("form-error").textContent = "";
  $("zone-img").removeAttribute("src");
  $("draw-help").textContent = "Test the connection or open an existing camera to draw zones on its picture.";
  setDrawMode(null); renderZoneList();
  dlg.showModal();
  if (c) {
    $("zone-img").src = `/api/cameras/${encodeURIComponent(c.id)}/snapshot?t=${Date.now()}`;
    $("draw-help").textContent = "Loading a picture from the camera…";
  }
  setTimeout(drawZones, 50);
}
$("add-camera").onclick = () => openCameraDialog(null);
$("cancel-camera").onclick = () => dlg.close();
$("zone-img").onload = () => { $("draw-help").textContent = "Draw zones (e.g. buffet) or the entry line on the picture."; drawZones(); };
$("zone-img").onerror = () => { if ($("zone-img").getAttribute("src")) $("draw-help").textContent = "No picture from this camera right now. Test the connection to load one."; };

$("test-btn").onclick = async () => {
  const btn = $("test-btn"); btn.disabled = true;
  $("test-result").textContent = "Connecting… (up to 15 seconds)";
  try {
    const r = await api("/api/cameras/test", { method: "POST", body: JSON.stringify({ source: form.source.value, camera_id: editor.camId }) });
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
  if (mode === "line") $("draw-help").textContent = "Click two points across the doorway, then click once on the INSIDE (venue) side.";
  drawZones();
}
$("draw-zone").onclick = () => setDrawMode(editor.mode === "zone" ? null : "zone");
$("draw-line").onclick = () => setDrawMode(editor.mode === "line" ? null : "line");
$("finish-zone").onclick = () => {
  if (editor.points.length < 3) { $("draw-help").textContent = "A zone needs at least 3 corners."; return; }
  let name = (prompt("Zone name (e.g. buffet, stage, entrance)") || "").trim();
  if (!name) return;
  editor.zones[name] = editor.points.map((p) => [round4(p[0]), round4(p[1])]);
  setDrawMode(null); renderZoneList();
};
const round4 = (v) => Math.round(Math.min(1, Math.max(0, v)) * 10000) / 10000;

function imageRect(canvasBox, img) {
  const iw = img.naturalWidth || 16, ih = img.naturalHeight || 9;
  const s = Math.min(canvasBox.width / iw, canvasBox.height / ih);
  return { x: (canvasBox.width - iw * s) / 2, y: (canvasBox.height - ih * s) / 2, w: iw * s, h: ih * s };
}
$("zone-canvas").addEventListener("click", (e) => {
  if (!editor.mode || !$("zone-img").naturalWidth) return;
  const box = e.target.getBoundingClientRect(); const r = imageRect(box, $("zone-img"));
  const p = [(e.clientX - box.left - r.x) / r.w, (e.clientY - box.top - r.y) / r.h];
  if (p[0] < 0 || p[0] > 1 || p[1] < 0 || p[1] > 1) return;
  editor.points.push(p);
  if (editor.mode === "line" && editor.points.length === 3) {
    const [a, b, inside] = editor.points;
    const cross = (b[0] - a[0]) * (inside[1] - a[1]) - (b[1] - a[1]) * (inside[0] - a[0]);
    editor.line = [[round4(a[0]), round4(a[1])], [round4(b[0]), round4(b[1])]];
    editor.in_side = cross > 0 ? "right" : "left";
    form.role.value = "gate";
    setDrawMode(null); renderZoneList();
    $("draw-help").textContent = "Entry line set. People crossing towards the green side count as entering.";
  }
  drawZones();
});
function drawZones() {
  const cv = $("zone-canvas"); const box = cv.getBoundingClientRect(); if (!box.width) return;
  cv.width = box.width * devicePixelRatio; cv.height = box.height * devicePixelRatio;
  const ctx = cv.getContext("2d"); ctx.scale(devicePixelRatio, devicePixelRatio);
  const r = imageRect(box, $("zone-img"));
  const P = (p) => [r.x + p[0] * r.w, r.y + p[1] * r.h];
  ctx.font = "600 13px system-ui"; ctx.lineWidth = 2;
  for (const [name, poly] of Object.entries(editor.zones)) {
    ctx.beginPath(); poly.forEach((p, i) => (i ? ctx.lineTo(...P(p)) : ctx.moveTo(...P(p)))); ctx.closePath();
    ctx.fillStyle = "rgba(20,184,166,.18)"; ctx.fill(); ctx.strokeStyle = "#14b8a6"; ctx.stroke();
    const [lx, ly] = P(poly[0]); ctx.fillStyle = "#14b8a6"; ctx.fillText(name, lx + 4, ly + 14);
  }
  if (editor.line) {
    const [a, b] = editor.line.map(P);
    ctx.strokeStyle = "#f5b041"; ctx.lineWidth = 3; ctx.beginPath(); ctx.moveTo(...a); ctx.lineTo(...b); ctx.stroke();
    // Mark the inside side.
    const mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2; const dx = b[0] - a[0], dy = b[1] - a[1];
    const len = Math.hypot(dx, dy) || 1; const sign = editor.in_side === "right" ? 1 : -1;
    const nx = (-dy / len) * sign * -1, ny = (dx / len) * sign;
    ctx.fillStyle = "#2ecc71"; ctx.fillText("INSIDE ▸", mx + nx * 24 - 28, my + ny * 24);
  }
  if (editor.points.length) {
    ctx.strokeStyle = "#fff"; ctx.fillStyle = "#fff"; ctx.lineWidth = 2; ctx.beginPath();
    editor.points.forEach((p, i) => { const [x, y] = P(p); if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y); });
    ctx.stroke();
    for (const p of editor.points) { const [x, y] = P(p); ctx.beginPath(); ctx.arc(x, y, 4, 0, 7); ctx.fill(); }
  }
}
function renderZoneList() {
  const ul = $("zone-list"); ul.innerHTML = "";
  for (const name of Object.keys(editor.zones)) {
    const li = el("li", null, `Zone: ${name}`); const x = el("button", null, "✕"); x.type = "button"; x.title = `Remove zone ${name}`;
    x.onclick = () => { delete editor.zones[name]; renderZoneList(); drawZones(); };
    li.append(x); ul.append(li);
  }
  if (editor.line) {
    const li = el("li", null, "Entry line"); const x = el("button", null, "✕"); x.type = "button"; x.title = "Remove entry line";
    x.onclick = () => { editor.line = null; form.role.value = "roaming"; renderZoneList(); drawZones(); };
    li.append(x); ul.append(li);
  }
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  $("form-error").textContent = "";
  const body = {
    name: form.name.value.trim(), location: form.location.value.trim(), source: form.source.value.trim(),
    role: form.role.value, enabled: form.enabled.checked, detection: form.detection.checked,
    detection_fps: form.detection_fps.value ? Number(form.detection_fps.value) : null,
    zones: editor.zones, line: form.role.value === "gate" ? editor.line : null, in_side: editor.in_side,
  };
  try {
    if (editor.camId) await api(`/api/cameras/${encodeURIComponent(editor.camId)}`, { method: "PUT", body: JSON.stringify(body) });
    else await api("/api/cameras", { method: "POST", body: JSON.stringify(body) });
    dlg.close(); await loadCameras();
  } catch (err) { $("form-error").textContent = err.message; }
});
$("delete-camera").onclick = async () => {
  if (!editor.deleteArmed) { editor.deleteArmed = true; $("delete-camera").textContent = "Click again to remove"; return; }
  try { await api(`/api/cameras/${encodeURIComponent(editor.camId)}`, { method: "DELETE" }); dlg.close(); await loadCameras(); }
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
  } catch (e) { $("chart").textContent = e.message; }
}
$("an-refresh").onclick = loadAnalytics;
onShow.analytics = loadAnalytics;

/* ------------------------------------------------------------------- settings */
const SETTING_LABELS = {
  event_name: "Event name", event_slug: "Event ID (EVENT_SLUG)", device: "Graphics card (DEVICE)", yolo_model: "Person detector (YOLO_MODEL)",
  yolo_confidence: "Detection confidence (YOLO_CONFIDENCE)", detection_fps: "AI frames per second per camera (DETECTION_FPS)",
  stream_fps: "Live video FPS when AI is off (STREAM_FPS)", reid_matcher: "Person matching (no face recognition)",
  reid_match_threshold: "Same guest at similarity ≥ (REID_MATCH_THRESHOLD)", reid_new_threshold: "New guest below similarity (REID_NEW_THRESHOLD)",
  min_track_frames: "Frames before a person can be confirmed (MIN_TRACK_FRAMES)", min_track_seconds: "Seconds before a person can be confirmed (MIN_TRACK_SECONDS)",
  crossing_debounce_seconds: "Repeat crossings ignored within (s)", retention_days: "Keep photos for (days)", people_folder: "People folders",
  cameras_file: "Camera settings file", dashboard_user: "Dashboard user", redis: "Redis in use",
};
onShow.settings = async () => {
  try {
    const s = await api("/api/settings"); const t = $("settings-table"); t.innerHTML = "";
    for (const [k, v] of Object.entries(s)) { const r = el("tr"); r.append(el("td", null, SETTING_LABELS[k] || k), el("td", null, String(v))); t.append(r); }
  } catch (e) { $("settings-table").textContent = e.message; }
};

/* ---------------------------------------------------------------------- start */
document.getElementById('js-warning')?.remove();
pollLive(); connectLive(); loadZones(); setInterval(loadZones, 30000);
onShow.event = async () => { pollLive(); loadZones(); if (!cam.configs.length) await loadCameras(); renderEventStatus(); renderEventActivity(); };
connectCameras();  // processor status in the sidebar, live activity everywhere
route();
