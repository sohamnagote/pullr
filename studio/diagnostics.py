"""Structured redacted error logging and component-level health diagnostics for PULLR."""
from __future__ import annotations

import collections
import json
import os
import re
import shutil
import subprocess
import threading
import time
import traceback
from pathlib import Path

from . import config

_lock = threading.Lock()
_STARTED_AT = time.time()

_SECRET_PATTERNS = (
    (re.compile(r"AIza[0-9A-Za-z\-_]{20,}"), "[REDACTED_KEY]"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}", re.I), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"((?:api[_-]?key|token|password|secret|x-goog-api-key|x-pullr-token)\s*[:=]\s*['\"]?)([^\s'\",}&]{4,})", re.I), r"\1[REDACTED]"),
)


def log_dir() -> Path:
    """Resolve KLYP STUDIO log directory cleanly alongside data/env roots."""
    env_file = (os.environ.get("PULLR_ENV_FILE") or "").strip()
    if env_file:
        p = Path(env_file).parent / "logs"
    elif config.DATA_DIR.name.lower() == "data":
        p = config.DATA_DIR.parent / "logs"
    else:
        p = config.DATA_DIR / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def redact(text: str) -> str:
    """Scrub API keys, bearer tokens, passwords, and secrets before logging."""
    s = str(text or "")
    for pat, repl in _SECRET_PATTERNS:
        s = pat.sub(repl, s)
    return s


def _sanitize_ctx(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in list(obj.items())[:25]:
            lk = str(k).lower()
            if any(sec in lk for sec in ("key", "token", "secret", "password", "auth", "cookie")):
                out[k] = "[REDACTED]"
            else:
                out[k] = _sanitize_ctx(v)
        return out
    if isinstance(obj, (list, tuple)):
        return [_sanitize_ctx(x) for x in obj[:25]]
    if isinstance(obj, str):
        return redact(obj)[:500]
    if isinstance(obj, (int, float, bool)) or obj is None:
        return obj
    return redact(str(obj))[:300]


def record_error(endpoint: str = "", method: str = "", err: BaseException | str | None = None,
                 stage: str = "", job_id: str = "", context: dict | None = None) -> dict:
    """Persist structured redacted error event to logs/errors.jsonl and emit console summary."""
    tb = ""
    err_type = "Error"
    msg = ""
    if isinstance(err, BaseException):
        err_type = type(err).__name__
        msg = redact(str(err))[:600]
        tb = redact("".join(traceback.format_exception(type(err), err, err.__traceback__)))[-4000:]
    elif err is not None:
        msg = redact(str(err))[:600]
    elif traceback.format_exc() and "NoneType: None" not in traceback.format_exc():
        tb = redact(traceback.format_exc())[-4000:]

    entry = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "ts": round(time.time(), 3),
        "endpoint": str(endpoint or "")[:200],
        "method": str(method or "")[:16],
        "job_id": str(job_id or "")[:80],
        "stage": str(stage or "")[:120],
        "error_type": err_type,
        "message": msg,
        "stack_trace": tb,
        "context": _sanitize_ctx(context or {}),
    }
    try:
        err_file = log_dir() / "errors.jsonl"
        line = json.dumps(entry, ensure_ascii=False)
        with _lock:
            with err_file.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
    except OSError:
        pass
    try:
        print(f"[KLYP STUDIO ERROR] {entry['method']} {entry['endpoint']} ({err_type}): {msg}", flush=True)
    except Exception:
        pass
    return entry


def recent_errors(limit: int = 20) -> list[dict]:
    """Return the latest structured backend errors (newest first)."""
    err_file = log_dir() / "errors.jsonl"
    if not err_file.is_file():
        return []
    items = collections.deque(maxlen=max(1, min(100, limit)))
    try:
        with err_file.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    items.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return list(reversed(items))


def report() -> dict:
    """Inspect real status across every KLYP STUDIO backend subsystem."""
    import sqlalchemy as sa
    from . import ai, db, engine_transcribe, jobs, performance

    components = {}

    # 1. Backend
    components["backend"] = {
        "status": "healthy",
        "state": "Running",
        "pid": os.getpid(),
        "port": config.PORT,
        "uptime_sec": round(time.time() - _STARTED_AT, 1),
    }

    # 2. Database
    try:
        t0 = time.perf_counter()
        with db.engine.connect() as c:
            c.execute(sa.text("SELECT 1"))
        db_ms = round((time.perf_counter() - t0) * 1000, 1)
        db_path = Path(db.DB_PATH) if hasattr(db, "DB_PATH") else (config.DATA_DIR / "peakcut.db")
        components["database"] = {
            "status": "healthy",
            "latency_ms": db_ms,
            "path": str(db_path),
            "size_mb": round(db_path.stat().st_size / (1024 * 1024), 2) if db_path.is_file() else 0.0,
        }
    except Exception as e:
        components["database"] = {"status": "unavailable", "detail": redact(str(e))}

    # 3. FFmpeg / FFprobe
    ffmpeg_path = shutil.which("ffmpeg") or ""
    ffprobe_path = shutil.which("ffprobe") or ""
    caps = performance.probe_capabilities()
    if ffmpeg_path and ffprobe_path:
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            ver = subprocess.check_output([ffmpeg_path, "-version"], text=True, timeout=3, creationflags=flags).splitlines()[0]
            components["ffmpeg"] = {
                "status": "healthy",
                "path": ffmpeg_path,
                "version": ver[:120],
                "encoder": caps.get("active_video_encoder", "libx264"),
                "nvenc_ok": bool(caps.get("nvenc_ok")),
                "qsv_ok": bool(caps.get("qsv_ok")),
            }
        except Exception as e:
            components["ffmpeg"] = {"status": "unavailable", "detail": redact(str(e))}
    else:
        components["ffmpeg"] = {"status": "unavailable", "detail": "ffmpeg or ffprobe missing from PATH"}

    # 4. GPU & CUDA
    gpu = performance.gpu_telemetry()
    if caps.get("cuda_ready"):
        components["gpu"] = {
            "status": "healthy",
            "name": gpu.get("name") or "CUDA GPU",
            "vram_free_mb": gpu.get("vram_free_mb", 0),
            "vram_total_mb": gpu.get("vram_total_mb", 0),
            "utilization_pct": gpu.get("utilization_pct", 0),
            "temperature_c": gpu.get("temperature_c"),
            "detail": "CUDA 12 runtime libraries loaded.",
        }
    elif caps.get("ct2_cuda_count", 0) > 0:
        components["gpu"] = {
            "status": "degraded",
            "name": gpu.get("name") or "NVIDIA GPU",
            "detail": caps.get("cuda_reason") or "CUDA GPU present, runtime DLLs missing",
        }
    else:
        components["gpu"] = {"status": "degraded", "detail": "No CUDA GPU active; CPU mode"}

    # 5. Transcription
    tcfg = engine_transcribe.get_transcription_settings()
    rt = performance.dashboard().get("runtime", {})
    tr_ok = bool(caps.get("cuda_ready") or tcfg.get("engine") in ("whisper", "parakeet"))
    components["transcription"] = {
        "status": "healthy" if caps.get("cuda_ready") else ("degraded" if tr_ok else "unavailable"),
        "engine": tcfg.get("engine", "whisper"),
        "model_size": tcfg.get("model_size", "base"),
        "compute_type": tcfg.get("compute_type", "int8"),
        "active_device": rt.get("inference_device") or ("cuda ready" if caps.get("cuda_ready") else "cpu"),
    }

    # 6. Gemini connectivity / config (optional cloud service — never crash local app if missing)
    try:
        ready = bool(config.ai_ready())
        prob = (ai.problem.get("text") or "").strip() if hasattr(ai, "problem") else ""
        if not ready:
            components["gemini"] = {"status": "unavailable", "detail": "No AI key configured in Settings -> AI"}
        elif prob:
            components["gemini"] = {"status": "degraded", "detail": redact(prob)[:200], "models": ai.models()[:3]}
        else:
            components["gemini"] = {"status": "healthy", "models": ai.models()[:3], "detail": "Configured and ready"}
    except Exception as e:
        components["gemini"] = {"status": "degraded", "detail": redact(str(e))}

    # 7. Background Job Manager & Workers
    try:
        q = jobs.queue_stats()
        lim = performance.concurrency_limits()
        components["job_manager"] = {
            "status": "healthy",
            "active_jobs": q.get("active_jobs", 0),
            "queue_length": q.get("queue_length", 0),
            "mode": performance.mode(),
            "workers": lim,
        }
    except Exception as e:
        components["job_manager"] = {"status": "unavailable", "detail": redact(str(e))}

    # 8. Storage directories
    try:
        usage = shutil.disk_usage(config.DATA_DIR)
        free_gb = round(usage.free / (1024 ** 3), 2)
        test_probe = config.TMP_DIR / ".write_probe"
        test_probe.write_text("ok", encoding="utf-8")
        test_probe.unlink(missing_ok=True)
        components["storage"] = {
            "status": "degraded" if free_gb < 2.0 else "healthy",
            "data_dir": str(config.DATA_DIR),
            "tmp_dir": str(config.TMP_DIR),
            "log_dir": str(log_dir()),
            "free_gb": free_gb,
        }
    except Exception as e:
        components["storage"] = {"status": "unavailable", "detail": redact(str(e)), "data_dir": str(config.DATA_DIR)}

    core_bad = any(components[k]["status"] == "unavailable" for k in ("backend", "database", "ffmpeg", "job_manager", "storage"))
    any_deg = any(v["status"] != "healthy" for v in components.values())
    overall = "unavailable" if core_bad else ("degraded" if any_deg else "healthy")
    return {
        "status": overall,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "components": components,
        "recent_errors": recent_errors(20),
    }
