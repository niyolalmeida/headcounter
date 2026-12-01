"""Cross-camera re-identification test: one person walks ENTRY -> HALL ->
BUFFET -> EXIT (any number of monitoring cameras in between) and the test
checks, step by step, that the app keeps him as ONE guest, saves his new
photos from every camera in his existing People folder, counts one entry and
one exit, and creates no other guest.

It runs the real camera processor (YOLO person detection, tracking, OSNet or
the colour fallback, colour correction, photo keeping) on:

* the live cameras of an event (``--event``; default: the running event, else
  the newest event with cameras), one camera at a time, in walking order. The
  person walks when the step starts; each step ends as soon as it is complete
  (or after ``--step-seconds``). ``--record`` also saves what each camera saw,
  so the same walk can be replayed later with ``--videos``.
* recorded clips (``--videos entry=a.mp4 hall=b.mp4 buffet=c.mp4 exit=d.mp4``),
  one after the other with ``--gap`` seconds of walking time in between.

Results go to a NEW test event (``Re-ID test <date>``) so a real event's
counts are never touched; ``--no-db`` keeps everything in memory and on disk
only. A report (report.txt, report.json, report.html with the photos) is
written to ``data/reid_tests/<time>/``.

No face recognition: body appearance only, like the app itself.
"""

from __future__ import annotations

import argparse
import dataclasses
import html
import json
import logging
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

from .camera_manager import mask_source, redact
from .config import CameraConfig, Settings, load_env_file
from .events import LiveHub
from .pipeline import DryRunStore, Processor, describe_decision
from .storage import EventStorage, events_root

log = logging.getLogger("headcounter.reid_test")

DEFAULT_LINE = [[0.0, 0.55], [1.0, 0.55]]  # recorded clips: a level line a little below the middle
MONITOR_SECONDS = 10.0                      # hall / buffet: keep watching this long after he is recognised


# -- recording of what the app stores ---------------------------------------------------
class RecordingStore:
    """Wraps the real store and notes every guest, photo, appearance vector,
    crossing and match decision that the processor writes, with the camera."""

    def __init__(self, inner):
        self._inner = inner
        self.persons: list[dict] = []
        self.photos: list[dict] = []
        self.embeddings: list[dict] = []
        self.crossings: list[dict] = []
        self.matches: list[dict] = []

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def create_person(self, camera_id, seen_at):
        pid = self._inner.create_person(camera_id, seen_at)
        self.persons.append({"person_id": pid, "camera": camera_id, "at": seen_at})
        return pid

    def add_embedding(self, person_id, kind, vector, camera_id):
        self._inner.add_embedding(person_id, kind, vector, camera_id)
        self.embeddings.append({"person_id": person_id, "camera": camera_id, "kind": kind, "size": int(len(vector))})

    def upsert_photo(self, person_id, camera_id, path, score=None, width=None, height=None, slot=1):
        self._inner.upsert_photo(person_id, camera_id, path, score, width, height, slot)
        self.photos.append({"person_id": person_id, "camera": camera_id, "path": str(path), "slot": slot,
                            "score": None if score is None else round(float(score), 3), "width": width, "height": height})

    def add_crossing(self, camera_id, person_id, direction, at, status="confirmed", track_ref=None, dedupe_key=None):
        r = self._inner.add_crossing(camera_id, person_id, direction, at, status, track_ref, dedupe_key=dedupe_key)
        self.crossings.append({"camera": camera_id, "person_id": person_id, "direction": direction, "status": status, "at": at})
        return r

    def add_identity_match(self, *a, **kw):
        return self._inner.add_identity_match(*a, **kw)


# -- steps ----------------------------------------------------------------------------
@dataclasses.dataclass
class Step:
    cam: CameraConfig
    started: float = 0.0
    ended: float = 0.0
    frames: int = 0
    timed_out: bool = False
    clip: str | None = None

    @property
    def label(self) -> str:
        return self.cam.name or self.cam.id


def order_cameras(cams: list[CameraConfig], names: list[str] | None) -> list[CameraConfig]:
    """Walking order: as given by --steps, else ENTRY, monitoring (as listed
    on the Cameras page), EXIT."""
    cams = [c for c in cams if c.enabled and c.detection]
    if names:
        out = []
        for n in names:
            key = n.strip().lower()
            match = [c for c in cams if key in (c.id.lower(), (c.name or "").lower())]
            if not match:
                raise SystemExit(f"no camera called '{n}'. Cameras: {', '.join(c.name or c.id for c in cams)}")
            out.append(match[0])
        return out
    rank = {"entry": 0, "monitoring": 1, "exit": 2}
    return sorted(cams, key=lambda c: rank.get(c.role, 1))


def video_cameras(specs: list[str], lines: dict[str, list]) -> list[tuple[CameraConfig, str]]:
    out = []
    for spec in specs:
        if "=" not in spec:
            raise SystemExit(f"--videos wants NAME=FILE, got '{spec}'")
        name, path = spec.split("=", 1)
        if not Path(path).is_file():
            raise SystemExit(f"video not found: {path}")
        key = name.strip().lower()
        role = "entry" if key.startswith("entr") else "exit" if key.startswith("exit") else "monitoring"
        line, side = lines.get(key, (DEFAULT_LINE, "right")) if role != "monitoring" else (None, "right")
        out.append((CameraConfig(id=key, name=name.strip().upper(), source=path, role=role, line=line, in_side=side,
                                 realtime=False), path))
    return out


def parse_lines(values: list[str] | None) -> dict[str, tuple[list, str]]:
    """--line entry=0,0.55,1,0.55,right"""
    out = {}
    for v in values or []:
        name, rest = v.split("=", 1)
        parts = rest.split(",")
        nums = [float(x) for x in parts[:4]]
        side = parts[4].strip() if len(parts) > 4 else "right"
        out[name.strip().lower()] = ([[nums[0], nums[1]], [nums[2], nums[3]]], side)
    return out


def instruction(cam: CameraConfig) -> str:
    if cam.role == "entry":
        return "walk IN through the door, across the line, towards the inside of the venue"
    if cam.role == "exit":
        return "walk OUT through the exit door, across the line, towards the outside"
    return f"walk into view and stay about {int(MONITOR_SECONDS) + 5} seconds, moving around and turning"


# -- running ------------------------------------------------------------------------------
class ReidTest:
    def __init__(self, settings: Settings, steps: list[Step], store, storage: EventStorage, tracker, outfit,
                 event_slug: str, mode: str):
        self.s, self.steps, self.storage = settings, steps, storage
        self.store = RecordingStore(store)
        self.hub = LiveHub(max_events=5000)
        self.tracker, self.outfit = tracker, outfit
        self.event_slug, self.mode = event_slug, mode
        # The processor never sees camera passwords (they'd be copied into the test event).
        cams = [dataclasses.replace(st.cam, source=mask_source(st.cam.source)) for st in steps]
        self.proc = Processor(settings, cams, self.store, tracker, outfit, hub=self.hub, storage=storage)
        self.guest: str | None = None

    # One step is complete when the test guest was recognised on this camera
    # (and, for ENTRY/EXIT, his crossing was counted; for monitoring cameras,
    # after a few more seconds of photos).
    def _step_done(self, st: Step, now: float) -> bool:
        cid = st.cam.id
        ev = [e for e in self.hub.events if e["camera_id"] == cid and e["at"] >= st.started]
        seen = [e for e in ev if e["type"] in ("guest_new", "guest_matched")]
        if not seen:
            return False
        if st.cam.role == "entry":
            return any(e["type"] == "entry_confirmed" for e in ev)
        if st.cam.role == "exit":
            return any(e["type"] == "exit_confirmed" for e in ev)
        return now - seen[0]["at"] >= MONITOR_SECONDS

    def _process(self, cid: str, image, now: float) -> None:
        dets = self.tracker.detect_batch([cid], [image])[0]
        self.proc.process(cid, image, dets, now)
        self.proc.maybe_checkpoint(now)

    def _say_new_events(self, seen: int) -> int:
        events = list(self.hub.events)
        for e in events[seen:]:
            if e["type"] in ("guest_new", "guest_matched", "match_uncertain", "entry_confirmed", "exit_confirmed",
                             "crossing_ignored", "crossing_unresolved", "review_queued"):
                print(f"    {e['camera_name']}: {e['message']}", flush=True)
        return len(events)

    def run_live(self, step_seconds: float, record_dir: Path | None, countdown: float) -> None:
        from .ingest import CameraStream

        seen = 0
        for i, st in enumerate(self.steps, 1):
            print(f"\n\aSTEP {i}/{len(self.steps)}  {st.cam.role.upper()} camera '{st.label}'", flush=True)
            print(f"  -> The test person should now {instruction(st.cam)}.", flush=True)
            stream = CameraStream(st.cam).start()
            writer = None
            try:
                t_open = time.time()
                while stream.latest() is None:
                    if time.time() - t_open > 20:
                        raise SystemExit(f"camera '{st.label}' sent no picture in 20 s: {redact(stream.last_error or '')}")
                    time.sleep(0.1)
                if countdown:
                    time.sleep(countdown)
                st.started = time.time()
                fps = st.cam.detection_fps or self.s.detection_fps
                last = 0.0
                done_at = None
                while True:
                    now = time.time()
                    if now - st.started > step_seconds:
                        st.timed_out = True
                        print(f"  !! step not complete after {int(step_seconds)} s, moving on", flush=True)
                        break
                    if now - last < 1.0 / fps:
                        time.sleep(0.005)
                        continue
                    f = stream.latest()
                    if f is None:
                        continue
                    last = now
                    if record_dir is not None:
                        writer = writer or _video_writer(record_dir / f"{i}_{st.cam.id}.mp4", f.image, fps)
                        writer.write(f.image)
                    self._process(st.cam.id, f.image, now)
                    st.frames += 1
                    seen = self._say_new_events(seen)
                    if done_at is None and self._step_done(st, now):
                        done_at = now
                        print("  OK step complete", flush=True)
                    if done_at is not None and now - done_at >= 2.0:
                        break
            finally:
                stream.stop()
                if writer is not None:
                    writer.release()
                    st.clip = str(record_dir / f"{i}_{st.cam.id}.mp4")
            st.ended = time.time()
        self.proc.maybe_checkpoint(time.time(), force=True)
        self._say_new_events(seen)

    def run_videos(self, clips: list[str], gap: float) -> None:
        import cv2

        t = time.time()
        seen = 0
        for i, (st, path) in enumerate(zip(self.steps, clips), 1):
            print(f"\nSTEP {i}/{len(self.steps)}  {st.cam.role.upper()} camera '{st.label}'  ({Path(path).name})", flush=True)
            cap = cv2.VideoCapture(path)
            fps = cap.get(cv2.CAP_PROP_FPS) or 15.0
            every = max(1, round(fps / (st.cam.detection_fps or self.s.detection_fps)))
            st.started, st.clip = t, path
            idx = 0
            while True:
                ok, img = cap.read()
                if not ok:
                    break
                if idx % every == 0:
                    self._process(st.cam.id, img, t + idx / fps)
                    st.frames += 1
                    seen = self._say_new_events(seen)
                idx += 1
            cap.release()
            st.ended = t + idx / fps
            t = st.ended + gap  # walking to the next camera
        self.proc.maybe_checkpoint(t, force=True)
        self._say_new_events(seen)


def _video_writer(path: Path, image, fps: float):
    import cv2

    path.parent.mkdir(parents=True, exist_ok=True)
    h, w = image.shape[:2]
    return cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), max(1.0, float(fps)), (w, h))


# -- checking ----------------------------------------------------------------------------
def evaluate(t: ReidTest, db=None, event_id=None) -> dict:
    """Step-by-step PASS/FAIL against what the app actually stored."""
    rec, steps = t.store, t.steps
    events = list(t.hub.events)
    first = steps[0]
    created = rec.persons
    guest = created[0]["person_id"] if created else None
    folder = t.storage.person_dir(guest) if guest else None
    out_steps = []

    def check(rows, ok, what, detail=""):
        rows.append({"ok": bool(ok), "check": what, "detail": detail})

    for i, st in enumerate(steps, 1):
        cid = st.cam.id
        ev = [e for e in events if e["camera_id"] == cid]
        decisions = [e for e in ev if e["type"] in ("guest_new", "guest_matched", "match_uncertain")]
        rows: list[dict] = []
        new_here = [p for p in created if p["camera"] == cid]
        photos_here = [p for p in rec.photos if p["camera"] == cid and p["person_id"] == guest]
        files_here = sorted({Path(p["path"]).name for p in photos_here if Path(p["path"]).is_file()})
        emb_here = [e for e in rec.embeddings if e["camera"] == cid and e["person_id"] == guest]
        check(rows, any(e["type"] == "track_created" for e in ev), "person detected and tracked",
              f"{sum(1 for e in ev if e['type'] == 'track_created')} track(s), {st.frames} frames analysed")
        if st is first:
            check(rows, len(new_here) == 1 and guest is not None, "one new Global Guest ID created",
                  ", ".join(p["person_id"] for p in new_here) or "none")
        else:
            m = [e for e in decisions if e["type"] == "guest_matched" and e["person_id"] == guest]
            info = m[0]["extra"] if m else {}
            detail = (f"{guest}, similarity {info.get('similarity')}, method {info.get('method')}"
                      + (f", next closest {info.get('second_similarity')}" if info.get("second_similarity") is not None else "")
                      if m else "; ".join(e["message"] for e in decisions) or "not recognised")
            check(rows, bool(m), f"recognised as the same guest ({guest})", detail)
            check(rows, not new_here, "no new guest created", ", ".join(p["person_id"] for p in new_here) or "none")
        if st.cam.role in ("entry", "exit"):
            want = "in" if st.cam.role == "entry" else "out"
            cr = [c for c in rec.crossings if c["camera"] == cid and c["person_id"] == guest and c["direction"] == want]
            check(rows, any(c["status"] == "confirmed" for c in cr),
                  f"{'ENTRY' if want == 'in' else 'EXIT'} line crossed in the {'entry' if want == 'in' else 'exit'} direction and counted",
                  ", ".join(c["status"] for c in cr) or "no crossing")
        check(rows, bool(files_here) and all(folder.resolve() in Path(p["path"]).resolve().parents for p in photos_here),
              "photo(s) saved in his People folder", ", ".join(files_here) or "no photo from this camera")
        # A view almost identical to one already stored is not stored again
        # (the gallery keeps distinct views), so later cameras may add none.
        sims = [d["extra"].get("similarity") or 0 for d in decisions if d["type"] == "guest_matched" and d["person_id"] == guest]
        duplicate = st is not first and bool(sims) and max(sims) >= t.proc.resolver.gallery.diversity
        check(rows, bool(emb_here) or duplicate, "appearance vector(s) saved for him from this camera",
              f"{len(emb_here)} vector(s)" + (f" ({emb_here[0]['kind']}, {emb_here[0]['size']} values)" if emb_here else "")
              + (" (this view is almost identical to one already stored)" if duplicate and not emb_here else ""))
        out_steps.append({"step": i, "camera": st.label, "camera_id": cid, "role": st.cam.role, "timed_out": st.timed_out,
                          "clip": st.clip, "checks": rows,
                          "decisions": [{"type": e["type"], "message": e["message"], "track_id": e["track_id"],
                                         "person_id": e["person_id"], "similarity": e["extra"].get("similarity"),
                                         "second": e["extra"].get("second_similarity"), "method": e["extra"].get("method"),
                                         "candidate": e["extra"].get("candidate"),
                                         "explain": describe_decision(cid, e["track_id"], e["extra"])
                                         if e["extra"].get("result") else e["message"]} for e in decisions],
                          "photos": photos_here, "ok": all(r["ok"] for r in rows)})

    snap = t.proc.snapshot()
    overall: list[dict] = []
    check(overall, len(created) == 1, "exactly one guest created in the whole test",
          ", ".join(p["person_id"] for p in created) or "none")
    folders = sorted(d.name for d in t.storage.people_dir.iterdir() if d.is_dir()) if t.storage.people_dir.exists() else []
    check(overall, folders == ([guest] if guest else []), "exactly one People folder", ", ".join(folders) or "none")
    cams_with_photo = sorted({p["camera"] for p in rec.photos if p["person_id"] == guest})
    check(overall, len(cams_with_photo) == len(steps), "his folder has photos from every camera",
          f"{len(cams_with_photo)} of {len(steps)}: {', '.join(cams_with_photo)}")
    check(overall, snap["pending_review"] == 0, "nothing sent to review", f"{snap['pending_review']} review item(s)")
    roles = {st.cam.role for st in steps}
    if "entry" in roles:
        check(overall, snap["total_in"] == 1, "entries counted: 1", str(snap["total_in"]))
    if "exit" in roles:
        check(overall, snap["total_out"] == 1, "exits counted: 1", str(snap["total_out"]))
    meta = folder / "metadata.json" if folder else None
    meta_doc = json.loads(meta.read_text()) if meta and meta.is_file() else None
    check(overall, bool(meta_doc) and meta_doc.get("person_id") == guest, "metadata.json written for him",
          f"status {meta_doc.get('status')}, entries {meta_doc.get('confirmed_entries')}, exits {meta_doc.get('confirmed_exits')}"
          if meta_doc else "missing")
    if db is not None and guest:
        n_emb = db.execute("SELECT count(*) FROM embeddings WHERE event_id = %s AND person_id = %s", (event_id, guest), fetch="one")[0]
        n_ph = db.execute("SELECT count(*) FROM photos WHERE event_id = %s AND person_id = %s", (event_id, guest), fetch="one")[0]
        n_p = db.execute("SELECT count(*) FROM persons WHERE event_id = %s AND merged_into IS NULL", (event_id,), fetch="one")[0]
        check(overall, n_p == 1 and n_emb > 0 and n_ph > 0, "saved in PostgreSQL",
              f"{n_p} guest(s), {n_emb} appearance vector(s), {n_ph} photo record(s)")
    return {
        "passed": all(s["ok"] for s in out_steps) and all(r["ok"] for r in overall),
        "guest": guest,
        "folder": str(folder) if folder else None,
        "matcher": getattr(t.outfit, "kind", "color"),
        "thresholds": {"same_guest": t.proc.resolver.match_threshold, "new_guest": t.proc.resolver.new_threshold,
                       "walking_time_floor": round(t.proc.resolver.transit_floor, 3)},
        "colour_correction": t.proc.colour.describe(),
        "counts": {k: snap[k] for k in ("unique_guests", "total_in", "total_out", "inside", "pending_review")},
        "steps": out_steps,
        "overall": overall,
        "event": t.event_slug,
        "mode": t.mode,
    }


# -- report ------------------------------------------------------------------------------
def text_report(r: dict) -> str:
    L = [f"CROSS-CAMERA RE-ID TEST: {'PASS' if r['passed'] else 'FAIL'}",
         f"when: {r['when']}   mode: {r['mode']}   test event: {r['event']}",
         f"matcher: {r['matcher']}   same guest >= {r['thresholds']['same_guest']}, new guest < "
         f"{r['thresholds']['new_guest']}, just-walked-from-another-camera >= {r['thresholds']['walking_time_floor']}",
         f"guest: {r['guest']}   folder: {r['folder']}", ""]
    for s in r["steps"]:
        L.append(f"STEP {s['step']} {s['role'].upper()} '{s['camera']}': {'PASS' if s['ok'] else 'FAIL'}"
                 + ("  (timed out)" if s["timed_out"] else ""))
        for c in s["checks"]:
            L.append(f"  [{'x' if c['ok'] else ' '}] {c['check']}: {c['detail']}")
        for d in s["decisions"]:
            L.append(f"      decision: {d.get('explain') or d['message']}")
        L.append("")
    L.append("WHOLE TEST:")
    for c in r["overall"]:
        L.append(f"  [{'x' if c['ok'] else ' '}] {c['check']}: {c['detail']}")
    cc = r.get("colour_correction") or {}
    if cc:
        L.append("")
        L.append("colour correction per camera: " + "; ".join(f"{k} wb {v['white_balance']} gamma {v['gamma']}" for k, v in cc.items()))
    return "\n".join(L) + "\n"


def html_report(r: dict, out: Path) -> str:
    def esc(x):
        return html.escape(str(x))

    parts = [f"""<!doctype html><html><head><meta charset="utf-8"><title>Re-ID test {esc(r['when'])}</title>
<style>body{{font:14px system-ui,sans-serif;margin:24px;max-width:1100px;background:#fff;color:#111}}
.pass{{color:#0a7a2f}}.fail{{color:#b3261e}}table{{border-collapse:collapse;width:100%;margin:6px 0 14px}}
td{{border-bottom:1px solid #ddd;padding:4px 6px;vertical-align:top}}.shots img{{height:180px;margin:4px;border:1px solid #ccc}}
h2{{margin-top:28px}}code{{background:#f3f3f3;padding:1px 4px}}</style></head><body>
<h1 class="{'pass' if r['passed'] else 'fail'}">Cross-camera Re-ID test: {'PASS' if r['passed'] else 'FAIL'}</h1>
<p>{esc(r['when'])} &middot; mode {esc(r['mode'])} &middot; test event <code>{esc(r['event'])}</code> &middot;
matcher <b>{esc(r['matcher'])}</b> (same guest &ge; {r['thresholds']['same_guest']}, new guest &lt; {r['thresholds']['new_guest']})</p>
<p>Guest <b>{esc(r['guest'])}</b>, folder <code>{esc(r['folder'])}</code></p>"""]
    for s in r["steps"]:
        parts.append(f"<h2 class=\"{'pass' if s['ok'] else 'fail'}\">Step {s['step']}: {esc(s['role'].upper())} camera "
                     f"&lsquo;{esc(s['camera'])}&rsquo; &mdash; {'PASS' if s['ok'] else 'FAIL'}</h2><table>")
        for c in s["checks"]:
            parts.append(f"<tr><td class=\"{'pass' if c['ok'] else 'fail'}\">{'&#10003;' if c['ok'] else '&#10007;'}</td>"
                         f"<td>{esc(c['check'])}</td><td>{esc(c['detail'])}</td></tr>")
        parts.append("</table><div class=shots>")
        for p in s["photos"]:
            src = Path(p["path"])
            if src.is_file():
                dest = out / "photos" / src.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
                parts.append(f"<img src=\"photos/{esc(src.name)}\" title=\"{esc(src.name)} quality {esc(p['score'])}\">")
        parts.append("</div>")
    parts.append("<h2>Whole test</h2><table>")
    for c in r["overall"]:
        parts.append(f"<tr><td class=\"{'pass' if c['ok'] else 'fail'}\">{'&#10003;' if c['ok'] else '&#10007;'}</td>"
                     f"<td>{esc(c['check'])}</td><td>{esc(c['detail'])}</td></tr>")
    parts.append("</table></body></html>")
    return "\n".join(parts)


def write_report(r: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(r, indent=2, default=str), encoding="utf-8")
    (out / "report.txt").write_text(text_report(r), encoding="utf-8")
    (out / "report.html").write_text(html_report(r, out), encoding="utf-8")


# -- command line ------------------------------------------------------------------------
def _pick_event(db, slug: str | None) -> str:
    from .event_registry import running_event

    if slug:
        return slug
    slug = running_event(db)
    if slug:
        return slug
    row = db.execute("""SELECT e.slug FROM events e WHERE EXISTS (SELECT 1 FROM cameras c WHERE c.event_id = e.id)
                        AND e.name NOT LIKE 'Re-ID test%%' ORDER BY e.created_at DESC LIMIT 1""", fetch="one")
    if not row:
        raise SystemExit("no event with cameras: add the cameras on the website first (or use --videos)")
    return row[0]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Cross-camera re-identification test (one person, ENTRY -> ... -> EXIT)")
    ap.add_argument("--event", help="use this event's cameras (default: the running event, else the newest with cameras)")
    ap.add_argument("--steps", help="camera names in walking order, e.g. 'Entrance,Hall,Buffet,Exit'")
    ap.add_argument("--videos", nargs="+", metavar="NAME=FILE", help="recorded clips instead of live cameras, in walking order")
    ap.add_argument("--line", action="append", metavar="NAME=x1,y1,x2,y2[,left|right]",
                    help="counting line for an ENTRY/EXIT clip (default 0,0.55,1,0.55,right)")
    ap.add_argument("--gap", type=float, default=15.0, help="seconds of walking between clips (default 15)")
    ap.add_argument("--step-seconds", type=float, default=120.0, help="live: give up on a step after this long (default 120)")
    ap.add_argument("--countdown", type=float, default=3.0, help="live: seconds between a camera connecting and the step starting")
    ap.add_argument("--record", action="store_true", help="live: also save each camera's video of the walk in the report folder")
    ap.add_argument("--no-db", action="store_true", help="keep results out of PostgreSQL (memory and disk only)")
    ap.add_argument("--out", help="report folder (default data/reid_tests/<time>)")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    load_env_file()
    settings = Settings()
    when = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = Path(args.out) if args.out else Path(settings.photo_root).parent / "reid_tests" / stamp

    db = None
    if not args.no_db or not args.videos:
        from .db import Database

        db = Database(settings.database_url)
        db.apply_schema()

    clips: list[str] = []
    if args.videos:
        pairs = video_cameras(args.videos, parse_lines(args.line))
        cams = [c for c, _ in pairs]
        clips = [p for _, p in pairs]
        source = "recorded clips"
    else:
        from .camera_manager import DbCameraManager

        live_slug = _pick_event(db, args.event)
        cams = order_cameras(DbCameraManager(db, live_slug).load(), args.steps.split(",") if args.steps else None)
        if not cams:
            raise SystemExit(f"event {live_slug} has no cameras switched on")
        source = f"live cameras of event {live_slug}"
    steps = [Step(c) for c in cams]

    name = f"Re-ID test {when[:16]}"
    if args.no_db:
        slug = f"reid-test-{stamp}"
        store = DryRunStore()
        storage = EventStorage(out / "events", slug)
    else:
        from .db import PostgresStore
        from .event_registry import create_event

        ev = create_event(db, name, "Headcounter test", None, events_root(settings))
        slug = ev["slug"]
        store = PostgresStore(db, slug, name)
        storage = EventStorage(events_root(settings), slug)
    settings = dataclasses.replace(settings, event_slug=slug, event_name=name)

    from .models import OutfitEmbedder, make_tracker

    tracker = make_tracker(settings.yolo_model, settings.device, settings.yolo_confidence)
    outfit = OutfitEmbedder(settings.device, settings.osnet_weights, settings.models_dir)
    store.embedding_model = outfit.kind
    test = ReidTest(settings, steps, store, storage, tracker, outfit, slug, "live" if not args.videos else "recorded clips")

    print(f"Cross-camera re-ID test on {source}. Matcher: {outfit.kind}.")
    print("Walking order: " + " -> ".join(f"{s.label} ({s.cam.role.upper()})" for s in steps))
    print("Only the test person should be in front of the cameras during the test.")
    if args.videos:
        test.run_videos(clips, args.gap)
    else:
        test.run_live(args.step_seconds, out / "clips" if args.record else None, args.countdown)

    result = evaluate(test, db if not args.no_db else None, getattr(store, "event_id", None))
    result["when"], result["source"] = when, source
    if not args.no_db:  # finished: listed as a stopped event, never started by accident
        db.execute("UPDATE events SET status = 'stopped', ended_at = now() WHERE slug = %s", (slug,))
    write_report(result, out)
    print()
    print(text_report(result))
    print(f"Report: {out / 'report.html'}  (text version: {out / 'report.txt'})")
    if not args.no_db:
        print(f"The test guest is also on the website: All events > '{name}' > People.")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
