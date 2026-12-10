"""Where KLYP STUDIO keeps everything: one folder, which the owner can see, open and move.

Everything KLYP STUDIO makes or downloads lives in one folder: the videos, the clips, the recordings, the list of
creators, the database and the speech model. By default that is the "data" folder inside KLYP STUDIO's own folder.
It can be moved (to a bigger drive, for instance) from Settings, Storage: the choice is written to storage.json,
and the next time KLYP STUDIO starts it moves what is there and carries on from the new place (see config.py; nothing
is moved while KLYP STUDIO is running, when files are open)."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import config, load

_used = {"at": 0.0, "bytes": 0}


def _size(folder: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(folder):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def used_bytes() -> int:
    """How much KLYP STUDIO's folder holds. Added up at most once a minute."""
    if time.time() - _used["at"] > 60:
        _used.update(at=time.time(), bytes=_size(config.DATA_DIR))
    return _used["bytes"]


def drive_of(path: Path) -> str:
    p = Path(path).resolve()
    return p.drive or p.anchor or str(p)


def full_message() -> str:
    """What to tell someone when there is no room for a new video: which drive, how much is left, what to do."""
    try:
        free = shutil_free(config.DATA_DIR)
    except OSError:
        free = 0.0
    return (f"The drive KLYP STUDIO saves to ({drive_of(config.DATA_DIR)}) is almost full: {free:.1f} GB free, and KLYP STUDIO needs "
            f"at least {load.MIN_FREE_DISK_GB:g} GB to make clips safely. Free up some space on that drive, or move "
            f"KLYP STUDIO's folder to a bigger drive in Settings, Storage.")


def shutil_free(path: Path) -> float:
    import shutil
    return shutil.disk_usage(path).free / 1e9


def pending() -> str:
    """A new folder that was chosen and takes effect at the next start, or ""."""
    try:
        d = json.loads(config.STORAGE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    p = str(d.get("path") or "")
    return p if p and Path(p).resolve() != config.DATA_DIR.resolve() else ""


def temp_stats() -> dict:
    """Scan temporary folders and orphaned download/render files older than 1 hour."""
    cutoff = time.time() - 3600
    total_b, count = 0, 0
    roots = [config.TMP_DIR]
    if config.USERS_DIR.is_dir():
        roots.extend(config.USERS_DIR.glob("*/tmp"))
    for r in roots:
        if not r.is_dir():
            continue
        for p in r.rglob("*"):
            if p.is_file():
                try:
                    st = p.stat()
                    if st.st_mtime < cutoff:
                        total_b += st.st_size
                        count += 1
                except OSError:
                    pass
    for pat in ("*.part", "*.ytdl"):
        if config.USERS_DIR.is_dir():
            for p in config.USERS_DIR.rglob(pat):
                if p.is_file():
                    try:
                        st = p.stat()
                        if st.st_mtime < cutoff:
                            total_b += st.st_size
                            count += 1
                    except OSError:
                        pass
    return {"bytes": total_b, "files": count}


def clean_temp() -> dict:
    """Safely delete stale temporary files and orphaned download fragments."""
    cutoff = time.time() - 3600
    freed, removed = 0, 0
    roots = [config.TMP_DIR]
    if config.USERS_DIR.is_dir():
        roots.extend(config.USERS_DIR.glob("*/tmp"))
    for r in roots:
        if not r.is_dir():
            continue
        for p in list(r.rglob("*")):
            if p.is_file():
                try:
                    st = p.stat()
                    if st.st_mtime < cutoff:
                        p.unlink(missing_ok=True)
                        freed += st.st_size
                        removed += 1
                except OSError:
                    pass
    for pat in ("*.part", "*.ytdl"):
        if config.USERS_DIR.is_dir():
            for p in list(config.USERS_DIR.rglob(pat)):
                if p.is_file():
                    try:
                        st = p.stat()
                        if st.st_mtime < cutoff:
                            p.unlink(missing_ok=True)
                            freed += st.st_size
                            removed += 1
                    except OSError:
                        pass
    _used["at"] = 0.0
    return {"freed_bytes": freed, "freed_mb": round(freed / 1e6, 1), "removed": removed}


def info(local: bool) -> dict:
    import shutil
    try:
        u = shutil.disk_usage(config.DATA_DIR)
        free, total = u.free / 1e9, u.total / 1e9
    except OSError:
        free, total = 0.0, 0.0
    tstats = temp_stats()
    return {"path": str(config.DATA_DIR.resolve()), "drive": drive_of(config.DATA_DIR), "free_gb": round(free, 1),
            "total_gb": round(total, 1), "used_gb": round(used_bytes() / 1e9, 2), "min_free_gb": load.MIN_FREE_DISK_GB,
            "full": free < load.MIN_FREE_DISK_GB, "fixed": config.DATA_FROM == "env", "pending": pending(),
            "reclaimable_mb": round(tstats["bytes"] / 1e6, 1), "reclaimable_files": tstats["files"],
            # opening a folder or showing a "choose folder" window only makes sense on the computer KLYP STUDIO runs on
            "local": bool(local)}


def open_folder():
    """Show KLYP STUDIO's folder in the computer's file manager."""
    p = str(config.DATA_DIR.resolve())
    if sys.platform == "win32":
        os.startfile(p)                                   # noqa: S606 - the owner's own folder, on their own computer
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])
    else:
        subprocess.Popen(["xdg-open", p])


_PICK = ("import tkinter as tk\nfrom tkinter import filedialog\nr = tk.Tk()\nr.withdraw()\nr.attributes('-topmost', True)\n"
         "print(filedialog.askdirectory(title='Choose where KLYP STUDIO keeps its videos and clips') or '')\n")


def pick_folder() -> str:
    """The computer's own "choose a folder" window. Returns the folder, or "" if it was closed or cannot be shown."""
    try:
        r = subprocess.run([sys.executable, "-c", _PICK], capture_output=True, text=True, timeout=600,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return ""
    out = (r.stdout or "").strip().splitlines()
    return str(Path(out[-1])) if r.returncode == 0 and out and out[-1].strip() else ""


def change(path: str, move: bool = True) -> dict:
    """Choose a new folder. It is checked now (it can be made, written to, and has room) and used from the next
    start; with `move`, what is in the current folder is moved there then."""
    if config.DATA_FROM == "env":
        raise ValueError("The folder is set with PEAKCUT_DATA in the .env file. Change it there, or remove that line to choose it here.")
    raw = str(path or "").strip().strip('"')
    if not raw:
        raise ValueError("Choose a folder.")
    new = Path(os.path.expanduser(raw))
    if not new.is_absolute():
        raise ValueError("Give the whole path of the folder, for example D:\\KLYP-STUDIO.")
    new, old = new.resolve(), config.DATA_DIR.resolve()
    if new == old:
        raise ValueError("That is the folder KLYP STUDIO already uses.")
    if old in new.parents or new in old.parents:
        raise ValueError("Choose a folder that is not inside KLYP STUDIO's current folder (or the other way round).")
    try:
        new.mkdir(parents=True, exist_ok=True)
        probe = new / ".peakcut-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError:
        raise ValueError("KLYP STUDIO can't write to that folder. Choose another one, or check the drive is connected.")
    need = used_bytes() / 1e9 if move and drive_of(new) != drive_of(old) else 0.0
    if shutil_free(new) < need + load.MIN_FREE_DISK_GB:
        raise ValueError(f"There isn't enough room there: {shutil_free(new):.1f} GB free, and KLYP STUDIO needs about "
                         f"{need + load.MIN_FREE_DISK_GB:.1f} GB.")
    data = {"path": str(new)}
    if move:
        data["move_from"] = str(old)
    tmp = config.STORAGE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(config.STORAGE_FILE)
    return {"path": str(new), "move": bool(move)}


def cancel_change():
    """Forget a chosen folder that has not taken effect yet."""
    if pending():
        if config.DATA_FROM == "chosen":
            config.STORAGE_FILE.write_text(json.dumps({"path": str(config.DATA_DIR.resolve())}, indent=1), encoding="utf-8")
        else:
            config.STORAGE_FILE.unlink(missing_ok=True)


# ==============================================================================
# Retention Policies, Safe Original Deletion, Storage Dashboard & Auto Scheduler
# ==============================================================================
import calendar
import datetime as _dt
import secrets
import threading
import sqlalchemy as sa

RETENTION_POLICIES = ("never", "1_week", "1_month", "2_months", "3_months", "custom")
RETENTION_ANCHORS = ("imported", "last_used")
WARNING_WINDOWS = {"24h": 86400, "3d": 3 * 86400, "7d": 7 * 86400, "none": 0}

_ret_lock = threading.RLock()
_sched_state = {"started": False, "last_run": 0.0, "stop": False}


def _retention_file() -> Path:
    return config.DATA_DIR / "retention_settings.json"


def _retention_defaults() -> dict:
    return {
        "enabled": False,            # disabled by default until user explicitly turns on Auto Delete
        "policy": "never",           # never | 1_week | 1_month | 2_months | 3_months | custom
        "anchor": "imported",        # imported | last_used
        "custom_value": 14,
        "custom_unit": "days",       # days | weeks | months
        "warning_window": "3d",      # 24h | 3d | 7d | none
        "paused": False,
        "check_interval_sec": 900,
    }


def get_retention_settings() -> dict:
    d = _retention_defaults()
    f = _retention_file()
    if f.is_file():
        try:
            raw = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k in d:
                    if k in raw:
                        d[k] = raw[k]
        except (OSError, ValueError, TypeError):
            pass
    if d.get("policy") not in RETENTION_POLICIES:
        d["policy"] = "never"
    if d.get("anchor") not in RETENTION_ANCHORS:
        d["anchor"] = "imported"
    if d.get("warning_window") not in WARNING_WINDOWS:
        d["warning_window"] = "3d"
    if d.get("custom_unit") not in ("days", "weeks", "months"):
        d["custom_unit"] = "days"
    d["custom_value"] = max(1, min(3650, int(d.get("custom_value") or 14)))
    d["enabled"] = bool(d.get("enabled")) and d["policy"] != "never"
    d["paused"] = bool(d.get("paused"))
    return d


def save_retention_settings(patch: dict) -> dict:
    with _ret_lock:
        cur = get_retention_settings()
        if "policy" in patch:
            p = str(patch["policy"] or "never").strip().lower()
            if p not in RETENTION_POLICIES:
                raise ValueError("Unsupported retention policy.")
            cur["policy"] = p
            if p == "never":
                cur["enabled"] = False
            elif "enabled" not in patch:
                cur["enabled"] = True
        if "enabled" in patch:
            cur["enabled"] = bool(patch["enabled"]) and cur["policy"] != "never"
        if "anchor" in patch:
            a = str(patch["anchor"] or "imported").strip().lower()
            if a not in RETENTION_ANCHORS:
                raise ValueError("Retention anchor must be 'imported' or 'last_used'.")
            cur["anchor"] = a
        if "custom_value" in patch:
            cur["custom_value"] = max(1, min(3650, int(patch["custom_value"])))
        if "custom_unit" in patch:
            u = str(patch["custom_unit"] or "days").strip().lower()
            if u not in ("days", "weeks", "months"):
                raise ValueError("Custom unit must be days, weeks, or months.")
            cur["custom_unit"] = u
        if "warning_window" in patch:
            w = str(patch["warning_window"] or "3d").strip().lower()
            if w not in WARNING_WINDOWS:
                raise ValueError("Warning window must be 24h, 3d, 7d, or none.")
            cur["warning_window"] = w
        if "paused" in patch:
            cur["paused"] = bool(patch["paused"])
        f = _retention_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, indent=2), encoding="utf-8")
        tmp.replace(f)
        return dict(cur)


def add_calendar_months(anchor_ts: float, months: int) -> float:
    """Exact calendar-month addition clamping month-end days safely (e.g. Jan 31 + 1 month -> Feb 28/29)."""
    dt = _dt.datetime.fromtimestamp(float(anchor_ts))
    total_m = (dt.month - 1) + int(months)
    year = dt.year + total_m // 12
    month = (total_m % 12) + 1
    max_day = calendar.monthrange(year, month)[1]
    day = min(dt.day, max_day)
    target = dt.replace(year=year, month=month, day=day)
    return target.timestamp()


def calculate_deletion_timestamp(
    anchor_ts: float,
    policy: str,
    custom_value: int = 0,
    custom_unit: str = "days",
) -> float | None:
    if not anchor_ts or anchor_ts <= 0 or policy == "never":
        return None
    if policy == "1_week":
        return float(anchor_ts) + 7 * 86400
    if policy == "1_month":
        return add_calendar_months(anchor_ts, 1)
    if policy == "2_months":
        return add_calendar_months(anchor_ts, 2)
    if policy == "3_months":
        return add_calendar_months(anchor_ts, 3)
    if policy == "custom":
        val = max(1, int(custom_value or 1))
        u = str(custom_unit or "days").lower()
        if u == "weeks":
            return float(anchor_ts) + val * 7 * 86400
        if u == "months":
            return add_calendar_months(anchor_ts, val)
        return float(anchor_ts) + val * 86400
    return None


def _is_pullr_managed_path(path_str: str) -> bool:
    """Only delete original media stored strictly inside KLYP STUDIO's managed DATA_DIR (never arbitrary user paths)."""
    if not path_str:
        return False
    try:
        target = Path(path_str).resolve()
        data_root = config.DATA_DIR.resolve()
        return data_root in target.parents
    except OSError:
        return False


def _active_source_refs() -> tuple[set[str], set[str]]:
    """Return (active_source_ids, active_file_paths) referenced by live, queued, or running jobs."""
    from . import db, jobs
    sids: set[str] = set()
    paths: set[str] = set()
    active_jids: set[str] = set()

    def _collect_job(j: dict):
        if not isinstance(j, dict):
            return
        if j.get("status") in ("queued", "running", "live"):
            if j.get("id"):
                active_jids.add(str(j["id"]))
            opts = j.get("options") or {}
            if opts.get("source_id"):
                sids.add(str(opts["source_id"]))
            sp = j.get("source_path") or (j.get("source") or {}).get("path") or ""
            if sp:
                try:
                    paths.add(str(Path(sp).resolve()).lower())
                except OSError:
                    pass

    try:
        for j in list(getattr(jobs, "_jobs", {}).values()):
            _collect_job(j)
        jobs_roots = list(config.USERS_DIR.glob("*/jobs/*/job.json")) if config.USERS_DIR.is_dir() else []
        for jf in jobs_roots:
            try:
                _collect_job(json.loads(jf.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        with db.engine.connect() as c:
            if active_jids:
                cb_rows = c.execute(
                    sa.select(db.clip_batches.c.source_id).where(
                        db.clip_batches.c.job_id.in_(list(active_jids))
                    )
                ).fetchall()
                for r in cb_rows:
                    if r[0]:
                        sids.add(str(r[0]))
            rows = c.execute(
                sa.select(db.bulk_batch_items.c.source_id).where(
                    db.bulk_batch_items.c.status.in_(["queued", "downloading", "validating", "aligning", "transcribing", "analyzing", "rendering", "processing"])
                )
            ).fetchall()
            for r in rows:
                if r[0]:
                    sids.add(str(r[0]))
    except Exception:
        pass
    return sids, paths


def _is_source_active(src: dict, active_sids: set[str], active_paths: set[str]) -> bool:
    if str(src.get("id") or "") in active_sids:
        return True
    lp = src.get("local_file_path") or ""
    if lp:
        try:
            if str(Path(lp).resolve()).lower() in active_paths:
                return True
        except OSError:
            pass
    return False


def source_retention_info(src: dict, global_cfg: dict | None = None, active_refs: tuple[set[str], set[str]] | None = None, now_ts: float | None = None) -> dict:
    cfg = global_cfg or get_retention_settings()
    now_t = float(now_ts or time.time())
    active_sids, active_paths = active_refs if active_refs is not None else _active_source_refs()
    lp = src.get("local_file_path") or ""
    has_file = bool(lp and Path(lp).is_file())
    managed = _is_pullr_managed_path(lp) if has_file else False
    if src.get("keep_forever") or src.get("exclude_auto_delete"):
        return {"status": "protected", "reason": "Keep Forever", "delete_at": None, "days_remaining": None, "managed": managed, "has_file": has_file}
    if _is_source_active(src, active_sids, active_paths):
        return {"status": "active", "reason": "Active job running", "delete_at": None, "days_remaining": None, "managed": managed, "has_file": has_file}
    if not has_file or src.get("original_deleted"):
        return {"status": "no_original", "reason": "Original removed (clips kept)", "delete_at": None, "days_remaining": None, "managed": managed, "has_file": has_file}
    if not managed:
        return {"status": "external_ref", "reason": "External file reference (protected)", "delete_at": None, "days_remaining": None, "managed": False, "has_file": has_file}

    pol = str(src.get("retention_policy") or "inherit")
    if pol == "inherit":
        if not cfg.get("enabled") or cfg.get("policy") == "never":
            return {"status": "never", "reason": "Never auto-delete", "delete_at": None, "days_remaining": None, "managed": True, "has_file": True}
        eff_pol = cfg["policy"]
        cval = int(cfg.get("custom_value") or 14)
        cunit = str(cfg.get("custom_unit") or "days")
        anch = str(cfg.get("anchor") or "imported")
    else:
        if pol == "never":
            return {"status": "never", "reason": "Never auto-delete", "delete_at": None, "days_remaining": None, "managed": True, "has_file": True}
        eff_pol = pol
        cval = int(src.get("retention_custom_value") or cfg.get("custom_value") or 14)
        cunit = str(src.get("retention_custom_unit") or cfg.get("custom_unit") or "days")
        anch = str(src.get("retention_anchor") or cfg.get("anchor") or "imported")

    base_ts = float(src.get("last_used_at") if anch == "last_used" else src.get("imported_at") or src.get("imported_at") or now_t)
    if src.get("retention_reset_at"):
        base_ts = max(base_ts, float(src["retention_reset_at"]))
    del_ts = calculate_deletion_timestamp(base_ts, eff_pol, cval, cunit)
    if del_ts is None:
        return {"status": "never", "reason": "Never auto-delete", "delete_at": None, "days_remaining": None, "managed": True, "has_file": True}

    rem_sec = del_ts - now_t
    warn_sec = WARNING_WINDOWS.get(str(cfg.get("warning_window") or "3d"), 0)
    if rem_sec <= 0:
        st = "due"
    elif warn_sec > 0 and rem_sec <= warn_sec:
        st = "warning"
    else:
        st = "scheduled"
    return {
        "status": st,
        "policy": eff_pol,
        "delete_at": round(del_ts, 2),
        "days_remaining": round(rem_sec / 86400.0, 2),
        "managed": True,
        "has_file": True,
    }


def _log_deletion(uid: str, sid: str, title: str, fpath: str, fsize: int, mode: str, action: str, policy_used: str, status: str, reclaimed: int, error: str = ""):
    from . import db
    with db.engine.begin() as c:
        c.execute(
            db.deletion_history.insert().values(
                id="del_" + secrets.token_hex(6),
                user_id=uid,
                source_id=str(sid or "")[:64],
                title=str(title or "")[:300],
                file_path=str(fpath or ""),
                file_size_bytes=int(fsize or 0),
                deleted_at=time.time(),
                mode=str(mode or "manual")[:20],
                action=str(action or "delete_original")[:32],
                policy_used=str(policy_used or "")[:64],
                status=str(status or "deleted")[:32],
                reclaimed_bytes=int(reclaimed or 0),
                error=str(error or "")[:500],
            )
        )


def delete_source_original(uid: str, sid: str, mode: str = "manual", policy_used: str = "manual") -> dict:
    """Delete ONLY PULLR-managed original source video while preserving generated clips, transcripts & metadata."""
    from . import db, sources
    src = sources.get_source(uid, sid)
    if not src:
        raise ValueError("Source not found")
    active_sids, active_paths = _active_source_refs()
    if _is_source_active(src, active_sids, active_paths):
        _log_deletion(uid, sid, src.get("title", ""), src.get("local_file_path", ""), int(src.get("file_size_bytes") or 0),
                      mode, "delete_original", policy_used, "skipped_active", 0, "Active job in progress")
        raise RuntimeError("This source video is currently being used by an active job. Wait until it finishes.")

    lp = src.get("local_file_path") or ""
    fsize = int(src.get("file_size_bytes") or 0)
    reclaimed = 0
    if not lp:
        with db.engine.begin() as c:
            c.execute(db.video_sources.update().where(db.video_sources.c.id == sid, db.video_sources.c.user_id == uid).values(
                local_file_path="", original_deleted=True, original_deleted_at=time.time()
            ))
        return {"ok": True, "status": "already_deleted", "reclaimed_bytes": 0}

    p = Path(lp)
    if not _is_pullr_managed_path(lp):
        # Never delete external files user imported by reference! Clear KLYP STUDIO's path pointer cleanly if manual, skip if auto.
        if mode == "auto":
            return {"ok": False, "status": "skipped_external", "reclaimed_bytes": 0}
        with db.engine.begin() as c:
            c.execute(db.video_sources.update().where(db.video_sources.c.id == sid, db.video_sources.c.user_id == uid).values(
                local_file_path="", original_deleted=True, original_deleted_at=time.time()
            ))
        _log_deletion(uid, sid, src.get("title", ""), lp, fsize, mode, "delete_original", policy_used, "unlinked_external", 0)
        return {"ok": True, "status": "unlinked_external", "reclaimed_bytes": 0}

    status = "deleted"
    err_msg = ""
    if p.is_file():
        try:
            fsize = int(p.stat().st_size)
        except OSError:
            pass
        last_exc = None
        for attempt in range(3):
            try:
                p.unlink()
                reclaimed = fsize
                last_exc = None
                break
            except OSError as e:
                last_exc = e
                time.sleep(0.25 * (attempt + 1))
        if last_exc is not None:
            status = "failed"
            err_msg = str(last_exc)
            _log_deletion(uid, sid, src.get("title", ""), lp, fsize, mode, "delete_original", policy_used, status, 0, err_msg)
            raise RuntimeError(f"Could not delete locked file ({last_exc}).")
    else:
        status = "missing"

    with db.engine.begin() as c:
        c.execute(db.video_sources.update().where(db.video_sources.c.id == sid, db.video_sources.c.user_id == uid).values(
            local_file_path="", original_deleted=True, original_deleted_at=time.time()
        ))
    _log_deletion(uid, sid, src.get("title", ""), lp, fsize, mode, "delete_original", policy_used, status, reclaimed, err_msg)
    _used["at"] = 0.0
    return {"ok": True, "status": status, "reclaimed_bytes": reclaimed}


def remove_source_completely(uid: str, sid: str, delete_clips: bool = False, confirmed: bool = True) -> dict:
    """Explicit destructive source removal: deletes original KLYP STUDIO video, source metadata, and optionally generated clips."""
    from . import db, jobs, sources
    if not confirmed:
        raise ValueError("Explicit confirmation is required to remove source completely.")
    src = sources.get_source(uid, sid)
    if not src:
        raise ValueError("Source not found")
    active_sids, active_paths = _active_source_refs()
    if _is_source_active(src, active_sids, active_paths):
        raise RuntimeError("This source has an active processing job. Cancel or wait for it first.")

    reclaimed = 0
    lp = src.get("local_file_path") or ""
    fsize = int(src.get("file_size_bytes") or 0)
    if lp and _is_pullr_managed_path(lp) and Path(lp).is_file():
        p = Path(lp)
        fsize = int(p.stat().st_size)
        p.unlink(missing_ok=True)
        reclaimed += fsize

    for k in ("transcript_path", "words_path"):
        fp = src.get(k) or ""
        if fp and _is_pullr_managed_path(fp) and Path(fp).is_file():
            try:
                sz = Path(fp).stat().st_size
                Path(fp).unlink(missing_ok=True)
                reclaimed += sz
            except OSError:
                pass

    if delete_clips:
        for b in src.get("batches") or []:
            jid = b.get("job_id")
            if jid:
                jdir = config.user_dir(uid) / "jobs" / str(jid)
                if jdir.is_dir():
                    reclaimed += _size(jdir)
                try:
                    jobs.delete(jid)
                except Exception:
                    pass

    with db.engine.begin() as c:
        c.execute(db.clip_batches.delete().where(db.clip_batches.c.source_id == sid, db.clip_batches.c.user_id == uid))
        c.execute(db.video_sources.delete().where(db.video_sources.c.id == sid, db.video_sources.c.user_id == uid))
    _log_deletion(
        uid, sid, src.get("title", ""), lp, fsize, "manual",
        "remove_with_clips" if delete_clips else "remove_source",
        "manual", "deleted", reclaimed,
    )
    _used["at"] = 0.0
    return {"ok": True, "reclaimed_bytes": reclaimed, "deleted_clips": bool(delete_clips)}


def set_source_protection(uid: str, sid: str, patch: dict) -> dict:
    from . import db, sources
    src = sources.get_source(uid, sid)
    if not src:
        raise ValueError("Source not found")
    upd: dict = {}
    if "keep_forever" in patch:
        upd["keep_forever"] = bool(patch["keep_forever"])
    if "exclude_auto_delete" in patch:
        upd["exclude_auto_delete"] = bool(patch["exclude_auto_delete"])
    if patch.get("reset_retention"):
        upd["retention_reset_at"] = time.time()
    if "retention_policy" in patch:
        p = str(patch["retention_policy"] or "inherit").strip().lower()
        if p not in (*RETENTION_POLICIES, "inherit"):
            raise ValueError("Invalid retention policy.")
        upd["retention_policy"] = p
    if "retention_anchor" in patch:
        a = str(patch["retention_anchor"] or "").strip().lower()
        if a in ("", *RETENTION_ANCHORS):
            upd["retention_anchor"] = a
    if "retention_custom_value" in patch:
        upd["retention_custom_value"] = max(1, min(3650, int(patch["retention_custom_value"])))
    if "retention_custom_unit" in patch:
        u = str(patch["retention_custom_unit"] or "days").strip().lower()
        if u in ("days", "weeks", "months"):
            upd["retention_custom_unit"] = u
    if upd:
        with db.engine.begin() as c:
            c.execute(db.video_sources.update().where(db.video_sources.c.id == sid, db.video_sources.c.user_id == uid).values(**upd))
    updated = sources.get_source(uid, sid) or {**src, **upd}
    updated["retention"] = source_retention_info(updated)
    return updated


def run_cleanup_once(uid: str | None = None, force: bool = False) -> dict:
    """Evaluate all PULLR-managed sources against active retention rules, emit warnings, and delete expired originals."""
    from . import db, notices, sources
    cfg = get_retention_settings()
    if cfg.get("paused") and not force:
        return {"ok": True, "skipped": "paused", "deleted": 0, "reclaimed_bytes": 0, "warned": 0}
    now_t = time.time()
    active_refs = _active_source_refs()
    deleted, warned, failed = 0, 0, 0
    reclaimed = 0

    with db.engine.connect() as c:
        q = sa.select(db.video_sources)
        if uid:
            q = q.where(db.video_sources.c.user_id == uid)
        rows = [dict(r._mapping) for r in c.execute(q).fetchall()]

    for src in rows:
        suid = str(src.get("user_id") or "u_local")
        rinfo = source_retention_info(src, global_cfg=cfg, active_refs=active_refs, now_ts=now_t)
        if rinfo["status"] == "warning":
            warned += 1
            try:
                days = max(1, int(round(rinfo.get("days_remaining") or 1)))
                notices.add(
                    suid, "account",
                    f"Scheduled original cleanup in {days}d",
                    f"{(src.get('title') or 'Video')[:100]} (clips remain safe)",
                    "/app/settings/storage",
                    ref=f"retwarn_{src['id']}_{int((rinfo.get('delete_at') or 0) // 86400)}",
                )
            except Exception:
                pass
        elif rinfo["status"] == "due":
            try:
                res = delete_source_original(suid, src["id"], mode="auto", policy_used=rinfo.get("policy") or cfg["policy"])
                if res.get("status") in ("deleted", "missing"):
                    deleted += 1
                    reclaimed += int(res.get("reclaimed_bytes") or 0)
            except Exception:
                failed += 1

    _sched_state["last_run"] = now_t
    return {"ok": True, "deleted": deleted, "reclaimed_bytes": reclaimed, "warned": warned, "failed": failed}


def start_scheduler():
    """Start the singleton background retention scheduler safely (prevents duplicate schedulers)."""
    with _ret_lock:
        if _sched_state["started"]:
            return
        _sched_state["started"] = True
        _sched_state["stop"] = False

    def _loop():
        time.sleep(3.0)
        while not _sched_state["stop"]:
            try:
                cfg = get_retention_settings()
                if cfg.get("enabled") and not cfg.get("paused"):
                    run_cleanup_once()
                wait_s = max(60, int(cfg.get("check_interval_sec") or 900))
            except Exception:
                wait_s = 900
            for _ in range(wait_s):
                if _sched_state["stop"]:
                    return
                time.sleep(1.0)

    t = threading.Thread(target=_loop, daemon=True, name="pullr-retention-scheduler")
    t.start()


def stop_scheduler():
    _sched_state["stop"] = True
    _sched_state["started"] = False


def list_deletion_history(uid: str, limit: int = 50) -> list[dict]:
    from . import db
    with db.engine.connect() as c:
        rows = c.execute(
            sa.select(db.deletion_history)
            .where(db.deletion_history.c.user_id == uid)
            .order_by(db.deletion_history.c.deleted_at.desc())
            .limit(limit)
        ).fetchall()
    return [dict(r._mapping) for r in rows]


def dashboard(uid: str, local: bool = True) -> dict:
    """Comprehensive storage breakdown, source retention inventory, and deletion history."""
    from . import sources
    base = info(local)
    ret = get_retention_settings()
    active_refs = _active_source_refs()
    now_t = time.time()

    src_bytes = 0
    clip_bytes = 0
    export_bytes = 0

    # Walk managed jobs directory accurately to classify sources vs generated clips vs exports
    u_jobs = config.user_dir(uid) / "jobs"
    if u_jobs.is_dir():
        for jdir in u_jobs.iterdir():
            if not jdir.is_dir():
                continue
            clips_sub = jdir / "clips"
            if clips_sub.is_dir():
                for p in clips_sub.rglob("*"):
                    if p.is_file():
                        try:
                            clip_bytes += p.stat().st_size
                        except OSError:
                            pass
            for p in jdir.iterdir():
                if p.is_file() and p.stem.startswith("source") and p.suffix.lower() in (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".part"):
                    try:
                        src_bytes += p.stat().st_size
                    except OSError:
                        pass

    u_uploads = config.user_dir(uid) / "uploads"
    if u_uploads.is_dir():
        src_bytes += _size(u_uploads)
    u_exports = config.user_dir(uid) / "exports"
    if u_exports.is_dir():
        export_bytes += _size(u_exports)

    all_srcs = sources.list_sources(uid)
    hydrated: list[dict] = []
    upcoming: list[dict] = []
    protected_list: list[dict] = []
    reclaimable_originals = 0

    for s in all_srcs:
        rinfo = source_retention_info(s, global_cfg=ret, active_refs=active_refs, now_ts=now_t)
        fsize = int(s.get("file_size_bytes") or 0)
        item = {
            **s,
            "file_size_bytes": fsize,
            "retention": rinfo,
        }
        hydrated.append(item)
        if rinfo.get("has_file") and rinfo.get("managed"):
            if rinfo["status"] == "protected":
                protected_list.append(item)
            elif rinfo["status"] in ("scheduled", "warning", "due"):
                upcoming.append(item)
            if rinfo["status"] != "active" and rinfo["status"] != "protected":
                reclaimable_originals += fsize

    largest = sorted([s for s in hydrated if s.get("file_ready")], key=lambda x: -int(x.get("file_size_bytes") or 0))[:10]
    oldest = sorted([s for s in hydrated if s.get("file_ready")], key=lambda x: float(x.get("imported_at") or 0))[:10]
    upcoming.sort(key=lambda x: float((x.get("retention") or {}).get("delete_at") or 9e18))
    tstats = temp_stats()

    return {
        **base,
        "retention": ret,
        "breakdown": {
            "total_pullr_bytes": int(used_bytes()),
            "original_sources_bytes": int(src_bytes),
            "generated_clips_bytes": int(clip_bytes),
            "exports_bytes": int(export_bytes),
            "temp_bytes": int(tstats["bytes"]),
            "reclaimable_originals_bytes": int(reclaimable_originals),
            "reclaimable_total_bytes": int(reclaimable_originals + tstats["bytes"]),
        },
        "sources": hydrated,
        "largest_sources": largest,
        "oldest_sources": oldest,
        "upcoming_deletions": upcoming,
        "protected_sources": protected_list,
        "history": list_deletion_history(uid, limit=50),
    }
