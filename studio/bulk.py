"""Bulk Video Link Import, Validation, Duplicate Detection, and Resource-Aware Batch Queue."""
import json
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import sqlalchemy as sa

from . import config, db, gdrive, media, sources

_URL_RE = re.compile(r"https?://[^\s,<>\"'\]]+", re.I)
_SUPPORTED_DOMAINS = tuple(
    sorted(set(config.ALLOWED_SITES) | {"youtube.com", "youtu.be", "twitch.tv", "kick.com", "instagram.com", "drive.google.com", "docs.google.com", "drive.usercontent.google.com"})
)
_LOCK = threading.RLock()


def parse_bulk_urls(raw_text: str) -> list[str]:
    """Extract candidate URLs or lines from pasted multi-line / comma / space-separated text."""
    text = str(raw_text or "").strip()
    if not text:
        return []
    found: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        # Split on commas or whitespace, keeping any http(s) URLs or non-empty tokens
        parts = [p.strip().rstrip(".,;)") for p in re.split(r"[\s,]+", line) if p.strip()]
        for p in parts:
            if p:
                found.append(p)
    return found


def _is_valid_http_url(u: str) -> bool:
    try:
        p = urlparse(u)
        if p.scheme not in ("http", "https") or not p.netloc:
            return False
        host = p.hostname or ""
        return "." in host and len(host) >= 4
    except Exception:
        return False


def _platform_supported(u: str) -> tuple[bool, str]:
    try:
        host = (urlparse(u).hostname or "").lower()
    except Exception:
        return False, "unknown"
    plat = sources.detect_platform(u)
    if any(host == d or host.endswith("." + d) for d in _SUPPORTED_DOMAINS):
        return True, plat
    # Also allow direct video file URLs (.mp4, .mov, .mkv, .webm)
    path_low = (urlparse(u).path or "").lower()
    if any(path_low.endswith(ext) for ext in (".mp4", ".mov", ".mkv", ".webm", ".m4v")):
        return True, "video"
    return False, plat


def _has_video_identifier(u: str, plat: str) -> bool:
    low = u.lower()
    if plat == "youtube":
        return bool(re.search(r"(?:youtu\.be/|youtube\.com/watch\?(?:[^#]*&)?v=|youtube\.com/shorts/|youtube\.com/live/|youtube\.com/embed/)([A-Za-z0-9_-]{11})", u))
    if plat == "twitch":
        return bool(re.search(r"twitch\.tv/videos/\d+", low))
    if plat == "kick":
        return bool(re.search(r"kick\.com/[^/]+/(?:videos|clips)/", low))
    if plat == "instagram":
        return bool(re.search(r"instagram\.com/(?:reel|reels|p)/[A-Za-z0-9_-]+", u, re.I))
    if plat == "gdrive":
        return gdrive.has_file_id(u)
    return True


def validate_links(uid: str, raw_text: str, check_accessibility: bool = False) -> dict:
    """Validate pasted URLs, normalize canonical IDs, detect duplicates and existing KLYP STUDIO sources."""
    tokens = parse_bulk_urls(raw_text)
    seen_canonical: set[str] = set()
    items: list[dict] = []
    counts = {
        "total": len(tokens),
        "ready": 0,
        "already_imported": 0,
        "duplicate": 0,
        "invalid": 0,
        "unsupported": 0,
        "unavailable": 0,
    }

    for idx, raw in enumerate(tokens):
        if not _is_valid_http_url(raw):
            counts["invalid"] += 1
            items.append({
                "index": idx,
                "raw_url": raw,
                "canonical_url": raw,
                "platform": "unknown",
                "validation_status": "Invalid URL",
                "eligible": False,
                "action": "skip",
                "reason": "Not a valid http(s) URL.",
            })
            continue

        supported, plat = _platform_supported(raw)
        if not supported:
            counts["unsupported"] += 1
            items.append({
                "index": idx,
                "raw_url": raw,
                "canonical_url": raw,
                "platform": plat,
                "validation_status": "Unsupported Platform",
                "eligible": False,
                "action": "skip",
                "reason": "Supported: YouTube, Twitch VODs, Kick, Google Drive, Instagram Reels, or direct MP4 URLs.",
            })
            continue

        if not _has_video_identifier(raw, plat):
            counts["invalid"] += 1
            reason_msg = "Missing video identifier (paste a single video URL, not a channel home page)."
            if plat == "gdrive":
                parsed_gd = gdrive.parse_gdrive_url(raw)
                if parsed_gd.get("kind") == "folder":
                    reason_msg = "Google Drive folder link is not supported. Paste a direct link to a single video file."
                elif parsed_gd.get("kind") == "google_doc":
                    reason_msg = "Google Docs/Slides/Sheets links are not video files."
                else:
                    reason_msg = "Missing Google Drive file ID in link (paste a /file/d/... or open?id=... link)."
            items.append({
                "index": idx,
                "raw_url": raw,
                "canonical_url": raw,
                "platform": plat,
                "validation_status": "Invalid URL",
                "eligible": False,
                "action": "skip",
                "reason": reason_msg,
            })
            continue

        canonical = sources.normalize_url(raw)
        if canonical in seen_canonical:
            counts["duplicate"] += 1
            items.append({
                "index": idx,
                "raw_url": raw,
                "canonical_url": canonical,
                "platform": plat,
                "validation_status": "Duplicate",
                "eligible": False,
                "action": "skip",
                "reason": "Duplicate of an earlier link in this list.",
            })
            continue
        seen_canonical.add(canonical)

        existing = sources.find_by_url(uid, canonical)
        if existing:
            full_src = sources.get_source(uid, existing["id"]) or existing
            file_ready = bool(full_src.get("local_file_path") and Path(full_src["local_file_path"]).is_file())
            words_ready = bool(full_src.get("words_path") and Path(full_src["words_path"]).is_file())
            counts["already_imported"] += 1
            items.append({
                "index": idx,
                "raw_url": raw,
                "canonical_url": canonical,
                "platform": plat,
                "validation_status": "Already Imported",
                "eligible": True,
                "action": "more_clips",
                "source_id": full_src["id"],
                "title": full_src.get("title") or canonical,
                "clip_count": int(full_src.get("clip_count") or 0),
                "file_ready": file_ready,
                "transcript_ready": words_ready,
                "reason": "Source already exists in Video Sources. Reuse cached media/transcript or skip.",
            })
            continue

        if check_accessibility:
            try:
                meta = media.info(canonical)
                if meta.get("kind") != "video":
                    counts["invalid"] += 1
                    items.append({
                        "index": idx,
                        "raw_url": raw,
                        "canonical_url": canonical,
                        "platform": plat,
                        "validation_status": "Invalid URL",
                        "eligible": False,
                        "action": "skip",
                        "reason": "Link points to a channel or playlist rather than a single video.",
                    })
                    continue
                if meta.get("is_live"):
                    counts["unavailable"] += 1
                    items.append({
                        "index": idx,
                        "raw_url": raw,
                        "canonical_url": canonical,
                        "platform": plat,
                        "validation_status": "Unavailable Source",
                        "eligible": False,
                        "action": "skip",
                        "reason": "Live streams cannot be bulk-imported; record them in Live instead.",
                    })
                    continue
            except Exception as e:
                counts["unavailable"] += 1
                items.append({
                    "index": idx,
                    "raw_url": raw,
                    "canonical_url": canonical,
                    "platform": plat,
                    "validation_status": "Unavailable Source",
                    "eligible": False,
                    "action": "skip",
                    "reason": str(e)[:180] or "Downloader could not access this URL.",
                })
                continue

        counts["ready"] += 1
        items.append({
            "index": idx,
            "raw_url": raw,
            "canonical_url": canonical,
            "platform": plat,
            "validation_status": "Ready to Import",
            "eligible": True,
            "action": "import",
            "reason": "Ready to import and clip.",
        })

    return {"summary": counts, "items": items}


def create_bulk_batch(
    uid: str,
    items: list[dict],
    options: Optional[dict] = None,
    name: str = "",
    creator: str = "",
    client_token: str = "",
) -> dict:
    """Create a persistent bulk batch and separate jobs for each actionable link."""
    from . import jobs

    opts = dict(options or {})
    tok = str(client_token or "").strip()[:80]
    with _LOCK:
        if tok:
            with db.engine.connect() as c:
                dup = c.execute(
                    sa.select(db.bulk_batches.c.id).where(
                        db.bulk_batches.c.user_id == uid,
                        db.bulk_batches.c.client_token == tok,
                        db.bulk_batches.c.created_at >= time.time() - 30.0,
                    )
                ).first()
                if dup:
                    return get_batch(uid, dup._mapping["id"]) or {}

        actionable = [it for it in (items or []) if it.get("action") in ("import", "more_clips")]
        if not actionable:
            raise ValueError("No eligible links selected for processing.")

        now_t = time.time()
        with db.engine.begin() as c:
            max_num = c.execute(
                sa.select(sa.func.max(db.bulk_batches.c.batch_num)).where(db.bulk_batches.c.user_id == uid)
            ).scalar() or 0
            bnum = int(max_num) + 1
            bid = "bb_" + secrets.token_hex(6)
            bname = (name or f"Bulk Batch #{bnum:03d}")[:160]
            c.execute(
                db.bulk_batches.insert().values(
                    id=bid,
                    user_id=uid,
                    batch_num=bnum,
                    name=bname,
                    status="running",
                    total_count=len(actionable),
                    client_token=tok,
                    options_json=json.dumps(opts, separators=(",", ":"))[:4000],
                    created_at=now_t,
                    updated_at=now_t,
                )
            )

        for idx, it in enumerate(actionable):
            raw_url = str(it.get("raw_url") or it.get("canonical_url") or "").strip()
            canon = sources.normalize_url(str(it.get("canonical_url") or raw_url))
            plat = str(it.get("platform") or sources.detect_platform(canon))
            act = str(it.get("action") or "import")
            sid = str(it.get("source_id") or "")
            item_id = "bbi_" + secrets.token_hex(6)
            job_id = ""
            item_status = "queued"
            err = ""
            title = str(it.get("title") or canon)[:300]

            try:
                job_opts = dict(opts)
                job_opts["bulk_batch_id"] = bid
                job_opts["bulk_item_id"] = item_id
                if it.get("drive_file_id"):
                    job_opts["drive_file_id"] = str(it["drive_file_id"])[:140]
                if it.get("modified_time"):
                    job_opts["drive_modified_at"] = str(it["modified_time"])[:64]
                if it.get("size_bytes"):
                    job_opts["drive_size_bytes"] = int(it["size_bytes"])
                if it.get("force_reimport") or it.get("import_state") == "modified":
                    job_opts["force_reimport"] = True

                if act == "more_clips" and sid and not job_opts.get("force_reimport") and not job_opts.get("import_only"):
                    j = jobs.create_more_clips_from_source(uid, sid, options=job_opts, creator=creator)
                    job_id = j["id"]
                    title = j.get("title") or title
                else:
                    # Check again if unchanged source exists in DB to avoid redundant download
                    ex = sources.find_by_drive_or_url(uid, job_opts.get("drive_file_id", ""), canon) if not job_opts.get("force_reimport") else None
                    if ex and not job_opts.get("force_reimport") and not job_opts.get("import_only"):
                        sid = ex["id"]
                        j = jobs.create_more_clips_from_source(uid, sid, options=job_opts, creator=creator)
                    else:
                        j = jobs.create(
                            {"type": "url", "url": canon, "name": title},
                            job_opts,
                            enqueue=True,
                            creator=creator or None,
                        )
                    job_id = j["id"]
                    title = j.get("title") or title
            except Exception as e:
                item_status = "error"
                err = str(e)[:400]

            with db.engine.begin() as c:
                c.execute(
                    db.bulk_batch_items.insert().values(
                        id=item_id,
                        batch_id=bid,
                        user_id=uid,
                        raw_url=raw_url[:600],
                        canonical_url=canon[:600],
                        platform=plat[:40],
                        title=title,
                        action=act,
                        validation_status=str(it.get("validation_status") or "Ready to Import")[:40],
                        source_id=sid,
                        job_id=job_id,
                        status=item_status,
                        error=err,
                        sort_order=idx,
                        created_at=now_t,
                        updated_at=now_t,
                    )
                )

    return get_batch(uid, bid) or {"id": bid}


def _live_item_view(row_dict: dict) -> dict:
    from . import jobs
    d = dict(row_dict)
    jid = d.get("job_id") or ""
    j = jobs.get(jid) if jid else None
    if j:
        d["title"] = j.get("title") or d.get("title") or d.get("canonical_url")
        d["progress"] = float(j.get("progress") or 0.0)
        d["stage"] = j.get("stage") or ""
        clips = [c for c in (j.get("clips") or []) if c.get("status") != "dropped"]
        d["clip_count"] = len(clips)
        d["clips_done"] = sum(1 for c in clips if c.get("status") == "done")
        j_st = j.get("status") or "queued"
        if j_st == "done":
            d["status"] = "done"
            d["error"] = ""
        elif j_st == "error":
            d["status"] = "cancelled" if (j.get("error") == jobs.CANCELLED or d.get("status") == "cancelled") else "error"
            d["error"] = j.get("error") or d.get("error") or ""
        elif j_st == "cancelled":
            d["status"] = "cancelled"
        elif j_st == "running":
            st_low = (j.get("stage") or "").lower()
            if "download" in st_low or "audio" in st_low or "getting" in st_low:
                d["status"] = "downloading"
            elif "validat" in st_low or "extract" in st_low:
                d["status"] = "validating"
            elif "align" in st_low:
                d["status"] = "aligning"
            elif "transcrib" in st_low or "speech" in st_low or "transcript" in st_low:
                d["status"] = "transcribing"
            elif "moment" in st_low or "finding" in st_low or "detect" in st_low or "ai" in st_low:
                d["status"] = "analyzing"
            elif "clip" in st_low or "render" in st_low or "making" in st_low or "final" in st_low:
                d["status"] = "rendering"
            else:
                d["status"] = "processing"
        else:
            if d.get("status") not in ("paused", "cancelled", "skipped"):
                d["status"] = "queued"
    else:
        d["progress"] = 1.0 if d.get("status") == "done" else 0.0
        d["stage"] = d.get("status") or "queued"
        d["clip_count"] = 0
        d["clips_done"] = 0
    return d


def _hydrate_batch(batch_row: dict, item_rows: list[dict]) -> dict:
    items = [_live_item_view(r) for r in item_rows]
    total = len(items)
    completed = sum(1 for x in items if x["status"] == "done")
    failed = sum(1 for x in items if x["status"] == "error")
    cancelled = sum(1 for x in items if x["status"] in ("cancelled", "skipped"))
    processing = sum(1 for x in items if x["status"] in ("downloading", "transcribing", "analyzing", "rendering", "processing"))
    queued = sum(1 for x in items if x["status"] in ("queued", "paused"))
    overall_prog = (sum(float(x.get("progress") or 0.0) for x in items) / total) if total else 0.0

    b_status = batch_row.get("status") or "running"
    if b_status not in ("paused", "cancelled"):
        if total > 0 and (completed + failed + cancelled) >= total:
            b_status = "done"
        else:
            b_status = "running"

    return {
        **batch_row,
        "status": b_status,
        "total": total,
        "completed": completed,
        "processing": processing,
        "queued": queued,
        "failed": failed,
        "cancelled": cancelled,
        "progress": round(overall_prog, 4),
        "items": items,
    }


def list_batches(uid: str, limit: int = 20) -> list[dict]:
    with db.engine.connect() as c:
        b_rows = c.execute(
            sa.select(db.bulk_batches)
            .where(db.bulk_batches.c.user_id == uid)
            .order_by(db.bulk_batches.c.created_at.desc())
            .limit(limit)
        ).fetchall()
        out = []
        for br in b_rows:
            bd = dict(br._mapping)
            i_rows = c.execute(
                sa.select(db.bulk_batch_items)
                .where(db.bulk_batch_items.c.batch_id == bd["id"], db.bulk_batch_items.c.user_id == uid)
                .order_by(db.bulk_batch_items.c.sort_order.asc())
            ).fetchall()
            out.append(_hydrate_batch(bd, [dict(r._mapping) for r in i_rows]))
        return out


def get_batch(uid: str, bid: str) -> Optional[dict]:
    with db.engine.connect() as c:
        br = c.execute(
            sa.select(db.bulk_batches).where(db.bulk_batches.c.id == bid, db.bulk_batches.c.user_id == uid)
        ).first()
        if not br:
            return None
        i_rows = c.execute(
            sa.select(db.bulk_batch_items)
            .where(db.bulk_batch_items.c.batch_id == bid, db.bulk_batch_items.c.user_id == uid)
            .order_by(db.bulk_batch_items.c.sort_order.asc())
        ).fetchall()
        return _hydrate_batch(dict(br._mapping), [dict(r._mapping) for r in i_rows])


def is_batch_paused(bid: str) -> bool:
    if not bid:
        return False
    with db.engine.connect() as c:
        st = c.execute(sa.select(db.bulk_batches.c.status).where(db.bulk_batches.c.id == bid)).scalar()
    return st == "paused"


def update_item_from_job(job_id: str, status: str, error: str = "", source_id: str = ""):
    if not job_id:
        return
    now_t = time.time()
    patch = {"status": str(status)[:32], "updated_at": now_t}
    if error is not None:
        patch["error"] = str(error)[:400]
    if source_id:
        patch["source_id"] = str(source_id)[:64]
    with db.engine.begin() as c:
        c.execute(db.bulk_batch_items.update().where(db.bulk_batch_items.c.job_id == job_id).values(**patch))
        if status in ("done", "error", "cancelled", "skipped"):
            bid = c.execute(sa.select(db.bulk_batch_items.c.batch_id).where(db.bulk_batch_items.c.job_id == job_id)).scalar()
            if bid:
                rows = c.execute(sa.select(db.bulk_batch_items.c.status).where(db.bulk_batch_items.c.batch_id == bid)).fetchall()
                sts = [r[0] for r in rows]
                if sts and all(s in ("done", "error", "cancelled", "skipped") for s in sts):
                    b_name = c.execute(sa.select(db.bulk_batches.c.name).where(db.bulk_batches.c.id == bid)).scalar() or "Bulk Batch"
                    done_n = sum(1 for s in sts if s == "done")
                    try:
                        from . import notices
                        notices.push_desktop("batch_done", f"{b_name} finished", f"{done_n}/{len(sts)} videos completed.")
                    except Exception:  # noqa: BLE001
                        pass


def pause_batch(uid: str, bid: str) -> Optional[dict]:
    now_t = time.time()
    with db.engine.begin() as c:
        row = c.execute(sa.select(db.bulk_batches).where(db.bulk_batches.c.id == bid, db.bulk_batches.c.user_id == uid)).first()
        if not row:
            return None
        c.execute(db.bulk_batches.update().where(db.bulk_batches.c.id == bid).values(status="paused", updated_at=now_t))
        c.execute(
            db.bulk_batch_items.update()
            .where(db.bulk_batch_items.c.batch_id == bid, db.bulk_batch_items.c.status == "queued")
            .values(status="paused", updated_at=now_t)
        )
    return get_batch(uid, bid)


def resume_batch(uid: str, bid: str) -> Optional[dict]:
    from . import jobs
    now_t = time.time()
    with db.engine.begin() as c:
        row = c.execute(sa.select(db.bulk_batches).where(db.bulk_batches.c.id == bid, db.bulk_batches.c.user_id == uid)).first()
        if not row:
            return None
        c.execute(db.bulk_batches.update().where(db.bulk_batches.c.id == bid).values(status="running", updated_at=now_t))
        items = c.execute(
            sa.select(db.bulk_batch_items).where(
                db.bulk_batch_items.c.batch_id == bid,
                db.bulk_batch_items.c.status.in_(["paused", "queued"]),
            )
        ).fetchall()
        c.execute(
            db.bulk_batch_items.update()
            .where(db.bulk_batch_items.c.batch_id == bid, db.bulk_batch_items.c.status == "paused")
            .values(status="queued", updated_at=now_t)
        )
    for it in items:
        jid = it._mapping.get("job_id")
        j = jobs.get(jid) if jid else None
        if j and j.get("status") == "queued":
            jobs.enqueue(j)
    return get_batch(uid, bid)


def cancel_batch(uid: str, bid: str) -> Optional[dict]:
    from . import jobs
    now_t = time.time()
    with db.engine.begin() as c:
        row = c.execute(sa.select(db.bulk_batches).where(db.bulk_batches.c.id == bid, db.bulk_batches.c.user_id == uid)).first()
        if not row:
            return None
        c.execute(db.bulk_batches.update().where(db.bulk_batches.c.id == bid).values(status="cancelled", updated_at=now_t))
        items = c.execute(
            sa.select(db.bulk_batch_items).where(
                db.bulk_batch_items.c.batch_id == bid,
                db.bulk_batch_items.c.status.in_(["queued", "paused"]),
            )
        ).fetchall()
        c.execute(
            db.bulk_batch_items.update()
            .where(
                db.bulk_batch_items.c.batch_id == bid,
                db.bulk_batch_items.c.status.in_(["queued", "paused"]),
            )
            .values(status="cancelled", error="Cancelled by user.", updated_at=now_t)
        )
    for it in items:
        jid = it._mapping.get("job_id")
        if jid:
            try:
                jobs.cancel(jid)
            except Exception:
                pass
    return get_batch(uid, bid)


def retry_batch(uid: str, bid: str) -> Optional[dict]:
    from . import jobs
    now_t = time.time()
    with db.engine.connect() as c:
        br = c.execute(sa.select(db.bulk_batches).where(db.bulk_batches.c.id == bid, db.bulk_batches.c.user_id == uid)).first()
        if not br:
            return None
        opts = json.loads(br._mapping.get("options_json") or "{}")
        failed_items = c.execute(
            sa.select(db.bulk_batch_items).where(
                db.bulk_batch_items.c.batch_id == bid,
                db.bulk_batch_items.c.status.in_(["error", "cancelled"]),
            )
        ).fetchall()

    if not failed_items:
        return get_batch(uid, bid)

    with db.engine.begin() as c:
        c.execute(db.bulk_batches.update().where(db.bulk_batches.c.id == bid).values(status="running", updated_at=now_t))

    for it in failed_items:
        d = dict(it._mapping)
        job_opts = dict(opts)
        job_opts["bulk_batch_id"] = bid
        job_opts["bulk_item_id"] = d["id"]
        try:
            if d.get("source_id"):
                j = jobs.create_more_clips_from_source(uid, d["source_id"], options=job_opts)
            else:
                j = jobs.create({"type": "url", "url": d["canonical_url"], "name": d["title"]}, job_opts, enqueue=True)
            with db.engine.begin() as c:
                c.execute(
                    db.bulk_batch_items.update()
                    .where(db.bulk_batch_items.c.id == d["id"])
                    .values(job_id=j["id"], status="queued", error="", updated_at=now_t)
                )
        except Exception as e:
            with db.engine.begin() as c:
                c.execute(
                    db.bulk_batch_items.update()
                    .where(db.bulk_batch_items.c.id == d["id"])
                    .values(status="error", error=str(e)[:400], updated_at=now_t)
                )

    return get_batch(uid, bid)


def delete_batch(uid: str, bid: str, delete_jobs: bool = False) -> bool:
    """Delete a bulk batch (and optionally its jobs), cancelling any active items first."""
    from . import jobs
    with db.engine.connect() as c:
        row = c.execute(
            sa.select(db.bulk_batches.c.id).where(
                db.bulk_batches.c.id == bid,
                db.bulk_batches.c.user_id == uid,
            )
        ).fetchone()
        if not row:
            return False
        items = c.execute(
            sa.select(db.bulk_batch_items.c.job_id).where(db.bulk_batch_items.c.batch_id == bid)
        ).fetchall()
    for r in items:
        jid = r._mapping.get("job_id")
        if not jid:
            continue
        try:
            jobs.cancel(jid)
        except Exception:
            pass
        if delete_jobs:
            try:
                jobs.delete(jid)
            except Exception:
                pass
    with db.engine.begin() as c:
        c.execute(db.bulk_batch_items.delete().where(db.bulk_batch_items.c.batch_id == bid))
        c.execute(db.bulk_batches.delete().where(db.bulk_batches.c.id == bid, db.bulk_batches.c.user_id == uid))
    return True


def retry_item(uid: str, bid: str, item_id: str) -> Optional[dict]:
    """Retry a single failed/cancelled video inside a bulk/folder batch without resetting other items."""
    from . import jobs
    now_t = time.time()
    with db.engine.connect() as c:
        br = c.execute(sa.select(db.bulk_batches).where(db.bulk_batches.c.id == bid, db.bulk_batches.c.user_id == uid)).first()
        it = c.execute(
            sa.select(db.bulk_batch_items).where(
                db.bulk_batch_items.c.id == item_id,
                db.bulk_batch_items.c.batch_id == bid,
                db.bulk_batch_items.c.user_id == uid,
            )
        ).first()
    if not br or not it:
        return None
    opts = json.loads(br._mapping.get("options_json") or "{}")
    d = dict(it._mapping)
    job_opts = {**opts, "bulk_batch_id": bid, "bulk_item_id": d["id"]}
    try:
        if d.get("source_id") and not job_opts.get("force_reimport") and not job_opts.get("import_only"):
            j = jobs.create_more_clips_from_source(uid, d["source_id"], options=job_opts)
        else:
            j = jobs.create({"type": "url", "url": d["canonical_url"], "name": d["title"]}, job_opts, enqueue=True)
        with db.engine.begin() as c:
            c.execute(db.bulk_batches.update().where(db.bulk_batches.c.id == bid).values(status="running", updated_at=now_t))
            c.execute(
                db.bulk_batch_items.update()
                .where(db.bulk_batch_items.c.id == item_id)
                .values(job_id=j["id"], status="queued", error="", updated_at=now_t)
            )
    except Exception as e:
        with db.engine.begin() as c:
            c.execute(
                db.bulk_batch_items.update()
                .where(db.bulk_batch_items.c.id == item_id)
                .values(status="error", error=str(e)[:400], updated_at=now_t)
            )
    return get_batch(uid, bid)


def cancel_item(uid: str, bid: str, item_id: str) -> Optional[dict]:
    """Cancel one video inside a bulk/folder batch cleanly."""
    from . import jobs
    now_t = time.time()
    with db.engine.connect() as c:
        it = c.execute(
            sa.select(db.bulk_batch_items).where(
                db.bulk_batch_items.c.id == item_id,
                db.bulk_batch_items.c.batch_id == bid,
                db.bulk_batch_items.c.user_id == uid,
            )
        ).first()
    if not it:
        return None
    jid = it._mapping.get("job_id")
    if jid:
        try:
            jobs.cancel(jid)
        except Exception:
            pass
    with db.engine.begin() as c:
        c.execute(
            db.bulk_batch_items.update()
            .where(db.bulk_batch_items.c.id == item_id)
            .values(status="cancelled", error="Cancelled by user.", updated_at=now_t)
        )
    return get_batch(uid, bid)


def recover_pending_batches():
    """On server startup, recover any unfinished bulk batch items whose jobs were interrupted."""
    from . import ctx, jobs
    with db.engine.connect() as c:
        running_batches = c.execute(
            sa.select(db.bulk_batches.c.id).where(db.bulk_batches.c.status == "running")
        ).fetchall()
        bids = [r._mapping["id"] for r in running_batches]
        if not bids:
            return
        items = c.execute(
            sa.select(db.bulk_batch_items.c.job_id, db.bulk_batch_items.c.user_id).where(
                db.bulk_batch_items.c.batch_id.in_(bids),
                db.bulk_batch_items.c.status.in_(["queued", "downloading", "transcribing", "analyzing", "rendering", "processing"]),
            )
        ).fetchall()
    for it in items:
        jid = it._mapping.get("job_id")
        uid = it._mapping.get("user_id") or "u_local"
        if not jid:
            continue
        try:
            with ctx.as_user(uid):
                j = jobs.get(jid)
                if j and j.get("status") == "queued":
                    # Re-enqueue only if not already in _q; FairQueue deduplicates by job id
                    jobs.enqueue(j)
        except Exception:
            pass
