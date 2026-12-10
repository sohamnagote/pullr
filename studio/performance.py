"""Hardware detection, 6GB VRAM budget manager, performance modes, and real-time system telemetry."""
import collections
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import config, load

MODES = ("balanced", "high_performance", "max_throughput", "efficiency", "battery_saver")
EXPORT_PROFILES = ("fast", "balanced", "quality")

# Approximate VRAM footprint (MiB) for Faster-Whisper models including workspace activations.
_WHISPER_VRAM_MB = {
    "tiny": {"int8": 220, "int8_float16": 260, "float16": 340, "float32": 580},
    "base": {"int8": 290, "int8_float16": 340, "float16": 480, "float32": 820},
    "small": {"int8": 520, "int8_float16": 680, "float16": 1050, "float32": 1950},
    "medium": {"int8": 1050, "int8_float16": 1450, "float16": 2250, "float32": 4400},
    "large-v2": {"int8": 1550, "int8_float16": 1950, "float16": 3100, "float32": 6400},
    "large-v3": {"int8": 1550, "int8_float16": 1950, "float16": 3100, "float32": 6400},
    "large-v3-turbo": {"int8": 950, "int8_float16": 1250, "float16": 1850, "float32": 3600},
    "turbo": {"int8": 950, "int8_float16": 1250, "float16": 1850, "float32": 3600},
}

_lock = threading.RLock()
_cfg_cache = {"at": -1, "data": None}
_gpu_cache = {"at": 0.0, "data": None}
_caps_cache = {"at": 0.0, "data": None}
_nvml_state = {"loaded": False, "lib": None, "handle": None, "err": ""}

_runtime = {
    "current_task": "",
    "active_ai_model": "",
    "inference_device": "auto",
    "whisper_init_sec": 0.0,
    "network_speed_bps": 0.0,
    "network_speed_at": 0.0,
    "upload_speed_bps": 0.0,
    "upload_speed_at": 0.0,
    "eta_sec": None,
    "eta_at": 0.0,
    "render_speeds": collections.deque(maxlen=12),
    "recent_durations": collections.deque(maxlen=12),
    "cuda_oom_fallbacks": 0,
}
_disk_prev = {"at": 0.0, "read": 0, "write": 0, "read_mbps": 0.0, "write_mbps": 0.0}


def _perf_file() -> Path:
    return config.DATA_DIR / "performance.json"


def _defaults() -> dict:
    return {
        "mode": "max_throughput",
        "export_profile": "balanced",
        "detailed_monitoring": True,
        "idle_unload_minutes": 10,
    }


def get_settings() -> dict:
    """Load persisted performance settings with safe defaults."""
    f = _perf_file()
    try:
        mt = f.stat().st_mtime_ns
    except OSError:
        mt = 0
    with _lock:
        if _cfg_cache["data"] is not None and _cfg_cache["at"] == mt:
            return dict(_cfg_cache["data"])
        d = _defaults()
        if mt:
            try:
                raw = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    if raw.get("mode") in MODES:
                        d["mode"] = raw["mode"]
                    if raw.get("export_profile") in EXPORT_PROFILES:
                        d["export_profile"] = raw["export_profile"]
                    if "detailed_monitoring" in raw:
                        d["detailed_monitoring"] = bool(raw["detailed_monitoring"])
                    if "idle_unload_minutes" in raw:
                        d["idle_unload_minutes"] = max(1, min(120, int(raw["idle_unload_minutes"])))
            except (OSError, ValueError, TypeError):
                pass
        _cfg_cache.update(at=mt, data=d)
        return dict(d)


def save_settings(patch: dict) -> dict:
    """Validate and save performance settings cleanly."""
    with _lock:
        cur = get_settings()
        if "mode" in patch:
            m = str(patch["mode"]).strip().lower()
            if m not in MODES:
                raise ValueError("Mode must be balanced, high_performance, max_throughput, or efficiency.")
            if m == "battery_saver":
                m = "efficiency"
            cur["mode"] = m
        if "export_profile" in patch:
            ep = str(patch["export_profile"]).strip().lower()
            if ep not in EXPORT_PROFILES:
                raise ValueError("Export profile must be fast, balanced, or quality.")
            cur["export_profile"] = ep
        if "detailed_monitoring" in patch:
            cur["detailed_monitoring"] = bool(patch["detailed_monitoring"])
        if "idle_unload_minutes" in patch:
            cur["idle_unload_minutes"] = max(1, min(120, int(patch["idle_unload_minutes"])))
        f = _perf_file()
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, indent=2), encoding="utf-8")
        tmp.replace(f)
        _cfg_cache["at"] = -1
        return dict(cur)


def mode() -> str:
    return get_settings()["mode"]


def export_profile() -> str:
    return get_settings()["export_profile"]


def _nvidia_pkg_roots() -> list[Path]:
    """Find every installed `nvidia` namespace directory across venvs and standalone runtime site-packages."""
    roots: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path):
        try:
            if p.is_dir():
                rp = str(p.resolve()).lower()
                if rp not in seen:
                    seen.add(rp)
                    roots.append(p)
        except OSError:
            pass

    _add(Path(sys.prefix) / "Lib" / "site-packages" / "nvidia")
    _add(Path(__file__).resolve().parent.parent.parent / "runtime" / "site-packages" / "nvidia")
    for entry in sys.path:
        if entry:
            _add(Path(entry) / "nvidia")
    try:
        import nvidia  # type: ignore
        for p in getattr(nvidia, "__path__", []) or []:
            _add(Path(p))
    except Exception:
        pass
    return roots


def _register_nvidia_dlls() -> list[str]:
    """Ensure pip-installed nvidia CUDA 12 runtime bin dirs are on Windows DLL search path."""
    found_dirs = []
    if os.name == "nt":
        for sp in _nvidia_pkg_roots():
            for bin_dir in sp.glob("*/bin"):
                if bin_dir.is_dir():
                    s = str(bin_dir)
                    if s not in found_dirs:
                        found_dirs.append(s)
                    try:
                        os.add_dll_directory(s)
                    except OSError:
                        pass
                    if s not in os.environ.get("PATH", ""):
                        os.environ["PATH"] = s + os.pathsep + os.environ.get("PATH", "")
    return found_dirs


def _find_dll(name_glob: str) -> str:
    """Check if a required CUDA runtime DLL is loadable via nvidia package dirs or PATH."""
    _register_nvidia_dlls()
    search_roots = []
    for sp in _nvidia_pkg_roots():
        search_roots.extend(p for p in sp.glob("*/bin") if p.is_dir())
    for p in os.environ.get("PATH", "").split(os.pathsep):
        if p and Path(p).is_dir():
            search_roots.append(Path(p))
    for root in search_roots:
        for hit in root.glob(name_glob):
            if hit.is_file():
                return str(hit)
    return ""


def _init_nvml():
    """Load nvml.dll once for sub-millisecond GPU utilization, VRAM, and thermal telemetry."""
    with _lock:
        if _nvml_state["loaded"]:
            return _nvml_state["lib"], _nvml_state["handle"]
        _nvml_state["loaded"] = True
        if os.name != "nt":
            return None, None
        candidates = [
            Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "nvml.dll",
            Path(r"C:\Program Files\NVIDIA Corporation\NVSMI\nvml.dll"),
        ]
        dll = next((str(p) for p in candidates if p.is_file()), None)
        if not dll:
            _nvml_state["err"] = "nvml.dll not found"
            return None, None
        try:
            lib = ctypes.WinDLL(dll)
            rc = lib.nvmlInit_v2()
            if rc != 0:
                _nvml_state["err"] = f"nvmlInit_v2 returned {rc}"
                return None, None
            handle = ctypes.c_void_p()
            rc = lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(handle))
            if rc != 0:
                _nvml_state["err"] = f"nvmlDeviceGetHandleByIndex_v2 returned {rc}"
                return None, None
            _nvml_state["lib"] = lib
            _nvml_state["handle"] = handle
            return lib, handle
        except Exception as e:
            _nvml_state["err"] = str(e)
            return None, None


class _NvmlMemory(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


class _NvmlUtil(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


def gpu_telemetry(max_age: float = 1.0) -> dict:
    """Real GPU telemetry (name, VRAM total/used/free MiB, GPU %, temp C, driver) cached briefly."""
    now = time.time()
    with _lock:
        if _gpu_cache["data"] is not None and now - _gpu_cache["at"] < max_age:
            return dict(_gpu_cache["data"])
    info = {
        "available": False,
        "name": "",
        "vram_total_mb": 0,
        "vram_used_mb": 0,
        "vram_free_mb": 0,
        "utilization_pct": 0,
        "temperature_c": None,
        "driver_version": "",
    }
    lib, handle = _init_nvml()
    if lib and handle:
        try:
            buf = ctypes.create_string_buffer(96)
            if lib.nvmlDeviceGetName(handle, buf, 96) == 0:
                info["name"] = buf.value.decode("utf-8", errors="replace")
            mem = _NvmlMemory()
            if lib.nvmlDeviceGetMemoryInfo(handle, ctypes.byref(mem)) == 0:
                info["vram_total_mb"] = int(mem.total // (1024 * 1024))
                info["vram_used_mb"] = int(mem.used // (1024 * 1024))
                info["vram_free_mb"] = int(mem.free // (1024 * 1024))
                info["available"] = info["vram_total_mb"] > 0
            util = _NvmlUtil()
            if lib.nvmlDeviceGetUtilizationRates(handle, ctypes.byref(util)) == 0:
                info["utilization_pct"] = int(util.gpu)
            temp = ctypes.c_uint()
            if lib.nvmlDeviceGetTemperature(handle, 0, ctypes.byref(temp)) == 0:
                info["temperature_c"] = int(temp.value)
            drv = ctypes.create_string_buffer(80)
            if lib.nvmlSystemGetDriverVersion(drv, 80) == 0:
                info["driver_version"] = drv.value.decode("utf-8", errors="replace")
        except Exception:
            pass
    if not info["available"]:
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            out = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu,driver_version",
                 "--format=csv,noheader,nounits"],
                text=True, timeout=3, creationflags=flags, stderr=subprocess.DEVNULL,
            ).strip()
            if out:
                parts = [p.strip() for p in out.splitlines()[0].split(",")]
                if len(parts) >= 7:
                    info.update(
                        available=True,
                        name=parts[0],
                        vram_total_mb=int(float(parts[1])),
                        vram_used_mb=int(float(parts[2])),
                        vram_free_mb=int(float(parts[3])),
                        utilization_pct=int(float(parts[4])),
                        temperature_c=int(float(parts[5])),
                        driver_version=parts[6],
                    )
        except Exception:
            pass
    with _lock:
        _gpu_cache.update(at=time.time(), data=info)
        return dict(info)


def system_memory() -> dict:
    """Return total and free system RAM in GB."""
    if os.name == "nt":
        class _Mem(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
                (n, ctypes.c_ulonglong) for n in ("total", "avail", "tpf", "apf", "tv", "av", "aev")
            ]
        m = _Mem()
        m.dwLength = ctypes.sizeof(_Mem)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        total_gb = round(m.total / (1024 ** 3), 2)
        free_gb = round(m.avail / (1024 ** 3), 2)
        used_gb = round(max(0.0, total_gb - free_gb), 2)
        return {"total_gb": total_gb, "used_gb": used_gb, "free_gb": free_gb, "used_pct": int(m.dwMemoryLoad)}
    st = load.state()
    return {"total_gb": 16.0, "used_gb": 0.0, "free_gb": float(st.get("ram_free_gb") or 0.0), "used_pct": 0}


def probe_capabilities(force: bool = False) -> dict:
    """Inspect real CUDA, CTranslate2, ONNX Runtime, and FFmpeg hardware encoder capabilities."""
    now = time.time()
    with _lock:
        if not force and _caps_cache["data"] is not None and now - _caps_cache["at"] < 600:
            return dict(_caps_cache["data"])

    gpu = gpu_telemetry()
    cublas = _find_dll("cublas64_12*.dll")
    cudnn = _find_dll("cudnn*64_9*.dll") or _find_dll("cudnn*64_8*.dll")
    ct2_cuda_count, ct2_types = 0, []
    try:
        import ctranslate2
        ct2_cuda_count = int(ctranslate2.get_cuda_device_count())
        if ct2_cuda_count > 0:
            ct2_types = sorted(ctranslate2.get_supported_compute_types("cuda"))
    except Exception:
        pass

    cuda_ready = bool(ct2_cuda_count > 0 and cublas and cudnn)
    if ct2_cuda_count <= 0:
        cuda_reason = "No CUDA-capable GPU detected by CTranslate2."
    elif not cublas or not cudnn:
        missing = [n for n, hit in (("cuBLAS 12 (cublas64_12.dll)", cublas), ("cuDNN 9 (cudnn64_9.dll)", cudnn)) if not hit]
        cuda_reason = f"CUDA GPU detected, but runtime libraries missing: {', '.join(missing)}. Using CPU int8 fallback."
    else:
        cuda_reason = f"CUDA active on {gpu.get('name') or 'NVIDIA GPU'} ({', '.join(ct2_types[:3])})."

    onnx_providers = []
    try:
        import onnxruntime
        onnx_providers = list(onnxruntime.get_available_providers())
    except Exception:
        pass

    # Real 1-frame probe for FFmpeg NVENC & QSV so we report verified status + exact error reasons.
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    nvenc_ok, nvenc_reason = False, "Not probed"
    qsv_ok, qsv_reason = False, "Not probed"
    try:
        p = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=black:s=256x256:d=0.1",
             "-pix_fmt", "yuv420p", "-c:v", "h264_nvenc", "-f", "null", "-"],
            capture_output=True, text=True, timeout=6, creationflags=flags,
        )
        nvenc_ok = p.returncode == 0
        if nvenc_ok:
            nvenc_reason = "h264_nvenc active"
        else:
            lines = [l.strip() for l in (p.stderr or "").splitlines() if l.strip()]
            drv_line = next((l for l in lines if "minimum required" in l.lower() or "api version" in l.lower() or "h264_nvenc" in l.lower()), "")
            nvenc_reason = drv_line or (lines[-1] if lines else "h264_nvenc failed")
    except Exception as e:
        nvenc_reason = str(e)
    try:
        p = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=black:s=256x256:d=0.1",
             "-pix_fmt", "nv12", "-c:v", "h264_qsv", "-f", "null", "-"],
            capture_output=True, text=True, timeout=6, creationflags=flags,
        )
        qsv_ok = p.returncode == 0
        qsv_reason = "h264_qsv (Intel QuickSync) available" if qsv_ok else (p.stderr.strip().splitlines()[-1] if p.stderr.strip() else "h264_qsv failed")
    except Exception as e:
        qsv_reason = str(e)

    caps = {
        "cuda_ready": cuda_ready,
        "cuda_reason": cuda_reason,
        "ct2_cuda_count": ct2_cuda_count,
        "ct2_compute_types": ct2_types,
        "cublas_loaded": bool(cublas),
        "cudnn_loaded": bool(cudnn),
        "onnx_providers": onnx_providers,
        "nvenc_ok": nvenc_ok,
        "nvenc_reason": nvenc_reason,
        "qsv_ok": qsv_ok,
        "qsv_reason": qsv_reason,
        "active_video_encoder": "h264_nvenc" if nvenc_ok else "h264_qsv (Intel QuickSync)" if qsv_ok else "libx264",
    }
    with _lock:
        _caps_cache.update(at=time.time(), data=caps)
        return dict(caps)


def choose_whisper_device(model_size: str = "base", requested_compute: str = "int8") -> tuple[str, str, str]:
    """Select safe (device, compute_type, reason) respecting Performance Mode & 6GB VRAM."""
    m = mode()
    prov_env = os.environ.get("PEAKCUT_ASR_PROVIDER", "").strip().lower()
    if prov_env == "cpu":
        return "cpu", "int8", "Forced CPU via PEAKCUT_ASR_PROVIDER"

    caps = probe_capabilities()
    if not caps["cuda_ready"]:
        return "cpu", "int8", caps["cuda_reason"]

    if m == "battery_saver" and prov_env != "cuda":
        return "cpu", "int8", "Battery Saver mode prefers CPU int8 to avoid holding GPU power"

    gpu = gpu_telemetry(max_age=1.5)
    free_mb = gpu.get("vram_free_mb") or 0
    size_key = (model_size or "base").strip().lower()
    table = _WHISPER_VRAM_MB.get(size_key, {"int8": 1550, "int8_float16": 1950, "float16": 3100, "float32": 6400})

    # Keep modest VRAM headroom on 6GB RTX 4050 (350 MiB in full-power modes) so large-v3 stays on GPU.
    reserve = 350 if m in ("max_throughput", "high_performance") else 500
    budget_mb = max(0, free_mb - reserve)
    req = (requested_compute or "").strip().lower()

    if req == "float16" and "float16" in caps["ct2_compute_types"] and table["float16"] <= budget_mb:
        return "cuda", "float16", f"RTX CUDA float16 (~{table['float16']} MiB within {free_mb} MiB free VRAM)"
    if "int8_float16" in caps["ct2_compute_types"] and table["int8_float16"] <= budget_mb:
        return "cuda", "int8_float16", f"RTX CUDA int8_float16 (~{table['int8_float16']} MiB within {free_mb} MiB free VRAM)"
    if "int8" in caps["ct2_compute_types"] and table.get("int8", 9999) <= budget_mb:
        return "cuda", "int8", f"RTX CUDA int8 (~{table.get('int8')} MiB within {free_mb} MiB free VRAM)"
    if "float16" in caps["ct2_compute_types"] and table["float16"] <= budget_mb:
        return "cuda", "float16", f"RTX CUDA float16 (~{table['float16']} MiB within {free_mb} MiB free VRAM)"

    return "cpu", "int8", f"Insufficient free VRAM ({free_mb} MiB) for GPU {size_key}; falling back to CPU int8"


def concurrency_limits() -> dict:
    """Resource-aware concurrency tuned to drive 16-core CPU, 16GB RAM, and 6GB RTX 4050 at full useful speed."""
    m = mode()
    ram_free = system_memory().get("free_gb", 8.0)
    cores = os.cpu_count() or 8
    caps = probe_capabilities()
    if m in ("battery_saver", "efficiency"):
        return {
            "job_workers": 1,
            "render_workers": 2,
            "ai_window_workers": 2,
            "whisper_batch_size": 4 if caps["cuda_ready"] else 1,
            "max_cached_cuda_models": 0,
            "cpu_threads": 4,
            "busy_cpu": 75.0,
        }
    if m == "max_throughput":
        return {
            "job_workers": 6 if ram_free >= 0.8 else 4,
            "render_workers": 8 if ram_free >= 0.6 else 4,
            "ai_window_workers": 10,
            "whisper_batch_size": 32 if caps["cuda_ready"] else 4,
            "max_cached_cuda_models": 1,
            "cpu_threads": max(8, cores),
            "busy_cpu": 99.5,
        }
    if m == "high_performance":
        return {
            "job_workers": 4 if ram_free >= 0.8 else 3,
            "render_workers": max(6, min(10, cores)) if ram_free >= 0.6 else 4,
            "ai_window_workers": 8,
            "whisper_batch_size": 24 if caps["cuda_ready"] else 2,
            "max_cached_cuda_models": 1,   # 6GB VRAM: keep 1 large GPU model warm, never stack multiple!
            "cpu_threads": max(8, cores),
            "busy_cpu": 97.0,
        }
    return {
        "job_workers": 2,
        "render_workers": 4 if ram_free >= 1.0 else 3,
        "ai_window_workers": 3,
        "whisper_batch_size": 8 if caps["cuda_ready"] else 1,
        "max_cached_cuda_models": 1,
        "cpu_threads": 6,
        "busy_cpu": 88.0,
    }


def set_runtime(current_task: str = None, active_ai_model: str = None, inference_device: str = None,
                whisper_init_sec: float = None):
    with _lock:
        if current_task is not None:
            _runtime["current_task"] = current_task
        if active_ai_model is not None:
            _runtime["active_ai_model"] = active_ai_model
        if inference_device is not None:
            _runtime["inference_device"] = inference_device
        if whisper_init_sec is not None:
            _runtime["whisper_init_sec"] = round(float(whisper_init_sec), 3)


def set_network_speed(bps: float):
    with _lock:
        _runtime["network_speed_bps"] = max(0.0, float(bps or 0.0))
        _runtime["network_speed_at"] = time.time()


def set_upload_speed(bps: float):
    with _lock:
        _runtime["upload_speed_bps"] = max(0.0, float(bps or 0.0))
        _runtime["upload_speed_at"] = time.time()


def set_eta(seconds: float | None):
    with _lock:
        _runtime["eta_sec"] = max(0.0, float(seconds)) if seconds is not None else None
        _runtime["eta_at"] = time.time()


def disk_io_telemetry() -> dict:
    """Real OS-wide physical disk read/write MB/s via Windows IOCTL_DISK_PERFORMANCE."""
    if os.name != "nt":
        return {"read_mbps": 0.0, "write_mbps": 0.0, "total_mbps": 0.0}
    try:
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.CreateFileW.restype = wintypes.HANDLE
        h = k32.CreateFileW(r"\\.\PhysicalDrive0", 0, 3, None, 3, 0, None)
        if not h or h == wintypes.HANDLE(-1).value:
            return {"read_mbps": 0.0, "write_mbps": 0.0, "total_mbps": 0.0}
        class _DiskPerf(ctypes.Structure):
            _fields_ = [
                ("BytesRead", ctypes.c_longlong),
                ("BytesWritten", ctypes.c_longlong),
                ("ReadTime", ctypes.c_longlong),
                ("WriteTime", ctypes.c_longlong),
                ("IdleTime", ctypes.c_longlong),
                ("ReadCount", ctypes.c_ulong),
                ("WriteCount", ctypes.c_ulong),
                ("QueueDepth", ctypes.c_ulong),
                ("SplitCount", ctypes.c_ulong),
                ("QueryTime", ctypes.c_longlong),
                ("StorageDeviceNumber", ctypes.c_ulong),
                ("StorageManagerName", ctypes.c_wchar * 8),
            ]
        dp = _DiskPerf()
        ret = wintypes.DWORD()
        ok = k32.DeviceIoControl(h, 0x00070020, None, 0, ctypes.byref(dp), ctypes.sizeof(dp), ctypes.byref(ret), None)
        k32.CloseHandle(h)
        if not ok:
            return {"read_mbps": 0.0, "write_mbps": 0.0, "total_mbps": 0.0}
        now = time.monotonic()
        with _lock:
            dt = now - _disk_prev["at"]
            if _disk_prev["at"] > 0 and dt >= 0.4:
                r_mbps = max(0.0, (dp.BytesRead - _disk_prev["read"]) / dt / (1024 * 1024))
                w_mbps = max(0.0, (dp.BytesWritten - _disk_prev["write"]) / dt / (1024 * 1024))
                _disk_prev.update(at=now, read=dp.BytesRead, write=dp.BytesWritten,
                                  read_mbps=round(r_mbps, 2), write_mbps=round(w_mbps, 2))
            elif _disk_prev["at"] == 0:
                _disk_prev.update(at=now, read=dp.BytesRead, write=dp.BytesWritten)
            r, w = _disk_prev["read_mbps"], _disk_prev["write_mbps"]
            return {"read_mbps": r, "write_mbps": w, "total_mbps": round(r + w, 2)}
    except Exception:
        return {"read_mbps": 0.0, "write_mbps": 0.0, "total_mbps": 0.0}


def note_cuda_oom():
    with _lock:
        _runtime["cuda_oom_fallbacks"] += 1


def record_render(clip_duration: float, elapsed_sec: float):
    if elapsed_sec <= 0:
        return
    with _lock:
        if clip_duration > 0:
            _runtime["render_speeds"].append(round(clip_duration / elapsed_sec, 2))
        _runtime["recent_durations"].append(round(elapsed_sec, 2))


def dashboard() -> dict:
    """Complete Performance Dashboard snapshot for Settings -> Performance."""
    cfg = get_settings()
    caps = probe_capabilities()
    gpu = gpu_telemetry() if cfg["detailed_monitoring"] else {
        "available": caps["ct2_cuda_count"] > 0, "name": "", "vram_total_mb": 0, "vram_used_mb": 0,
        "vram_free_mb": 0, "utilization_pct": 0, "temperature_c": None, "driver_version": "",
    }
    sys_load = load.state()
    ram = system_memory()
    try:
        from . import jobs
        q_stats = jobs.queue_stats()
    except Exception:
        q_stats = {"active_jobs": 0, "queue_length": 0}

    disk_io = disk_io_telemetry()
    with _lock:
        speeds = list(_runtime["render_speeds"])
        durs = list(_runtime["recent_durations"])
        net_bps = _runtime["network_speed_bps"] if (time.time() - _runtime["network_speed_at"]) < 6.0 else 0.0
        up_bps = _runtime["upload_speed_bps"] if (time.time() - _runtime["upload_speed_at"]) < 6.0 else 0.0
        eta_sec = _runtime["eta_sec"] if (_runtime["eta_sec"] is not None and (time.time() - _runtime["eta_at"]) < 15.0) else None
        rt = {
            "current_task": _runtime["current_task"],
            "active_ai_model": _runtime["active_ai_model"],
            "inference_device": _runtime["inference_device"],
            "whisper_init_sec": _runtime["whisper_init_sec"],
            "network_speed_mbps": round(net_bps * 8 / 1_000_000, 2) if net_bps else 0.0,
            "network_speed_bps": round(net_bps),
            "upload_speed_mbps": round(up_bps * 8 / 1_000_000, 2) if up_bps else 0.0,
            "upload_speed_bps": round(up_bps),
            "disk_io_mbps": disk_io["total_mbps"],
            "disk_read_mbps": disk_io["read_mbps"],
            "disk_write_mbps": disk_io["write_mbps"],
            "eta_sec": round(eta_sec) if eta_sec is not None else None,
            "active_jobs": q_stats["active_jobs"],
            "queue_length": q_stats["queue_length"],
            "avg_render_speed_x": round(sum(speeds) / len(speeds), 2) if speeds else 0.0,
            "last_render_duration_sec": durs[-1] if durs else 0.0,
            "cuda_oom_fallbacks": _runtime["cuda_oom_fallbacks"],
        }
    mem_pressure = ram.get("free_gb", 8.0) < 2.0 or (gpu.get("available") and gpu.get("vram_free_mb", 6000) < 500)
    if mem_pressure:
        bottleneck = "Memory / VRAM pressure"
    elif rt["network_speed_bps"] > 0 and "audio" in rt["current_task"].lower():
        bottleneck = "Network download"
    elif "finding" in rt["current_task"].lower() or "looking" in rt["current_task"].lower():
        bottleneck = "Remote Gemini AI API"
    elif (sys_load.get("cpu") or 0) >= 85:
        bottleneck = "CPU encoding / filtering"
    elif (gpu.get("utilization_pct") or 0) >= 85:
        bottleneck = "GPU CUDA inference"
    else:
        bottleneck = "None (balanced)"
    indicators = {
        "gpu_active": bool(caps.get("cuda_ready") and "cpu" not in str(rt["inference_device"]).lower()),
        "cpu_fallback": not caps.get("cuda_ready") or "cpu" in str(rt["inference_device"]).lower(),
        "memory_pressure": mem_pressure,
        "hw_encode_active": bool(caps.get("nvenc_ok")),
        "bottleneck": bottleneck,
    }
    return {
        "settings": cfg,
        "limits": concurrency_limits(),
        "gpu": gpu,
        "cpu": {"usage_pct": sys_load.get("cpu", 0), "cores": os.cpu_count() or 1},
        "ram": ram,
        "disk_free_gb": sys_load.get("disk_free_gb", 0),
        "capabilities": caps,
        "runtime": rt,
        "indicators": indicators,
    }
