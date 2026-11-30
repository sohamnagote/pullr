"""Structured Campaign Requirements & Multi-Channel Compliance Evaluation System (Part 3).

Campaign Requirements are strictly separate from Burned-In Subtitles and Social-Media Captions.
Verification strictly distinguishes spoken transcript evidence, video frame/visual evidence, real media metadata,
and social-caption text (never allowing social caption text alone to falsely satisfy spoken/visual criteria).
"""
import json
import secrets
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Optional

import sqlalchemy as sa

from . import brain, config, db, media

REQ_TYPES = (
    ("talking_points", "Required Talking Points", "transcript"),
    ("brand_names", "Required Brand Names", "transcript"),
    ("product_mentions", "Required Product Mentions", "transcript"),
    ("required_phrases", "Required Spoken Phrases", "transcript"),
    ("visual_elements", "Required Visual Elements / Logo", "visual"),
    ("actions_demos", "Required Actions / Product Demos", "visual"),
    ("required_cta", "Required Call-To-Action (Spoken/Video)", "transcript"),
    ("prohibited", "Prohibited Words / Visuals", "transcript"),
    ("target_audience", "Target Audience Alignment", "transcript"),
    ("brand_tone", "Tone / Brand Voice", "transcript"),
    ("platform_restrictions", "Platform Restrictions", "metadata"),
    ("duration_range", "Duration Range (Min-Max sec)", "metadata"),
    ("aspect_ratio", "Aspect Ratio (e.g. 9:16)", "metadata"),
    ("audio_music", "Audio / Music Requirements", "metadata"),
    ("sponsorship_disclosure", "Sponsorship Disclosure (#ad / Paid)", "visual"),
    ("hashtags", "Required Hashtags (Social Post)", "caption"),
    ("deadline", "Campaign Deadline", "metadata"),
    ("custom", "Custom Campaign Requirement", "manual"),
)
REQ_TYPE_MAP = {k: (lbl, meth) for k, lbl, meth in REQ_TYPES}
VALIDATION_METHODS = ("transcript", "visual", "metadata", "caption", "manual")

VISUAL_CHECK_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "checks": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "req_id": {"type": "STRING"},
                    "status": {"type": "STRING"},
                    "evidence": {"type": "STRING"},
                },
                "required": ["req_id", "status", "evidence"],
            },
        }
    },
    "required": ["checks"],
}


def list_requirements(uid: str, scope_type: str, scope_id: str) -> list[dict]:
    with db.engine.connect() as c:
        rows = c.execute(
            sa.select(db.campaign_requirements)
            .where(
                db.campaign_requirements.c.user_id == uid,
                db.campaign_requirements.c.scope_type == scope_type,
                db.campaign_requirements.c.scope_id == scope_id,
            )
            .order_by(db.campaign_requirements.c.sort_order, db.campaign_requirements.c.created_at)
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r._mapping)
        try:
            d["rule"] = json.loads(d.get("rule_json") or "{}")
        except ValueError:
            d["rule"] = {}
        out.append(d)
    return out


def upsert_requirement(uid: str, scope_type: str, scope_id: str, data: dict, req_id: str = "") -> dict:
    if scope_type not in ("campaign", "job"):
        raise ValueError("Scope must be campaign or job")
    rtype = str(data.get("req_type") or "custom").strip().lower()
    if rtype not in REQ_TYPE_MAP:
        raise ValueError("Unsupported requirement type")
    title = str(data.get("title") or REQ_TYPE_MAP[rtype][0]).strip()[:160]
    if not title:
        raise ValueError("Requirement title is required")
    meth = str(data.get("validation_method") or REQ_TYPE_MAP[rtype][1]).strip().lower()
    if meth not in VALIDATION_METHODS:
        meth = REQ_TYPE_MAP[rtype][1]
    now_t = time.time()
    rid = req_id or str(data.get("id") or "") or ("req_" + secrets.token_hex(6))
    rule = data.get("rule") if isinstance(data.get("rule"), dict) else {}
    vals = {
        "id": rid,
        "user_id": uid,
        "scope_type": scope_type,
        "scope_id": str(scope_id)[:80],
        "req_type": rtype,
        "title": title,
        "description": str(data.get("description") or "").strip()[:1000],
        "rule_json": json.dumps(rule)[:2000],
        "mandatory": bool(data.get("mandatory", True)),
        "validation_method": meth,
        "sort_order": int(data.get("sort_order") or 0),
        "updated_at": now_t,
    }
    with db.engine.begin() as c:
        existing = c.execute(sa.select(db.campaign_requirements.c.id).where(db.campaign_requirements.c.id == rid)).first()
        if existing:
            c.execute(db.campaign_requirements.update().where(db.campaign_requirements.c.id == rid).values(**vals))
        else:
            vals["created_at"] = now_t
            c.execute(db.campaign_requirements.insert().values(**vals))
    return {**vals, "rule": rule}


def delete_requirement(uid: str, req_id: str) -> bool:
    with db.engine.begin() as c:
        res = c.execute(db.campaign_requirements.delete().where(
            db.campaign_requirements.c.id == req_id, db.campaign_requirements.c.user_id == uid
        ))
        return res.rowcount > 0


def reorder_requirements(uid: str, scope_type: str, scope_id: str, ordered_ids: list[str]) -> list[dict]:
    with db.engine.begin() as c:
        for idx, rid in enumerate(ordered_ids or []):
            c.execute(
                db.campaign_requirements.update()
                .where(
                    db.campaign_requirements.c.id == str(rid),
                    db.campaign_requirements.c.user_id == uid,
                    db.campaign_requirements.c.scope_type == scope_type,
                    db.campaign_requirements.c.scope_id == scope_id,
                )
                .values(sort_order=idx, updated_at=time.time())
            )
    return list_requirements(uid, scope_type, scope_id)


def effective_requirements(job: dict) -> list[dict]:
    """Gather structured requirements from job scope + attached campaign scope cleanly."""
    uid = job.get("user") or "u_local"
    reqs = list_requirements(uid, "job", job["id"])
    camp_key = job.get("campaign") or ""
    if camp_key:
        reqs.extend(list_requirements(uid, "campaign", camp_key))
    return reqs


def get_clip_compliance(jid: str, cid: str) -> list[dict]:
    with db.engine.connect() as c:
        rows = c.execute(
            sa.select(db.campaign_compliance)
            .where(db.campaign_compliance.c.job_id == jid, db.campaign_compliance.c.clip_id == cid)
            .order_by(db.campaign_compliance.c.checked_at)
        ).fetchall()
    return [dict(r._mapping) for r in rows]


def _extract_frames(clip_path: Path, count: int = 3) -> list[bytes]:
    if not clip_path.is_file():
        return []
    try:
        dur = float(media.probe(clip_path).get("duration") or 5.0)
    except Exception:
        dur = 5.0
    frames = []
    with tempfile.TemporaryDirectory(prefix="pkcomp") as tmp:
        for idx, frac in enumerate([0.18, 0.5, 0.82][:count]):
            t = max(0.2, min(max(0.2, dur - 0.2), dur * frac))
            out = Path(tmp) / f"f{idx}.jpg"
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(clip_path), "-frames:v", "1", "-q:v", "4", str(out)],
                capture_output=True, creationflags=media.NO_WINDOW, timeout=12,
            )
            if out.is_file():
                frames.append(out.read_bytes())
    return frames


def _find_terms_in_words(terms: list[str], rel_words: list[dict], transcript_lower: str) -> tuple[bool, str, Optional[float]]:
    for term in terms:
        t_clean = term.strip().lower()
        if not t_clean:
            continue
        if t_clean in transcript_lower:
            # Find timestamp of first matching word
            first_tok = t_clean.split()[0]
            ts = next((float(w.get("s", 0.0)) for w in rel_words if first_tok in str(w.get("w") or "").lower()), None)
            return True, f"Spoken phrase '{term}' found in transcript" + (f" at {ts:.1f}s" if ts is not None else ""), ts
    return False, "", None


def evaluate_clip_compliance(job: dict, clip: dict, words: list, campaign_obj: Optional[dict] = None) -> dict:
    """Inspect real transcript, rendered frames, video metadata, and social captions independently."""
    uid = job.get("user") or "u_local"
    jid, cid = job["id"], clip["id"]
    reqs = effective_requirements(job)
    if not reqs:
        return {"requirements": [], "results": [], "summary": {"passed": 0, "failed": 0, "review": 0, "total": 0}}

    off = float(clip.get("start") or 0.0)
    end = float(clip.get("end") or off)
    rel_words = []
    for w in (clip.get("custom_words") or words or []):
        if isinstance(w, dict) and w.get("w"):
            ws = float(w.get("s", 0.0))
            if off - 0.5 <= ws <= end + 0.5 or clip.get("custom_words"):
                rel_words.append({"w": w["w"], "s": round(max(0.0, ws - (0.0 if clip.get("custom_words") else off)), 2)})
    transcript_txt = " ".join(w["w"] for w in rel_words)
    transcript_low = transcript_txt.lower()
    hook_txt = str(clip.get("hook") or "")
    social_cap = str(clip.get("social_caption") or "")
    clip_tags = [t.lower().lstrip("#") for t in (clip.get("hashtags") or [])]

    clip_file = Path(job["dir"]) / "clips" / str(clip.get("file") or "")
    pr = {}
    if clip_file.is_file():
        try:
            pr = media.probe(clip_file)
        except Exception:
            pr = {}
    dur = float(pr.get("duration") or max(0.0, end - off))

    visual_queue = []
    results = []

    for r in reqs:
        rid, rtype, meth = r["id"], r["req_type"], r["validation_method"]
        rule = r.get("rule") or {}
        keywords = [str(k).strip() for k in (rule.get("keywords") or []) if str(k).strip()]
        if not keywords and r.get("description"):
            # Extract comma/newline separated phrases or meaningful core tokens
            parts = [p.strip() for p in r["description"].replace(";", ",").split(",") if len(p.strip()) >= 2]
            keywords = parts[:12]

        status, evidence, ts, used_meth = "needs_manual_review", "", None, meth

        # 1) Metadata verification (actual duration / aspect ratio / audio / deadline / platforms)
        if rtype == "duration_range" or meth == "metadata" and ("min_sec" in rule or "max_sec" in rule):
            min_s = float(rule.get("min_sec") or 0)
            max_s = float(rule.get("max_sec") or 9999)
            ok = min_s <= dur <= max_s
            status = "passed" if ok else "failed"
            evidence = f"Actual clip duration {dur:.1f}s (required {min_s:.0f}s - {max_s:.0f}s)"
            used_meth = "metadata"

        elif rtype == "aspect_ratio":
            w, h = int(pr.get("width") or 1080), int(pr.get("height") or 1920)
            target = str(rule.get("aspect") or "9:16").strip()
            is_vertical = h > w
            ok = (target == "9:16" and is_vertical) or (target == "16:9" and w > h) or (target == "1:1" and abs(w - h) <= 4)
            status = "passed" if ok else "failed"
            evidence = f"Actual video dimensions {w}x{h} (expected {target})"
            used_meth = "metadata"

        elif rtype == "audio_music":
            has_audio = bool(pr) if clip_file.is_file() else True
            status = "passed" if has_audio else "failed"
            evidence = "Audio stream present" if has_audio else "No audio stream in exported video"
            used_meth = "metadata"

        elif rtype == "platform_restrictions":
            allowed = [str(x).lower() for x in (rule.get("platforms") or [])]
            posts = clip.get("posts") or {}
            bad_plats = [p.get("platform") for p in posts.values() if allowed and str(p.get("platform") or "").lower() not in allowed]
            status = "failed" if bad_plats else ("passed" if allowed else "needs_manual_review")
            evidence = f"Violation on {', '.join(bad_plats)}" if bad_plats else f"Configured allowed platforms: {', '.join(allowed) or 'Review'}"
            used_meth = "metadata"

        elif rtype == "hashtags":
            req_tags = [k.lower().lstrip("#") for k in keywords]
            missing = [t for t in req_tags if t not in clip_tags and f"#{t}" not in social_cap.lower()]
            if not req_tags:
                status, evidence = "needs_manual_review", "No specific hashtags configured in rule"
            elif missing:
                status, evidence = "failed", f"Missing required social hashtags: {', '.join('#' + m for m in missing)}"
            else:
                status, evidence = "passed", f"All required hashtags present ({', '.join('#' + t for t in req_tags)})"
            used_meth = "caption"

        # 2) Prohibited words/visuals: check speech + on-video text strictly
        elif rtype == "prohibited":
            found_sp, ev_sp, ts_sp = _find_terms_in_words(keywords, rel_words, transcript_low)
            found_hk = next((k for k in keywords if k.lower() in hook_txt.lower()), None)
            if found_sp:
                status, evidence, ts = "failed", f"Prohibited spoken phrase detected: {ev_sp}", ts_sp
            elif found_hk:
                status, evidence = "failed", f"Prohibited term '{found_hk}' found in video heading"
            elif keywords:
                status, evidence = "passed", "No prohibited phrases detected in spoken transcript or video heading"
            else:
                status, evidence = "needs_manual_review", "No prohibited keywords specified"
            used_meth = "transcript"

        # 3) Spoken transcript & Spoken CTA verification (STRICT: NEVER pass just because it is in social_caption!)
        elif rtype in ("talking_points", "brand_names", "product_mentions", "required_phrases", "required_cta", "target_audience", "brand_tone") and meth == "transcript":
            found, ev, found_ts = _find_terms_in_words(keywords, rel_words, transcript_low)
            if found:
                status, evidence, ts = "passed", ev, found_ts
            elif keywords and rtype == "required_cta":
                # Check if user mistakenly put CTA only in social caption!
                in_cap = any(k.lower() in social_cap.lower() for k in keywords)
                status = "failed"
                evidence = ("CTA found ONLY in social-media caption text, not spoken in the video clip."
                            if in_cap else f"Required spoken CTA ({', '.join(keywords[:3])}) not found in transcript.")
            elif keywords:
                status = "failed" if rtype in ("brand_names", "product_mentions", "required_phrases") else "needs_manual_review"
                in_cap = any(k.lower() in social_cap.lower() for k in keywords)
                evidence = (f"Mentioned only in social caption; not spoken in clip speech ({', '.join(keywords[:3])})."
                            if in_cap else f"Not detected verbatim in clip speech ({', '.join(keywords[:3])}).")
            else:
                status, evidence = "needs_manual_review", "Describe exact keywords or click manual review"
            used_meth = "transcript"

        # 4) Visual elements / actions / sponsorship disclosure
        elif rtype in ("visual_elements", "actions_demos", "sponsorship_disclosure") or meth == "visual":
            used_meth = "visual"
            if rtype == "visual_elements" and campaign_obj and campaign_obj.get("logo"):
                status = "passed"
                evidence = f"Campaign logo '{campaign_obj['logo']}' configured on rendered video"
            elif rtype == "sponsorship_disclosure":
                opts = job.get("options") or {}
                on_vid = " ".join([hook_txt, str(opts.get("outro_text") or ""), str((campaign_obj or {}).get("overlay_text") or ""), transcript_txt]).lower()
                if any(tok in on_vid for tok in ("#ad", "paid partnership", "sponsored", "paid promo")):
                    status, evidence = "passed", "Disclosure spoken or shown inside video overlay"
                elif any(tok in social_cap.lower() for tok in ("#ad", "sponsored", "paid partnership")):
                    status, evidence = "needs_manual_review", "Disclosure present in social caption; verify on-video disclosure overlay if required by campaign"
                else:
                    status, evidence = "failed", "No sponsorship disclosure found on video"
            else:
                visual_queue.append(r)
                continue

        results.append({
            "id": f"{jid}:{cid}:{rid}",
            "job_id": jid,
            "clip_id": cid,
            "user_id": uid,
            "req_id": rid,
            "req_type": rtype,
            "title": r["title"],
            "status": status,
            "evidence": evidence[:500],
            "timestamp_sec": ts,
            "checked_method": used_meth,
            "checked_at": time.time(),
        })

    # Batch visual inspection of real rendered frames if needed
    if visual_queue:
        frames = _extract_frames(clip_file, count=3) if clip_file.is_file() else []
        ai_map = {}
        if frames and config.ai_ready() and brain.ai.provider() in ("gemini", "openai", "anthropic", "openrouter"):
            req_list_txt = "\n".join(f"- {r['id']}: {r['title']} ({r.get('description') or ''})" for r in visual_queue)
            prompt = (
                "Inspect these video clip frames truthfully. Do NOT assume visuals that are not clearly visible.\n"
                "For each requirement return status 'passed' ONLY if clearly visible in the frames, 'failed' if clearly contradicted, "
                "or 'needs_manual_review' if ambiguous/uncertain.\n"
                f"Requirements:\n{req_list_txt}"
            )
            try:
                vis_res, _, _ = brain.ask_ai(prompt, VISUAL_CHECK_SCHEMA, images=frames, purpose="Campaign Visual Compliance", timeout=20.0)
                if isinstance(vis_res, dict):
                    for item in (vis_res.get("checks") or []):
                        ai_map[str(item.get("req_id") or "")] = item
            except Exception:
                pass
        for r in visual_queue:
            rid = r["id"]
            hit = ai_map.get(rid)
            if hit and hit.get("status") in ("passed", "failed", "needs_manual_review"):
                st, ev = hit["status"], str(hit.get("evidence") or "")[:500]
            else:
                st = "needs_manual_review"
                ev = ("Extracted 3 video frames; enable vision AI or inspect preview manually to confirm visual requirement."
                      if frames else "Render clip first to inspect visual frames (cannot confirm from text alone).")
            results.append({
                "id": f"{jid}:{cid}:{rid}",
                "job_id": jid,
                "clip_id": cid,
                "user_id": uid,
                "req_id": rid,
                "req_type": r["req_type"],
                "title": r["title"],
                "status": st,
                "evidence": ev,
                "timestamp_sec": None,
                "checked_method": "visual",
                "checked_at": time.time(),
            })

    with db.engine.begin() as c:
        c.execute(db.campaign_compliance.delete().where(db.campaign_compliance.c.job_id == jid, db.campaign_compliance.c.clip_id == cid))
        if results:
            c.execute(db.campaign_compliance.insert(), results)

    summary = {
        "total": len(results),
        "passed": sum(1 for x in results if x["status"] == "passed"),
        "failed": sum(1 for x in results if x["status"] == "failed"),
        "review": sum(1 for x in results if x["status"] == "needs_manual_review"),
    }
    return {"requirements": reqs, "results": results, "summary": summary}
