"""Video Source Library: persist imported source videos, reuse downloads/transcripts, and track clip batches."""
import json
import re
import secrets
import time
from pathlib import Path
from typing import Optional

import sqlalchemy as sa

from . import db


def normalize_url(url: str) -> str:
    s = str(url or "").strip()
    if not s:
        return ""
    m = re.search(r"(?:youtu\.be/|youtube\.com/watch\?(?:[^#]*&)?v=|youtube\.com/shorts/|youtube\.com/live/|youtube\.com/embed/)([A-Za-z0-9_-]{11})", s)
    if m:
        return f"https://www.youtube.com/watch?v={m.group(1)}"
    m_tw = re.search(r"twitch\.tv/videos/(\d+)", s, re.I)
    if m_tw:
        return f"https://www.twitch.tv/videos/{m_tw.group(1)}"
    m_ig = re.search(r"instagram\.com/(?:reel|reels|p)/([A-Za-z0-9_-]+)", s, re.I)
    if m_ig:
        return f"https://www.instagram.com/reel/{m_ig.group(1)}"
    from . import gdrive
    if gdrive.is_gdrive(s):
        return gdrive.normalize_url(s)
    return s.split("#", 1)[0].rstrip("/")


def detect_platform(url: str) -> str:
    low = str(url or "").lower()
    if "youtube.com" in low or "youtu.be" in low:
        return "youtube"
    if "twitch.tv" in low:
        return "twitch"
    if "kick.com" in low:
        return "kick"
    if "instagram.com" in low:
        return "instagram"
    from . import gdrive
    if gdrive.is_gdrive(url):
        return "gdrive"
    return "video" if not low.startswith("http") else "web"


def find_by_url(uid: str, url: str) -> Optional[dict]:
    norm = normalize_url(url)
    if not norm:
        return None
    with db.engine.connect() as c:
        row = c.execute(
            sa.select(db.video_sources).where(
                db.video_sources.c.user_id == uid,
                db.video_sources.c.url == norm,
            )
        ).first()
    return dict(row._mapping) if row else None


def find_by_drive_or_url(uid: str, drive_file_id: str, url: str = "") -> Optional[dict]:
    fid = str(drive_file_id or "").strip()
    if fid:
        with db.engine.connect() as c:
            row = c.execute(
                sa.select(db.video_sources).where(
                    db.video_sources.c.user_id == uid,
                    db.video_sources.c.drive_file_id == fid,
                )
            ).first()
            if row:
                return dict(row._mapping)
    return find_by_url(uid, url) if url else None


def get_source(uid: str, sid: str) -> Optional[dict]:
    if not sid:
        return None
    with db.engine.connect() as c:
        row = c.execute(
            sa.select(db.video_sources).where(
                db.video_sources.c.id == sid,
                db.video_sources.c.user_id == uid,
            )
        ).first()
        if not row:
            return None
        src = dict(row._mapping)
        batches = c.execute(
            sa.select(db.clip_batches)
            .where(db.clip_batches.c.source_id == sid, db.clip_batches.c.user_id == uid)
            .order_by(db.clip_batches.c.batch_num.desc())
        ).fetchall()
        src["batches"] = [dict(b._mapping) for b in batches]
        return src


def list_sources(uid: str) -> list[dict]:
    with db.engine.connect() as c:
        rows = c.execute(
            sa.select(db.video_sources)
            .where(db.video_sources.c.user_id == uid)
            .order_by(db.video_sources.c.last_used_at.desc())
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r._mapping)
            batches = c.execute(
                sa.select(db.clip_batches.c.id, db.clip_batches.c.job_id, db.clip_batches.c.batch_num,
                          db.clip_batches.c.clip_count, db.clip_batches.c.created_at, db.clip_batches.c.intervals_json)
                .where(db.clip_batches.c.source_id == d["id"], db.clip_batches.c.user_id == uid)
                .order_by(db.clip_batches.c.batch_num.desc())
            ).fetchall()
            d["batches"] = [dict(b._mapping) for b in batches]
            lp = d.get("local_file_path") or ""
            d["file_ready"] = bool(lp and Path(lp).is_file())
            if d["file_ready"] and not int(d.get("file_size_bytes") or 0):
                try:
                    d["file_size_bytes"] = int(Path(lp).stat().st_size)
                except OSError:
                    pass
            d["transcript_ready"] = bool(d.get("words_path") and Path(d["words_path"]).is_file())
            latest_jid = d["batches"][0]["job_id"] if d["batches"] else ""
            d["latest_job_id"] = latest_jid
            d["last_batch_at"] = d["batches"][0]["created_at"] if d["batches"] else d.get("last_used_at")
            latest_status = "done"
            if latest_jid:
                jrow = c.execute(sa.select(db.job_records.c.status).where(db.job_records.c.id == latest_jid)).first()
                if jrow:
                    latest_status = jrow._mapping["status"] or "done"
            d["status"] = latest_status
            out.append(d)
        return out


def upsert_source(
    uid: str,
    url: str,
    title: str = "",
    platform: str = "",
    thumbnail_url: str = "",
    local_file_path: str = "",
    duration: float = 0.0,
    transcript_path: str = "",
    words_path: str = "",
    notes: str = "",
    file_size_bytes: int = 0,
    drive_file_id: str = "",
    drive_modified_at: str = "",
) -> dict:
    from . import gdrive
    norm = normalize_url(url)
    if not drive_file_id and gdrive.is_gdrive(url):
        drive_file_id = gdrive.parse_gdrive_url(url).get("file_id") or ""
    if local_file_path and Path(local_file_path).is_file() and not file_size_bytes:
        try:
            file_size_bytes = int(Path(local_file_path).stat().st_size)
        except OSError:
            pass
    now_t = time.time()
    existing = find_by_drive_or_url(uid, drive_file_id, norm) if (norm or drive_file_id) else None
    if existing:
        patch = {"last_used_at": now_t}
        if title:
            patch["title"] = str(title)[:300]
        if platform:
            patch["platform"] = str(platform)[:40]
        if thumbnail_url:
            patch["thumbnail_url"] = str(thumbnail_url)[:600]
        if local_file_path and Path(local_file_path).is_file():
            patch["local_file_path"] = str(local_file_path)
            patch["original_deleted"] = False
            patch["original_deleted_at"] = None
        if file_size_bytes and int(file_size_bytes) > 0:
            patch["file_size_bytes"] = int(file_size_bytes)
        if drive_file_id:
            patch["drive_file_id"] = str(drive_file_id)[:140]
        if drive_modified_at:
            patch["drive_modified_at"] = str(drive_modified_at)[:64]
        if duration and float(duration) > 0:
            patch["duration"] = float(duration)
        if transcript_path and Path(transcript_path).is_file():
            patch["transcript_path"] = str(transcript_path)
        if words_path and Path(words_path).is_file():
            patch["words_path"] = str(words_path)
        if notes:
            patch["notes"] = str(notes)
        with db.engine.begin() as c:
            c.execute(
                db.video_sources.update()
                .where(db.video_sources.c.id == existing["id"])
                .values(**patch)
            )
        return {**existing, **patch}

    sid = "src_" + secrets.token_hex(6)
    vals = {
        "id": sid,
        "user_id": uid,
        "url": norm or f"local://{sid}",
        "title": str(title or "Untitled Video")[:300],
        "platform": str(platform or detect_platform(norm))[:40],
        "thumbnail_url": str(thumbnail_url or "")[:600],
        "local_file_path": str(local_file_path or ""),
        "duration": float(duration or 0.0),
        "transcript_path": str(transcript_path or ""),
        "words_path": str(words_path or ""),
        "imported_at": now_t,
        "last_used_at": now_t,
        "clip_count": 0,
        "notes": str(notes or ""),
        "file_size_bytes": int(file_size_bytes or 0),
        "original_deleted": False,
        "keep_forever": False,
        "exclude_auto_delete": False,
        "retention_policy": "inherit",
        "retention_anchor": "",
        "retention_custom_value": 0,
        "retention_custom_unit": "days",
        "drive_file_id": str(drive_file_id or "")[:140],
        "drive_modified_at": str(drive_modified_at or "")[:64],
    }
    with db.engine.begin() as c:
        c.execute(db.video_sources.insert().values(**vals))
    return vals


def record_batch(uid: str, source_id: str, job_id: str, clip_count: int = 0, options: Optional[dict] = None,
                 intervals: Optional[list] = None) -> dict:
    now_t = time.time()
    iv_json = json.dumps([[round(float(a), 2), round(float(b), 2)] for a, b in (intervals or [])], separators=(",", ":"))[:8000]
    with db.engine.begin() as c:
        existing = c.execute(
            sa.select(db.clip_batches).where(
                db.clip_batches.c.source_id == source_id,
                db.clip_batches.c.job_id == job_id,
                db.clip_batches.c.user_id == uid,
            )
        ).first()
        if existing:
            prev_cnt = int(existing._mapping.get("clip_count") or 0)
            delta = max(0, int(clip_count) - prev_cnt)
            c.execute(
                db.clip_batches.update()
                .where(db.clip_batches.c.id == existing._mapping["id"])
                .values(clip_count=int(clip_count), intervals_json=iv_json)
            )
            if delta:
                c.execute(
                    db.video_sources.update()
                    .where(db.video_sources.c.id == source_id)
                    .values(clip_count=db.video_sources.c.clip_count + delta, last_used_at=now_t)
                )
            return {**dict(existing._mapping), "clip_count": int(clip_count), "intervals_json": iv_json}

        max_num = c.execute(
            sa.select(sa.func.max(db.clip_batches.c.batch_num)).where(
                db.clip_batches.c.source_id == source_id,
                db.clip_batches.c.user_id == uid,
            )
        ).scalar() or 0
        bid = "bat_" + secrets.token_hex(6)
        vals = {
            "id": bid,
            "source_id": source_id,
            "job_id": job_id,
            "user_id": uid,
            "batch_num": int(max_num) + 1,
            "clip_count": int(clip_count),
            "created_at": now_t,
            "options_json": json.dumps(options or {}, separators=(",", ":"))[:2000],
            "intervals_json": iv_json,
        }
        c.execute(db.clip_batches.insert().values(**vals))
        c.execute(
            db.video_sources.update()
            .where(db.video_sources.c.id == source_id)
            .values(clip_count=db.video_sources.c.clip_count + int(clip_count), last_used_at=now_t)
        )
        return vals


def used_intervals(uid: str, source_id: str) -> list[list[float]]:
    """Return all previously generated [start, end] clip intervals for a source across all batches."""
    src = get_source(uid, source_id)
    if not src:
        return []
    out: list[list[float]] = []
    for b in src.get("batches") or []:
        try:
            ivs = json.loads(b.get("intervals_json") or "[]")
            for pair in ivs:
                if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                    out.append([float(pair[0]), float(pair[1])])
        except (ValueError, TypeError):
            pass
    # Fallback: read clips directly from job JSON files if intervals_json was empty on older batches
    if not out:
        from . import config
        jobs_dir = config.user_dir(uid) / "jobs"
        for b in src.get("batches") or []:
            jf = jobs_dir / str(b.get("job_id") or "") / "job.json"
            if jf.is_file():
                try:
                    jd = json.loads(jf.read_text(encoding="utf-8"))
                    for c in jd.get("clips") or []:
                        if c.get("status") != "dropped" and c.get("start") is not None and c.get("end") is not None:
                            out.append([float(c["start"]), float(c["end"])])
                except (OSError, ValueError, TypeError):
                    pass
    return out


def delete_source(uid: str, sid: str, delete_files: bool = False) -> bool:
    src = get_source(uid, sid)
    if not src:
        return False
    if delete_files:
        for k in ("local_file_path", "transcript_path", "words_path"):
            p = src.get(k)
            if p:
                try:
                    Path(p).unlink(missing_ok=True)
                except OSError:
                    pass
    with db.engine.begin() as c:
        c.execute(db.clip_batches.delete().where(db.clip_batches.c.source_id == sid, db.clip_batches.c.user_id == uid))
        res = c.execute(db.video_sources.delete().where(db.video_sources.c.id == sid, db.video_sources.c.user_id == uid))
        return res.rowcount > 0
