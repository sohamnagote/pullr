"""KLYP STUDIO Export Quality, True Lossless, Native 4K, Aspect Ratio & Color Preservation System."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from . import media

QUALITY_TIERS = {
    "lossless": {
        "label": "True Lossless",
        "desc": "Mathematically lossless FFV1 (MKV) + FLAC audio (or H.264 CRF 0). Huge files, zero compression loss.",
        "lossless": True,
        "crf": 0,
        "cq": 0,
        "audio_codec": "flac",
        "audio_bitrate": "lossless",
    },
    "visually_lossless": {
        "label": "Visually Lossless / Max Quality",
        "desc": "CRF 14 / CQ 14 near-transparent master MP4 with 320 kbps AAC audio.",
        "lossless": False,
        "crf": 14,
        "cq": 14,
        "audio_codec": "aac",
        "audio_bitrate": "320k",
    },
    "high": {
        "label": "High Quality (Default)",
        "desc": "Sharp CRF 16 / CQ 16 social & YouTube quality with 256 kbps AAC audio.",
        "lossless": False,
        "crf": 16,
        "cq": 16,
        "audio_codec": "aac",
        "audio_bitrate": "256k",
    },
    "standard": {
        "label": "Standard / Social Media",
        "desc": "Balanced CRF 20 / CQ 20 fast-upload MP4 with 192 kbps AAC audio.",
        "lossless": False,
        "crf": 20,
        "cq": 20,
        "audio_codec": "aac",
        "audio_bitrate": "192k",
    },
}

ASPECTS = {
    "9:16": (9, 16),
    "16:9": (16, 9),
    "1:1": (1, 1),
    "4:5": (4, 5),
    "4:3": (4, 3),
    "original": None,
}
RESOLUTIONS = ("original", "1080p", "1440p", "4k", "custom")
CODECS = ("auto", "h264", "h265", "ffv1")


def clean_quality(raw: Any) -> dict[str, Any]:
    r = raw if isinstance(raw, dict) else {}
    tier = str(r.get("tier") or "visually_lossless")
    if tier not in QUALITY_TIERS:
        tier = "visually_lossless"
    res = str(r.get("resolution") or "4k")
    if res not in RESOLUTIONS:
        res = "4k"
    aspect = str(r.get("aspect") or "9:16")
    if aspect not in ASPECTS and aspect != "custom":
        aspect = "9:16"
    codec = str(r.get("codec") or ("ffv1" if tier == "lossless" else "h264"))
    if codec not in CODECS:
        codec = "h264"
    fps_raw = str(r.get("fps") or "original").lower()
    fps = fps_raw if fps_raw in ("original", "24", "25", "30", "50", "60") else "original"
    pix = str(r.get("pix_fmt") or "auto").lower()
    if pix not in ("auto", "yuv420p", "yuv420p10le", "yuv422p"):
        pix = "auto"
    container = "mkv" if (tier == "lossless" and codec == "ffv1") else "mp4"
    return {
        "tier": tier,
        "resolution": res,
        "aspect": aspect,
        "codec": codec,
        "fps": fps,
        "pix_fmt": pix,
        "container": container,
        "custom_w": max(320, min(4096, int(r.get("custom_w") or 1080))) & ~1,
        "custom_h": max(320, min(4096, int(r.get("custom_h") or 1920))) & ~1,
        "crf_override": int(r["crf_override"]) if r.get("crf_override") not in (None, "", "auto") else None,
        "preserve_color": bool(r.get("preserve_color", True)),
        "scaler": "lanczos",
    }


def _export_cfg_path() -> Path:
    from . import config
    return config.DATA_DIR / "export_settings.json"


def get_master_setting() -> bool:
    p = _export_cfg_path()
    if p.is_file():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if "save_lossless_master" in d:
                return bool(d["save_lossless_master"])
        except Exception:
            pass
    return True


def set_master_setting(enabled: bool) -> bool:
    p = _export_cfg_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"save_lossless_master": bool(enabled)}, indent=2), encoding="utf-8")
    return bool(enabled)


def master_disk_usage() -> dict[str, Any]:
    import shutil
    from . import config
    total_bytes = 0
    count = 0
    if config.USERS.is_dir():
        for f in config.USERS.rglob("*.master.mkv"):
            try:
                total_bytes += f.stat().st_size
                count += 1
            except OSError:
                pass
    try:
        free_bytes = shutil.disk_usage(config.DATA_DIR).free
    except OSError:
        free_bytes = 0
    return {
        "save_lossless_master": get_master_setting(),
        "master_bytes": total_bytes,
        "master_count": count,
        "free_bytes": free_bytes,
    }


def has_free_space(min_bytes: int = 2 * 1024 * 1024 * 1024) -> bool:
    import shutil
    from . import config
    try:
        return shutil.disk_usage(config.DATA_DIR).free >= min_bytes
    except OSError:
        return True


def resolve_dimensions(q_cfg: dict[str, Any], src_w: int, src_h: int) -> tuple[int, int, bool]:
    """Compute exact even (out_w, out_h, is_upscaled) from quality config and source dimensions."""
    sw, sh = max(2, int(src_w or 1920)), max(2, int(src_h or 1080))
    res = q_cfg["resolution"]
    aspect = q_cfg["aspect"]

    if res == "custom":
        ow, oh = q_cfg["custom_w"], q_cfg["custom_h"]
        return ow, oh, (ow > sw or oh > sh)

    if aspect == "original":
        ar_w, ar_h = sw, sh
    else:
        ar_w, ar_h = ASPECTS.get(aspect) or (9, 16)

    if res == "original":
        if aspect == "original":
            return sw & ~1, sh & ~1, False
        # Preserve the source's short/long pixel density without arbitrary downscaling
        base_short = min(sw, sh)
        if ar_w <= ar_h:
            ow = max(720, base_short) & ~1
            oh = int(round(ow * ar_h / ar_w)) & ~1
        else:
            oh = max(720, base_short) & ~1
            ow = int(round(oh * ar_w / ar_h)) & ~1
        return ow, oh, (ow > sw and oh > sh)

    short_map = {"1080p": 1080, "1440p": 1440, "4k": 2160}
    target_short = short_map.get(res, 1080)
    if ar_w <= ar_h:
        ow = target_short & ~1
        oh = int(round(ow * ar_h / ar_w)) & ~1
    else:
        oh = target_short & ~1
        ow = int(round(oh * ar_w / ar_h)) & ~1
    is_up = ow > sw and oh > sh
    return ow, oh, is_up


def probe_color_meta(src_path: str | Path) -> dict[str, Any]:
    """Read source video resolution, fps, bit-depth, color primaries, transfer, space, and HDR status."""
    p = Path(src_path)
    if not p.is_file():
        return {"width": 1920, "height": 1080, "fps": 30.0, "pix_fmt": "yuv420p", "is_hdr": False}
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height,r_frame_rate,pix_fmt,color_primaries,color_transfer,color_space,color_range,bit_rate",
             "-of", "json", str(p)],
            capture_output=True, text=True, timeout=15, creationflags=media.NO_WINDOW,
        ).stdout
        st = (json.loads(out).get("streams") or [{}])[0]
        rfr = str(st.get("r_frame_rate") or "30/1")
        num, _, den = rfr.partition("/")
        fps = round(float(num) / max(1.0, float(den or 1)), 3) if num else 30.0
        trc = str(st.get("color_transfer") or "")
        is_hdr = trc in ("smpte2084", "arib-std-b67")
        return {
            "width": int(st.get("width") or 1920),
            "height": int(st.get("height") or 1080),
            "fps": fps,
            "pix_fmt": str(st.get("pix_fmt") or "yuv420p"),
            "color_primaries": str(st.get("color_primaries") or ""),
            "color_transfer": trc,
            "color_space": str(st.get("color_space") or ""),
            "color_range": str(st.get("color_range") or ""),
            "bit_rate": int(st.get("bit_rate") or 0),
            "is_hdr": is_hdr,
        }
    except Exception:
        return {"width": 1920, "height": 1080, "fps": 30.0, "pix_fmt": "yuv420p", "is_hdr": False}


def estimate_export(src_path: str | Path, q_raw: Any, clip_dur: float) -> dict[str, Any]:
    """Compute an honest pre-export summary (resolution, codec, lossless status, HDR, size/time estimate)."""
    q = clean_quality(q_raw)
    meta = probe_color_meta(src_path)
    ow, oh, is_up = resolve_dimensions(q, meta["width"], meta["height"])
    tier_info = QUALITY_TIERS[q["tier"]]
    dur = max(1.0, float(clip_dur or 30.0))

    # Rough honest bitrate estimate in Mbps for social/4K/lossless output
    px_ratio = (ow * oh) / float(1080 * 1920)
    mbps_map = {"lossless": 85.0, "visually_lossless": 24.0, "high": 14.0, "standard": 8.0}
    mbps = mbps_map[q["tier"]] * max(0.5, px_ratio)
    est_mb = round((mbps * dur) / 8.0, 1)
    est_sec = round(max(3.0, dur * (0.9 if q["tier"] == "lossless" else 0.45) * max(1.0, px_ratio * 0.7)), 1)

    return {
        "width": ow,
        "height": oh,
        "aspect": q["aspect"],
        "resolution": q["resolution"],
        "upscaled_from_lower_res": is_up,
        "source_resolution": f"{meta['width']}x{meta['height']}",
        "fps": meta["fps"] if q["fps"] == "original" else float(q["fps"]),
        "tier": q["tier"],
        "tier_label": tier_info["label"],
        "is_lossless": tier_info["lossless"],
        "codec": q["codec"],
        "container": q["container"],
        "audio_codec": tier_info["audio_codec"],
        "audio_bitrate": tier_info["audio_bitrate"],
        "is_hdr": meta["is_hdr"],
        "color_status": "HDR Preserved" if meta["is_hdr"] else "SDR (BT.709)",
        "estimated_mb": est_mb,
        "estimated_sec": est_sec,
        "is_estimate": True,
    }
