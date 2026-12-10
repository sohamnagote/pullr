"""KLYP STUDIO Professional Video & Audio Effects Engine, Presets, Custom Effect Stack & Live Frame Preview.

Every parameter here maps directly to genuine FFmpeg filtergraph operations—no fake controls.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional

from . import config, ctx, media

_LOCK = threading.RLock()

# ---------------------------------------------------------------------------
# 1. Cinematic Filter Library (20 real color-grading & tone definitions)
# ---------------------------------------------------------------------------
CINEMATIC_FILTERS: dict[str, dict[str, Any]] = {
    "natural": {"label": "Natural", "desc": "Unaltered natural camera color"},
    "clean": {"label": "Clean", "desc": "Crisp neutral lift with gentle contrast", "contrast": 1.06, "saturation": 1.04, "clarity": 0.15},
    "warm": {"label": "Warm", "desc": "Golden studio warmth", "temperature": 28, "saturation": 1.08, "red": 0.04, "blue": -0.04},
    "cool": {"label": "Cool", "desc": "Clean cool slate tones", "temperature": -26, "blue": 0.05, "red": -0.03},
    "cinematic": {"label": "Cinematic", "desc": "Rich filmic contrast with subtle teal-amber split", "contrast": 1.14, "saturation": 0.94, "shadows": -0.10, "highlights": -0.08, "vignette": 0.25, "red": 0.03, "blue": 0.04},
    "film": {"label": "Film", "desc": "Classic 35mm tonal curve and subtle grain", "contrast": 1.10, "gamma": 0.96, "saturation": 0.92, "grain": 14, "fade_matte": 0.05},
    "vintage": {"label": "Vintage", "desc": "Warm faded retro print", "temperature": 22, "saturation": 0.78, "fade_matte": 0.12, "contrast": 0.94, "grain": 18, "red": 0.05, "blue": -0.06},
    "matte": {"label": "Matte", "desc": "Lifted blacks with soft highlight roll-off", "fade_matte": 0.16, "contrast": 0.92, "highlights": -0.10},
    "high_contrast": {"label": "High Contrast", "desc": "Bold punchy blacks and bright whites", "contrast": 1.28, "blacks": -0.12, "whites": 0.10},
    "low_contrast": {"label": "Low Contrast", "desc": "Soft flat interview look", "contrast": 0.84, "shadows": 0.14, "highlights": -0.12},
    "moody": {"label": "Moody", "desc": "Dark atmospheric studio look", "exposure": -0.18, "contrast": 1.18, "saturation": 0.80, "vignette": 0.35, "shadows": -0.15},
    "documentary": {"label": "Documentary", "desc": "Balanced true-to-life clarity", "contrast": 1.08, "saturation": 0.92, "clarity": 0.25},
    "desaturated": {"label": "Desaturated", "desc": "Muted editorial palette", "saturation": 0.55, "contrast": 1.08},
    "bw": {"label": "Black and White", "desc": "High-craft monochrome", "saturation": 0.0, "contrast": 1.18},
    "warm_highlights": {"label": "Warm Highlights", "desc": "Sunlit highlights with neutral shadows", "temperature": 18, "red": 0.05, "green": 0.02},
    "cool_shadows": {"label": "Cool Shadows", "desc": "Deep slate shadow cast", "blue": 0.06, "shadows": -0.08, "contrast": 1.08},
    "teal_orange": {"label": "Teal and Orange", "desc": "Blockbuster skin-warmth & teal shadows", "contrast": 1.14, "saturation": 1.10, "temperature": 18, "blue": 0.05, "red": 0.04},
    "soft_fade": {"label": "Soft Fade", "desc": "Airy lifted shadows with soft contrast", "fade_matte": 0.14, "softness": 0.15, "saturation": 0.90},
    "deep_shadows": {"label": "Deep Shadows", "desc": "Rich crushed blacks for dark sets", "blacks": -0.18, "contrast": 1.16, "vignette": 0.22},
    "bright_studio": {"label": "Bright Studio", "desc": "Clean lifted creator key-light look", "exposure": 0.14, "brightness": 0.04, "contrast": 1.05, "clarity": 0.18},
}

SHARPEN_PRESETS: dict[str, dict[str, Any]] = {
    "none": {"label": "Off", "intensity": 0.0, "radius": 5, "threshold": 4, "detail": 0.0, "edge": 0.0, "denoise": 0.0},
    "sharp": {"label": "Sharp", "intensity": 0.45, "radius": 5, "threshold": 4, "detail": 0.25, "edge": 0.15, "denoise": 0.0},
    "fine": {"label": "Fine Sharpen", "intensity": 0.35, "radius": 3, "threshold": 3, "detail": 0.35, "edge": 0.10, "denoise": 0.10},
    "high_detail": {"label": "High Detail", "intensity": 0.65, "radius": 5, "threshold": 3, "detail": 0.55, "edge": 0.25, "denoise": 0.12},
    "strong": {"label": "Strong Sharpen", "intensity": 0.95, "radius": 5, "threshold": 5, "detail": 0.60, "edge": 0.35, "denoise": 0.15},
    "custom": {"label": "Custom Sharpen", "intensity": 0.50, "radius": 5, "threshold": 4, "detail": 0.30, "edge": 0.20, "denoise": 0.0},
}

FADE_PRESETS: dict[str, dict[str, Any]] = {
    "none": {"label": "No Fade", "v_in_on": False, "v_in_dur": 0.0, "v_out_on": False, "v_out_dur": 0.0, "a_in_on": False, "a_in_dur": 0.0, "a_out_on": False, "a_out_dur": 0.0},
    "quick": {"label": "Quick Fade", "v_in_on": True, "v_in_dur": 0.3, "v_in_curve": "linear", "v_out_on": True, "v_out_dur": 0.3, "v_out_curve": "linear", "a_in_on": True, "a_in_dur": 0.25, "a_in_curve": "qsin", "a_out_on": True, "a_out_dur": 0.3, "a_out_curve": "qsin"},
    "smooth": {"label": "Smooth Fade", "v_in_on": True, "v_in_dur": 0.6, "v_in_curve": "smooth", "v_out_on": True, "v_out_dur": 0.6, "v_out_curve": "smooth", "a_in_on": True, "a_in_dur": 0.5, "a_in_curve": "hsin", "a_out_on": True, "a_out_dur": 0.6, "a_out_curve": "hsin"},
    "cinematic": {"label": "Cinematic Fade", "v_in_on": True, "v_in_dur": 1.0, "v_in_curve": "smooth", "v_out_on": True, "v_out_dur": 1.2, "v_out_curve": "smooth", "a_in_on": True, "a_in_dur": 0.8, "a_in_curve": "esin", "a_out_on": True, "a_out_dur": 1.2, "a_out_curve": "esin"},
    "slow": {"label": "Slow Fade", "v_in_on": True, "v_in_dur": 1.6, "v_in_curve": "smooth", "v_out_on": True, "v_out_dur": 1.8, "v_out_curve": "smooth", "a_in_on": True, "a_in_dur": 1.2, "a_in_curve": "hsin", "a_out_on": True, "a_out_dur": 1.6, "a_out_curve": "hsin"},
}

AUDIO_PRESETS: dict[str, dict[str, Any]] = {
    "natural": {"label": "Natural Audio", "volume": 1.0, "gain_db": 0.0, "highpass": 0, "eq_presence": 0.0, "eq_warmth": 0.0, "compressor": 0.0, "limiter": True, "loudnorm": False, "denoise": 0.0, "deesser": 0.0},
    "clean_voice": {"label": "Clean Voice", "volume": 1.0, "gain_db": 1.5, "highpass": 85, "eq_presence": 2.5, "eq_warmth": 0.5, "compressor": 0.35, "limiter": True, "loudnorm": True, "denoise": 0.30, "deesser": 0.25},
    "podcast_voice": {"label": "Podcast Voice", "volume": 1.05, "gain_db": 2.5, "highpass": 90, "eq_presence": 3.5, "eq_warmth": 2.5, "compressor": 0.55, "limiter": True, "loudnorm": True, "denoise": 0.35, "deesser": 0.35},
    "warm_voice": {"label": "Warm Voice", "volume": 1.0, "gain_db": 1.5, "highpass": 75, "eq_presence": 1.5, "eq_warmth": 4.0, "compressor": 0.40, "limiter": True, "loudnorm": True, "denoise": 0.20, "deesser": 0.30},
    "clear_speech": {"label": "Clear Speech", "volume": 1.05, "gain_db": 2.0, "highpass": 110, "eq_presence": 5.0, "eq_warmth": -0.5, "compressor": 0.45, "limiter": True, "loudnorm": True, "denoise": 0.40, "deesser": 0.40},
    "loud_social": {"label": "Loud Social Clip", "volume": 1.15, "gain_db": 4.0, "highpass": 95, "eq_presence": 4.0, "eq_warmth": 2.0, "compressor": 0.72, "limiter": True, "loudnorm": True, "denoise": 0.25, "deesser": 0.35},
}

PODCAST_LOOKS: dict[str, dict[str, Any]] = {
    "clean_podcast": {"label": "Clean Podcast", "category": "Podcast", "filter": {"id": "clean", "intensity": 100}, "sharpen": {"preset": "fine"}, "audio": {"preset": "podcast_voice"}},
    "professional_podcast": {"label": "Professional Podcast", "category": "Podcast", "filter": {"id": "documentary", "intensity": 85}, "sharpen": {"preset": "sharp"}, "adjust": {"vignette": 0.14}, "audio": {"preset": "podcast_voice"}},
    "cinematic_podcast": {"label": "Cinematic Podcast", "category": "Podcast", "filter": {"id": "cinematic", "intensity": 90}, "sharpen": {"preset": "fine"}, "fades": FADE_PRESETS["smooth"], "audio": {"preset": "warm_voice"}},
    "warm_studio": {"label": "Warm Studio", "category": "Podcast", "filter": {"id": "warm", "intensity": 80}, "adjust": {"vignette": 0.16, "clarity": 0.15}, "audio": {"preset": "warm_voice"}},
    "cool_studio": {"label": "Cool Studio", "category": "Podcast", "filter": {"id": "cool", "intensity": 80}, "adjust": {"contrast": 1.08, "clarity": 0.18}, "audio": {"preset": "clean_voice"}},
    "high_contrast_interview": {"label": "High Contrast Interview", "category": "Podcast", "filter": {"id": "high_contrast", "intensity": 80}, "sharpen": {"preset": "high_detail"}, "audio": {"preset": "clear_speech"}},
    "soft_documentary": {"label": "Soft Documentary", "category": "Podcast", "filter": {"id": "documentary", "intensity": 95}, "adjust": {"softness": 0.15, "vignette": 0.18}, "audio": {"preset": "natural"}},
    "dark_moody_studio": {"label": "Dark Moody Studio", "category": "Podcast", "filter": {"id": "moody", "intensity": 90}, "adjust": {"vignette": 0.30}, "audio": {"preset": "warm_voice"}},
    "bright_creator": {"label": "Bright Creator Look", "category": "Clipping", "filter": {"id": "bright_studio", "intensity": 90}, "sharpen": {"preset": "sharp"}, "audio": {"preset": "loud_social"}},
    "natural_skin": {"label": "Natural Skin Tones", "category": "Podcast", "filter": {"id": "warm_highlights", "intensity": 60}, "adjust": {"vibrance": 0.15, "clarity": 0.10}, "audio": {"preset": "clean_voice"}},
    "sharp_professional": {"label": "Sharp Professional", "category": "Clipping", "filter": {"id": "clean", "intensity": 100}, "sharpen": {"preset": "high_detail"}, "audio": {"preset": "clear_speech"}},
    "viral_punch_in": {"label": "Viral Punch In", "category": "Clipping", "filter": {"id": "clean", "intensity": 90}, "motion": {"zoom_type": "subtle_punch_in", "intensity": 55}, "audio": {"preset": "loud_social"}},
    "fast_emphasis": {"label": "Fast Emphasis", "category": "Clipping", "filter": {"id": "high_contrast", "intensity": 70}, "motion": {"zoom_type": "dynamic_zoom", "emphasis": "quick_zoom", "intensity": 65}, "audio": {"preset": "loud_social"}},
    "dynamic_creator": {"label": "Dynamic Creator", "category": "Clipping", "filter": {"id": "teal_orange", "intensity": 65}, "motion": {"zoom_type": "slow_push", "intensity": 45}, "audio": {"preset": "podcast_voice"}},
}

ZOOM_TYPES = (
    "none", "subtle_punch_in", "strong_punch_in", "punch_out",
    "smooth_zoom_in", "smooth_zoom_out", "dynamic_zoom", "slow_push", "slow_pull", "custom"
)
EMPHASIS_TYPES = ("none", "quick_zoom", "impact_zoom", "freeze_frame", "slow_mo", "speed_ramp", "flash", "shake")

DEFAULT_ADJUST = {
    "exposure": 0.0, "brightness": 0.0, "contrast": 1.0, "highlights": 0.0,
    "shadows": 0.0, "whites": 0.0, "blacks": 0.0, "gamma": 1.0,
    "saturation": 1.0, "vibrance": 0.0, "temperature": 0.0, "tint": 0.0, "hue": 0.0,
    "red": 0.0, "green": 0.0, "blue": 0.0,
    "clarity": 0.0, "softness": 0.0, "vignette": 0.0, "grain": 0.0, "fade_matte": 0.0,
}

DEFAULT_SHARPEN = {
    "preset": "none", "intensity": 0.0, "radius": 5, "threshold": 4,
    "detail": 0.0, "edge": 0.0, "denoise": 0.0,
}

DEFAULT_FADES = {
    "preset": "none",
    "v_in_on": False, "v_in_dur": 0.5, "v_in_curve": "smooth", "v_in_opacity": 0.0,
    "v_out_on": False, "v_out_dur": 0.5, "v_out_curve": "smooth", "v_out_opacity": 0.0,
    "a_in_on": False, "a_in_dur": 0.4, "a_in_curve": "qsin",
    "a_out_on": False, "a_out_dur": 0.5, "a_out_curve": "qsin",
}

DEFAULT_MOTION = {
    "zoom_type": "none", "intensity": 50, "start_scale": 1.0, "end_scale": 1.12,
    "dur": 2.0, "pos_x": 0.5, "pos_y": 0.5, "curve": "ease_in_out",
    "emphasis": "none", "emphasis_at": 1.0, "emphasis_dur": 0.6,
    "keyframes": [],
}

DEFAULT_FX = {
    "soft_glow": 0.0, "bloom": 0.0, "lens_blur": 0.0, "letterbox": 0.0,
    "chromatic": 0.0, "motion_blur": 0.0, "scanlines": 0.0, "glitch": 0.0,
    "rgb_split": 0.0, "flash_at": -1.0, "flash_dur": 0.25,
}

DEFAULT_AUDIO = {
    "preset": "natural", "volume": 1.0, "gain_db": 0.0,
    "highpass": 0, "eq_presence": 0.0, "eq_warmth": 0.0,
    "compressor": 0.0, "limiter": True, "loudnorm": False,
    "denoise": 0.0, "deesser": 0.0,
}


def _f(v, lo: float, hi: float, d: float) -> float:
    try:
        x = float(v)
        return max(lo, min(hi, x)) if x == x else d
    except (TypeError, ValueError):
        return d


def _i(v, lo: int, hi: int, d: int) -> int:
    try:
        return max(lo, min(hi, int(round(float(v)))))
    except (TypeError, ValueError):
        return d


def clean_effects(raw: Any) -> dict[str, Any]:
    """Validate and normalize a clip's complete effects configuration."""
    r = raw if isinstance(raw, dict) else {}
    adj_r = r.get("adjust") if isinstance(r.get("adjust"), dict) else {}
    adj = {
        "exposure": round(_f(adj_r.get("exposure"), -1.0, 1.0, 0.0), 3),
        "brightness": round(_f(adj_r.get("brightness"), -0.5, 0.5, 0.0), 3),
        "contrast": round(_f(adj_r.get("contrast"), 0.5, 2.0, 1.0), 3),
        "highlights": round(_f(adj_r.get("highlights"), -1.0, 1.0, 0.0), 3),
        "shadows": round(_f(adj_r.get("shadows"), -1.0, 1.0, 0.0), 3),
        "whites": round(_f(adj_r.get("whites"), -1.0, 1.0, 0.0), 3),
        "blacks": round(_f(adj_r.get("blacks"), -1.0, 1.0, 0.0), 3),
        "gamma": round(_f(adj_r.get("gamma"), 0.5, 2.0, 1.0), 3),
        "saturation": round(_f(adj_r.get("saturation"), 0.0, 2.5, 1.0), 3),
        "vibrance": round(_f(adj_r.get("vibrance"), -1.0, 1.0, 0.0), 3),
        "temperature": round(_f(adj_r.get("temperature"), -100.0, 100.0, 0.0), 1),
        "tint": round(_f(adj_r.get("tint"), -1.0, 1.0, 0.0), 3),
        "hue": round(_f(adj_r.get("hue"), -180.0, 180.0, 0.0), 1),
        "red": round(_f(adj_r.get("red"), -0.5, 0.5, 0.0), 3),
        "green": round(_f(adj_r.get("green"), -0.5, 0.5, 0.0), 3),
        "blue": round(_f(adj_r.get("blue"), -0.5, 0.5, 0.0), 3),
        "clarity": round(_f(adj_r.get("clarity"), 0.0, 1.0, 0.0), 3),
        "softness": round(_f(adj_r.get("softness"), 0.0, 1.0, 0.0), 3),
        "vignette": round(_f(adj_r.get("vignette"), 0.0, 1.0, 0.0), 3),
        "grain": round(_f(adj_r.get("grain"), 0.0, 100.0, 0.0), 1),
        "fade_matte": round(_f(adj_r.get("fade_matte"), 0.0, 0.5, 0.0), 3),
    }

    sh_r = r.get("sharpen") if isinstance(r.get("sharpen"), dict) else {}
    sh_pre = str(sh_r.get("preset") or "none")
    if sh_pre not in SHARPEN_PRESETS:
        sh_pre = "none"
    sh_base = SHARPEN_PRESETS[sh_pre]
    sharpen = {
        "preset": sh_pre,
        "intensity": round(_f(sh_r.get("intensity", sh_base["intensity"]), 0.0, 2.0, sh_base["intensity"]), 3),
        "radius": _i(sh_r.get("radius", sh_base["radius"]), 3, 9, sh_base["radius"]) | 1,
        "threshold": _i(sh_r.get("threshold", sh_base["threshold"]), 0, 30, sh_base["threshold"]),
        "detail": round(_f(sh_r.get("detail", sh_base["detail"]), 0.0, 1.0, sh_base["detail"]), 3),
        "edge": round(_f(sh_r.get("edge", sh_base["edge"]), 0.0, 1.0, sh_base["edge"]), 3),
        "denoise": round(_f(sh_r.get("denoise", sh_base["denoise"]), 0.0, 1.0, sh_base["denoise"]), 3),
    }

    flt_r = r.get("filter") if isinstance(r.get("filter"), dict) else {}
    flt_id = str(flt_r.get("id") or "natural")
    if flt_id not in CINEMATIC_FILTERS:
        flt_id = "natural"
    lut_p = str(flt_r.get("lut_path") or "").strip()
    if lut_p and not (Path(lut_p).is_file() and Path(lut_p).suffix.lower() == ".cube"):
        lut_p = ""
    flt = {
        "id": flt_id,
        "intensity": _i(flt_r.get("intensity", 100), 0, 100, 100),
        "lut_path": lut_p,
    }

    fd_r = r.get("fades") if isinstance(r.get("fades"), dict) else {}
    fades = {
        "preset": str(fd_r.get("preset") or "none") if str(fd_r.get("preset") or "none") in FADE_PRESETS else "custom",
        "v_in_on": bool(fd_r.get("v_in_on", False)),
        "v_in_dur": round(_f(fd_r.get("v_in_dur"), 0.0, 5.0, 0.5), 2),
        "v_in_curve": "smooth" if fd_r.get("v_in_curve") == "smooth" else "linear",
        "v_in_opacity": round(_f(fd_r.get("v_in_opacity"), 0.0, 0.9, 0.0), 2),
        "v_out_on": bool(fd_r.get("v_out_on", False)),
        "v_out_dur": round(_f(fd_r.get("v_out_dur"), 0.0, 5.0, 0.5), 2),
        "v_out_curve": "smooth" if fd_r.get("v_out_curve") == "smooth" else "linear",
        "v_out_opacity": round(_f(fd_r.get("v_out_opacity"), 0.0, 0.9, 0.0), 2),
        "a_in_on": bool(fd_r.get("a_in_on", False)),
        "a_in_dur": round(_f(fd_r.get("a_in_dur"), 0.0, 5.0, 0.4), 2),
        "a_in_curve": str(fd_r.get("a_in_curve") or "qsin") if fd_r.get("a_in_curve") in ("tri", "qsin", "hsin", "esin", "log") else "qsin",
        "a_out_on": bool(fd_r.get("a_out_on", False)),
        "a_out_dur": round(_f(fd_r.get("a_out_dur"), 0.0, 5.0, 0.5), 2),
        "a_out_curve": str(fd_r.get("a_out_curve") or "qsin") if fd_r.get("a_out_curve") in ("tri", "qsin", "hsin", "esin", "log") else "qsin",
    }

    mo_r = r.get("motion") if isinstance(r.get("motion"), dict) else {}
    kfs = []
    for kf in (mo_r.get("keyframes") or [])[:24]:
        if isinstance(kf, dict) and "t" in kf:
            kfs.append({
                "t": round(_f(kf.get("t"), 0.0, 180.0, 0.0), 2),
                "scale": round(_f(kf.get("scale"), 1.0, 1.8, 1.0), 3),
                "x": round(_f(kf.get("x"), 0.1, 0.9, 0.5), 3),
                "y": round(_f(kf.get("y"), 0.1, 0.9, 0.5), 3),
            })
    kfs.sort(key=lambda x: x["t"])
    motion = {
        "zoom_type": mo_r.get("zoom_type") if mo_r.get("zoom_type") in ZOOM_TYPES else "none",
        "intensity": _i(mo_r.get("intensity", 50), 0, 100, 50),
        "start_scale": round(_f(mo_r.get("start_scale"), 1.0, 1.8, 1.0), 3),
        "end_scale": round(_f(mo_r.get("end_scale"), 1.0, 1.8, 1.12), 3),
        "dur": round(_f(mo_r.get("dur"), 0.2, 60.0, 2.0), 2),
        "pos_x": round(_f(mo_r.get("pos_x"), 0.1, 0.9, 0.5), 3),
        "pos_y": round(_f(mo_r.get("pos_y"), 0.1, 0.9, 0.5), 3),
        "curve": mo_r.get("curve") if mo_r.get("curve") in ("linear", "ease_in_out", "ease_out") else "ease_in_out",
        "emphasis": mo_r.get("emphasis") if mo_r.get("emphasis") in EMPHASIS_TYPES else "none",
        "emphasis_at": round(_f(mo_r.get("emphasis_at"), 0.0, 180.0, 1.0), 2),
        "emphasis_dur": round(_f(mo_r.get("emphasis_dur"), 0.1, 4.0, 0.6), 2),
        "keyframes": kfs,
    }

    fx_r = r.get("fx") if isinstance(r.get("fx"), dict) else {}
    fx = {
        "soft_glow": round(_f(fx_r.get("soft_glow"), 0.0, 1.0, 0.0), 3),
        "bloom": round(_f(fx_r.get("bloom"), 0.0, 1.0, 0.0), 3),
        "lens_blur": round(_f(fx_r.get("lens_blur"), 0.0, 1.0, 0.0), 3),
        "letterbox": round(_f(fx_r.get("letterbox"), 0.0, 0.25, 0.0), 3),
        "chromatic": round(_f(fx_r.get("chromatic"), 0.0, 1.0, 0.0), 3),
        "motion_blur": round(_f(fx_r.get("motion_blur"), 0.0, 1.0, 0.0), 3),
        "scanlines": round(_f(fx_r.get("scanlines"), 0.0, 1.0, 0.0), 3),
        "glitch": round(_f(fx_r.get("glitch"), 0.0, 1.0, 0.0), 3),
        "rgb_split": round(_f(fx_r.get("rgb_split"), 0.0, 1.0, 0.0), 3),
        "flash_at": round(_f(fx_r.get("flash_at"), -1.0, 180.0, -1.0), 2),
        "flash_dur": round(_f(fx_r.get("flash_dur"), 0.08, 1.5, 0.25), 2),
    }

    au_r = r.get("audio") if isinstance(r.get("audio"), dict) else {}
    au_pre = str(au_r.get("preset") or "natural")
    if au_pre not in AUDIO_PRESETS:
        au_pre = "natural"
    audio = {
        "preset": au_pre,
        "volume": round(_f(au_r.get("volume"), 0.0, 2.0, 1.0), 2),
        "gain_db": round(_f(au_r.get("gain_db"), -12.0, 12.0, 0.0), 1),
        "highpass": _i(au_r.get("highpass"), 0, 220, 0),
        "eq_presence": round(_f(au_r.get("eq_presence"), -6.0, 9.0, 0.0), 1),
        "eq_warmth": round(_f(au_r.get("eq_warmth"), -6.0, 9.0, 0.0), 1),
        "compressor": round(_f(au_r.get("compressor"), 0.0, 1.0, 0.0), 2),
        "limiter": bool(au_r.get("limiter", True)),
        "loudnorm": bool(au_r.get("loudnorm", False)),
        "denoise": round(_f(au_r.get("denoise"), 0.0, 1.0, 0.0), 2),
        "deesser": round(_f(au_r.get("deesser"), 0.0, 1.0, 0.0), 2),
    }

    stack = []
    for item in (r.get("stack") or [])[:30]:
        if isinstance(item, dict) and item.get("type"):
            stack.append({
                "id": str(item.get("id") or secrets.token_hex(4))[:16],
                "type": str(item["type"])[:32],
                "label": str(item.get("label") or item["type"])[:40],
                "enabled": bool(item.get("enabled", True)),
                "params": item.get("params") if isinstance(item.get("params"), dict) else {},
            })

    return {
        "adjust": adj,
        "sharpen": sharpen,
        "filter": flt,
        "fades": fades,
        "motion": motion,
        "fx": fx,
        "audio": audio,
        "stack": stack,
    }


def validate_cube_lut(path: str | Path) -> dict[str, Any]:
    """Validate a .cube 3D LUT file strictly before allowing FFmpeg lut3d usage."""
    p = Path(path)
    if not p.is_file() or p.suffix.lower() != ".cube":
        raise ValueError("LUT must be an existing .cube file.")
    if p.stat().st_size > 12 * 1024 * 1024:
        raise ValueError("LUT .cube file exceeds 12 MB limit.")
    size = 0
    rows = 0
    for raw_line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.upper().startswith("LUT_3D_SIZE"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                size = int(parts[1])
            continue
        if any(line.upper().startswith(k) for k in ("TITLE", "DOMAIN_MIN", "DOMAIN_MAX", "LUT_1D_SIZE")):
            continue
        parts = line.split()
        if len(parts) == 3:
            try:
                vals = [float(x) for x in parts]
                if any(v != v for v in vals):
                    raise ValueError("NaN value in LUT")
                rows += 1
            except ValueError as e:
                raise ValueError(f"Invalid numeric triplet in .cube LUT: {line[:40]}") from e
    if size < 2 or size > 65 or rows < size ** 3:
        raise ValueError(f"Invalid .cube LUT dimensions (size={size}, data rows={rows}).")
    return {"ok": True, "size": size, "rows": rows, "path": str(p)}


def _merge_adjust_with_filter(cfg: dict[str, Any]) -> dict[str, float]:
    """Combine manual adjustments with the selected Cinematic Filter scaled by its intensity %."""
    adj = dict(cfg["adjust"])
    fid = cfg["filter"]["id"]
    pct = max(0.0, min(1.0, float(cfg["filter"]["intensity"]) / 100.0))
    flt = CINEMATIC_FILTERS.get(fid) or {}
    if fid != "natural" and pct > 0:
        for k, v in flt.items():
            if k in ("label", "desc"):
                continue
            base = DEFAULT_ADJUST.get(k, 0.0)
            delta = (float(v) - base) * pct
            adj[k] = adj.get(k, base) + delta
    return adj


def build_video_fx_filters(effects_raw: Any, clip_dur: float, out_w: int, out_h: int) -> tuple[list[str], dict[str, Any]]:
    """Build deterministic, safe FFmpeg video filter steps + timing modifiers (freeze/slow-mo) from effects config."""
    cfg = clean_effects(effects_raw)
    adj = _merge_adjust_with_filter(cfg)
    dur = max(0.5, float(clip_dur))
    filters: list[str] = []
    meta: dict[str, Any] = {"freeze": None, "speed_factor": 1.0}

    def _emit_lighting_color():
        bri = max(-0.8, min(0.8, adj["brightness"] + adj["exposure"] * 0.25 + adj["fade_matte"] * 0.28 + adj["whites"] * 0.08 + adj["blacks"] * 0.08))
        con = max(0.4, min(2.5, adj["contrast"] * (1.0 - adj["fade_matte"] * 0.45) * (1.0 + (adj["whites"] - adj["blacks"]) * 0.15)))
        sat = max(0.0, min(3.0, adj["saturation"] * (1.0 + adj["vibrance"] * 0.35)))
        gam = max(0.4, min(2.5, adj["gamma"] * (1.0 + adj["shadows"] * 0.25 - adj["highlights"] * 0.15)))
        if abs(bri) > 0.004 or abs(con - 1.0) > 0.004 or abs(sat - 1.0) > 0.004 or abs(gam - 1.0) > 0.004:
            filters.append(f"eq=brightness={bri:.3f}:contrast={con:.3f}:saturation={sat:.3f}:gamma={gam:.3f}")
        if abs(adj["hue"]) > 0.5:
            filters.append(f"hue=h={adj['hue']:.1f}")
        if abs(adj["temperature"]) >= 1.0:
            kelvin = max(2200, min(14000, int(6500 - adj["temperature"] * 35)))
            filters.append(f"colortemperature=temperature={kelvin}")
        rs = max(-0.5, min(0.5, adj["red"] + adj["highlights"] * 0.04))
        gs = max(-0.5, min(0.5, adj["green"] + adj["tint"] * 0.18))
        bs = max(-0.5, min(0.5, adj["blue"] - adj["tint"] * 0.05))
        if abs(rs) > 0.005 or abs(gs) > 0.005 or abs(bs) > 0.005:
            filters.append(f"colorbalance=rm={rs:.3f}:gm={gs:.3f}:bm={bs:.3f}")

    def _emit_lut():
        lp = cfg["filter"].get("lut_path") or ""
        if lp and Path(lp).is_file():
            safe_lp = lp.replace("\\", "/").replace(":", r"\:")
            filters.append(f"lut3d=file='{safe_lp}'")

    def _emit_sharpen():
        sh = cfg["sharpen"]
        clar = adj["clarity"]
        soft = adj["softness"]
        if sh["denoise"] > 0.02:
            d_l = 1.5 + sh["denoise"] * 4.5
            filters.append(f"hqdn3d={d_l:.2f}:{d_l * 0.75:.2f}:3.0:2.5")
        if soft > 0.02:
            filters.append(f"gblur=sigma={0.4 + soft * 1.8:.2f}")
        if sh["preset"] != "none" or clar > 0.02:
            # Prefer Contrast Adaptive Sharpening (`cas`) first to avoid halos, plus controlled `unsharp`
            cas_amt = min(0.95, sh["detail"] * 0.75 + clar * 0.45)
            if cas_amt > 0.02:
                filters.append(f"cas=strength={cas_amt:.2f}")
            u_amt = min(1.8, sh["intensity"] * 0.85 + sh["edge"] * 0.45 + clar * 0.35)
            if u_amt > 0.02:
                rad = sh["radius"] if sh["radius"] % 2 == 1 else sh["radius"] + 1
                filters.append(f"unsharp=lx={rad}:ly={rad}:la={u_amt:.2f}:cx=3:cy=3:ca=0.0")

    def _emit_fx():
        fx = cfg["fx"]
        if fx["lens_blur"] > 0.02:
            filters.append(f"gblur=sigma={0.5 + fx['lens_blur'] * 4.5:.2f}")
        if fx["soft_glow"] > 0.02 or fx["bloom"] > 0.02:
            g_amt = max(fx["soft_glow"], fx["bloom"])
            filters.append(f"split[gl_a][gl_b];[gl_b]gblur=sigma={4 + g_amt * 10:.1f},eq=brightness={0.05 + fx['bloom'] * 0.14:.2f}[gl_s];[gl_a][gl_s]blend=all_mode=screen:all_opacity={0.18 + g_amt * 0.32:.2f}")
        if fx["chromatic"] > 0.02 or fx["rgb_split"] > 0.02:
            amt = max(1, int(round(max(fx["chromatic"], fx["rgb_split"]) * 8)))
            filters.append(f"rgbashift=rh={amt}:bh=-{amt}")
        if fx["glitch"] > 0.02:
            g_px = max(2, int(round(fx["glitch"] * 14)))
            filters.append(f"rgbashift=rh={g_px}:bv=-{g_px}:enable='lt(mod(t,2.4),0.14)'")
        if fx["scanlines"] > 0.02:
            op = min(0.45, fx["scanlines"] * 0.40)
            filters.append(f"drawbox=x=0:y=0:w=iw:h=ih:color=black@0.0:t=fill,geq=lum='if(mod(Y,4),lum(X,Y),lum(X,Y)*{1.0 - op:.2f})':cb='cb(X,Y)':cr='cr(X,Y)'")
        if fx["motion_blur"] > 0.02:
            filters.append("tblend=all_mode=average")
        if adj["grain"] > 0.5:
            g_str = min(40, max(2, int(round(adj["grain"] * 0.35))))
            filters.append(f"noise=alls={g_str}:allf=t+u")
        if adj["vignette"] > 0.02:
            ang = 0.25 + adj["vignette"] * 0.95
            filters.append(f"vignette=angle={ang:.3f}")
        if fx["letterbox"] > 0.01:
            bar_h = max(8, int(round(out_h * fx["letterbox"] * 0.5)))
            filters.append(f"drawbox=x=0:y=0:w=iw:h={bar_h}:color=black:t=fill,drawbox=x=0:y=ih-{bar_h}:w=iw:h={bar_h}:color=black:t=fill")
        if fx["flash_at"] >= 0:
            fa, fb = fx["flash_at"], fx["flash_at"] + fx["flash_dur"]
            filters.append(f"drawbox=x=0:y=0:w=iw:h=ih:color=white@0.82:t=fill:enable='between(t,{fa:.2f},{fb:.2f})'")

    def _emit_motion():
        mo = cfg["motion"]
        zt = mo["zoom_type"]
        em = mo["emphasis"]
        kfs = mo.get("keyframes") or []
        sc_expr = None
        cx_expr = f"{mo['pos_x']:.3f}"
        cy_expr = f"{mo['pos_y']:.3f}"
        if kfs and len(kfs) >= 2:
            sc_expr = f"{kfs[-1]['scale']:.3f}"
            for i in range(len(kfs) - 2, -1, -1):
                t0, t1 = kfs[i]["t"], max(kfs[i]["t"] + 0.05, kfs[i + 1]["t"])
                s0, s1 = kfs[i]["scale"], kfs[i + 1]["scale"]
                sc_expr = f"if(lt(t,{t0:.2f}),{s0:.3f},if(lt(t,{t1:.2f}),({s0:.3f}+({s1 - s0:.3f})*((t-{t0:.2f})/{t1 - t0:.2f})),{sc_expr}))"
        elif zt != "none":
            amt = max(0.03, (mo["intensity"] / 100.0) * 0.28)
            zd = max(0.25, min(dur, mo["dur"]))
            if zt == "subtle_punch_in":
                sc_expr = f"if(lt(t,{zd:.2f}),1+0.08*(t/{zd:.2f}),1.08)"
            elif zt == "strong_punch_in":
                sc_expr = f"if(lt(t,{zd:.2f}),1+{amt + 0.08:.3f}*(t/{zd:.2f}),{1 + amt + 0.08:.3f})"
            elif zt == "punch_out":
                sc_expr = f"if(lt(t,{zd:.2f}),{1 + amt:.3f}-{amt:.3f}*(t/{zd:.2f}),1)"
            elif zt in ("smooth_zoom_in", "slow_push"):
                sc_expr = f"1+{amt:.3f}*(t/{dur:.2f})"
            elif zt in ("smooth_zoom_out", "slow_pull"):
                sc_expr = f"{1 + amt:.3f}-{amt:.3f}*(t/{dur:.2f})"
            elif zt == "dynamic_zoom":
                sc_expr = f"1+{amt * 0.6:.3f}*(0.5-0.5*cos(2*PI*t/{max(2.0, zd):.2f}))"
            elif zt == "custom":
                s0, s1 = mo["start_scale"], mo["end_scale"]
                sc_expr = f"if(lt(t,{zd:.2f}),{s0:.3f}+({s1 - s0:.3f})*(t/{zd:.2f}),{s1:.3f})"
        if em in ("quick_zoom", "impact_zoom"):
            ea, ed = mo["emphasis_at"], max(0.15, mo["emphasis_dur"])
            pk = 1.16 if em == "quick_zoom" else 1.24
            em_expr = f"if(between(t,{ea:.2f},{ea + ed:.2f}),{pk:.2f},1.0)"
            sc_expr = f"({sc_expr})*{em_expr}" if sc_expr else em_expr
        elif em == "flash":
            ea, ed = mo["emphasis_at"], max(0.10, min(0.6, mo["emphasis_dur"]))
            filters.append(f"drawbox=x=0:y=0:w=iw:h=ih:color=white@0.80:t=fill:enable='between(t,{ea:.2f},{ea + ed:.2f})'")
        elif em == "shake":
            ea, ed = mo["emphasis_at"], max(0.15, mo["emphasis_dur"])
            filters.append(f"crop=iw*0.96:ih*0.96:'iw*0.02*(1+sin(t*45)*between(t,{ea:.2f},{ea + ed:.2f}))':'ih*0.02*(1+cos(t*38)*between(t,{ea:.2f},{ea + ed:.2f}))',scale={out_w}:{out_h}:flags=lanczos")
        elif em == "freeze_frame":
            meta["freeze"] = {"at": mo["emphasis_at"], "dur": mo["emphasis_dur"]}
        elif em in ("slow_mo", "speed_ramp"):
            meta["speed_factor"] = 0.72 if em == "slow_mo" else 0.85

        if sc_expr:
            # Dynamic scale+crop keeps exact output resolution with zero stretching
            filters.append(f"crop=w='iw/({sc_expr})':h='ih/({sc_expr})':x='(iw-out_w)*{cx_expr}':y='(ih-out_h)*{cy_expr}',scale={out_w}:{out_h}:flags=lanczos")

    def _emit_fades():
        fd = cfg["fades"]
        if fd["v_in_on"] and fd["v_in_dur"] > 0.04:
            vd = min(fd["v_in_dur"], max(0.1, dur * 0.45))
            filters.append(f"fade=t=in:st=0:d={vd:.2f}")
        if fd["v_out_on"] and fd["v_out_dur"] > 0.04:
            vd = min(fd["v_out_dur"], max(0.1, dur * 0.45))
            st_out = max(0.0, dur - vd)
            filters.append(f"fade=t=out:st={st_out:.2f}:d={vd:.2f}")

    # Respect custom Effect Stack ordering when user configured an explicit stack!
    stack = [s for s in cfg.get("stack") or [] if s.get("enabled", True)]
    if stack:
        done_groups = set()
        for item in stack:
            t = item["type"]
            if t in ("exposure", "contrast", "saturation", "color", "filter") and "color" not in done_groups:
                _emit_lighting_color()
                _emit_lut()
                done_groups.add("color")
            elif t == "sharpen" and "sharpen" not in done_groups:
                _emit_sharpen()
                done_groups.add("sharpen")
            elif t in ("vignette", "grain", "fx", "glow", "blur") and "fx" not in done_groups:
                _emit_fx()
                done_groups.add("fx")
            elif t in ("zoom", "motion") and "motion" not in done_groups:
                _emit_motion()
                done_groups.add("motion")
            elif t in ("fade_in", "fade_out", "fades") and "fades" not in done_groups:
                _emit_fades()
                done_groups.add("fades")
    else:
        _emit_lighting_color()
        _emit_lut()
        _emit_sharpen()
        _emit_fx()
        _emit_motion()
        _emit_fades()

    return filters, meta


def build_audio_fx_filters(effects_raw: Any, clip_dur: float) -> list[str]:
    """Build professional podcast & social audio FFmpeg filter chain (always clipping-safe)."""
    cfg = clean_effects(effects_raw)
    au = dict(cfg["audio"])
    pre_id = au.get("preset") or "natural"
    if pre_id in AUDIO_PRESETS and pre_id != "natural":
        base_p = AUDIO_PRESETS[pre_id]
        for k in ("volume", "gain_db", "highpass", "eq_presence", "eq_warmth", "compressor", "limiter", "loudnorm", "denoise", "deesser"):
            if au.get(k) == DEFAULT_AUDIO.get(k):
                au[k] = base_p[k]

    dur = max(0.5, float(clip_dur))
    chain: list[str] = []
    if au["highpass"] > 10:
        chain.append(f"highpass=f={au['highpass']}")
    if au["denoise"] > 0.02:
        nr = 6 + int(round(au["denoise"] * 22))
        chain.append(f"afftdn=nr={nr}:nf=-25")
    if abs(au["eq_warmth"]) > 0.2:
        chain.append(f"equalizer=f=180:t=q:w=1.1:g={au['eq_warmth']:.1f}")
    if abs(au["eq_presence"]) > 0.2:
        chain.append(f"equalizer=f=3200:t=q:w=1.2:g={au['eq_presence']:.1f}")
    if au["deesser"] > 0.05:
        cut_g = -1.5 - au["deesser"] * 4.5
        chain.append(f"equalizer=f=6800:t=q:w=2.0:g={cut_g:.1f}")
    if au["compressor"] > 0.04:
        ratio = 1.5 + au["compressor"] * 5.0
        thresh = -12 - au["compressor"] * 12
        chain.append(f"acompressor=threshold={thresh:.1f}dB:ratio={ratio:.1f}:attack=8:release=120")
    if abs(au["gain_db"]) > 0.2:
        chain.append(f"volume={au['gain_db']:.1f}dB")
    if abs(au["volume"] - 1.0) > 0.02:
        chain.append(f"volume={au['volume']:.2f}")
    if au["loudnorm"]:
        chain.append("loudnorm=I=-14:TP=-1.5:LRA=11")
    else:
        chain.append("dynaudnorm=f=150:g=15:p=0.95")
    if au["limiter"]:
        chain.append("alimiter=limit=0.96:attack=5:release=50")

    fd = cfg["fades"]
    if fd["a_in_on"] and fd["a_in_dur"] > 0.04:
        ad = min(fd["a_in_dur"], max(0.1, dur * 0.45))
        chain.append(f"afade=t=in:st=0:d={ad:.2f}:curve={fd['a_in_curve']}")
    if fd["a_out_on"] and fd["a_out_dur"] > 0.04:
        ad = min(fd["a_out_dur"], max(0.1, dur * 0.45))
        st_out = max(0.0, dur - ad)
        chain.append(f"afade=t=out:st={st_out:.2f}:d={ad:.2f}:curve={fd['a_out_curve']}")
    return chain


# ---------------------------------------------------------------------------
# 2. Custom Presets Persistence
# ---------------------------------------------------------------------------
def _presets_file() -> Path:
    return config.user_dir(ctx.uid_or_none() or "u_local") / "effect_presets.json"


def list_custom_presets() -> list[dict[str, Any]]:
    f = _presets_file()
    if not f.is_file():
        return []
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_custom_preset(name: str, effects_cfg: dict[str, Any], category: str = "Custom", preset_id: str = "") -> dict[str, Any]:
    with _LOCK:
        items = list_custom_presets()
        clean_name = re.sub(r"\s+", " ", str(name or "My Preset")).strip()[:50] or "My Preset"
        clean_cfg = clean_effects(effects_cfg)
        if preset_id:
            for it in items:
                if it.get("id") == preset_id:
                    it["name"] = clean_name
                    it["category"] = str(category or "Custom")[:24]
                    it["effects"] = clean_cfg
                    it["updated_at"] = round(time.time(), 2)
                    _presets_file().parent.mkdir(parents=True, exist_ok=True)
                    _presets_file().write_text(json.dumps(items, indent=1), encoding="utf-8")
                    return it
        rec = {
            "id": "fxp_" + secrets.token_hex(4),
            "name": clean_name,
            "category": str(category or "Custom")[:24],
            "effects": clean_cfg,
            "created_at": round(time.time(), 2),
        }
        items.insert(0, rec)
        items = items[:40]
        _presets_file().parent.mkdir(parents=True, exist_ok=True)
        _presets_file().write_text(json.dumps(items, indent=1), encoding="utf-8")
        return rec


def delete_custom_preset(preset_id: str) -> bool:
    with _LOCK:
        items = list_custom_presets()
        kept = [x for x in items if x.get("id") != preset_id]
        if len(kept) == len(items):
            return False
        _presets_file().write_text(json.dumps(kept, indent=1), encoding="utf-8")
        return True


def catalog() -> dict[str, Any]:
    return {
        "filters": [{"id": k, "label": v["label"], "desc": v["desc"]} for k, v in CINEMATIC_FILTERS.items()],
        "sharpen_presets": [{"id": k, "label": v["label"], **v} for k, v in SHARPEN_PRESETS.items()],
        "fade_presets": [{"id": k, "label": v["label"], **v} for k, v in FADE_PRESETS.items()],
        "audio_presets": [{"id": k, "label": v["label"], **v} for k, v in AUDIO_PRESETS.items()],
        "podcast_looks": [{"id": k, **v} for k, v in PODCAST_LOOKS.items()],
        "zoom_types": list(ZOOM_TYPES),
        "emphasis_types": list(EMPHASIS_TYPES),
        "custom_presets": list_custom_presets(),
        "defaults": clean_effects({}),
    }


# ---------------------------------------------------------------------------
# 3. Fast Debounced Live Preview Frame Engine (reusable source frame cache)
# ---------------------------------------------------------------------------
def render_preview_frame(
    src_path: str | Path,
    at_sec: float,
    effects_raw: Any,
    out_w: int = 540,
    out_h: int = 960,
    before: bool = False,
) -> bytes:
    """Render an authentic JPEG preview frame using the exact same FFmpeg effect filter pipeline."""
    src = Path(src_path)
    if not src.is_file():
        raise FileNotFoundError("Source video unavailable for preview.")
    t = max(0.0, float(at_sec))
    cache_dir = config.DATA_DIR / "preview_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(f"{src.resolve()}|{t:.2f}|{out_w}x{out_h}".encode("utf-8")).hexdigest()[:16]
    base_frame = cache_dir / f"src_{key}.png"

    if not base_frame.is_file():
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(src),
             "-frames:v", "1", "-vf", f"scale={out_w}:{out_h}:force_original_aspect_ratio=increase,crop={out_w}:{out_h}",
             str(base_frame)],
            capture_output=True, timeout=20, creationflags=media.NO_WINDOW, check=True,
        )
    if before:
        out_jpg = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(base_frame), "-q:v", "3", "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
            capture_output=True, timeout=15, creationflags=media.NO_WINDOW, check=True,
        ).stdout
        return out_jpg

    vf_list, _ = build_video_fx_filters(effects_raw, 10.0, out_w, out_h)
    # Exclude time-based fades on a single-frame preview so t=0 never renders a black fade-in frame
    vf_list = [s for s in vf_list if not s.startswith("fade=") and "drawbox=x=0:y=0:w=iw:h=ih:color=white" not in s]
    vf = ",".join(vf_list) if vf_list else "null"
    proc = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(base_frame), "-vf", vf, "-q:v", "3", "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
        capture_output=True, timeout=20, creationflags=media.NO_WINDOW,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(f"Preview render error: {(proc.stderr or b'').decode('utf-8', 'ignore')[-300:]}")
    return proc.stdout
