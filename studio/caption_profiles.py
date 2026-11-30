"""Saved Custom Caption Instruction Profiles & normalization helpers."""
import re
import secrets
import time
from typing import Optional

import sqlalchemy as sa

from . import db

TONES = ("automatic", "casual", "professional", "funny", "engaging")


def normalize_ig_handle(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    # Extract username if a full instagram.com URL was pasted
    m = re.search(r"instagram\.com/([A-Za-z0-9_.]+)", s, re.I)
    if m:
        s = m.group(1)
    s = re.sub(r"[^A-Za-z0-9_.]", "", s.lstrip("@"))[:60]
    return f"@{s}" if s else ""


def normalize_hashtags(raw: str) -> list[str]:
    if isinstance(raw, list):
        tokens = raw
    else:
        tokens = re.split(r"[\s,;]+", str(raw or ""))
    out = []
    seen = set()
    for t in tokens:
        clean = re.sub(r"[^\w]", "", str(t).lstrip("#"))[:40]
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            out.append(clean)
    return out[:20]


def normalize_custom_instructions(raw: Optional[dict]) -> dict:
    d = raw if isinstance(raw, dict) else {}
    tone = str(d.get("tone") or "automatic").strip().lower()
    if tone not in TONES:
        tone = "automatic"
    try:
        max_tags = max(0, min(15, int(d.get("max_hashtags") if d.get("max_hashtags") is not None else 5)))
    except (TypeError, ValueError):
        max_tags = 5

    yt_url = str(d.get("youtube_url") or "").strip()[:300]
    ig_url = str(d.get("instagram_url") or "").strip()[:300]
    if yt_url and not re.match(r"^https?://", yt_url, re.I):
        yt_url = ""
    if ig_url and not re.match(r"^https?://", ig_url, re.I):
        ig_url = ""

    return {
        "name": str(d.get("name") or "").strip()[:120],
        "creator_name": str(d.get("creator_name") or "").strip()[:120],
        "instagram_handle": normalize_ig_handle(d.get("instagram_handle") or ""),
        "youtube_channel": str(d.get("youtube_channel") or "").strip()[:120],
        "youtube_url": yt_url,
        "instagram_url": ig_url,
        "instructions": str(d.get("instructions") or "").strip()[:2000],
        "include_creator_mention": bool(d.get("include_creator_mention", True)),
        "include_youtube_name": bool(d.get("include_youtube_name", True)),
        "include_instagram_handle": bool(d.get("include_instagram_handle", True)),
        "include_hashtags": bool(d.get("include_hashtags", True)),
        "custom_hashtags": " ".join(f"#{t}" for t in normalize_hashtags(d.get("custom_hashtags") or "")),
        "max_hashtags": max_tags,
        "tone": tone,
    }


def build_instruction_preview(raw: Optional[dict]) -> str:
    cfg = normalize_custom_instructions(raw)
    parts = []
    if cfg["include_creator_mention"] and cfg["creator_name"]:
        parts.append(f"Creator: {cfg['creator_name']}")
    if cfg["include_instagram_handle"] and cfg["instagram_handle"]:
        parts.append(f"Instagram: {cfg['instagram_handle']}")
    if cfg["include_youtube_name"] and cfg["youtube_channel"]:
        yt = cfg["youtube_channel"] + (f" ({cfg['youtube_url']})" if cfg["youtube_url"] else "")
        parts.append(f"YouTube: {yt}")
    if cfg["tone"] != "automatic":
        parts.append(f"Tone: {cfg['tone'].title()}")
    if not cfg["include_hashtags"] or cfg["max_hashtags"] == 0:
        parts.append("Hashtags: Disabled")
    else:
        tag_note = f"up to {cfg['max_hashtags']}"
        if cfg["custom_hashtags"]:
            tag_note += f" (include {cfg['custom_hashtags']})"
        parts.append(f"Hashtags: {tag_note}")
    if cfg["instructions"]:
        parts.append(f"Instructions: {cfg['instructions']}")
    return " | ".join(parts) if parts else "Default AI caption generation (no custom instructions active)."


def list_profiles(uid: str) -> list[dict]:
    with db.engine.connect() as c:
        rows = c.execute(
            sa.select(db.caption_instruction_profiles)
            .where(db.caption_instruction_profiles.c.user_id == uid)
            .order_by(db.caption_instruction_profiles.c.updated_at.desc())
        ).fetchall()
    return [dict(r._mapping) for r in rows]


def get_profile(uid: str, pid: str) -> Optional[dict]:
    if not pid:
        return None
    with db.engine.connect() as c:
        row = c.execute(
            sa.select(db.caption_instruction_profiles).where(
                db.caption_instruction_profiles.c.id == pid,
                db.caption_instruction_profiles.c.user_id == uid,
            )
        ).first()
    return dict(row._mapping) if row else None


def create_profile(uid: str, data: dict) -> dict:
    cfg = normalize_custom_instructions(data)
    name = cfg["name"] or cfg["creator_name"] or "Custom Profile"
    now_t = time.time()
    pid = "cp_" + secrets.token_hex(6)
    vals = {
        "id": pid,
        "user_id": uid,
        **cfg,
        "name": name,
        "created_at": now_t,
        "updated_at": now_t,
    }
    with db.engine.begin() as c:
        c.execute(db.caption_instruction_profiles.insert().values(**vals))
    return vals


def update_profile(uid: str, pid: str, data: dict) -> dict:
    old = get_profile(uid, pid)
    if not old:
        raise KeyError("Profile not found")
    merged = {**old, **(data or {})}
    cfg = normalize_custom_instructions(merged)
    name = cfg["name"] or old["name"]
    now_t = time.time()
    vals = {**cfg, "name": name, "updated_at": now_t}
    with db.engine.begin() as c:
        c.execute(
            db.caption_instruction_profiles.update()
            .where(db.caption_instruction_profiles.c.id == pid, db.caption_instruction_profiles.c.user_id == uid)
            .values(**vals)
        )
    return {**old, **vals}


def duplicate_profile(uid: str, pid: str) -> dict:
    old = get_profile(uid, pid)
    if not old:
        raise KeyError("Profile not found")
    copy_data = dict(old)
    copy_data["name"] = f"{old['name'][:110]} (Copy)"
    return create_profile(uid, copy_data)


def delete_profile(uid: str, pid: str) -> bool:
    with db.engine.begin() as c:
        res = c.execute(
            db.caption_instruction_profiles.delete().where(
                db.caption_instruction_profiles.c.id == pid,
                db.caption_instruction_profiles.c.user_id == uid,
            )
        )
        return res.rowcount > 0
