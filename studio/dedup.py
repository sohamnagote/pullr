"""Duplicate & Repost Guard: transcript, shingle, time-interval & audio contour fingerprinting."""
import hashlib
import json
import re
import secrets
import time
from typing import Optional

import numpy as np
import sqlalchemy as sa

from . import db, roman, sources


def _normalize_words(words_or_text) -> list[str]:
    if isinstance(words_or_text, str):
        text = words_or_text
    else:
        text = " ".join(str(w.get("w") or "") for w in (words_or_text or []) if isinstance(w, dict))
    rom = roman.to_roman(text).lower()
    return [t for t in re.findall(r"[a-z0-9]+", rom) if t]


def compute_audio_fp(pcm_slice: Optional[np.ndarray]) -> str:
    """Compute a compact 32-nibble quantized RMS envelope contour for coarse audio similarity matching."""
    if pcm_slice is None or len(pcm_slice) < 3200:
        return ""
    x = pcm_slice.astype(np.float32)
    if np.abs(x).max() > 1.5:
        x = x / 32768.0
    bins = np.array_split(x, 32)
    rms = np.array([float(np.sqrt(np.mean(b ** 2) + 1e-9)) for b in bins], dtype=np.float32)
    hi = float(rms.max()) or 1.0
    norm = np.clip((rms / hi) * 15.0, 0, 15).astype(int)
    return "".join(f"{int(v):x}" for v in norm)


def _audio_sim(fp1: str, fp2: str) -> float:
    if not fp1 or not fp2 or len(fp1) != len(fp2):
        return 0.0
    a = np.array([int(c, 16) for c in fp1], dtype=np.float32)
    b = np.array([int(c, 16) for c in fp2], dtype=np.float32)
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    if na < 1e-6 or nb < 1e-6:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def compute_signatures(words_or_text, pcm_slice: Optional[np.ndarray] = None) -> dict:
    toks = _normalize_words(words_or_text)
    if len(toks) < 6:
        return {"text_hash": "", "shingles": [], "audio_fp": compute_audio_fp(pcm_slice)}
    joined = " ".join(toks)
    thash = hashlib.sha256(joined.encode("utf-8")).hexdigest()
    shingles = sorted({
        hashlib.blake2b(" ".join(toks[i:i + 3]).encode("utf-8"), digest_size=6).hexdigest()
        for i in range(max(0, len(toks) - 2))
    })[:120]
    return {"text_hash": thash, "shingles": shingles, "audio_fp": compute_audio_fp(pcm_slice)}


def _interval_overlap_ratio(a0: float, b0: float, a1: float, b1: float) -> float:
    inter = max(0.0, min(b0, b1) - max(a0, a1))
    if inter <= 0:
        return 0.0
    min_d = max(1.0, min(b0 - a0, b1 - a1))
    return inter / min_d


def check_duplicate(
    uid: str,
    words_or_text,
    pcm_slice: Optional[np.ndarray] = None,
    source_url: str = "",
    start: float = 0.0,
    end: float = 0.0,
    job_id: str = "",
    clip_id: str = "",
) -> Optional[dict]:
    """Return match metadata if this clip matches a previously clipped/posted segment for `uid`."""
    if not uid:
        return None
    sig = compute_signatures(words_or_text, pcm_slice)
    norm_url = sources.normalize_url(source_url) if source_url else ""
    sh_set = set(sig["shingles"])

    with db.engine.connect() as c:
        rows = c.execute(
            sa.select(db.clip_fingerprints)
            .where(db.clip_fingerprints.c.user_id == uid)
            .order_by(db.clip_fingerprints.c.created_at.desc())
            .limit(800)
        ).fetchall()

    best = None
    best_score = 0.0
    for r in rows:
        m = dict(r._mapping)
        if job_id and clip_id and m.get("job_id") == job_id and m.get("clip_id") == clip_id:
            continue
        score = 0.0
        reason = ""
        if sig["text_hash"] and m.get("text_hash") == sig["text_hash"]:
            score, reason = 1.0, "identical_transcript"
        else:
            if sh_set and m.get("shingles_json"):
                try:
                    other = set(json.loads(m["shingles_json"]))
                    if other and len(sh_set & other) >= 5:
                        jac = len(sh_set & other) / max(1, len(sh_set | other))
                        if jac >= 0.60:
                            score, reason = round(jac, 3), "matching_transcript"
                except (ValueError, TypeError):
                    pass
            if not reason and sig["audio_fp"] and m.get("audio_fp"):
                asim = _audio_sim(sig["audio_fp"], m["audio_fp"])
                if asim >= 0.94 and sh_set and m.get("shingles_json"):
                    try:
                        other = set(json.loads(m["shingles_json"]))
                        jac = len(sh_set & other) / max(1, len(sh_set | other)) if other else 0.0
                        if jac >= 0.28:
                            score, reason = round(asim, 3), "audio_and_speech_match"
                    except (ValueError, TypeError):
                        pass
            if not reason and norm_url and m.get("source_url") == norm_url and end > start:
                ov = _interval_overlap_ratio(start, end, float(m.get("start_sec") or 0), float(m.get("end_sec") or 0))
                if ov >= 0.55:
                    score, reason = round(ov, 3), "overlapping_source_segment"
        if reason and score > best_score:
            best_score = score
            try:
                posted_acc = json.loads(m.get("posted_accounts_json") or "[]")
            except (ValueError, TypeError):
                posted_acc = []
            best = {
                "duplicate": True,
                "score": score,
                "reason": reason,
                "fingerprint_id": m["id"],
                "match_job_id": m.get("job_id") or "",
                "match_clip_id": m.get("clip_id") or "",
                "match_title": m.get("title") or "",
                "posted_accounts": posted_acc,
            }
    return best


def register_clip(
    uid: str,
    job_id: str,
    clip_id: str,
    words_or_text,
    pcm_slice: Optional[np.ndarray] = None,
    creator_id: str = "",
    source_url: str = "",
    title: str = "",
    start: float = 0.0,
    end: float = 0.0,
) -> Optional[str]:
    if not uid or not job_id or not clip_id:
        return None
    sig = compute_signatures(words_or_text, pcm_slice)
    if not sig["text_hash"] and not sig["audio_fp"]:
        return None
    norm_url = sources.normalize_url(source_url) if source_url else ""
    now_t = time.time()
    sh_json = json.dumps(sig["shingles"], separators=(",", ":"))
    with db.engine.begin() as c:
        row = c.execute(
            sa.select(db.clip_fingerprints.c.id).where(
                db.clip_fingerprints.c.user_id == uid,
                db.clip_fingerprints.c.job_id == job_id,
                db.clip_fingerprints.c.clip_id == clip_id,
            )
        ).first()
        vals = {
            "creator_id": str(creator_id or "")[:64],
            "source_url": norm_url[:600],
            "title": str(title or "")[:256],
            "start_sec": float(start or 0.0),
            "end_sec": float(end or 0.0),
            "text_hash": sig["text_hash"],
            "shingles_json": sh_json,
            "audio_fp": sig["audio_fp"],
        }
        if row:
            c.execute(db.clip_fingerprints.update().where(db.clip_fingerprints.c.id == row._mapping["id"]).values(**vals))
            return row._mapping["id"]
        fid = "fp_" + secrets.token_hex(6)
        c.execute(db.clip_fingerprints.insert().values(
            id=fid, user_id=uid, job_id=job_id, clip_id=clip_id,
            posted_accounts_json="[]", created_at=now_t, **vals
        ))
        return fid


def mark_posted(uid: str, job_id: str, clip_id: str, account_id: str) -> None:
    if not uid or not account_id:
        return
    with db.engine.begin() as c:
        row = c.execute(
            sa.select(db.clip_fingerprints).where(
                db.clip_fingerprints.c.user_id == uid,
                db.clip_fingerprints.c.job_id == job_id,
                db.clip_fingerprints.c.clip_id == clip_id,
            )
        ).first()
        if not row:
            return
        m = dict(row._mapping)
        try:
            accs = json.loads(m.get("posted_accounts_json") or "[]")
        except (ValueError, TypeError):
            accs = []
        if account_id not in accs:
            accs.append(account_id)
            c.execute(
                db.clip_fingerprints.update()
                .where(db.clip_fingerprints.c.id == m["id"])
                .values(posted_accounts_json=json.dumps(accs, separators=(",", ":")))
            )


def is_repost_blocked(uid: str, job_id: str, clip_id: str, account_id: str, words_or_text=None, source_url: str = "", start: float = 0.0, end: float = 0.0) -> Optional[dict]:
    """Check if this clip (or an identical/duplicate fingerprint) has already been posted to `account_id`."""
    if not uid or not account_id:
        return None
    if words_or_text:
        m = check_duplicate(uid, words_or_text, source_url=source_url, start=start, end=end, job_id="", clip_id="")
        if m and account_id in (m.get("posted_accounts") or []):
            return m
    with db.engine.connect() as c:
        row = c.execute(
            sa.select(db.clip_fingerprints).where(
                db.clip_fingerprints.c.user_id == uid,
                db.clip_fingerprints.c.job_id == job_id,
                db.clip_fingerprints.c.clip_id == clip_id,
            )
        ).first()
    if row:
        try:
            accs = json.loads(row._mapping.get("posted_accounts_json") or "[]")
        except (ValueError, TypeError):
            accs = []
        if account_id in accs:
            return {"duplicate": True, "reason": "already_posted_account", "match_title": row._mapping.get("title") or ""}
    return None


def list_fingerprints(uid: str, limit: int = 80) -> list[dict]:
    with db.engine.connect() as c:
        rows = c.execute(
            sa.select(db.clip_fingerprints)
            .where(db.clip_fingerprints.c.user_id == uid)
            .order_by(db.clip_fingerprints.c.created_at.desc())
            .limit(max(1, min(200, int(limit))))
        ).fetchall()
    out = []
    for r in rows:
        m = dict(r._mapping)
        try:
            m["posted_accounts"] = json.loads(m.pop("posted_accounts_json", "[]") or "[]")
        except (ValueError, TypeError):
            m["posted_accounts"] = []
        m.pop("shingles_json", None)
        out.append(m)
    return out


def delete_fingerprint(uid: str, fid: str) -> bool:
    with db.engine.begin() as c:
        res = c.execute(
            db.clip_fingerprints.delete().where(
                db.clip_fingerprints.c.id == fid,
                db.clip_fingerprints.c.user_id == uid,
            )
        )
        return res.rowcount > 0
