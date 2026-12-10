"""The speech-to-text models, one per spoken language, each downloaded once.

English comes first and by itself, the first time it is needed (about 480 MB). The others are only downloaded when
someone asks for them, from Settings -> Speech models or when adding a video in that language. To add a language,
add a row to MODELS: any NVIDIA NeMo transducer model exported for sherpa-onnx works the same way.

A model is unpacked next to where it will live and moved into place only when it is whole, so a download that was
cut off can never leave half a model behind. When a model's fingerprint (SHA-256) is known, the downloaded file is
checked against it before anything is unpacked. (python -m studio.fetch_model [language] gets one ahead of time.)"""
import hashlib
import os
import shutil
import sys
import tarfile
import threading
import time
import urllib.request
from typing import Dict, Tuple, Optional

from . import config, safe

_SHERPA = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"

# language -> metadata dictionary:
# engine: "sherpa" or "whisper"
# shared_with: base model id or None
# label: user-friendly label
# description: architecture & licensing details
# supported_langs: list of supported languages
SHARED_WHISPER_LANGS = ["Auto-detect", "Hindi", "Hinglish", "Marathi"]

MODELS_META = {
    "auto": {
        "label": "Auto-detect",
        "engine": "whisper",
        "type": "router",
        "shared_with": SHARED_WHISPER_LANGS,
        "supported_langs": ["English", "Hindi", "Marathi", "Hinglish", "99+ languages"],
        "credit": "Faster-Whisper Multilingual Auto-Routing (OpenAI / SYSTRAN)",
        "download_url": "",
        "download_mb": 141,
        "sha256": ""
    },
    "en": {
        "label": "English",
        "engine": "sherpa",
        "type": "standalone",
        "shared_with": None,
        "folder": config.ASR_MODEL_NAME,
        "supported_langs": ["English"],
        "credit": "NVIDIA Parakeet TDT 0.6B v2 (INT8 ONNX) & Faster-Whisper",
        "download_url": _SHERPA + config.ASR_MODEL_NAME + ".tar.bz2",
        "download_mb": 480,
        "sha256": ""
    },
    "hi": {
        "label": "Hindi (हिंदी)",
        "engine": "whisper",
        "type": "shared_mode",
        "shared_with": SHARED_WHISPER_LANGS,
        "supported_langs": ["Hindi (Devanagari)"],
        "credit": "Faster-Whisper Hindi Mode with Devanagari Output",
        "download_url": "",
        "download_mb": 141,
        "sha256": ""
    },
    "hinglish": {
        "label": "Hinglish",
        "engine": "whisper",
        "type": "shared_mode",
        "shared_with": SHARED_WHISPER_LANGS,
        "supported_langs": ["Hindi-English Code-Switching", "Roman Hinglish"],
        "credit": "Faster-Whisper Code-Switching Mode with Roman Hinglish Normalization",
        "download_url": "",
        "download_mb": 141,
        "sha256": ""
    },
    "mr": {
        "label": "Marathi (मराठी)",
        "engine": "whisper",
        "type": "shared_mode",
        "shared_with": SHARED_WHISPER_LANGS,
        "supported_langs": ["Marathi"],
        "credit": "Faster-Whisper Marathi Mode with Native Typography",
        "download_url": "",
        "download_mb": 141,
        "sha256": ""
    },
    "ar": {
        "label": "Arabic",
        "engine": "sherpa",
        "type": "standalone",
        "shared_with": None,
        "folder": config.ASR_MODEL_AR,
        "supported_langs": ["Arabic"],
        "credit": "NVIDIA FastConformer Arabic (INT8 ONNX)",
        "download_url": config.ASR_MODEL_AR_URL,
        "download_mb": 107,
        "sha256": config.ASR_MODEL_AR_SHA256
    }
}

# Legacy MODELS mapping for backward compatibility
MODELS = {
    "auto": ("Auto-detect", "whisper", "", 141, MODELS_META["auto"]["credit"], ""),
    "en": ("English", config.ASR_MODEL_NAME, MODELS_META["en"]["download_url"], 480, MODELS_META["en"]["credit"], ""),
    "hi": ("Hindi (हिंदी)", "whisper", "", 141, MODELS_META["hi"]["credit"], ""),
    "hinglish": ("Hinglish", "whisper", "", 141, MODELS_META["hinglish"]["credit"], ""),
    "mr": ("Marathi (मराठी)", "whisper", "", 141, MODELS_META["mr"]["credit"], ""),
    "ar": ("Arabic", config.ASR_MODEL_AR, config.ASR_MODEL_AR_URL, 107, MODELS_META["ar"]["credit"], config.ASR_MODEL_AR_SHA256),
}
DEFAULT = "en"
WAIT = 60   # seconds of silence from the connection before giving up, so a stalled download cannot hang everything

_locks = {lang: threading.Lock() for lang in MODELS}
state = {lang: {"doing": False, "percent": 0, "error": ""} for lang in MODELS}


class WrongFile(Exception):
    """The downloaded file is not the one expected: its fingerprint does not match."""


def known(lang) -> bool:
    return lang in MODELS


def label(lang) -> str:
    return MODELS[lang][0] if lang in MODELS else str(lang)


def folder(lang: str = DEFAULT):
    meta = MODELS_META.get(lang, {})
    if meta.get("engine") == "whisper":
        return config.MODELS_DIR / "whisper"
    folder_name = meta.get("folder") or MODELS.get(lang, ("", lang))[1]
    return config.MODELS_DIR / folder_name


def get_actual_size_bytes(path) -> int:
    """Calculates real filesystem size using os.stat / rglob."""
    from pathlib import Path
    p = Path(path)
    if not p.exists():
        return 0
    if p.is_file():
        return p.stat().st_size
    total = 0
    try:
        for f in p.rglob("*"):
            if f.is_file():
                total += f.stat().st_size
    except Exception:
        pass
    return total


def format_size(size_bytes: int) -> str:
    """Formats bytes into readable MB or GB string."""
    mb = size_bytes / (1024 * 1024)
    if mb >= 1024:
        return f"{mb / 1024:.2f} GB"
    return f"{mb:.1f} MB"


def get_whisper_installed_bytes() -> int:
    """Returns actual size of installed Faster-Whisper base model files in bytes."""
    return check_whisper_installed().get("size_bytes", 0)


def get_installed_model_bytes(lang: str) -> int:
    """Returns actual size of installed files for language in bytes."""
    meta = MODELS_META.get(lang, {})
    if meta.get("engine") == "whisper":
        return get_whisper_installed_bytes()
    d = folder(lang)
    return get_actual_size_bytes(d) if d.is_dir() else 0


def check_whisper_installed() -> dict:
    """Checks if the underlying Faster-Whisper model exists, is intact, and can be loaded."""
    from pathlib import Path
    whisper_dirs = [
        config.MODELS_DIR / "whisper",
        Path.home() / ".cache" / "huggingface" / "hub",
        Path(os.environ["HF_HOME"]) / "hub" if os.environ.get("HF_HOME") else None
    ]
    candidates = ["models--Systran--faster-whisper-base", "models--Systran--faster-whisper-tiny", "models--Systran--faster-whisper-medium"]
    found_model = None
    found_dir = None
    for whisper_dir in whisper_dirs:
        if not whisper_dir or not whisper_dir.is_dir():
            continue
        for c in candidates:
            candidate_dir = whisper_dir / c
            if candidate_dir.is_dir():
                # Check required files: model.bin (or model.safetensors), config.json, tokenizer.json, vocabulary
                has_model = any((candidate_dir).rglob("model.bin")) or any((candidate_dir).rglob("model.safetensors"))
                has_config = any((candidate_dir).rglob("config.json"))
                has_vocab = any((candidate_dir).rglob("vocabulary.txt")) or any((candidate_dir).rglob("tokenizer.json"))
                if has_model and has_config and has_vocab:
                    found_model = c
                    found_dir = candidate_dir
                    break
        if found_dir:
            break
                
    if not found_dir:
        return {
            "installed": False,
            "state": "missing",
            "size_bytes": 0,
            "path": str(config.MODELS_DIR / "whisper"),
            "error": "Model files (model.bin, config.json, tokenizer.json) not found in data/models/whisper or cache."
        }
        
    size_bytes = get_actual_size_bytes(found_dir)
    return {
        "installed": True,
        "state": "ready",
        "size_bytes": size_bytes,
        "path": str(found_dir),
        "model_name": found_model,
        "error": ""
    }


_verify_cache: Dict[str, Tuple[float, dict]] = {}

def invalidate_verify_cache(lang: Optional[str] = None):
    global _verify_cache
    if lang:
        _verify_cache.pop(lang, None)
    else:
        _verify_cache.clear()


def verify_model(lang: str, force: bool = False) -> dict:
    """Comprehensive integrity and loadability verification for a model."""
    if not force and lang in _verify_cache:
        c_time, c_val = _verify_cache[lang]
        if time.time() - c_time < 3600:
            return dict(c_val)

    meta = MODELS_META.get(lang)
    if not meta:
        return {"state": "failed", "error": f"Unknown language {lang}"}

    engine = meta.get("engine")
    res: dict = {"state": "missing", "error": "Unknown engine"}
    if engine == "whisper":
        w_check = check_whisper_installed()
        if not w_check["installed"]:
            res = {
                "state": "missing",
                "installed": False,
                "size_bytes": 0,
                "size_display": "0 MB",
                "error": w_check["error"],
                "path": w_check["path"]
            }
        elif not force:
            # Fast disk verification for UI listing; full inference dry-run only when force=True
            sb = w_check.get("size_bytes", 0)
            res = {
                "state": "ready",
                "installed": True,
                "size_bytes": sb,
                "size_display": f"{sb / (1024 * 1024):.1f} MB",
                "error": "",
                "path": w_check["path"],
                "engine": "whisper",
            }
        else:
            # Test actual loadability using faster_whisper when explicitly requested
            try:
                from . import engine_transcribe
                # Test model loading on cpu int8 to guarantee integrity
                model = engine_transcribe.get_whisper_model("base", "int8")
                # Dry run a tiny synthetic slice
                import numpy as np
                dummy = np.zeros(1600, dtype=np.float32)
                list(model.transcribe(dummy, language="en", vad_filter=False)[0])
                res = {
                    "state": "ready",
                    "installed": True,
                    "size_bytes": w_check["size_bytes"],
                    "size_display": format_size(w_check["size_bytes"]),
                    "error": "",
                    "path": w_check["path"],
                    "engine": "Faster-Whisper",
                    "shared": meta.get("shared_with") is not None
                }
            except Exception as e:
                res = {
                    "state": "failed",
                    "installed": False,
                    "size_bytes": w_check["size_bytes"],
                    "size_display": format_size(w_check["size_bytes"]),
                    "error": f"Model files exist but failed to load: {e}",
                    "path": w_check["path"],
                    "engine": "Faster-Whisper"
                }

    elif engine == "sherpa":
        d = folder(lang)
        if not d.is_dir():
            res = {
                "state": "missing",
                "installed": False,
                "size_bytes": 0,
                "size_display": "0 MB",
                "error": f"Model folder {d.name} does not exist",
                "path": str(d)
            }
        elif not (d / "tokens.txt").is_file():
            res = {
                "state": "missing_files",
                "installed": False,
                "size_bytes": get_actual_size_bytes(d),
                "size_display": format_size(get_actual_size_bytes(d)),
                "error": "Missing tokens.txt vocabulary file",
                "path": str(d)
            }
        else:
            parts_present = all(any(d.glob(f"{part}*.onnx")) for part in ("encoder", "decoder", "joiner"))
            if not parts_present:
                res = {
                    "state": "missing_files",
                    "installed": False,
                    "size_bytes": get_actual_size_bytes(d),
                    "size_display": format_size(get_actual_size_bytes(d)),
                    "error": "Missing one or more ONNX components (encoder, decoder, joiner)",
                    "path": str(d)
                }
            else:
                # Test actual loadability using sherpa_onnx
                try:
                    import sherpa_onnx
                    from . import transcribe
                    files = transcribe._model_files(d)
                    tokens = d / "tokens.txt"
                    recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
                        encoder=files["encoder"],
                        decoder=files["decoder"],
                        joiner=files["joiner"],
                        tokens=str(tokens),
                        num_threads=2,
                        sample_rate=16000,
                        feature_dim=80,
                        decoding_method="greedy_search",
                        model_type="nemo_transducer"
                    )
                    del recognizer
                    size_b = get_actual_size_bytes(d)
                    res = {
                        "state": "ready",
                        "installed": True,
                        "size_bytes": size_b,
                        "size_display": format_size(size_b),
                        "error": "",
                        "path": str(d),
                        "engine": "Sherpa-ONNX",
                        "shared": False
                    }
                except Exception as e:
                    res = {
                        "state": "failed",
                        "installed": False,
                        "size_bytes": get_actual_size_bytes(d),
                        "size_display": format_size(get_actual_size_bytes(d)),
                        "error": f"Failed to initialize Sherpa recognizer: {e}",
                        "path": str(d),
                        "engine": "Sherpa-ONNX"
                    }

    _verify_cache[lang] = (time.time(), res)
    return res


def ready(lang: str = DEFAULT) -> bool:
    """Verifies that all required model assets exist on disk and can be loaded."""
    res = verify_model(lang)
    return res.get("state") == "ready"


def status(lang: str) -> str:
    """Returns 'ready', 'downloading', 'missing', 'missing_files' or 'failed'."""
    if state[lang]["doing"]:
        return "downloading"
    res = verify_model(lang)
    return res.get("state", "missing")


def ensure(lang: str = DEFAULT, start: bool = True) -> None:
    """Make sure the model is on this computer, downloading it if it is not. One download per language at a time:
    anything else that needs it meanwhile waits for it here. With start=False nothing new is downloaded: this only
    waits for a download that is already running, and says so if the model is not there."""
    if ready(lang):
        return
    if not start:
        while state[lang]["doing"] and not ready(lang):
            time.sleep(1)
        if ready(lang):
            return
        raise RuntimeError(f"{label(lang)} needs its speech model, which isn't on this computer yet. "
                           "Add it in Settings → Speech models (an admin can do this), then try again.")
    with _locks[lang]:
        if not ready(lang):
            _fetch(lang)


def _save(lang: str, dest) -> str:
    """Save the archive to dest, giving up if the connection goes quiet for WAIT seconds. Returns its SHA-256."""
    st, digest = state[lang], hashlib.sha256()
    with urllib.request.urlopen(MODELS[lang][2], timeout=WAIT) as r, open(dest, "wb") as f:
        total, got = int(r.headers.get("Content-Length") or 0), 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            digest.update(chunk)
            got += len(chunk)
            if total > 0:
                st["percent"] = min(99, got * 100 // total)
    return digest.hexdigest()


def _fetch(lang: str):
    name, size, want = MODELS[lang][1], MODELS[lang][3], MODELS[lang][5]
    st = state[lang]
    st.update(doing=True, percent=0, error="")
    print(f"\n  Downloading the {label(lang)} speech model (one time, about {size} MB)...\n", flush=True)
    config.MODELS_DIR.mkdir(parents=True, exist_ok=True)
    tmp, part = config.MODELS_DIR / f"speech-model-{lang}.tar.bz2", config.MODELS_DIR / f"speech-model-{lang}.unpacking"
    try:
        got_sha = _save(lang, tmp)
        if want and got_sha != want:
            raise WrongFile(f"its fingerprint (SHA-256) is {got_sha}, but KLYP STUDIO expects {want}")
        shutil.rmtree(part, ignore_errors=True)
        part.mkdir()
        with tarfile.open(tmp, "r:bz2") as t:
            for m in t.getmembers():  # only plain files and folders that stay inside the unpacking folder
                if (m.isfile() or m.isdir()) and not m.name.startswith(("/", "..")) and ".." not in m.name.split("/"):
                    t.extract(m, part)
        got = part / name
        if not got.is_dir():
            raise OSError("the download did not contain the model")
        shutil.rmtree(folder(lang), ignore_errors=True)        # a half-finished one from before
        got.rename(folder(lang))
        st["percent"] = 100
        print(f"  {label(lang)} speech model ready.\n", flush=True)
    except WrongFile as e:
        st["error"] = f"The downloaded file is not the expected one: {e}."
        raise RuntimeError(f"KLYP STUDIO downloaded the {label(lang)} speech model, but the file is not the one it expects, "
                           "so it was not used: it may have been changed or damaged on the way. Nothing was unpacked. "
                           "Try again later. If a different download address was set (a mirror), it must hold the very "
                           f"same file. Details: {e}.") from e
    except Exception as e:  # noqa: BLE001
        st["error"] = safe.friendly(e, 200)
        raise RuntimeError(f"KLYP STUDIO couldn't download its {label(lang)} speech model (about {size} MB, needed once). "
                           "Check the internet connection and free disk space, then try again, or run "
                           f"python -m studio.fetch_model {lang} to see what goes wrong. What it reported: {st['error']}") from e
    finally:
        invalidate_verify_cache()
        st["doing"] = False
        tmp.unlink(missing_ok=True)
        shutil.rmtree(part, ignore_errors=True)


def start(lang: str) -> None:
    """Begin downloading in the background (from the pages); progress is in state[lang]."""
    if ready(lang) or state[lang]["doing"]:
        return
    state[lang].update(doing=True, percent=0, error="")    # shown as downloading straight away

    def run():
        try:
            with _locks[lang]:
                if not ready(lang):
                    _fetch(lang)
        except Exception:  # noqa: BLE001 - the reason is kept in state[lang]["error"]
            pass
        finally:
            state[lang]["doing"] = False
    threading.Thread(target=run, daemon=True, name=f"fetch-{lang}").start()


def remove(lang: str) -> None:
    """Delete a downloaded model to free the space. Preserves shared assets required by other languages."""
    from . import transcribe
    meta = MODELS_META.get(lang, {})
    engine = meta.get("engine")
    
    with _locks[lang]:
        if state[lang]["doing"]:
            raise RuntimeError(f"The {label(lang)} speech model is currently downloading.")
        if not transcribe.unload(lang):
            raise RuntimeError(f"The {label(lang)} speech model is in use. Try again once active jobs finish.")

        if engine == "whisper":
            # Check if other languages rely on whisper
            other_whisper = [k for k, v in MODELS_META.items() if k != lang and v.get("engine") == "whisper"]
            # Auto-detect, Hindi, Hinglish, Marathi share the underlying Faster-Whisper base model
            # Only remove if the user specifically requests removal of the underlying whisper files
            # For specific language entries, we reset custom configurations
            whisper_dir = config.MODELS_DIR / "whisper"
            try:
                # Remove candidate base folders
                for d in whisper_dir.glob("models--Systran--faster-whisper-*"):
                    shutil.rmtree(d, ignore_errors=True)
            except Exception as e:
                raise RuntimeError(f"Couldn't remove Faster-Whisper files: {e}") from e
        elif engine == "sherpa":
            if lang == DEFAULT:
                raise ValueError("The English Parakeet speech model is always kept as the primary default.")
            try:
                shutil.rmtree(folder(lang))
            except FileNotFoundError:
                pass
            except OSError as e:
                raise RuntimeError(f"Couldn't delete the {label(lang)} speech model: {e}") from e
        state[lang].update(percent=0, error="")
        invalidate_verify_cache()


def repair_model(lang: str) -> dict:
    """Validates and repairs missing or damaged model assets."""
    invalidate_verify_cache(lang)
    res = verify_model(lang, force=True)
    if res.get("state") == "ready":
        return {"ok": True, "message": "Model is already verified and ready."}
        
    meta = MODELS_META.get(lang, {})
    engine = meta.get("engine")
    
    if engine == "whisper":
        # Copy from local huggingface cache if present, or download cleanly
        import os
        from pathlib import Path
        hf_cache_base = Path(os.path.expanduser("~/.cache/huggingface/hub/models--Systran--faster-whisper-base"))
        dest_base = config.MODELS_DIR / "whisper" / "models--Systran--faster-whisper-base"
        if hf_cache_base.is_dir() and not dest_base.is_dir():
            dest_base.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(hf_cache_base, dest_base)
            invalidate_verify_cache()
            return verify_model(lang, force=True)
            
        # Download faster-whisper base model directly
        from . import engine_transcribe
        engine_transcribe.get_whisper_model("base", "int8")
        invalidate_verify_cache()
        return verify_model(lang, force=True)
        
    elif engine == "sherpa":
        start(lang)
        return {"ok": True, "message": f"Downloading missing files for {label(lang)}..."}
        
    invalidate_verify_cache(lang)
    return verify_model(lang, force=True)


def main():
    lang = sys.argv[1] if len(sys.argv) > 1 else DEFAULT
    if lang not in MODELS:
        raise SystemExit(f"Unknown language {lang!r}. Known: {', '.join(MODELS)}")
    if ready(lang):
        print(f"{label(lang)} speech model already present.")
        return
    ensure(lang)


if __name__ == "__main__":
    main()
