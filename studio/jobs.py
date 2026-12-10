"""Job pipeline: get video -> audio -> transcript -> AI picks -> rendered clips. One heavy task at a time."""
import collections
from concurrent.futures import ThreadPoolExecutor
import json
import os
import math
import queue
import re
import shutil
import threading
import time
import traceback
import uuid
from pathlib import Path

from . import (ai, brain, bulk, compliance, config, creators, ctx, db,
               facecam, fetch_model, games, gdrive, hashtags, load, media, quality, render, roman, safe, sources,
               templates, transcribe, usage)

# Resource-aware stage concurrency limits (full-throughput defaults for 16-core / 16GB / RTX 4050)
_DL_SEM = threading.Semaphore(max(1, int(config.env("PULLR_MAX_DL", "6"))))
_ASR_SEM = threading.Semaphore(max(1, int(config.env("PULLR_MAX_ASR", "1"))))
_AI_SEM = threading.Semaphore(max(1, int(config.env("PULLR_MAX_AI", "6"))))
_RENDER_SEM = threading.Semaphore(max(1, int(config.env("PULLR_MAX_RENDER", "8"))))

class _FairQueue:
    """Whose video is next. Each person has their own line and the lines take turns, so someone who adds ten
    videos does not make everyone else wait behind all ten. Small tasks (re-making one clip) go first."""

    def __init__(self):
        self.cv = threading.Condition()
        self.quick = collections.deque()
        self.lines = {}                       # user -> their waiting videos, oldest first
        self.turn = collections.deque()       # users with something waiting, in the order they will be served
        self.epoch = 0                        # goes up whenever the line moves
        self._pos = (0.0, {})
        self.running = 0                      # videos being worked on right now
        self.last_start = 0.0
        self.held = False                     # videos are waiting only because the machine is near full

    def _room(self) -> bool:
        """May one more video start? Respects active Performance Mode & system CPU/RAM limits."""
        if self.running == 0:
            return True
        from . import performance
        lim = performance.concurrency_limits()
        max_w = min(config.JOB_WORKERS, int(lim.get("job_workers", config.JOB_WORKERS)))
        return self.running < max_w and time.time() - self.last_start > 1.0 and not load.busy()

    def done(self, jid=None):
        with self.cv:
            self.running = max(0, self.running - 1)
            self.cv.notify_all()

    def put(self, item, user=None):
        with self.cv:
            if user is None:
                if item in self.quick:
                    return
                self.quick.append(item)
            else:
                if user in self.lines and item in self.lines[user]:
                    return
                if user not in self.lines:
                    self.lines[user] = collections.deque()
                    self.turn.append(user)
                self.lines[user].append(item)
            self.epoch += 1
            self.cv.notify()

    def get(self, quick_only=False):
        with self.cv:
            while True:
                if self.quick:
                    self.epoch += 1
                    return self.quick.popleft()
                if not quick_only and self.turn:
                    if self._room():
                        break
                    if not self.held:
                        self.held = True
                        self.epoch += 1
                elif self.held:
                    self.held = False
                    self.epoch += 1
                self.cv.wait(1.0)             # looked at again every second: the line moves the moment there is room
            self.epoch += 1
            self.held = False
            self.running += 1
            self.last_start = time.time()
            user = self.turn.popleft()
            item = self.lines[user].popleft()
            if self.lines[user]:
                self.turn.append(user)
            else:
                del self.lines[user]
            return item

    def ahead(self) -> dict:
        """job id -> how many videos will start before it. Worked out at most once a second."""
        with self.cv:
            if time.time() - self._pos[0] < 1:
                return self._pos[1]
            out, lines, order, n = {}, {u: list(q) for u, q in self.lines.items()}, list(self.turn), 0
            depth = 0
            while order:
                nxt = []
                for u in order:
                    if depth < len(lines[u]):
                        out[lines[u][depth][1]] = n
                        n += 1
                        if depth + 1 < len(lines[u]):
                            nxt.append(u)
                order, depth = nxt, depth + 1
            self._pos = (time.time(), out)
            return out


_q = _FairQueue()


def queue_stats() -> dict:
    with _q.cv:
        queued = sum(len(q) for q in _q.lines.values()) + len(_q.quick)
        return {"active_jobs": _q.running, "queue_length": queued}
_live_q: "queue.Queue" = queue.Queue()   # live clips never wait behind a long video
_jobs: dict = {}
_by_user: dict = {}                       # user -> {job id: job}: listing one person's videos never scans everyone's
_lock = threading.RLock()
on_clip_ready: list = []   # callbacks (job, clip), run once when a clip first finishes
_cancelled_jobs: set = set()   # jids that have been requested to cancel

DEFAULTS = {"max_clips": 6, "min_len": 15, "max_len": 60, "style": "bounce", "layout": "blur", "quality": 720,
            "range_start": None, "range_end": None, "captions": True, "dedup_guard": True, "hook_text": "", "description_text": "",
            "lang": "auto", "output_lang": "original", "script": "auto",   # lang: spoken language, output_lang: target language, script: roman/devanagari/auto
            "template": "", "cap_lang": "", "dual_lang": "", "watermark": "",
            "outro_text": "", "campaign_req": "",
            "orig_vol": 1.0, "music_vol": 0.18}


LIMITS = {"max_clips": (1, 20), "min_len": (5, 120), "max_len": (10, 180), "quality": (360, 2160)}
ALLOWED_SCRIPTS = {"auto", "roman", "devanagari"}
ALLOWED_OUTPUT_LANGS = {"original", "en", "hi", "hinglish"}


def clean_options(options) -> dict:
    """Only known settings, each inside its allowed range. Raises ValueError on nonsense."""
    out = {}
    for k, v in (options if isinstance(options, dict) else {}).items():
        if k in ("captions", "dedup_guard"):
            if not isinstance(v, bool):
                raise ValueError(f"{k} must be on or off.")
            out[k] = v
            continue
        if k in ("hook_text", "description_text"):     # kept even when empty: it clears the creator's own text for this video
            out[k] = creators.clean_hook(v) if k == "hook_text" else creators.clean_description(v)
            continue
        if k not in DEFAULTS or v in ("", None):
            continue
        if k in LIMITS:
            lo, hi = LIMITS[k]
            v = max(lo, min(hi, int(float(v))))
        elif k == "style":
            v = v if v in render.STYLES else DEFAULTS["style"]
        elif k == "layout":
            v = v if v in render.LAYOUTS else DEFAULTS["layout"]
        elif k == "lang":
            v = v if fetch_model.known(v) else DEFAULTS["lang"]
        elif k == "script":
            v = str(v).lower() if str(v).lower() in ALLOWED_SCRIPTS else DEFAULTS["script"]
        elif k == "output_lang":
            v = str(v).lower() if str(v).lower() in ALLOWED_OUTPUT_LANGS else DEFAULTS["output_lang"]
        elif k == "template":
            v = str(v)[:64]                      # checked when the video is created (templates.pick)
        elif k == "cap_lang":                    # the captions' language: "" is the language spoken
            v = v if v in brain.CAP_LANGS else ""
        elif k == "dual_lang":                   # secondary bilingual subtitle language
            v = v if v in brain.CAP_LANGS else ""
        elif k in ("orig_vol", "music_vol"):
            v = round(max(0.0, min(2.0, float(v))), 2)
        elif k == "watermark":
            v = str(v or "").strip()[:40]
        elif k == "outro_text":
            v = str(v or "").strip()[:80]
        elif k == "campaign_req":
            v = str(v or "").strip()[:2000]
        else:                                    # range_start, range_end: seconds into the video
            v = float(v)
            if not math.isfinite(v) or v < 0:
                raise ValueError("That part of the video isn't valid.")
            out[k] = v
            continue
        out[k] = v
    if out.get("range_end") is not None and out["range_end"] <= out.get("range_start", 0):
        raise ValueError("The end of the chosen part must be after its start.")
    return out


def job_dir(jid) -> Path:
    return Path(_jobs[jid]["dir"])


HIDDEN = ("dir", "user", "source_path", "recover", "live_state")


def public(job) -> dict:
    """What the browser may see: no server paths, no owner id."""
    out = {k: v for k, v in job.items() if k not in HIDDEN}
    out["source"] = {k: v for k, v in job["source"].items() if k != "path"}
    out["clips"] = []
    for c in job["clips"]:
        if c.get("status") == "dropped":
            continue
        cc = {k: v for k, v in c.items() if k not in ("src", "fixed_words", "fixed_for", "heard", "trans_words", "trans_for", "history", "redo_stack")}
        cc["undo_count"] = len(c.get("history") or [])
        cc["redo_count"] = len(c.get("redo_stack") or [])
        out["clips"].append(cc)
    ai = job.get("ai") or {}
    out["ai"] = {"tokens": ai.get("tokens", 0), "note": ai.get("note", ""), "used": bool(ai.get("model"))}   # never the model, never raw errors
    if job.get("status") == "queued":
        n = _q.ahead().get(job["id"])
        if n:
            out["stage"] = (f"High demand right now: {n} video{'s' if n != 1 else ''} ahead of yours" if _q.held else
                            f"Waiting in line: {n} video{'s' if n != 1 else ''} ahead of yours")
        elif n == 0 and _q.held:
            out["stage"] = "High demand right now: yours is next"
    return out


def save(job):
    if job.get("_deleted"):
        return
    ctx.bump(job.get("user"))
    with _lock:
        if job.get("_deleted"):
            return
        d = Path(job["dir"])
        if not d.is_dir():
            return
        for _ in range(5):
            try:
                text = json.dumps(job, indent=1)
                break
            except RuntimeError:  # changed mid-dump by another thread
                time.sleep(0.05)
        else:
            return
        try:
            tmp = d / "job.json.tmp"
            tmp.write_text(text, encoding="utf-8")
            _put_in_place(tmp, d / "job.json")
        except FileNotFoundError:
            return
    db.sync_job_record(job)


def _put_in_place(tmp: Path, target: Path):
    """Move the freshly written job.json over the old one.

    Windows refuses this ("Access is denied") for a moment whenever anything else has the old file open: a virus
    scanner, the search indexer, or another part of KLYP STUDIO reading it. A download saves many times a second, so it
    happens, and it used to stop the whole video. So it is tried again a few times, and if the file is still busy
    it is written in place; as a last resort this save is skipped, because the next one carries the same news."""
    for i in range(8):
        try:
            tmp.replace(target)
            return
        except PermissionError:
            time.sleep(0.05 * (i + 1))
    try:
        target.write_text(tmp.read_text(encoding="utf-8"), encoding="utf-8")
        tmp.unlink(missing_ok=True)
    except OSError:
        pass


class Cancelled(Exception):
    """The owner cancelled this video: its work stops at the next step."""


def _set(job, **kw):
    if job.get("cancel_asked") and "status" not in kw and not kw.get("_final"):
        raise Cancelled()
    kw.pop("_final", None)
    with _lock:
        job.update(kw)
    if "stage" in kw or "status" in kw:
        from . import performance
        st = job.get("status")
        if st in ("done", "error", "cancelled"):
            performance.set_runtime(current_task="")
        else:
            title = job.get("title") or (job.get("source") or {}).get("name") or "Video"
            performance.set_runtime(current_task=f"{title}: {job.get('stage') or st}")
    save(job)


CANCELLED = "Cancelled by you."


def _remap(path, folder: Path):
    """Paths saved before data moved into per-user folders (or on another machine): find the file by name."""
    if path and not Path(path).exists():
        cand = folder / Path(str(path).replace("\\", "/")).name
        if cand.exists():
            return str(cand)
    return path


def _load_file(f: Path, uid: str):
    try:
        job = json.loads(f.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return
    for c in job.get("clips") or []:          # cancelled before this fix: those unfinished clips were left as errors
        if c.get("status") == "error" and c.get("error") == "Cancelled.":
            c.update(status="dropped", error=None)
    job.update(dir=str(f.parent), user=uid)
    job.setdefault("kind", "video")
    job.setdefault("creator", None)
    job.setdefault("options", {}).setdefault("captions", True)
    if job.get("source_path"):
        job["source_path"] = _remap(job["source_path"], f.parent)
    if job.get("source", {}).get("path"):
        job["source"]["path"] = _remap(job["source"]["path"], f.parent)
    if job.get("status") in ("queued", "running") and job.get("kind") != "live":
        # Picked up again as soon as the server is back (jobs.start), from the last finished part of the transcript.
        job.update(status="queued", stage="Picking up where it stopped", error=None, resume=True)
    if job.get("status") == "live":
        from . import capture
        if capture.running(job["id"]):
            job["attach"] = True          # the recorder kept recording through the update: live.start picks it up
        else:
            job.update(status="done", stage="Recording paused by a server update", was_live=True)
    buffered = job.get("kind") == "live" and any((f.parent / "buffer").glob("*.ts"))
    clips_dir = f.parent / "clips"
    for c in job.get("clips", []):
        cid = c.get("id")
        c.setdefault("captions", job["options"]["captions"])
        if c.get("src"):
            c["src"] = _remap(c["src"], f.parent / "clips")
        # Reconcile disk state: if output video exists and is complete, mark as done
        clips_dir = f.parent / "clips"
        mp4_path = clips_dir / f"{cid}.mp4"
        jpg_path = clips_dir / f"{cid}.jpg"
        if mp4_path.is_file() and mp4_path.stat().st_size > 1000:
            c["file"] = f"{cid}.mp4"
            if jpg_path.is_file() and jpg_path.stat().st_size > 100:
                c["cover"] = f"{cid}.jpg"
            else:
                try:
                    from . import render
                    render.run(["ffmpeg", "-y", "-v", "error", "-ss", "0.5", "-i", str(mp4_path), "-frames:v", "1", "-q:v", "3", str(jpg_path)])
                    if jpg_path.is_file():
                        c["cover"] = f"{cid}.jpg"
                except Exception:
                    pass
            c["status"] = "done"
            c["error"] = None
        elif c.get("status") in ("rendering", "queued"):
            if job.get("attach"):
                c["status"] = "queued"  # the recording is still going: live.attach finishes these
            elif buffered and not c.get("src"):
                c["status"] = "queued"  # the stream is still on disk: live.recover() finishes these
                job["recover"] = True
            elif job.get("resume"):
                c["status"] = "queued"  # the video is being picked up again: this clip is made then
            elif job.get("kind") != "live" and (f.parent / "words.json").is_file():
                c["status"] = "queued"  # a single clip being re-made: jobs.start() makes it again
                job.setdefault("remake", []).append(c["id"])
            else:
                c.update(status="error", error="Interrupted by a restart. Open it and press Save and re-make.")
    if job.get("clips") and all(c.get("status") == "done" for c in job["clips"]):
        job["status"] = "done"
        job["stage"] = "Done"
        job["progress"] = 1.0
        job["resume"] = False
    _jobs[job["id"]] = job
    _by_user.setdefault(uid, {})[job["id"]] = job


def load_user(uid: str):
    d = config.USERS_DIR / uid
    for f in list((d / "jobs").glob("*/job.json")) + list((d / "creators").glob("*/*/*/job.json")):
        _load_file(f, uid)


def load_all():
    for d in config.USERS_DIR.iterdir():
        if d.is_dir():
            load_user(d.name)


def all_jobs() -> list:
    """Every user's jobs. Only for background work; never send this to a browser."""
    with _lock:
        return list(_jobs.values())


def list_jobs():
    u = ctx.uid()
    with _lock:
        return sorted((dict(j) for j in _by_user.get(u, {}).values()), key=lambda j: -float(j.get("created") or j.get("created_at") or 0.0))


def get(jid):
    """The job, only if it belongs to whoever this code is running for."""
    job = _jobs.get(jid)
    return job if job and job["user"] == ctx.uid() else None


def busy_count(user_id: str | None = None) -> int:
    try:
        u = user_id or ctx.uid()
    except Exception:
        u = user_id or "u_local"
    return sum(1 for j in list(_by_user.get(u, {}).values()) if j.get("kind", "video") == "video" and j.get("status") in ("queued", "running"))


def waiting_total() -> int:
    return sum(1 for j in list(_jobs.values()) if j.get("kind", "video") == "video" and j.get("status") == "queued")


def queue_epoch() -> int:
    return _q.epoch


def running_now() -> int:
    return _q.running


def create(source: dict, options: dict, enqueue=True, creator=None, kind="video") -> dict:
    jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:10]
    c = creators.get(creator) if creator else None
    asked = creators.campaign(c, (options or {}).get("campaign"))      # a video without a streamer can have one too
    camp = ((options or {}).get("campaign") if asked and asked.get("ready", True) else (c or {}).get("campaign_use", "")) or ""
    if c:
        d = creators.root(c["id"]) / ("live" if kind == "live" else "videos") / jid
        s = creators.settings_for(c, camp)          # a campaign's own result rules win over the creator's
        base = {**DEFAULTS, **{k: s[k] for k in ("max_clips", "min_len", "max_len", "style", "layout", "captions", "lang") if k in s},
                "hook_text": creators.clean_hook(s.get("hook_text")),
                "description_text": creators.clean_description(s.get("description_text"))}
        if s.get("focus"):
            base["focus"] = s["focus"]
    else:
        d, base, creator = config.user_dir(ctx.uid()) / "jobs" / jid, dict(DEFAULTS), None
        if camp and asked:                          # no streamer: the campaign's own result rules
            base.update({k: asked["rules"][k] for k in ("max_clips", "min_len", "max_len", "style", "layout") if k in asked["rules"]})
            if asked["rules"].get("focus"):
                base["focus"] = asked["rules"]["focus"]
    d.mkdir(parents=True)
    if c:                                           # the streamer's caption language, unless the video picks its own
        base.update(cap_lang=c.get("cap_lang") or "")
    picked = clean_options(options)
    opts = {**base, **picked}
    for _extra_k in ("avoid_intervals", "cached_words", "bulk_batch_id", "bulk_item_id", "source_id", "source_url", "caption_profile_id"):
        if (options or {}).get(_extra_k) is not None:
            opts[_extra_k] = options[_extra_k]
    # the look of its clips: the template picked for this video, else the streamer's, else the account's default
    opts["template"], opts["look"] = templates.pick(opts.get("template"), c)
    if picked.get("layout") and not picked.get("template"):    # a layout chosen for this video (e.g. gameplay) wins
        opts["look"] = {**opts["look"], "layout": picked["layout"]}
    opts["layout"] = opts["look"]["layout"]
    if "quality" not in picked:                     # worked out from the style: as sharp as what it shows needs
        opts["quality"] = render.needed_height(opts["look"], (c or {}).get("cam"))
    if opts["min_len"] >= opts["max_len"]:
        opts["min_len"] = max(5, opts["max_len"] - 5)
    job = {"id": jid, "user": ctx.uid(), "kind": kind, "creator": creator, "dir": str(d), "created": time.time(), "source": source,
           "options": opts, "status": "queued", "stage": "Waiting", "progress": 0.0,
           "title": source.get("name", ""), "uploader": "", "duration": 0, "clips": [], "error": None, "ai": {},
           # the campaign this video or recording is clipped for: the creator's campaign in use, unless one is named
           "campaign": camp}
    with _lock:
        _jobs[jid] = job
        _by_user.setdefault(job["user"], {})[jid] = job
    save(job)
    if enqueue:
        _q.put(("job", jid, None), user=job["user"])
    return job


def enqueue(job):
    save(job)
    _q.put(("job", job["id"], None), user=job["user"])


def submit(fn):
    """Run any heavy task (a render, a cleanup) on the single worker, in order."""
    _q.put(("fn", ctx.bind(fn), None))


def submit_live(fn):
    """Live-stream renders and cleanups: their own workers (config.LIVE_RENDER_WORKERS), so a long video can never
    hold them up."""
    _live_q.put(ctx.bind(fn))


def _live_worker():
    while True:
        fn = _live_q.get()
        try:
            fn()
        except Exception:  # noqa: BLE001
            traceback.print_exc()


def cancel(jid) -> bool:
    """Cancel an active or queued job cleanly, releasing resources."""
    if isinstance(jid, dict):
        jid = jid.get("id", "")
    with _lock:
        _cancelled_jobs.add(jid)
        job = _jobs.get(jid)
        if not job:
            return False
        job["cancel_asked"] = True
        if job["status"] in ("queued", "running"):
            job["status"] = "cancelled"
            job["stage"] = "Cancelled"
            job["error"] = "Job was cancelled by user."
            for c in job.get("clips", []):
                if c.get("status") in ("queued", "rendering"):
                    c["status"] = "dropped"
                    c["error"] = None
            save(job)
            ctx.bump(job["user"])
            bulk.update_item_from_job(jid, "cancelled", "Cancelled by user.")
            return True
    return False


def is_cancelled(jid: str) -> bool:
    return jid in _cancelled_jobs


def retry_job(jid: str) -> dict:
    """Retry a failed or interrupted job, resuming from existing assets."""
    with _lock:
        job = _jobs.get(jid)
        if not job:
            raise ValueError("No such video")
        _cancelled_jobs.discard(jid)
        job["status"] = "queued"
        job["stage"] = "Picking up where it stopped" if (Path(job["dir"]) / "words.json").is_file() else "Queued"
        job["error"] = None
        job["resume"] = True
        save(job)
        _q.put(("job", jid, None), user=job["user"])
        ctx.bump(job["user"])
        return job


def delete(jid):
    with _lock:
        _cancelled_jobs.add(jid)
        job = _jobs.pop(jid, None)
        if job:
            job["_deleted"] = True
            job["cancel_asked"] = True
            _by_user.get(job["user"], {}).pop(jid, None)
    if job:
        ctx.bump(job["user"])
        shutil.rmtree(job["dir"], ignore_errors=True)
    _cancelled_jobs.discard(jid)
    return bool(job)


def _tags(v) -> list:
    raw = v if isinstance(v, list) else str(v or "").replace(",", " ").split()
    out = []
    for t in raw:
        t = re.sub(r"[^\w]", "", str(t).lstrip("#"))[:40]
        if t and t.lower() not in (x.lower() for x in out):
            out.append(t)
    return out[:30]


def update_text(jid, cid, changes: dict):
    """The post text only (title, description, hashtags): saved straight away, the video is not made again."""
    job = _jobs[jid]
    clip = next(c for c in job["clips"] if c["id"] == cid)
    for k, n in (("title", 100), ("description", 2000), ("social_caption", 2500)):
        if k in changes:
            clip[k] = str(changes[k] or "")[:n]
    if "hashtags" in changes:
        clip["hashtags"] = _tags(changes["hashtags"])
    if "draft" in changes:
        d = changes["draft"] if isinstance(changes["draft"], dict) else {}
        keep = {}
        for k in ("hook", "style", "layout", "template"):
            if k in d:
                keep[k] = str(d[k])[:60 if k == "hook" else 20]
        for k in ("start", "end"):
            if k in d:
                try:
                    v = round(float(d[k]), 2)
                    if math.isfinite(v) and v >= 0:
                        keep[k] = v
                except (TypeError, ValueError):
                    pass
        if keep:
            clip["draft"] = keep
        else:
            clip.pop("draft", None)
    save(job)
    f = Path(job["dir"]) / "clips" / f"{cid}.json"
    if f.parent.is_dir():
        f.write_text(json.dumps({k: clip.get(k) for k in ("title", "description", "hashtags", "hook", "start", "end", "score")}, indent=1), encoding="utf-8")
    return clip


def copy_clip(jid, cid, changes: dict):
    """A new clip from this one, with the changes: the original and where it was posted stay as they are."""
    job = _jobs[jid]
    clip = next(c for c in job["clips"] if c["id"] == cid)
    n = 2
    while any(c["id"] == f"{cid}-{n}" for c in job["clips"]):
        n += 1
    new = {k: v for k, v in clip.items() if k not in ("posts", "file", "cover", "made_at")}
    new.update(id=f"{cid}-{n}", status="queued", error=None, asked=True)   # its version carries on: no second listen, no auto-post
    job["clips"].insert(job["clips"].index(clip) + 1, new)
    save(job)
    try:
        request_render(jid, new["id"], changes)
    except Exception:
        job["clips"].remove(new)
        save(job)
        raise
    return new["id"]


def restyle():
    """A style was changed, deleted or made the default: videos and recordings still being worked on make their
    clips that haven't been made yet with it as it is now (the clip's own template, else the streamer's or the
    default). Clips already made keep their look."""
    for j in list_jobs():
        if j.get("status") not in ("queued", "running", "live"):
            continue
        job = _jobs.get(j["id"])
        if not job:
            continue
        o = job.get("options") or {}
        c = creators.get(job["creator"]) if job.get("creator") else None
        changed = False
        if o.get("look"):
            tid, look = templates.pick(o.get("template") if templates.get(o.get("template")) else None, c)
            if look != o["look"]:
                o.update(template=tid, look=look, layout=look["layout"])
                changed = True
        for clip in job.get("clips") or []:
            if clip.get("status") != "queued" or not clip.get("look"):
                continue
            tid, look = templates.pick(clip.get("template") if templates.get(clip.get("template")) else None, c)
            if look != clip["look"]:
                clip.update(template=tid, look=look, layout=look["layout"])
                changed = True
        if changed:
            save(job)


def _clip_snapshot_data(clip: dict) -> dict:
    import copy
    keys = ("start", "end", "hook", "title", "description", "hashtags", "social_caption",
            "captions", "custom_words", "orig_vol",
            "music_vol", "template", "layout", "style", "lang", "script", "effects", "export_quality")
    return copy.deepcopy({k: clip[k] for k in keys if k in clip})


def snapshot_clip(jid: str, cid: str, label: str = "Edit"):
    """Record an undoable snapshot before mutating clip edit parameters."""
    job = _jobs[jid]
    clip = next(c for c in job["clips"] if c["id"] == cid)
    hist = list(clip.get("history") or [])
    hist.append({"at": time.time(), "label": str(label)[:40], "state": _clip_snapshot_data(clip)})
    clip["history"] = hist[-15:]
    clip["redo_stack"] = []


def undo_clip(jid: str, cid: str) -> dict:
    job = _jobs[jid]
    clip = next(c for c in job["clips"] if c["id"] == cid)
    hist = list(clip.get("history") or [])
    if not hist:
        raise ValueError("Nothing to undo.")
    redo = list(clip.get("redo_stack") or [])
    redo.append({"at": time.time(), "label": "Redo", "state": _clip_snapshot_data(clip)})
    snap = hist.pop()
    for k in ("start", "end", "hook", "title", "description", "hashtags", "social_caption",
              "captions", "ai_sfx", "sfx_events", "custom_words", "orig_vol", "sfx_vol",
              "music_vol", "template", "layout", "style", "lang", "script", "effects", "export_quality"):
        if k in snap["state"]:
            clip[k] = snap["state"][k]
        else:
            clip.pop(k, None)
    clip["history"] = hist
    clip["redo_stack"] = redo[-15:]
    save(job)
    return clip


def redo_clip(jid: str, cid: str) -> dict:
    job = _jobs[jid]
    clip = next(c for c in job["clips"] if c["id"] == cid)
    redo = list(clip.get("redo_stack") or [])
    if not redo:
        raise ValueError("Nothing to redo.")
    hist = list(clip.get("history") or [])
    hist.append({"at": time.time(), "label": "Undo", "state": _clip_snapshot_data(clip)})
    snap = redo.pop()
    for k in ("start", "end", "hook", "title", "description", "hashtags", "social_caption",
              "captions", "ai_sfx", "sfx_events", "custom_words", "orig_vol", "sfx_vol",
              "music_vol", "template", "layout", "style", "lang", "script", "effects", "export_quality"):
        if k in snap["state"]:
            clip[k] = snap["state"][k]
        else:
            clip.pop(k, None)
    clip["history"] = hist[-15:]
    clip["redo_stack"] = redo
    save(job)
    return clip


def split_clip(jid: str, cid: str, split_at: float) -> tuple[dict, dict]:
    """Split a clip cleanly into two clips at split_at (seconds into clip or source time)."""
    job = _jobs[jid]
    clip = next(c for c in job["clips"] if c["id"] == cid)
    s, e = float(clip["start"]), float(clip["end"])
    sp = float(split_at)
    # Interpret relative seconds inside clip (0..dur) when sp < s
    if sp < s:
        sp = s + sp
    sp = round(sp, 2)
    if sp - s < 3.0 or e - sp < 3.0:
        raise ValueError("Both halves of a split clip must be at least 3 seconds long.")
    snapshot_clip(jid, cid, label="Split")
    n = 2
    while any(c["id"] == f"{cid}_p{n}" for c in job["clips"]):
        n += 1
    new_id = f"{cid}_p{n}"
    p2 = {k: v for k, v in clip.items() if k not in ("posts", "file", "cover", "made_at", "history", "redo_stack")}
    p2.update(id=new_id, start=sp, end=e, status="queued", error=None, asked=True,
              title=f"{(clip.get('title') or 'Clip')[:88]} (Part {n})")
    if clip.get("custom_words"):
        p2["custom_words"] = [dict(w) for w in clip["custom_words"] if float(w.get("s", 0)) >= sp - 0.1]
        clip["custom_words"] = [dict(w) for w in clip["custom_words"] if float(w.get("s", 0)) < sp + 0.1]
    clip["end"] = sp
    job["clips"].insert(job["clips"].index(clip) + 1, p2)
    save(job)
    _q.put(("clip", jid, cid))
    _q.put(("clip", jid, new_id))
    return clip, p2


def regenerate_clip_subtitles(jid: str, cid: str, lang: str = "", script: str = "") -> list:
    """Regenerate clip word-level subtitles cleanly without affecting social captions or compliance."""
    job = _jobs[jid]
    clip = next(c for c in job["clips"] if c["id"] == cid)
    d = Path(job["dir"])
    all_w = json.loads((d / "words.json").read_text(encoding="utf-8")) if (d / "words.json").is_file() else []
    raw = [dict(w) for w in all_w if isinstance(w, dict) and clip["start"] - 0.3 <= _f(w.get("s")) <= clip["end"] + 0.3]
    tl = (lang or (job.get("options") or {}).get("cap_lang") or "").strip()
    sc = (script or clip.get("script") or (job.get("options") or {}).get("script") or "auto").strip().lower()
    if tl and raw and tl not in ("rom",) and tl != (job.get("lang") or "en"):
        try:
            usage.set_context(job.get("creator"), job.get("title") or "")
            raw, _ = brain.translate_captions(raw, tl, job.get("title") or "", "")
        except Exception:
            pass
    elif raw and sc != "devanagari" and (tl == "rom" or (job.get("lang") or "") in ("auto", "hi", "mr", "marathi", "ur", "hinglish")):
        raw = roman.words(raw)
    snapshot_clip(jid, cid, label="Regenerate subtitles")
    clip["custom_words"] = raw
    clip.pop("fixed_for", None)
    clip.pop("trans_for", None)
    save(job)
    return raw


def update_clip_effects(jid: str, cid: str, body: dict, render_now: bool = False) -> dict:
    """Persist validated video/audio effects and export quality settings for a clip."""
    from . import effects, export_quality
    job = _jobs[jid]
    clip = next(c for c in job["clips"] if c["id"] == cid)
    snapshot_clip(jid, cid, label="Effects & quality update")
    if isinstance(body.get("effects"), dict):
        clip["effects"] = effects.clean_effects(body["effects"])
    if isinstance(body.get("export_quality"), dict):
        clip["export_quality"] = export_quality.clean_quality(body["export_quality"])
    if isinstance(body.get("look"), dict):
        clip["look"] = templates.clean_look(body["look"])
    save(job)
    if render_now:
        request_render(jid, cid, {})
    return clip


def update_clip_audio(jid: str, cid: str, body: dict, render_now: bool = False) -> dict:
    """Update independent audio mixer levels (orig_vol, music_vol) per clip."""
    job = _jobs[jid]
    clip = next(c for c in job["clips"] if c["id"] == cid)
    snapshot_clip(jid, cid, label="Audio update")
    for k in ("orig_vol", "music_vol"):
        if k in body and body[k] is not None:
            clip[k] = round(max(0.0, min(2.0, float(body[k]))), 2)
    save(job)
    if render_now:
        request_render(jid, cid, {})
    return clip


def request_render(jid, cid, changes: dict):
    job = _jobs[jid]
    clip = next(c for c in job["clips"] if c["id"] == cid)
    snapshot_clip(jid, cid, label="Re-render")
    old_start, old_end = float(clip.get("start", 0.0)), float(clip.get("end", 0.0))
    new = dict(clip)
    if "captions" in changes:
        new.update(clean_options({"captions": changes["captions"]}))
    for k in ("orig_vol", "music_vol"):
        if k in changes and changes[k] is not None:
            new[k] = round(max(0.0, min(2.0, float(changes[k]))), 2)
    for k in ("start", "end"):
        if k in changes:
            new[k] = round(float(changes[k]), 2)
    if "src_offset" in clip:  # live clip: can only move inside the saved piece of stream
        new["start"] = max(new["start"], clip["src_offset"])
        new["end"] = min(new["end"], clip["src_end"])
    if not (math.isfinite(new["start"]) and math.isfinite(new["end"])) or new["start"] < 0:
        raise ValueError("Those times aren't valid.")
    if "src_offset" in clip and new["end"] - new["start"] < 3 and "start" not in changes and "end" not in changes:
        raise ValueError("This moment was not in the saved part of the stream, so it can't be made again.")
    if not 3 <= new["end"] - new["start"] <= 180:
        raise ValueError("A clip can be 3 to 180 seconds long.")
    for k in ("hook", "title", "description", "style", "layout", "lang", "script"):
        if k in changes:
            new[k] = str(changes[k])[:{"hook": 60, "title": 100, "description": 2000}.get(k, 40 if k == "style" else 20)]
    if changes.get("template"):                      # made again with another template
        tpl_id = str(changes["template"]).strip()
        t = templates.get(tpl_id)
        if not t:
            raise ValueError(f"Unknown template: {tpl_id}")
        raw_cap_font = str(((t.get("look") or {}).get("cap") or {}).get("font") or "").strip()
        if raw_cap_font:
            render._Font.get(raw_cap_font)
        new.update(template=t["id"], look=templates.clean_look(t["look"]), layout=t["look"]["layout"])
    elif "style" in changes or "layout" in changes:  # the old caption style and layout choices
        if "style" in changes and new.get("style") not in render.STYLES:
            raise ValueError(f"Unknown caption style: {new.get('style')!r}")
        if "layout" in changes and new.get("layout") not in render.LAYOUTS:
            raise ValueError(f"Unknown layout: {new.get('layout')!r}")
        new.pop("look", None)
        new["template"] = ""
    if "hashtags" in changes:
        new["hashtags"] = _tags(changes["hashtags"])
    if not new.get("template") and not isinstance(new.get("look"), dict):
        if not new.get("style"):
            new["style"] = DEFAULTS["style"]
        elif new["style"] not in render.STYLES:
            raise ValueError(f"Unknown caption style: {new.get('style')!r}")
    if new.get("layout") not in render.LAYOUTS:
        new["layout"] = DEFAULTS["layout"]
    new.pop("draft", None)
    clip.update(new, status="queued", error=None)
    clip.pop("draft", None)
    save(job)
    _q.put(("clip", jid, cid))


def clean_hashtags(v) -> list:
    """Hashtags typed by a person ("#funny gaming") or sent by the page as a list: plain words, at most 8."""
    if isinstance(v, str):
        v = v.split()
    if not isinstance(v, list):
        raise ValueError("Hashtags must be words separated by spaces.")
    tags = [re.sub(r"\W", "", str(h))[:30] for h in v[:50] if isinstance(h, (str, int))]
    return [t for t in tags if t][:8]


def save_post_text(job, clip, changes: dict):
    """Change a clip's title, description and hashtags without making the clip again. Posting reads them
    from the clip when it uploads, so the next post (or one still waiting in the queue) uses the new text."""
    text = {k: str(changes[k] or "")[:{"title": 100, "description": 2000}[k]] for k in ("title", "description") if k in changes}
    if "hashtags" in changes:
        text["hashtags"] = clean_hashtags(changes["hashtags"])
    if clip.get("hashtags_in_description") and not clip.get("fixed_description") and text:
        # This clip's description ends with its hashtags, and posting does not add them again. So the
        # description is put back together from the Hashtags box: the words, then one line of tags.
        desc = hashtags._TAG_IN_TEXT.sub("", text.get("description", clip.get("description") or "")).strip()
        line = " ".join("#" + t for t in text.get("hashtags", clip.get("hashtags") or []))
        text["description"] = ((desc + "\n\n" + line).strip() if desc else line)[:2000]
    with _lock:
        clip.update(text)
    save(job)
    side = Path(job["dir"]) / "clips" / f"{clip['id']}.json"   # the copy that sits next to the video file
    try:
        if side.is_file():
            side.write_text(json.dumps({**json.loads(side.read_text(encoding="utf-8")), **text}, indent=1), encoding="utf-8")
    except (OSError, ValueError):
        pass


def save_clip_social_captions(job, clip, captions_data: dict) -> dict:
    """Save AI-generated social publishing captions for a clip."""
    with _lock:
        clip["social_captions"] = captions_data
    save(job)
    side = Path(job["dir"]) / "clips" / f"{clip['id']}.json"
    try:
        if side.is_file():
            curr = json.loads(side.read_text(encoding="utf-8"))
            curr["social_captions"] = captions_data
            side.write_text(json.dumps(curr, indent=1), encoding="utf-8")
    except (OSError, ValueError):
        pass
    return captions_data


def get_clip_social_captions(job, clip) -> dict:
    """Retrieve saved social publishing captions for a clip."""
    return clip.get("social_captions") or {}


def apply_campaign_captions(jid: str, campaign_req: str) -> dict:
    """Save campaign requirements on a video job and generate viral, high-reach captions for all its clips."""
    from concurrent.futures import ThreadPoolExecutor

    job = _jobs[jid]
    req = str(campaign_req or "").strip()[:2000]
    with _lock:
        job["campaign_req"] = req
    d = Path(job["dir"])
    try:
        all_w = json.loads((d / "words.json").read_text(encoding="utf-8")) if (d / "words.json").is_file() else []
    except (OSError, ValueError):
        all_w = []
    who = creators.get(job["creator"]) if job.get("creator") else None
    camp_obj = creators.campaign(who, job.get("campaign") or "") if (who or job.get("campaign")) else None
    eff_req = req or str((camp_obj or {}).get("brief") or "").strip()
    lang = job.get("lang") or (job.get("options") or {}).get("lang") or "en"
    clips = [c for c in job.get("clips", []) if c.get("status") != "dropped"]

    def _gen(c):
        cw = c.get("custom_words") or [
            w for w in all_w if isinstance(w, dict) and c["start"] - 0.5 <= _f(w.get("s")) <= c["end"] + 0.5
        ]
        txt = " ".join(str(w.get("w", "")) for w in cw if w.get("w"))
        usage.set_context(job.get("creator"), job.get("title") or "")
        cap = brain.generate_quick_instagram_caption(
            transcript=txt,
            title=c.get("title") or job.get("title") or "",
            hook=c.get("hook") or "",
            lang=lang,
            hashtags_hint=c.get("hashtags"),
            campaign_req=eff_req,
        )
        return c["id"], cap

    results = {}
    if clips:
        with ThreadPoolExecutor(max_workers=min(4, len(clips))) as pool:
            for cid, cap in pool.map(_gen, clips):
                results[cid] = cap

    with _lock:
        for c in clips:
            if c["id"] in results and results[c["id"]]:
                c["social_caption"] = results[c["id"]]
                tags = re.findall(r"#(\w+)", results[c["id"]])
                if tags:
                    c["hashtags"] = list(dict.fromkeys(tags))[:8]
                side = d / "clips" / f"{c['id']}.json"
                try:
                    if side.is_file():
                        curr = json.loads(side.read_text(encoding="utf-8"))
                        curr["social_caption"] = c["social_caption"]
                        curr["hashtags"] = c.get("hashtags", [])
                        side.write_text(json.dumps(curr, indent=1), encoding="utf-8")
                except (OSError, ValueError):
                    pass
    save(job)
    return {"job": public(job), "updated": len(results), "campaign_req": req}


def plan_and_render_sfx(jid: str, cid: str) -> list[dict]:
    """Use AI to place precise timestamped SFX on a clip and queue it for re-render."""
    job = _jobs[jid]
    clip = next(c for c in job["clips"] if c["id"] == cid)
    d = Path(job["dir"])
    try:
        all_w = json.loads((d / "words.json").read_text(encoding="utf-8")) if (d / "words.json").is_file() else []
    except (OSError, ValueError):
        all_w = []
    off = float(clip.get("src_offset") if "src_offset" in clip else clip.get("start") or 0.0)
    cw = clip.get("custom_words") or [
        w for w in all_w if isinstance(w, dict) and clip["start"] - 0.5 <= _f(w.get("s")) <= clip["end"] + 0.5
    ]
    rel = [dict(w, s=max(0.0, _f(w.get("s")) - float(clip["start"])), e=max(0.0, _f(w.get("e")) - float(clip["start"]))) for w in cw]
    dur = max(1.0, float(clip["end"]) - float(clip["start"]))
    who = creators.get(job["creator"]) if job.get("creator") else None
    camp_obj = creators.campaign(who, job.get("campaign") or "") if (who or job.get("campaign")) else None
    req = str(job.get("campaign_req") or (job.get("options") or {}).get("campaign_req") or (camp_obj or {}).get("brief") or "").strip()
    usage.set_context(job.get("creator"), job.get("title") or "")
    events = brain.plan_sfx(rel, dur, title=clip.get("title") or job.get("title") or "",
                            hook=clip.get("hook") or "", requirements=req)
    request_render(jid, cid, {"ai_sfx": True, "sfx_events": events})
    return events


def spoken_in(job, clip) -> str:
    """What is said during a clip, from the video's transcript."""
    try:
        words = json.loads((Path(job["dir"]) / "words.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return " ".join(str(w.get("w", "")) for w in words
                    if isinstance(w, dict) and clip["start"] - 0.5 <= _f(w.get("s")) <= clip["end"] + 0.5)


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return -1.0


# Seconds of sound the AI hears before and after a decided clip, to find where it really starts and ends. More after:
# what a moment builds up to (the lift, the reveal, the punchline) often comes just after where it was first cut.
HEAR_BEFORE, HEAR_AFTER = 8, 20


def _clip_sound(src: Path, a: float, b: float) -> tuple:
    """This stretch of a file's sound: small and compressed for the AI, and as 16 kHz samples to find quiet moments."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="pc-listen-") as tmp:
        wav, small = Path(tmp) / "a.wav", Path(tmp) / "a.ogg"
        media.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, a):.2f}", "-t", f"{b - a:.2f}", "-i", str(src), "-vn",
                   "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)])
        pcm = media.load_audio(wav)
        try:
            media.run(["ffmpeg", "-y", "-v", "error", "-i", str(wav), "-c:a", "libopus", "-b:a", "24k", "-application", "voip", str(small)])
            return (small.read_bytes(), "audio/ogg"), pcm
        except Exception:  # noqa: BLE001 - no Opus in this ffmpeg: the plain sound, larger but the same to the AI
            return (wav.read_bytes(), "audio/wav"), pcm


def shows(job, clip) -> tuple:
    """(captions, heading): what this clip's style draws on it. Only these are asked of the AI, so a style without
    captions or without a heading costs nothing for them."""
    look = clip.get("look") if isinstance(clip.get("look"), dict) else (job.get("options") or {}).get("look")
    if not isinstance(look, dict):
        return True, True
    return (look.get("cap") or {}).get("show", True) is not False, (look.get("hook") or {}).get("show", True) is not False


def _listen(job, clip, src: Path, off: float, words: list):
    """A decided clip, heard by the AI once: it moves the start and end onto sentence boundaries and writes the
    captions from the sound. Sets clip["heard"] (its words on the video's clock) and the new start and end."""
    lo = clip.get("src_offset", 0.0) if clip.get("src") else 0.0
    hi = clip.get("src_end") or job.get("duration") or clip["end"]
    a, b = max(lo, clip["start"] - HEAR_BEFORE), min(hi, clip["end"] + HEAR_AFTER)
    if b - a < 3 or b - a > 240:
        return
    sound, pcm = _clip_sound(src, a - off, b - off)
    o = job.get("options") or {}
    caps, head = shows(job, clip)
    caps = caps and clip.get("captions", True)      # captions turned off for this clip: no words asked for
    # The words' timing comes from the local model run on this very sound, so it matches the video exactly: the
    # recording's transcript can sit seconds away from the video when its clocks have slipped.
    try:
        local = transcribe.transcribe(pcm, lang=_speech(job))
    except Exception:  # noqa: BLE001 - the transcript the clip was found with
        local = [dict(w, s=w["s"] - a, e=w["e"] - a) for w in words if a <= w["s"] <= b]
    got = brain.listen(sound, pcm, b - a, clip["start"] - a, clip["end"] - a, int(o.get("min_len", 15)), int(o.get("max_len", 60)),
                       local, near=bool(clip.get("asked")), title=job.get("title") or "", why=clip.get("reason") or "",
                       hook=clip.get("hook") or "", retime=(lambda lang: brain.word_times(sound, lang)) if caps else None,
                       spoken=job.get("lang") or "", heading=head)
    if caps:
        try:                             # the last pass: misheard words fixed from what is being talked about
            talk = " ".join(w["w"] for w in words if clip["start"] - 150 <= w["s"] < clip["start"])
            got["words"] = brain.fix_heard(got["words"], talk, job.get("title") or "")
        except Exception:  # noqa: BLE001 - the words as heard
            pass
    if got.get("hook") and head and not o.get("hook_text"):   # a heading written for the final cut (never over the person's own)
        clip.update(hook=got["hook"], first_hook=clip.get("hook") or "")
    clip.update(start=round(a + got["start"], 2), end=round(a + got["end"], 2),
                heard={"a": round(a + got["start"], 2), "b": round(a + got["end"], 2), "lang": got["lang"],
                       "words": [dict(w, s=round(w["s"] + a, 2), e=round(w["e"] + a, 2)) for w in got["words"]],
                **({} if caps else {"raw": True})})     # not proofread: done if the captions are turned on later


def can_listen() -> bool:
    """May a decided clip be heard by the AI (studio/brain.listen)? That sends the clip's sound, which only Gemini
    takes, so with any other provider the clip is made with the local speech-to-text words, as they are."""
    try:
        return config.LISTEN and ai.ready() and ai.provider() == "gemini"
    except Exception:  # noqa: BLE001
        return False


def _speech(job) -> str:
    """The language spoken in a video, for the local speech-to-text model: what YouTube says was spoken when its model
    is here, else the language chosen for the video (English unless another was chosen)."""
    said = str(job.get("lang") or "").lower().split("-")[0]
    if fetch_model.known(said) and (said == fetch_model.DEFAULT or fetch_model.ready(said)):
        return said
    lang = str((job.get("options") or {}).get("lang") or "").lower()
    return lang if fetch_model.known(lang) else fetch_model.DEFAULT


def _cam_box(job, who, src):
    """Where the streamer's cam is in this video: the streamer's own (found once, or set by hand), else found in this
    video and kept on it (and on the streamer). None when there's no separate cam to cut out."""
    from . import facecam
    if who and who.get("cam"):
        return who["cam"]
    if "cam_src" in job:
        return job["cam_src"]
    try:
        box = facecam.find([src], 12)
    except Exception:  # noqa: BLE001 - no cam: the clip is made with the style's other parts
        box = None
    job["cam_src"] = box
    if who and box:
        creators.update(who["id"], {"cam": box, "cam_auto": True})
        creators.log(who["id"], "Found the streamer's camera in the stream")
    save(job)
    return box


def sources_of(creator_id, limit=8) -> list:
    """Files of this streamer's newest videos and recordings, to look for their cam in."""
    out = []
    for j in list_jobs():
        if j.get("creator") != creator_id:
            continue
        cands = [j.get("source_path")] + [c.get("src") for c in reversed(j.get("clips") or [])]
        buf = Path(j["dir"]) / "buffer"
        if buf.is_dir():
            cands += [str(p) for p in sorted(buf.glob("*.ts"))[-limit:]]
        out += [p for p in cands if p and Path(p).is_file() and p not in out]
        if len(out) >= limit:
            break
    return out[:limit]


def render_one(job, clip, words):
    d = Path(job["dir"])
    t_clip0 = float(clip.get("started_at") or time.time())
    clip["status"] = "rendering"
    clip["stage"] = "Preparing"
    clip["started_at"] = round(t_clip0, 2)
    save(job)
    try:
        if not clip.get("src") and not job.get("source_path"):
            clip["stage"] = "Extracting"
            save(job)
            _piece_again(job, clip)
        off = clip.get("src_offset", 0.0)
        src = Path(clip["src"]) if clip.get("src") else Path(job["source_path"])
        if not src.is_file():
            raise RuntimeError("The original video is no longer kept, so this clip can't be made again. Add the video again to get new clips from it.")
        if not clip.get("src"):
            clip["end"] = min(clip["end"], job["duration"])
        has_local_words = sum(1 for w in (words or []) if clip["start"] - 1.5 <= w.get("s", -1) <= clip["end"] + 1.5) >= 3
        need_listen = (job.get("kind") == "live") or not has_local_words
        if need_listen and not clip.get("heard") and not clip.get("version") and not clip.get("listen_error") and can_listen():
            try:                         # the first time only: a clip someone has re-trimmed keeps their cut
                usage.set_context(job.get("creator"), job.get("title") or "")
                _listen(job, clip, src, off, words)
            except brain.NoSpeech as e:
                if not clip.get("asked"):        # a break screen or music: left out (a clip someone asked for is still made)
                    clip.update(status="dropped", error=None)
                    if clip.get("src"):
                        Path(clip["src"]).unlink(missing_ok=True)
                    if job.get("creator"):
                        creators.log(job["creator"], "A clip was left out: nobody talks in it")
                    save(job)
                    return
                clip["listen_error"] = safe.friendly(e, 200)
            except Exception as e:  # noqa: BLE001 - the clip is still made, with the local transcript
                clip["listen_error"] = safe.friendly(e, 200)
        if not clip.get("version") and not (job.get("options") or {}).get("hook_text") and render.split_hook(clip.get("hook") or "")[1]:
            # emoji on about one clip in three of a video or recording; the clips with the best scores keep theirs
            others = [c for c in job["clips"] if c is not clip and c.get("status") != "dropped"]
            allowed = max(1, -(-(len(others) + 1) // 3))
            ahead = [c for c in others if render.split_hook(c.get("hook") or "")[1] and c.get("score", 0) >= clip.get("score", 0)]
            if len(ahead) >= allowed:
                clip["hook"] = render.split_hook(clip["hook"])[0]
        heard = clip.get("heard")
        caps = shows(job, clip)[0] and clip.get("captions", True)     # the style shows captions, and they are not turned off
        local = dict(clip, start=clip["start"] - off, end=clip["end"] - off, hook=roman.to_roman(clip.get("hook") or ""))
        span = [round(clip["start"], 2), round(clip["end"], 2), "en2"]      # "en2": captions made always-English
        if not caps:                           # a style without captions: no words, and no AI call for them
            raw = []
        elif isinstance(clip.get("custom_words"), list) and clip["custom_words"]:
            raw = list(clip["custom_words"])   # respect manual subtitle edits or regenerated transcript
        elif heard and heard["a"] - 0.5 <= clip["start"] and clip["end"] <= heard["b"] + 0.5:
            raw = [dict(w) for w in heard["words"] if clip["start"] - 0.3 <= w["s"] < clip["end"]]   # what the AI heard
            heard.pop("raw", None)
            local_span = [dict(w) for w in words if float(w.get("e", w["s"] + 0.05)) > clip["start"] - 0.5 and float(w["s"]) <= clip["end"] + 0.5]
            want_script = (clip.get("script") or (job.get("options") or {}).get("script") or "auto").lower()
            if want_script != "devanagari":
                raw = roman.words(raw)
                local_span = roman.words(local_span)
            if local_span:
                if not raw or (len(local_span) >= len(raw) * 1.5 and (raw[-1]["e"] - raw[0]["s"]) < (clip["end"] - clip["start"]) * 0.45):
                    raw = local_span
                else:
                    prefix = [w for w in local_span if w["e"] <= raw[0]["s"] - 0.15] if (raw[0]["s"] - clip["start"] > 1.8) else []
                    tail = [w for w in local_span if w["s"] >= raw[-1]["e"] + 0.15] if (clip["end"] - raw[-1]["e"] > 1.8) else []
                    if prefix or tail:
                        raw = sorted(prefix + raw + tail, key=lambda x: (float(x["s"]), float(x["e"])))
        else:                                  # preserve exact verbatim local words without LLM rewriting
            raw = [dict(w) for w in words if float(w.get("e", w["s"] + 0.05)) > clip["start"] - 0.5 and float(w["s"]) <= clip["end"] + 0.5]
            want_script = (clip.get("script") or (job.get("options") or {}).get("script") or "auto").lower()
            out_lang = str((job.get("options") or {}).get("output_lang") or "original").lower()
            spoken_now = str(job.get("lang") or "auto").lower().split("-")[0]
            if out_lang == "en" and spoken_now and spoken_now not in ("en", "auto"):
                try:
                    raw = brain.translate_caption_words(raw, spoken_now, job.get("title") or "")
                except Exception:  # noqa: BLE001
                    pass
            elif want_script != "devanagari":
                raw = roman.words(raw)
        # the language picked for the captions (a recording: the streamer's, as it is now): translated by meaning,
        # each line on the moment its original line is said. Done once per span and language.
        who0 = creators.get(job["creator"]) if job.get("creator") else None
        tl = ((who0 or {}).get("cap_lang") if job.get("kind") == "live" else (job.get("options") or {}).get("cap_lang")) or ""
        spoken = ((heard or {}).get("lang") or job.get("lang") or "").split("-")[0]
        if tl and raw and not (tl in ("rom", "hinglish") and spoken in ("hi", "mr", "ur", "hinglish", "rom", "auto")) and (spoken != tl or tl in ("hi", "ur")):
            tkey = span + [tl]
            if clip.get("trans_for") == tkey and clip.get("trans_words"):
                raw = clip["trans_words"]
            else:
                try:                              # the captions only: the heading is never translated
                    usage.set_context(job.get("creator"), job.get("title") or "")
                    raw, _hk = brain.translate_captions(raw, tl, job.get("title") or "", "")
                    clip.update(trans_words=raw, trans_for=tkey)
                except Exception:  # noqa: BLE001 - the captions in the language spoken
                    pass
        # the last word on it: whatever was said, nothing is drawn in Hindi or Urdu script
        # (Urdu or Hindi asked for in their own script: drawn in it; any other language: never Hindi or Urdu script)
        script = tl if tl in ("hi", "ur") and raw and clip.get("trans_for") == span + [tl] else ""
        local.update(script=script, cap_lang=tl)
        near = [dict(w, s=w["s"] - off, e=w["e"] - off) for w in (raw if script or not raw else roman.words(raw))]
        who = creators.get(job["creator"]) if job.get("creator") else None
        if who or job.get("campaign"):   # its campaign's hashtags first, the campaign's logo and small text on the video
            clip["hashtags"] = creators.with_tags(who, clip.get("hashtags"), job.get("campaign"))
        extras = creators.clip_extras(who, job.get("campaign")) if (who or job.get("campaign")) else None
        if isinstance(clip.get("look"), dict) and clip["look"].get("cam"):       # a style with the streamer's cam
            box = clip["look"].get("cam_src") or _cam_box(job, who, src)          # drawn on the style, else found
            if box:
                extras = {**(extras or {}), "cam": box}
        need, got_h = int((job.get("options") or {}).get("quality") or 1080), int(job.get("height") or 0)
        clip["soft"] = bool(got_h and need > 1080 and got_h < need / 2)     # e.g. a 720p video with a zoomed-in cam
        opts = job.get("options") or {}
        spoken_words = near if near else [
            dict(w, s=w["s"] - off, e=w["e"] - off)
            for w in words
            if clip["start"] - 0.5 <= w["s"] <= clip["end"] + 0.5
        ]
        camp_obj = creators.campaign(who, job.get("campaign") or "") if (who or job.get("campaign")) else None
        camp_req = str(job.get("campaign_req") or opts.get("campaign_req") or (camp_obj or {}).get("brief") or "").strip()
        need_sx = (local.get("layout") or "blur") in ("crop", "gameplay", "podcast") and job.get("width") and job.get("height")
        dl = opts.get("dual_lang") or ""
        need_dual = bool(dl and raw and dl != tl and not (clip.get("dual_for") == span + [dl] and clip.get("dual_words")))
        need_vcap = not clip.get("social_caption")

        extras = {
            **(extras or {}),
            "orig_vol": clip.get("orig_vol") if "orig_vol" in clip else opts.get("orig_vol", 1.0),
            "music_vol": clip.get("music_vol") if "music_vol" in clip else opts.get("music_vol", 0.18),
        }
        if dl and raw and dl != tl and not need_dual and clip.get("dual_words"):
            extras = {**(extras or {}), "dual_words": [dict(w, s=w["s"] - off, e=w["e"] - off) for w in clip["dual_words"]]}
        if opts.get("watermark"):
            extras = {**(extras or {}), "watermark": opts["watermark"]}
        if opts.get("outro_text"):
            extras = {**(extras or {}), "outro_text": opts["outro_text"]}

        prep_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="clipprep")
        try:
            f_sx = prep_pool.submit(ctx.bind(facecam.speaker_track), src, float(clip["start"]), float(clip["end"]), int(job["width"]), int(job["height"])) if need_sx else None
            def _do_dual():
                try:
                    usage.set_context(job.get("creator"), job.get("title") or "")
                    dw, _ = brain.translate_captions(raw, dl, job.get("title") or "", "")
                    return dw
                except Exception:  # noqa: BLE001
                    return []
            def _do_vcap():
                usage.set_context(job.get("creator"), job.get("title") or "")
                clip_txt = " ".join(w.get("w", "") for w in spoken_words if w.get("w"))
                return brain.generate_quick_instagram_caption(
                    transcript=clip_txt,
                    title=clip.get("title") or job.get("title") or "",
                    hook=clip.get("hook") or "",
                    lang=job.get("lang") or opts.get("lang") or "en",
                    hashtags_hint=clip.get("hashtags"),
                    campaign_req=camp_req,
                )
            f_dual = prep_pool.submit(ctx.bind(_do_dual)) if need_dual else None
            f_vcap = prep_pool.submit(ctx.bind(_do_vcap)) if need_vcap else None
            if f_sx is not None:
                tr = f_sx.result()
                if tr:
                    longest = max(tr, key=lambda s: float(s.get("t1", 0)) - float(s.get("t0", 0)))
                    extras = {**(extras or {}), "speaker_x": float(longest["x"]), "speaker_track": tr}
            if f_dual is not None:
                draw_dual = f_dual.result()
                if draw_dual:
                    clip.update(dual_words=draw_dual, dual_for=span + [dl])
                    extras = {**(extras or {}), "dual_words": [dict(w, s=w["s"] - off, e=w["e"] - off) for w in draw_dual]}
            clip["stage"] = "Rendering"
            save(job)
            out = render.render_clip(src, d / "clips", clip["id"], local, near, job["width"], job["height"], extras=extras)
            clip["stage"] = "Finalizing"
            if f_vcap is not None:
                clip["social_caption"] = f_vcap.result()
        finally:
            prep_pool.shutdown(wait=False)
        clip_el = round(max(0.1, time.time() - t_clip0), 2)
        clip_dur = max(0.5, float(clip["end"]) - float(clip["start"]))
        clip.update(
            out,
            status="done",
            stage="Completed",
            finished_at=round(time.time(), 2),
            render_sec=clip_el,
            speed_x=round(clip_dur / clip_el, 1),
            version=clip.get("version", 0) + 1,
            error=None,
        )
        post = {k: clip[k] for k in ("title", "description", "hashtags", "hook", "start", "end", "score", "social_caption") if k in clip}
        (d / "clips" / f"{clip['id']}.json").write_text(json.dumps(post, indent=1), encoding="utf-8")
        if clip["version"] == 1:
            clip.setdefault("made_at", time.time())
            creators.log(job["creator"], f"Clip ready (score {clip.get('score', 0)}): {clip.get('title') or clip.get('hook') or clip['id']}")
            try:
                from . import notices
                if not job.get("_first_toast_sent"):
                    job["_first_toast_sent"] = True
                    c_lbl = clip.get("title") or clip.get("hook") or clip["id"]
                    notices.push_desktop("first_clip", "First clip ready!", f"{c_lbl[:80]} · {(job.get('title') or '')[:80]}")
            except Exception:  # noqa: BLE001
                pass
            try:
                from . import dedup
                src_u = (job.get("options") or {}).get("source_url") or (job.get("source") or {}).get("url") or ""
                dedup.register_clip(
                    job.get("user") or "u_local",
                    job["id"],
                    clip["id"],
                    spoken_words,
                    creator_id=job.get("creator") or "",
                    source_url=src_u,
                    title=clip.get("title") or clip.get("hook") or job.get("title") or "",
                    start=float(clip["start"]),
                    end=float(clip["end"]),
                )
            except Exception:  # noqa: BLE001
                pass
            save(job)
            for fn in on_clip_ready:
                try:
                    fn(job, clip)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
    except Exception as e:  # noqa: BLE001
        clip.update(status="error", error=safe.friendly(e, 400))
        creators.log(job["creator"], f"Clip failed: {safe.friendly(e, 200)}")
    save(job)


def _caption_words(job, clip, words, off):
    # Check if custom edited transcript is present for this clip
    if clip.get("custom_words"):
        return [dict(w, s=w["s"] - off, e=w["e"] - off) for w in clip["custom_words"]]

    opts = job.get("options") or {}
    lang = (opts.get("lang") or job.get("lang") or "en").lower()
    script = (opts.get("script") or job.get("script") or "auto").lower()
    output_lang = (opts.get("output_lang") or job.get("output_lang") or "original").lower()

    if script == "auto":
        target_script = "roman" if lang in ("auto", "en", "hinglish", "mr", "marathi") else "devanagari"
    else:
        target_script = script

    raw = [w for w in words if clip["start"] - 0.5 <= w["s"] <= clip["end"] + 0.5]

    if lang == "en" or target_script == "roman":
        cleaned = []
        for w in raw:
            wt = w.get("w", "")
            if roman.needs_roman(wt):
                wt = roman.to_roman(wt)
            cleaned.append(dict(w, w=wt))
        return [dict(w, s=w["s"] - off, e=w["e"] - off) for w in cleaned]

    return [dict(w, s=w["s"] - off, e=w["e"] - off) for w in raw]
CLIP_MINUTES = float(config.env("PEAKCUT_CLIP_MINUTES", "15"))     # the longest one clip may take to make


def _metrics(phase: str, eta_sec=None, detail: str = "", speed_label: str = "", done: int = 0, total: int = 0) -> dict:
    return {
        "phase": phase,
        "eta_sec": None if eta_sec is None else max(0, int(round(float(eta_sec)))),
        "eta_at": round(time.time(), 2),
        "detail": detail,
        "speed_label": speed_label,
        "done": int(done),
        "total": int(total),
    }


def _wait_for_clips(job, futures, began, workers):
    """Wait for a video's clips, updating real clip-by-clip progress and measured ETA."""
    left = list(futures)
    total_clips = max(1, len(left))
    base_prog = float(job.get("progress") or 0.75)
    finished_durs = []
    done_cnt = 0
    late = "This clip took too long and was stopped. Open it and click Retry to re-make."
    d = Path(job["dir"])
    clips_dir = d / "clips"
    while left:
        still = []
        changed = False
        for f, clip in left:
            cid = clip["id"]
            mp4_file = clips_dir / f"{cid}.mp4"
            jpg_file = clips_dir / f"{cid}.jpg"
            if f.done():
                try:
                    f.result()
                except Exception as e:
                    clip.update(status="error", error=safe.friendly(e, 300))
                    save(job)
                if mp4_file.is_file() and mp4_file.stat().st_size > 10000:
                    if not jpg_file.is_file() or jpg_file.stat().st_size < 100:
                        try:
                            from . import render
                            render.run(["ffmpeg", "-y", "-v", "error", "-ss", "0.5", "-i", str(mp4_file), "-frames:v", "1", "-q:v", "3", str(jpg_file)])
                        except Exception:
                            pass
                    clip.update(status="done", stage="Completed", file=f"{cid}.mp4", cover=f"{cid}.jpg", error=None)
                done_cnt += 1
                if began.get(cid):
                    finished_durs.append(max(0.4, time.time() - began[cid]))
                changed = True
                continue

            t = began.get(cid)
            if t and (time.time() - t > CLIP_MINUTES * 60):
                stalled_stage = clip.get("stage") or "Rendering"
                clip.update(status="error", stage="Failed", error=f"Clip stalled in stage '{stalled_stage}' and was stopped. Click Retry to re-make.")
                creators.log(job["creator"], f"Clip stopped after {CLIP_MINUTES:g} minutes in {stalled_stage}: {clip.get('title') or clip.get('hook') or cid}")
                done_cnt += 1
                changed = True
                continue
            still.append((f, clip))
        left = still
        if changed or left:
            rem = len(left)
            avg_s = (sum(finished_durs) / len(finished_durs)) if finished_durs else None
            eta_s = (rem / max(1, min(workers, max(1, rem)))) * avg_s if (avg_s is not None and rem > 0) else (0 if rem == 0 else None)
            prog = min(0.99, base_prog + (0.99 - base_prog) * (done_cnt / total_clips))
            det = f"{done_cnt}/{total_clips} clips · {workers} workers" + (f" · avg {avg_s:.1f}s/clip" if avg_s is not None else "")
            spd = f"{avg_s:.1f}s/clip" if avg_s is not None else f"{workers} workers"
            _set(job, stage=f"Rendering clips ({done_cnt}/{total_clips})", progress=round(prog, 3),
                 metrics=_metrics("render", eta_s, det, spd, done_cnt, total_clips))
        if left:
            time.sleep(0.5)


def _english_part(job, clip):
    """YouTube's English captions for just this clip, for a video in another language. Fetched once per video."""
    if (job.get("source") or {}).get("type") != "url":
        return None
    f = Path(job["dir"]) / "words_en.json"
    if f.is_file():
        en = json.loads(f.read_text(encoding="utf-8"))
    else:
        try:
            en = media.youtube_english_words(job["source"]["url"]) or []
        except Exception:  # noqa: BLE001 - YouTube often refuses its translations: the AI translates instead
            en = []
        f.write_text(json.dumps(en), encoding="utf-8")       # asked once per video, refused or not
    return [w for w in en if clip["start"] - 0.5 <= w["s"] <= clip["end"] + 0.5]


# ---------------------------------------------------------------- only the clips are kept
def _source_files(job) -> list:
    """The whole video (downloaded or uploaded) in this job's folder, if it is still there."""
    d = Path(job["dir"])
    found = {p for p in d.glob("source.*") if p.is_file()}
    for key in (job.get("source_path"), (job.get("source") or {}).get("path")):
        if key and Path(key).is_file() and Path(key).parent == d:
            found.add(Path(key))
    return [p for p in found if p.suffix.lower() not in (".json", ".txt")]


def tidies_sources() -> bool:
    """May KLYP STUDIO tidy people's files by itself? Off unless PEAKCUT_TIDY=1: then whole videos are deleted once their
    clips are made (each clip keeps its own stretch), clip stretches sharper than 1080p are made 1080p after a few
    days, and leftover stream pieces of finished recordings are deleted. Off, nothing is ever deleted or re-encoded."""
    return bool(getattr(config, "TIDY", False))


def slim(job, audio=None) -> int:
    """Delete a finished video's source, keeping what each clip needs: its own stretch of the video with a few
    seconds either side, so it can still be re-trimmed and re-made. Returns the bytes freed.

    A clip's stretch is cut without re-encoding, which lands on a keyframe a little before the asked time; where
    it really starts is found by matching its sound against the whole video's, as for long videos. If any clip's
    stretch cannot be made, the whole video is left alone. Only with PEAKCUT_TIDY=1."""
    if not tidies_sources() or job.get("kind") == "live":
        return 0
    if not job.get("clips") and time.time() - float(job.get("empty_since") or 0) < KEEP_EMPTY_DAYS * 86400:
        return 0                         # nothing was clipped: kept a while, in case they press "Clip anyway"
    if audio is None and job.get("status") in ("queued", "running", "live"):
        return 0                         # still being worked on (the pipeline itself calls with the audio, at its end)
    files = _source_files(job)
    if not files:
        return 0
    d = Path(job["dir"])
    src = Path(job["source_path"]) if job.get("source_path") and Path(job["source_path"]).is_file() else files[0]
    todo = [c for c in job.get("clips", []) if c.get("status") == "done" and not c.get("src")]
    if todo:
        if audio is None:
            wav = d / "slim.wav"
            try:
                media.extract_audio(src, wav)
                audio = media.load_audio(wav)
            finally:
                wav.unlink(missing_ok=True)
        made = []
        try:
            for clip in todo:
                want = max(0.0, clip["start"] - PAD)
                until = min(job.get("duration") or clip["end"] + PAD, clip["end"] + PAD)
                piece = d / "clips" / f"{clip['id']}.src{src.suffix.lower() or '.mp4'}"
                media.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{want:.2f}", "-t", f"{until - want:.2f}", "-i", str(src),
                           "-c", "copy", "-avoid_negative_ts", "make_zero", str(piece)], timeout=900)
                wav = d / "clips" / f"{clip['id']}.slim.wav"
                try:
                    media.extract_audio(piece, wav)
                    part = media.load_audio(wav)
                finally:
                    wav.unlink(missing_ok=True)
                meta = media.probe(piece)
                if meta["duration"] < (clip["end"] - clip["start"]) * 0.9:
                    raise RuntimeError("the kept stretch came out too short")
                off = media.find_offset(audio, part, want)
                made.append((clip, piece, round(off, 2), round(off + meta["duration"], 2)))
        except Exception:
            for _c, piece, _a, _b in made:
                piece.unlink(missing_ok=True)
            raise
        for clip, piece, a, b in made:
            clip.update(src=str(piece), src_offset=a, src_end=b)
        save(job)
    freed = 0
    for f in files:
        try:
            freed += f.stat().st_size
            f.unlink()
        except OSError:
            pass
    for f in list(d.glob("*.part")) + list(d.glob("*.ytdl")):
        f.unlink(missing_ok=True)
    return freed


SHRINK_DAYS = 3


def shrink_stretches(job) -> int:
    """A finished video's clips keep their stretch of the source so they can be re-made. Fetched sharper than 1080p
    for a style that zooms in, after SHRINK_DAYS each is made 1080p (same moments, same timing), so high quality
    rarely stays on the disk for long. Bytes freed. Only with PEAKCUT_TIDY=1."""
    if not tidies_sources():
        return 0
    freed = 0
    for c in job.get("clips") or []:
        src = Path(c.get("src") or "")
        if not src.is_file() or c.get("shrunk"):
            continue
        try:
            if media.probe(src)["height"] <= 1080:
                c["shrunk"] = True
                continue
            tmp = src.with_name(src.stem + ".1080" + src.suffix)
            media.run(["ffmpeg", "-y", "-v", "error", "-threads", "0", "-i", str(src), "-map", "0", "-vf", "scale=-2:1080:flags=fast_bilinear", "-c:v", "libx264",
                       "-preset", "superfast", "-crf", "20", "-c:a", "copy", str(tmp)], timeout=1800)
            before = src.stat().st_size
            tmp.replace(src)
            freed += max(0, before - src.stat().st_size)
            c["shrunk"] = True
        except Exception:  # noqa: BLE001 - left as it is
            pass
    if freed:
        save(job)
    return freed


def housekeep() -> dict:
    """Free the space that finished work no longer needs, for every account: whole videos whose clips are made,
    and the stream pieces left behind by recordings that a restart interrupted. Clips are never touched."""
    from . import live
    out = {"videos": 0, "recordings": 0, "bytes": 0}
    if not tidies_sources():             # off unless PEAKCUT_TIDY=1: nobody's files are touched
        return out
    for job in all_jobs():
        try:
            if job.get("status") in ("queued", "running", "live") or job["id"] in live.SESSIONS or job.get("recover") \
                    or job.get("resume") or job.get("remake"):
                continue
            if any(c.get("status") in ("queued", "rendering") for c in job.get("clips", [])):
                continue
            if job.get("kind") == "live":
                got = 0
                for f in (Path(job["dir"]) / "buffer").glob("*"):
                    try:
                        got += f.stat().st_size
                        f.unlink()
                    except OSError:
                        pass
                if got:
                    out["recordings"] += 1
                    out["bytes"] += got
            if time.time() - float(job.get("created") or 0) > SHRINK_DAYS * 86400:
                out["bytes"] += shrink_stretches(job)
            if job.get("kind") == "live":
                continue
            elif tidies_sources() and _source_files(job):
                token = ctx._uid.set(job["user"])
                try:
                    got = slim(job)
                finally:
                    ctx._uid.reset(token)
                if got:
                    out["videos"] += 1
                    out["bytes"] += got
        except Exception:  # noqa: BLE001 - one video that cannot be tidied is left as it is
            pass
    return out


def _housekeeping_loop():
    time.sleep(120)                      # after start-up has picked up interrupted work
    while True:
        try:
            got = housekeep()
            if got["bytes"]:
                print(f"[KLYP STUDIO] housekeeping freed {got['bytes'] / 1e9:.1f} GB: {got['videos']} finished videos, "
                      f"{got['recordings']} old recordings", flush=True)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        time.sleep(6 * 3600)


LONG_VIDEO = 40 * 60   # above this, fetch only the pieces that become clips
KEEP_EMPTY_DAYS = 3    # a video with no clips keeps its source this long, for "Clip anyway"
PAD = 8                # seconds kept either side of a fetched piece, so clips can be re-trimmed


def _piece_again(job, clip):
    """Remaking a clip whose own piece of the video was never fetched (its first try failed) and whose whole video
    is not here: fetch the piece now, cut exactly at the asked time, so no sound matching is needed."""
    src = job.get("source") or {}
    if src.get("type") != "url" or not src.get("url"):
        raise RuntimeError("The original video is no longer here, so this clip can't be made again. Add the video again.")
    d = Path(job["dir"])
    if media.is_gdrive(src["url"]):
        try:
            whole = media.download(src["url"], d, int(job["options"]["quality"]))
            meta = media.probe(whole)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"Could not fetch this Google Drive video again: {safe.friendly(e, 250)}") from e
        job["source_path"] = str(whole)
        job.setdefault("width", meta["width"])
        job.setdefault("height", meta["height"])
        clip.update(src=str(whole), src_offset=0.0, src_end=round(meta["duration"], 2))
        clip["end"] = min(clip["end"], clip["src_end"])
        return
    want = max(0.0, clip["start"] - PAD)
    until = clip["end"] + PAD if not job.get("duration") else min(job["duration"], clip["end"] + PAD)
    try:
        piece = media.download_section(src["url"], d / "clips", f"{clip['id']}.src", want, until,
                                       int(job["options"]["quality"]), exact=True)
        meta = media.probe(piece)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"Could not fetch this part of the video: {safe.friendly(e, 250)}") from e
    clip.update(src=str(piece), src_offset=round(want, 2), src_end=round(want + meta["duration"], 2))
    clip["end"] = min(clip["end"], clip["src_end"])
    job.setdefault("width", meta["width"])
    job.setdefault("height", meta["height"])


PIECE_TRIES = (0, 20, 60)   # seconds waited before each try at a clip's stretch


def _fetch_piece(job, clip, full_audio):
    """Long videos: download just this clip's stretch and pin down exactly where it starts. Tried a few times, a
    little apart (YouTube now and then refuses one stretch, or every download for a few minutes)."""
    for i, wait in enumerate(PIECE_TRIES):
        if wait:
            time.sleep(wait)
            if job.get("cancel_asked"):
                break
        clip.update(status="rendering" if clip.get("status") == "error" else clip.get("status"), error=None)
        _fetch_piece_once(job, clip, full_audio)
        if clip.get("status") != "error":
            return
        if i < len(PIECE_TRIES) - 1:
            media._yt_refused_until = 0.0          # the next try asks YouTube again, every way
            media._ROUTE_REFUSED.clear()


def _fetch_piece_once(job, clip, full_audio):
    d = Path(job["dir"])
    o = job["options"]
    try:
        # enough either side for the AI to hear where the moment really starts and what it builds up to after
        want = max(0.0, clip["start"] - max(PAD, HEAR_BEFORE))
        until = min(job["duration"], clip["end"] + max(PAD, HEAR_AFTER + 2))
        stem = f"{clip['id']}.src"
        for old in (d / "clips").glob(f"{clip['id']}.src*.*"):   # an earlier try's file (often the kept copy itself)
            try:
                old.unlink(missing_ok=True)
            except OSError:                        # still open (being played): this try writes under a new name
                stem = f"{clip['id']}.src{int(time.time())}"
        # with no sound of the whole video to match against (a clip made again later), it is cut at exactly `want`
        exact = len(full_audio) == 0
        piece = media.download_section(job["source"]["url"], d / "clips", stem, want, until, int(o["quality"]), exact=exact)
        part = None
        if not exact:
            wav = d / "clips" / f"{clip['id']}.wav"
            media.extract_audio(piece, wav)
            part = media.load_audio(wav)
            wav.unlink(missing_ok=True)
        meta = media.probe(piece)
        off = want if exact else media.find_offset(full_audio, part, want)
        clip.update(src=str(piece), src_offset=round(off, 2), src_end=round(off + meta["duration"], 2))
        clip["start"], clip["end"] = max(clip["start"], clip["src_offset"]), min(clip["end"], clip["src_end"])
        job.setdefault("width", meta["width"])
        job.setdefault("height", meta["height"])
    except media.YouTubeBlocked:
        clip.update(status="error", error="YouTube didn't send this part of the video just now. Press Try again in a few minutes.")
    except Exception as e:  # noqa: BLE001
        clip.update(status="error", error=f"Could not fetch this part of the video: {safe.friendly(e, 250)}")


BLOCK = 4 * 60          # stream long videos into AI + rendering in 4-min blocks for low time-to-first-clip
PROGRESSIVE_FROM = 4 * 60


def _covers(words: list, start: float, end: float) -> bool:
    """Is a borrowed transcript good enough to find clips with? It has to reach the end of the part being clipped
    and have a normal amount of talking in it; otherwise our own model writes the transcript."""
    inside = [w for w in words if start <= w["s"] <= end]
    minutes = max(0.5, (end - start) / 60)
    return len(inside) >= 25 * minutes and inside[-1]["s"] >= start + 0.85 * (end - start)


def _facecam(job) -> list | None:
    """Where the webcam is in the source: once for the whole video, for every clip of it.

    Only a sure answer is used. A box that is a scoreboard drawn over the game would
    put a picture of a scoreboard in the corner of the clip. One frame is also shown to
    the AI, which tells a person from a game character better than any measurement can;
    what it says is measured again on the picture, so it cannot do any harm."""
    path = job.get("source_path")
    if not path or not Path(path).is_file():
        return None
    try:
        box = facecam.detect(path, ask=brain.look_for_facecam)
    except Exception:  # noqa: BLE001 - a missing facecam is not a failure
        return None
    if not box or box.get("conf") != "high":
        return None
    job["facecam"] = [box["x"], box["y"], box["w"], box["h"]]
    return job["facecam"]


def _run_job(job):
    from concurrent.futures import ThreadPoolExecutor
    d = Path(job["dir"])
    o = job["options"]
    src = job["source"]
    # Which game this is: what the creator set, or what the title says. It decides the extra rules the AI
    # reads and the tags every post carries.
    game = job.get("game") or ""
    if not game and job.get("creator"):
        try:
            game = (creators.get(job["creator"]) or {}).get("game") or ""
        except Exception:  # noqa: BLE001
            game = ""
    if not game:
        game = games.detect(job["title"], src.get("name"))[0] or ""
    if game and job.get("game") != game:
        job["game"] = game
    from . import performance
    t0 = time.time()
    job["started_at"] = t0
    performance.set_runtime(current_task=f"{job.get('title') or src.get('name') or 'Video'}: Starting")
    notes = []
    if is_cancelled(job["id"]):
        _set(job, status="cancelled", stage="Cancelled", error="Job was cancelled by user.")
        bulk.update_item_from_job(job["id"], "cancelled", "Cancelled by user.")
        return
    if o.get("bulk_batch_id") and bulk.is_batch_paused(o["bulk_batch_id"]):
        _set(job, status="queued", stage="Paused in bulk queue")
        bulk.update_item_from_job(job["id"], "paused", "")
        return
    face = False       # where the webcam is in the source, found once; False means not looked for yet
    usage.set_context(job["creator"], job["title"] or src.get("name"))
    resuming = bool(job.pop("resume", False)) and (d / "words.json").is_file()
    cached_words = bool(o.get("cached_words")) and not resuming and (d / "words.json").is_file()
    # "Clip anyway": the transcript is already written; only the moments are picked again, and the AI must return
    # the best there are instead of none
    forcing = bool(o.get("force")) and not resuming and (d / "words.json").is_file()
    if resuming:   # after a restart: keep the transcript parts, clips and AI answers already made, and carry on
        _set(job, status="running", stage="Picking up where it stopped", error=None)
    elif forcing or cached_words:
        _set(job, status="running", stage="Reusing cached video & transcript", progress=0.05, error=None, clips=[], done_blocks=0)
    else:
        _set(job, status="running", stage="Getting the audio", progress=0.03, error=None, clips=[], ai={}, done_blocks=0)
    speech = o.get("lang") if fetch_model.known(o.get("lang")) else "auto"   # the language spoken
    if speech == "en":
        title_str = f"{job.get('title') or ''} {src.get('name') or ''}"
        title_toks = [{"w": t} for t in title_str.split()]
        if brain.looks_hinglish(title_toks) or any(roman.needs_roman(t["w"]) for t in title_toks):
            speech = "hinglish"
    if not forcing and not cached_words:
        if speech == fetch_model.DEFAULT and not transcribe.model_ready() and not transcribe.REMOTE:
            _set(job, stage="Getting the speech model (one time, about 480 MB)")
            fetch_model.ensure()
            _set(job, stage="Getting the audio")
        could_borrow = src["type"] == "url" and config.YT_TRANSCRIPT and media.is_youtube(src["url"])
        if speech != fetch_model.DEFAULT and not transcribe.REMOTE and not could_borrow and fetch_model.status(speech) == "missing":
            fetch_model.ensure(speech, start=False)      # says what to do, before any time is spent on the download
    fetch = ThreadPoolExecutor(1)
    video = None
    reused_words = False
    is_gd_url = src["type"] == "url" and media.is_gdrive(src["url"])
    gd_downloaded_video = None
    existing_src = (
        sources.find_by_drive_or_url(job["user"], str(o.get("drive_file_id") or ""), o.get("source_url") or src["url"])
        if src["type"] == "url" else None
    )
    drive_modified = bool(
        existing_src
        and o.get("drive_modified_at")
        and existing_src.get("drive_modified_at")
        and str(o["drive_modified_at"]) != str(existing_src.get("drive_modified_at"))
    )
    reused_file = existing_src.get("local_file_path") if (existing_src and not o.get("force_reimport") and not drive_modified) else ""
    if src["type"] == "url":
        if reused_file and Path(reused_file).is_file():
            pieces, audio_file = False, Path(reused_file)
            info = media.probe(audio_file)
            _set(job, title=existing_src.get("title") or audio_file.stem, duration=info["duration"],
                 source_path=str(audio_file), width=info["width"], height=info["height"],
                 stage="Reusing saved video source")
            if not job.get("thumb") and media.save_thumb(d, video=audio_file):
                _set(job, thumb=True)
        else:
            meta = media.info(src["url"])
            if meta["kind"] != "video":
                raise RuntimeError("That link is a channel or playlist, not a single video. Paste the link of one video.")
            if meta.get("duration") and ((o["range_end"] or meta["duration"]) - (o["range_start"] or 0)) > config.MAX_VIDEO_HOURS * 3600:
                raise RuntimeError(f"That is longer than {config.MAX_VIDEO_HOURS:g} hours. Choose a shorter part of it under Options.")
            if meta["is_live"]:
                raise RuntimeError("This link is a live stream, so it would never finish downloading. Open the creator, "
                                   "put this link under Setup, and press Start recording instead.")
            _set(job, title=meta["title"], uploader=meta["uploader"], duration=meta["duration"])
            if not is_gd_url and not job.get("thumb") and media.save_thumb(d, url=src["url"]):
                _set(job, thumb=True)
            usage.set_context(job["creator"], meta["title"])
            if is_gd_url:
                seen = [-1.0]

                def got_gd(p, speed_bps=0.0, dl=0, tot=0):
                    if p - seen[0] >= 0.02 or p >= 1:
                        seen[0] = p
                        pct = int(round(max(0.0, min(1.0, p)) * 100))
                        spd = f"{speed_bps / (1024 * 1024):.1f} MB/s" if speed_bps >= 1024 * 1024 else (
                            f"{speed_bps / 1024:.0f} KB/s" if speed_bps >= 1024 else "")
                        eta_s = ((tot - dl) / speed_bps) if (tot > dl and speed_bps > 1024) else None
                        det = f"{dl / 1e6:.1f} / {tot / 1e6:.1f} MB" if tot > 0 else f"{pct}%"
                        _set(job, stage=f"Downloading from Google Drive ({pct}%{' · ' + spd if spd else ''})",
                             progress=0.03 + 0.1 * p,
                             metrics=_metrics("download", eta_s, det, spd, dl, tot))

                with _DL_SEM:
                    gd_downloaded_video = media.download(src["url"], d, int(o["quality"]), on_status=got_gd, cancel_check=lambda: is_cancelled(job["id"]))
                _set(job, stage="Validating downloaded video", progress=0.14)
                info = media.probe(gd_downloaded_video)
                if ((o["range_end"] or info["duration"]) - (o["range_start"] or 0)) > config.MAX_VIDEO_HOURS * 3600:
                    raise RuntimeError(f"That video is longer than {config.MAX_VIDEO_HOURS:g} hours, which is the limit.")
                pieces = False
                audio_file = gd_downloaded_video
                _set(job, source_path=str(gd_downloaded_video), width=info["width"], height=info["height"],
                     duration=info["duration"], title=meta.get("title") or gd_downloaded_video.stem)
                if not job.get("thumb") and media.save_thumb(d, video=gd_downloaded_video):
                    _set(job, thumb=True)
            else:
                span = (o["range_end"] or meta["duration"]) - (o["range_start"] or 0)
                # long videos, and styles that zoom in (they need more than 1080p): only each clip's stretch is fetched,
                # at that quality, never the whole video
                pieces = span > LONG_VIDEO or meta["duration"] <= 0 or int(o["quality"]) > 1080
                if not pieces:  # shorter video: fetch all of it in the background while the audio is worked on
                    video = fetch.submit(media.download, src["url"], d, int(o["quality"]))
                seen = [-1.0]

                def got(p, speed_bps=0.0, dl=0, tot=0):
                    if p - seen[0] >= 0.02 or p >= 1:
                        seen[0] = p
                        pct = int(round(max(0.0, min(1.0, p)) * 100))
                        spd = f"{speed_bps / (1024 * 1024):.1f} MB/s" if speed_bps >= 1024 * 1024 else (
                            f"{speed_bps / 1024:.0f} KB/s" if speed_bps >= 1024 else "")
                        eta_s = ((tot - dl) / speed_bps) if (tot > dl and speed_bps > 1024) else None
                        det = f"{dl / 1e6:.1f} / {tot / 1e6:.1f} MB" if tot > 0 else f"{pct}%"
                        _set(job, stage=f"Getting the audio ({pct}%{' · ' + spd if spd else ''})",
                             progress=0.03 + 0.1 * p,
                             metrics=_metrics("download", eta_s, det, spd, dl, tot))

                with _DL_SEM:
                    audio_file = media.download_audio(src["url"], d, on_status=got)
    else:
        pieces, audio_file = False, Path(src["path"])
        info = media.probe(audio_file)
        if info["duration"] > config.MAX_VIDEO_HOURS * 3600:
            raise RuntimeError(f"That video is longer than {config.MAX_VIDEO_HOURS:g} hours, which is the limit.")
        _set(job, source_path=str(audio_file), width=info["width"], height=info["height"], duration=info["duration"])
        if not job.get("thumb") and media.save_thumb(d, video=audio_file):
            _set(job, thumb=True)
    wav = d / "audio.wav"
    media.extract_audio(audio_file, wav)
    audio = media.load_audio(wav)
    wav.unlink(missing_ok=True)
    kept_source = job.get("source_path") or ""
    if src["type"] == "url" and str(audio_file) != kept_source and not (existing_src and existing_src.get("local_file_path") and str(audio_file) == existing_src.get("local_file_path")):
        audio_file.unlink(missing_ok=True)
    if not job["duration"]:
        job["duration"] = len(audio) / 16000
    lo = int((o["range_start"] or 0) * 16000)
    hi = min(len(audio), int(o["range_end"] * 16000)) if o["range_end"] else len(audio)
    span = (hi - lo) / 16000
    db = media.loudness_per_second(audio[lo:hi])

    vlock, vstate = threading.Lock(), ({"path": gd_downloaded_video} if gd_downloaded_video else {})
    if o.get("import_only"):
        try:
            src_url = (src.get("url") if src.get("type") == "url" else f"file://{src.get('name') or job['id']}")
            if o.get("source_url"):
                src_url = o["source_url"]
            gd_meta = gdrive.parse_gdrive_url(src_url) if media.is_gdrive(src_url) else {}
            src_disk_sz = 0
            try:
                if job.get("source_path") and Path(job["source_path"]).is_file():
                    src_disk_sz = Path(job["source_path"]).stat().st_size
            except OSError:
                src_disk_sz = 0
            s_rec = sources.upsert_source(
                uid=job["user"],
                url=src_url,
                title=job.get("title") or src.get("name") or "Untitled Video",
                platform=sources.detect_platform(src_url),
                local_file_path=job.get("source_path") or "",
                duration=float(job.get("duration") or 0.0),
                file_size_bytes=int(o.get("drive_size_bytes") or src_disk_sz or 0),
                drive_file_id=str(o.get("drive_file_id") or gd_meta.get("file_id") or ""),
                drive_modified_at=str(o.get("drive_modified_at") or ""),
            )
            bulk.update_item_from_job(job["id"], "done", "", source_id=s_rec["id"])
        except Exception:  # noqa: BLE001
            pass
        _set(job, status="done", stage="Downloaded to Video Sources", progress=1.0, took=round(time.time() - t0))
        del audio
        return

    def whole_video():
        """Wait for the background download once; retry it, or give up and use pieces."""
        with vlock:
            if "path" not in vstate:
                path = None
                try:
                    path = video.result()
                except Exception as e:  # noqa: BLE001 - sites sometimes refuse a download
                    notes.append(f"Video download refused once ({str(e)[-80:]}), retrying")
                    try:
                        path = media.download(src["url"], d, int(o["quality"]))
                    except Exception as e2:  # noqa: BLE001
                        notes.append(f"Whole-video download failed ({str(e2)[-80:]}), fetching clip parts instead")
                if path:
                    info = media.probe(path)
                    job.update(source_path=str(path), width=info["width"], height=info["height"])
                vstate["path"] = path
            return vstate["path"]

    exact = {}      # clip id -> (from, to, words): our own model's words for just that clip

    began = {}      # clip id -> when work on it started

    def make(clip, words_now):
        began[clip["id"]] = time.time()
        clip["started_at"] = round(began[clip["id"]], 2)
        if src["type"] == "url" and (pieces or not whole_video()):
            clip["status"] = "rendering"
            clip["stage"] = "Extracting"
            save(job)
            _fetch_piece(job, clip, audio)
        if clip["status"] != "error" and clip.get("captions", True) and yt:
            # the clip was found with YouTube's transcript; listen locally if needed so word timings are accurate
            a0, b0 = max(lo, int((clip["start"] - 1.5) * 16000)), min(hi, int((clip["end"] + 1.5) * 16000))
            tw = []
            try:
                asr_hint = yt_model or yt_code or speech or "auto"
                if len(audio[a0:b0]) >= 1600:
                    tw = [dict(w, s=round(w["s"] + a0 / 16000, 2), e=round(w["e"] + a0 / 16000, 2))
                          for w in transcribe.transcribe(audio[a0:b0], lang=asr_hint)]
            except Exception:  # noqa: BLE001
                tw = []
            if len(tw) >= 3:
                exact[clip["id"]] = (a0 / 16000, b0 / 16000, tw)
                words_now = tw
        if clip["status"] != "error":
            render_one(job, clip, words_now)

    from . import performance
    lim = performance.concurrency_limits()
    renders = ThreadPoolExecutor(max(1, min(12, int(lim.get("render_workers", 8)))))
    futures = []
    step = BLOCK * 16000 if span > PROGRESSIVE_FROM else hi - lo
    blocks = [(x, min(hi, x + step)) for x in range(lo, hi, step)] or [(lo, hi)]
    words, tokens, model = [], 0, None
    done_blocks = 0
    yt = None
    if src["type"] == "url" and config.YT_TRANSCRIPT and media.is_youtube(src["url"]) and not forcing:
        try:
            yt = media.youtube_words(src["url"])
        except Exception:  # noqa: BLE001 - no transcript to borrow: ours is written as usual
            yt = None
        if yt and not _covers(yt[0], lo / 16000, hi / 16000):
            yt = None
        # Strict language matching: only borrow YouTube transcript if it matches user's chosen language mode
        if yt:
            yt_lang = (yt[1] or "").lower().split("-")[0]
            if speech != "auto":
                if speech == "en" and yt_lang != "en":
                    # User explicitly selected English, but YouTube provided Hindi or another language:
                    # Reject YouTube transcript so our local model writes an accurate English transcript.
                    yt = None
                elif speech in ("hi", "mr") and yt_lang != speech:
                    yt = None
                elif speech == "hinglish":
                    # YouTube does not generate native Roman Hinglish; run local transcription
                    yt = None
        job["transcript_from"] = "youtube" if yt else "own"
    if not forcing:
        job["lang"] = yt[1].lower().split("-")[0] if (yt and speech == "auto") else speech
    job["speech_lang"] = speech
    job["script"] = o.get("script") or "auto"
    job["output_lang"] = o.get("output_lang") or "original"
    # A clip found with YouTube's transcript gets its on-screen words from our own model, when there is one here
    # for the language YouTube says was spoken (English always; others once they are downloaded).
    yt_code = (yt[1].lower().split("-")[0] if yt else "")
    yt_model = yt_code if fetch_model.known(yt_code) and (yt_code == fetch_model.DEFAULT or fetch_model.ready(yt_code)) else ""
    if not yt and not forcing and not cached_words and speech != fetch_model.DEFAULT and not transcribe.REMOTE and not fetch_model.ready(speech):
        if fetch_model.state[speech]["doing"]:
            _set(job, stage=f"Waiting for the {fetch_model.label(speech)} speech model to finish downloading")
        fetch_model.ensure(speech, start=False)      # waits for a download already running, else says what to do
    if not forcing and not cached_words and not resuming and not o.get("force_reimport") and not drive_modified and existing_src and existing_src.get("words_path") and Path(existing_src["words_path"]).is_file():
        try:
            shutil.copy2(existing_src["words_path"], d / "words.json")
            words = json.loads((d / "words.json").read_text(encoding="utf-8"))
            if words:
                reused_words = True
                job["transcript_from"] = "cached_source"
        except (OSError, ValueError):
            words = []
    if forcing or cached_words:
        try:
            words = json.loads((d / "words.json").read_text(encoding="utf-8"))
        except ValueError:
            words = []
    if resuming:
        try:
            words = json.loads((d / "words.json").read_text(encoding="utf-8"))
        except ValueError:
            words = []
        done_blocks = min(int(job.get("done_blocks", 0)), len(blocks)) if words else 0
        tokens, model = int((job.get("ai") or {}).get("tokens", 0)), (job.get("ai") or {}).get("model")
        if done_blocks < len(blocks):     # words past the last finished part are transcribed again
            cut = blocks[done_blocks][0] / 16000
            words = [w for w in words if w["s"] < cut]
        pending_clips = sorted(
            [c for c in job["clips"] if c.get("status") not in ("done", "error", "dropped")],
            key=lambda c: -float(c.get("score") or 0),
        )
        for c in pending_clips:            # clips found before the restart: highest-scored clip dispatched first
            c["status"] = "queued"
            c["stage"] = "Queued"
            futures.append((renders.submit(ctx.bind(make), c, list(words)), c))
        save(job)
    # Transcribe one block at a time on GPU (ahead=1) so RTX 4050 BatchedInferencePipeline never contends
    # with itself, while overlapping the next block's transcription with AI clip-finding and FFmpeg rendering.
    ahead = ThreadPoolExecutor(1, thread_name_prefix="ahead")
    heard, now_on = {}, [done_blocks]
    tr_t0 = [time.time()]

    def hear(i):
        if i < len(blocks) and i >= done_blocks and i not in heard:
            a_, b_ = blocks[i]
            last = [0.0]

            def tp(p, i=i, a_=a_, b_=b_):
                if now_on[0] == i and p - last[0] > 0.04:      # only the part being shown moves the bar
                    last[0] = p
                    done_aud = max(0.0, ((a_ - lo) + p * (b_ - a_)) / 16000)
                    el_tr = time.time() - tr_t0[0]
                    rate = (done_aud / el_tr) if (done_aud >= 4.0 and el_tr >= 1.0) else None
                    eta_s = (max(0.0, span - done_aud) / rate) if rate and rate > 0.05 else None
                    spd_lbl = f"{rate:.1f}x RT" if rate else ""
                    dev = performance._runtime.get("inference_device") or "CUDA/CPU"
                    det = f"Block {i + 1}/{len(blocks)} · {dev}" + (f" · {spd_lbl}" if spd_lbl else "")
                    _set(job, progress=max(job["progress"], 0.14 + 0.62 * (done_aud / max(1.0, span))),
                         metrics=_metrics("transcribe", eta_s, det, spd_lbl, int(done_aud), int(span)))
            heard[i] = ahead.submit(ctx.bind(transcribe.transcribe), audio[a_:b_], tp, speech)

    # Pre-queue first 3 blocks immediately to keep GPU/CPU saturated
    if not forcing and not cached_words and not yt:
        for pre_i in range(done_blocks, min(len(blocks), done_blocks + 3)):
            hear(pre_i)

    # The ad breaks and static screens of the whole video, found once. It reads the video end to end,
    # so it is done here rather than for each clip, and only when asked for.
    statics = quality.static_ranges(job.get("source_path") or "") if config.SKIP_STATIC else []
    for bi, (a, b) in enumerate(blocks):
        if is_cancelled(job["id"]):
            _set(job, status="cancelled", stage="Cancelled", error="Job was cancelled by user.")
            return
        if bi < done_blocks:
            continue                      # transcribed and checked by the AI before the restart
        shift = a / 16000
        where = f" (block {bi + 1}/{len(blocks)})" if len(blocks) > 1 else ""
        if forcing or reused_words or cached_words:
            _set(job, stage="Looking closely for the best moments" + where,
                 metrics=_metrics("ai", None, f"Block {bi + 1}/{len(blocks)}", "", bi + 1, len(blocks)))
            bw = [dict(w, s=round(w["s"] - shift, 2), e=round(w["e"] - shift, 2)) for w in words if a / 16000 <= w["s"] < b / 16000]
        elif yt:
            _set(job, stage="Reading the transcript" + where,
                 metrics=_metrics("transcribe", None, f"YouTube transcript · Block {bi + 1}/{len(blocks)}", "", bi + 1, len(blocks)))
            bw = [dict(w, s=round(w["s"] - shift, 2), e=round(w["e"] - shift, 2)) for w in yt[0] if a / 16000 <= w["s"] < b / 16000]
        else:
            _set(job, stage="Writing the transcript" + where,
                 metrics=_metrics("transcribe", None, f"Block {bi + 1}/{len(blocks)} · Preparing speech engine", "", bi + 1, len(blocks)))
            now_on[0] = bi
            with _ASR_SEM:
                hear(bi)
                hear(bi + 1)
                hear(bi + 2)
                bw = heard.pop(bi).result()
        done_aud_b = (b - lo) / 16000
        el_tr = time.time() - tr_t0[0]
        rate = (done_aud_b / el_tr) if (not yt and not forcing and not cached_words and done_aud_b >= 4.0 and el_tr >= 1.0) else None
        eta_b = (max(0.0, span - done_aud_b) / rate) if rate and rate > 0.05 else None
        _set(job, progress=max(job["progress"], 0.14 + 0.62 * ((b - lo) / max(1, hi - lo))),
             metrics=_metrics("ai", eta_b, f"Finding clips · Block {bi + 1}/{len(blocks)}", f"{rate:.1f}x RT" if rate else "", bi + 1, len(blocks)))
        if not forcing and not reused_words and not cached_words:
            words += [dict(w, s=round(w["s"] + shift, 2), e=round(w["e"] + shift, 2)) for w in bw]
            (d / "words.json").write_text(json.dumps(words), encoding="utf-8")
        _set(job, stage=("Looking closely for the best moments" if forcing else "Finding the best moments") + where, word_count=len(words))
        left = int(o["max_clips"]) - len(job["clips"])
        if left <= 0 or len(bw) < 8:
            job["done_blocks"] = bi + 1
            save(job)
            continue
        quota = max(1, math.ceil(left / (len(blocks) - bi)))
        s0 = int((a - lo) / 16000)
        local_avoid = None
        if o.get("avoid_intervals"):
            local_avoid = [[float(iv[0]) - shift, float(iv[1]) - shift] for iv in o["avoid_intervals"]
                           if isinstance(iv, (list, tuple)) and len(iv) >= 2]
        try:
            with _AI_SEM:
                found, ai = brain.find_clips(bw, db[s0: s0 + int((b - a) / 16000) + 1], (b - a) / 16000, job["title"],
                                             job["uploader"], quota, int(o["min_len"]), int(o["max_len"]), notes.append,
                                             game=game, force=bool(o.get("force")), focus=o.get("focus") or o.get("campaign_req") or "",
                                             avoid_ranges=local_avoid)
        except brain.NoAI as e:
            if not job["clips"]:
                raise RuntimeError(f"No clips were made. {e}") from e
            notes.append("Part of the video was skipped because the AI stopped answering.")
            found, ai = [], {}
        tokens += ai.get("tokens", 0)
        model = ai.get("model") or model
        if ai.get("note"):
            notes.append(ai["note"])
        if found and statics:
            # A commercial or a "be right back" slate is not a clip. Any clip that sits mostly inside one
            # is dropped.
            keep = []
            for c in found:
                a_s, b_s = c["start"] + shift, c["end"] + shift
                inside = quality.static_overlap(a_s, b_s, statics)
                if inside > 0.5 * max(1.0, b_s - a_s):
                    notes.append(f"A clip from {round(a_s)}s was left out: it sat in an ad break or a static screen.")
                else:
                    keep.append(c)
            found = keep
        if found and o.get("dedup_guard", True) and not o.get("force"):
            from . import dedup
            src_u = o.get("source_url") or (src.get("url") if src.get("type") == "url" else "")
            unique_found = []
            for c in found:
                a_s, b_s = float(c["start"]) + shift, float(c["end"]) + shift
                cw = [w for w in words if a_s - 0.3 <= w["s"] <= b_s + 0.3]
                if not cw:
                    cw = [w for w in bw if c["start"] - 0.3 <= w["s"] <= c["end"] + 0.3]
                pcm_part = audio[max(0, int(a_s * 16000)):min(len(audio), int(b_s * 16000))] if len(audio) else None
                dup = dedup.check_duplicate(job["user"], cw, pcm_slice=pcm_part, source_url=src_u, start=a_s, end=b_s, job_id=job["id"])
                if dup and dup.get("score", 0) >= 0.72:
                    notes.append(f"Skipped duplicate clip at {round(a_s)}s ({dup['reason']} · {dup.get('match_title') or dup.get('match_job_id')}).")
                    continue
                if dup:
                    c["dedup_warning"] = f"Similar to existing clip ({int(round(dup['score'] * 100))}% match)"
                unique_found.append(c)
            found = unique_found
        for c in sorted(found, key=lambda x: -float(x.get("score") or 0)):
            c.update(id=f"clip{len(job['clips']) + 1:02d}", start=round(c["start"] + shift, 2),
                     end=round(c["end"] + shift, 2), style=o["style"], layout=o["layout"],
                     captions=o.get("captions", True), status="queued", stage="Candidate detected", version=0)
            if o.get("look"):
                c.update(look=o["look"], template=o.get("template", ""))
            if o.get("hook_text"):        # the person's own big text, on every clip, in place of the AI's
                c["hook"] = o["hook_text"]
            if o.get("description_text"):  # ...and their own description, exactly as written
                c["description"], c["fixed_description"] = o["description_text"], True
            else:                          # no description of their own: 3 to 5 fitting hashtags go at the end of the AI's
                hashtags.apply(c, words, job["title"], job["uploader"], game)
            # Only the gameplay layout uses a webcam, so it is only looked for then, and only once: a
            # stream with no webcam is not looked for again on every clip of it.
            if o["layout"] == "gameplay" and face is False:
                face = _facecam(job)
            if face:
                c["facecam"] = face
            job["clips"].append(c)
            futures.append((renders.submit(ctx.bind(make), c, list(words)), c))
        job["ai"] = {"model": model, "tokens": tokens, "note": "", "log": notes[-5:]}
        job["done_blocks"] = bi + 1       # a restart from here on carries on with the next part
        save(job)
    if futures:
        _set(job, stage=f"Rendering {len(futures)} clips ({renders._max_workers} workers)",
             progress=max(job["progress"], 0.76),
             metrics=_metrics("render", None, f"0/{len(futures)} clips · {renders._max_workers} parallel workers", f"{renders._max_workers} workers", 0, len(futures)))
    _wait_for_clips(job, futures, began, renders._max_workers)
    if exact:           # keep our own words for the clips in the saved transcript, so editing a clip later uses them
        for a_s, b_s, tw in exact.values():
            words = [w for w in words if not a_s <= w["s"] < b_s] + tw
        words.sort(key=lambda w: w["s"])
        (d / "words.json").write_text(json.dumps(words), encoding="utf-8")
    renders.shutdown(wait=False)
    ahead.shutdown(wait=False)
    fetch.shutdown(wait=False)
    o.pop("force", None)
    clips = [c for c in job["clips"] if c.get("status") != "dropped"]
    if not clips:
        job["empty_since"] = time.time()     # its source is kept a few days, for "Clip anyway"
    job["ai"] = {"model": model, "tokens": tokens, "log": notes[-5:], "note": ""}
    stage = "Done" if clips else ("No new unused moments left to clip (all strong moments already clipped)" if o.get("avoid_intervals") else "Done, but nothing clip-worthy was found")
    if forcing and not clips:
        stage = "Done, but there was no speech to clip"
    _set(job, status="done", stage=stage, progress=1.0, took=round(time.time() - t0),
         metrics=_metrics("done", 0, f"{len(clips)} clips ready in {round(time.time() - t0)}s", "", len(clips), len(clips)))
    s_id_recorded = ""
    try:
        src_url = (src.get("url") if src.get("type") == "url" else f"file://{src.get('name') or job['id']}")
        if o.get("source_url"):
            src_url = o["source_url"]
        w_file = d / "words.json"
        gd_meta = gdrive.parse_gdrive_url(src_url) if media.is_gdrive(src_url) else {}
        src_disk_sz = 0
        try:
            if job.get("source_path") and Path(job["source_path"]).is_file():
                src_disk_sz = Path(job["source_path"]).stat().st_size
        except OSError:
            src_disk_sz = 0
        s_rec = sources.upsert_source(
            uid=job["user"],
            url=src_url,
            title=job.get("title") or src.get("name") or "Untitled Video",
            platform=sources.detect_platform(src_url),
            local_file_path=job.get("source_path") or "",
            duration=float(job.get("duration") or 0.0),
            words_path=str(w_file) if w_file.is_file() else "",
            file_size_bytes=int(o.get("drive_size_bytes") or src_disk_sz or 0),
            drive_file_id=str(o.get("drive_file_id") or gd_meta.get("file_id") or ""),
            drive_modified_at=str(o.get("drive_modified_at") or ""),
        )
        s_id_recorded = s_rec["id"]
        ivs = [[c["start"], c["end"]] for c in clips]
        sources.record_batch(job["user"], s_rec["id"], job["id"], clip_count=len(clips), options=o, intervals=ivs)
    except Exception:  # noqa: BLE001
        pass
    bulk.update_item_from_job(job["id"], "done", "", source_id=s_id_recorded)
    try:
        from . import notices
        name = job.get("title") or job["source"].get("name") or "your video"
        notices.add(job.get("user"), "clips", f"{len(clips)} clip{'s' if len(clips) != 1 else ''} ready" if clips else "Nothing clip-worthy found",
                    name, f"/app/creators/{job['creator']}" if job.get("creator") else "/app/videos")
        notices.push_desktop("clips", f"{len(clips)} clip{'s' if len(clips) != 1 else ''} ready" if clips else "Video finished", name)
    except Exception:  # noqa: BLE001
        pass
    creators.log(job["creator"], f"Video finished with {len(clips)} clips in {round(time.time() - t0)}s: {job['title']}")
    # Tidying up comes after "ready": the clips are done and announced the moment the last one is made, and only
    # then is the whole video cut down to each clip's own stretch (which can take a while on a long video).
    try:
        slim(job, audio)                 # only the clips are kept from here on (only with PEAKCUT_TIDY=1)
    except Exception:  # noqa: BLE001 - the video is done either way; housekeeping tries again later
        traceback.print_exc()
    del audio


def _worker(quick_only=False):
    while True:
        kind, a, cid = _q.get(quick_only)
        if kind == "fn":
            try:
                a()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            continue
        job = _jobs.get(a)
        if not job:
            if kind == "job":
                _q.done(a)
            continue
        token = ctx._uid.set(job["user"])  # everything this job does runs as its owner
        try:
            if kind == "job":
                _run_job(job)
            else:
                clip = next(c for c in job["clips"] if c["id"] == cid)
                try:
                    words = json.loads((Path(job["dir"]) / "words.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    words = []          # no transcript kept: the clip is made without one
                srcf = clip.get("src") or job.get("source_path") or ""
                if (job.get("source") or {}).get("type") == "url" and not (srcf and Path(srcf).is_file()):
                    # its stretch of the video is not here (its first try failed, or the video was tidied away):
                    # fetched again, cut at exactly the asked time
                    import numpy as np
                    clip.pop("src", None)
                    _fetch_piece(job, clip, np.zeros(0, dtype=np.int16))
                    if clip.get("status") == "error":
                        save(job)
                        continue
                render_one(job, clip, words)
        except Cancelled:
            if job.get("_deleted") or is_cancelled(job["id"]) and job["id"] not in _jobs:
                continue
            for c in job["clips"]:
                if c.get("status") in ("queued", "rendering"):
                    c.update(status="dropped", error=None)        # not made: gone, not shown as a failed clip
            _set(job, status="error", error=CANCELLED, stage="Cancelled", _final=True)
            bulk.update_item_from_job(job["id"], "cancelled", CANCELLED)
        except Exception as e:  # noqa: BLE001
            if job.get("_deleted") or not Path(job["dir"]).is_dir():
                continue
            try:
                (Path(job["dir"]) / "error.log").write_text(traceback.format_exc(), encoding="utf-8")
            except OSError:
                pass
            try:
                from . import diagnostics
                diagnostics.record_error(
                    endpoint="worker", method=kind.upper(), err=e,
                    stage=job.get("stage", ""), job_id=job.get("id", ""),
                    context={"title": job.get("title", ""), "source_type": (job.get("source") or {}).get("type", "")},
                )
            except Exception:
                pass
            if kind == "job":
                for c in job["clips"]:
                    if c.get("status") in ("queued", "rendering"):
                        c.update(status="error", error="The video stopped before this clip was made.")
                err_msg = safe.friendly(e)
                _set(job, status="error", error=err_msg, stage="Stopped")
                bulk.update_item_from_job(job["id"], "error", err_msg)
                creators.log(job["creator"], f"Video failed: {err_msg[:200]}")
        finally:
            ctx._uid.reset(token)
            if kind == "job":
                _q.done(a)


def _pick_up_after_restart():
    """Videos and single clips that were being made when the server stopped: queued again, oldest first."""
    waiting = sorted((j for j in all_jobs() if j.get("status") == "queued" and j.get("resume")), key=lambda j: float(j.get("created") or j.get("created_at") or 0.0))
    for j in waiting:
        _q.put(("job", j["id"], None), user=j["user"])
    for j in all_jobs():
        for cid in j.pop("remake", []):
            _q.put(("clip", j["id"], cid))
        if j.get("status") == "done":
            save(j)


def _model_idle_reaper():
    """Periodically unload idle Whisper GPU/RAM models so 6GB VRAM isn't held unnecessarily."""
    from . import engine_transcribe, performance
    while True:
        time.sleep(120)
        try:
            idle_min = performance.get_settings().get("idle_unload_minutes", 10)
            engine_transcribe.unload_idle_models(max_idle_sec=float(idle_min) * 60.0)
        except Exception:  # noqa: BLE001
            pass


def create_more_clips_from_source(uid: str, sid: str, options: dict | None = None, creator: str = "") -> dict:
    """Create a new clip-generation batch job reusing an existing Video Source Library entry without overlapping old clips."""
    src_rec = sources.get_source(uid, sid)
    if not src_rec:
        raise ValueError("Source not found")
    opts = dict(options or {})
    local_p = src_rec.get("local_file_path") or ""
    url = src_rec.get("url") or ""
    if local_p and Path(local_p).is_file():
        source = {"type": "file", "name": src_rec.get("title") or Path(local_p).name, "path": local_p}
    elif url and not url.startswith("local://") and not url.startswith("file://"):
        source = {"type": "url", "url": url, "name": src_rec.get("title") or url}
    else:
        raise ValueError("Source video file or URL is no longer available.")

    # Load all previously generated clip intervals so new batches avoid duplicating prior clips
    used = sources.used_intervals(uid, sid)
    if used:
        opts["avoid_intervals"] = used
    opts["source_id"] = sid
    if url:
        opts["source_url"] = url

    job = create(source, opts, enqueue=False, creator=creator or None)
    if src_rec.get("words_path") and Path(src_rec["words_path"]).is_file():
        try:
            shutil.copy2(src_rec["words_path"], Path(job["dir"]) / "words.json")
            job["options"]["cached_words"] = True
            job["transcript_from"] = "cached_source"
        except OSError:
            pass
    if src_rec.get("title"):
        job["title"] = src_rec["title"]
    if src_rec.get("duration"):
        job["duration"] = src_rec["duration"]
    save(job)
    enqueue(job)
    return job


def start():
    load.start()
    load_all()
    _pick_up_after_restart()
    bulk.recover_pending_batches()
    for _ in range(max(1, config.JOB_WORKERS)):
        threading.Thread(target=_worker, daemon=True).start()
    threading.Thread(target=_worker, args=(True,), daemon=True).start()   # re-making a single clip never waits behind whole videos
    for _ in range(max(1, config.LIVE_RENDER_WORKERS)):
        threading.Thread(target=_live_worker, daemon=True).start()
    threading.Thread(target=_housekeeping_loop, daemon=True).start()
    threading.Thread(target=_model_idle_reaper, daemon=True).start()
