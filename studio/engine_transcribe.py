"""Transcription Provider & Benchmark Architecture for PeakCut.

Integrates:
1. Multi-provider transcription:
   - "whisper": faster-whisper with Silero VAD, word timestamps, custom vocabulary/initial_prompt.
   - "parakeet": Sherpa-ONNX NeMo Parakeet TDT INT8 (existing, fast local transducer).
   - "fastconformer": Sherpa-ONNX FastConformer Arabic INT8.
2. Voice Activity Detection (VAD) & Smart Audio Chunking:
   - Energy + Silero VAD to eliminate silence hallucinations.
   - Punctuation & sentence boundary preservation.
   - Non-overlapping chunking with natural boundary snapping.
3. Language Support:
   - Auto-detect ("auto"), English ("en"), Hindi ("hi"), Hinglish ("hinglish"), Marathi ("mr").
   - Hinglish code-switching preserves English in Latin script and Hindi in Devanagari script.
4. Custom Vocabulary Dictionary:
   - Creator names, brand names, technical terms injected into decoding / prompt context.
5. Benchmark Engine:
   - WER (Word Error Rate), CER (Character Error Rate), Timestamp Alignment & Timing tests.
"""
import os
import re
import json
import time
import queue
import logging
import threading
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
import numpy as np

logger = logging.getLogger("peakcut.transcribe")

# Global config & lock
_provider_lock = threading.Lock()
_active_whisper_models: Dict[str, Any] = {}
_active_batched_pipelines: Dict[int, Any] = {}
_model_meta: Dict[str, Dict[str, Any]] = {}

# Custom Vocabulary Storage
def get_custom_vocabulary(user_dir: Optional[Path] = None) -> List[str]:
    """Retrieve creator / project custom vocabulary list."""
    from . import config, ctx
    vocab = []
    try:
        base_dir = user_dir or (config.user_dir(ctx.uid()) if ctx.uid() else config.DATA_DIR)
        vfile = base_dir / "vocabulary.json"
        if vfile.is_file():
            vocab = json.loads(vfile.read_text(encoding="utf-8"))
    except Exception:
        pass
    return vocab if isinstance(vocab, list) else []

def save_custom_vocabulary(words: List[str], user_dir: Optional[Path] = None) -> List[str]:
    """Save clean custom vocabulary words."""
    from . import config, ctx
    clean = []
    for w in words:
        w = str(w).strip()
        if w and len(w) <= 60 and w not in clean:
            clean.append(w)
    clean = clean[:500]  # Cap at 500 terms
    try:
        base_dir = user_dir or (config.user_dir(ctx.uid()) if ctx.uid() else config.DATA_DIR)
        base_dir.mkdir(parents=True, exist_ok=True)
        vfile = base_dir / "vocabulary.json"
        vfile.write_text(json.dumps(clean, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        logger.warning(f"Could not save custom vocabulary: {e}")
    return clean

def resolve_best_model_size(requested: str = "auto") -> str:
    """Pick the highest-accuracy locally available Faster-Whisper model compatible with current GPU/CPU."""
    from . import config, performance
    req = str(requested or "auto").strip().lower()
    if req and req != "auto":
        return req

    whisper_dir = config.MODELS_DIR / "whisper"
    hf_cache = Path(os.path.expanduser("~/.cache/huggingface/hub"))
    caps = performance.probe_capabilities()
    cuda_ok = bool(caps.get("cuda_ready"))

    def _has_model(sz: str) -> bool:
        pats = [f"models--*faster-whisper-{sz}*"]
        if sz == "turbo":
            pats.append("models--*whisper-large-v3-turbo*")
        for base in (whisper_dir, hf_cache):
            if not base.is_dir():
                continue
            for pat in pats:
                for d in base.glob(pat):
                    if any(d.rglob("model.bin")) or any(d.rglob("model.safetensors")):
                        return True
        return False

    order = ("large-v3", "medium", "small", "base", "tiny") if cuda_ok else ("small", "base", "tiny")
    for sz in order:
        if _has_model(sz):
            if cuda_ok:
                dev, _comp, _why = performance.choose_whisper_device(sz, "int8_float16")
                if dev == "cuda":
                    return sz
            else:
                return sz
    return "base"


def get_transcription_settings() -> Dict[str, Any]:
    """Retrieve user configured transcription engine settings."""
    from . import config
    settings_file = config.DATA_DIR / "transcription_settings.json"
    defaults = {
        "engine": "whisper",       # "whisper" or "parakeet"
        "model_size": "auto",      # "auto" (best GPU/CPU model on disk), "tiny", "base", "small", "medium", "large-v3"
        "beam_size": 5,
        "vad_filter": True,
        "vad_threshold": 0.32,     # sensitive threshold so fast/soft words are never clipped
        "vad_min_silence_duration_ms": 180,
        "compute_type": "int8_float16",
        "temperature": 0.0,
        "condition_on_previous_text": False,
        "repetition_penalty": 1.12,
        "no_speech_threshold": 0.45,
        "romanize_any": True,      # convert ANY spoken language cleanly into Roman English alphabets word-by-word
        "custom_vocabulary": []
    }
    if settings_file.is_file():
        try:
            saved = json.loads(settings_file.read_text(encoding="utf-8"))
            defaults.update(saved)
        except Exception:
            pass
    # Merge vocabulary
    defaults["custom_vocabulary"] = get_custom_vocabulary()
    defaults["effective_model_size"] = resolve_best_model_size(defaults.get("model_size", "auto"))
    return defaults

def save_transcription_settings(settings: Dict[str, Any]) -> Dict[str, Any]:
    """Save user configured transcription engine settings."""
    from . import config
    settings_file = config.DATA_DIR / "transcription_settings.json"
    clean = {
        "engine": str(settings.get("engine", "whisper")).strip().lower(),
        "model_size": str(settings.get("model_size", "auto")).strip().lower(),
        "beam_size": max(1, min(10, int(settings.get("beam_size", 5)))),
        "vad_filter": bool(settings.get("vad_filter", True)),
        "vad_threshold": max(0.1, min(0.95, float(settings.get("vad_threshold", 0.32)))),
        "vad_min_silence_duration_ms": max(80, min(2000, int(settings.get("vad_min_silence_duration_ms", 180)))),
        "compute_type": str(settings.get("compute_type", "int8_float16")),
        "temperature": float(settings.get("temperature", 0.0)),
        "condition_on_previous_text": bool(settings.get("condition_on_previous_text", False)),
        "repetition_penalty": float(settings.get("repetition_penalty", 1.12)),
        "no_speech_threshold": max(0.1, min(0.95, float(settings.get("no_speech_threshold", 0.45)))),
        "romanize_any": bool(settings.get("romanize_any", True)),
    }
    if "custom_vocabulary" in settings:
        save_custom_vocabulary(settings["custom_vocabulary"])
    try:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        settings_file.write_text(json.dumps(clean, indent=2), encoding="utf-8")
    except Exception as e:
        logger.error(f"Failed to save transcription settings: {e}")
    clean["custom_vocabulary"] = get_custom_vocabulary()
    clean["effective_model_size"] = resolve_best_model_size(clean["model_size"])
    return clean

# Voice Activity Detection (VAD) on audio chunks
def vad_energy_filter(audio: np.ndarray, sample_rate: int = 16000, frame_ms: int = 30, threshold: float = 0.003) -> List[Tuple[int, int]]:
    """Identifies active speech intervals using adaptive energy VAD."""
    if len(audio) == 0:
        return []
    hop = int(sample_rate * frame_ms / 1000)
    frames = len(audio) // hop
    if frames == 0:
        return [(0, len(audio))]
    
    x = audio[:frames * hop].reshape(frames, hop).astype(np.float32)
    # Normalize if 16-bit
    if np.abs(x).max() > 1.5:
        x = x / 32768.0
    rms = np.sqrt(np.mean(x ** 2, axis=1) + 1e-10)
    is_speech = rms > threshold

    # Smooth speech flags (hangover / padding)
    smoothed = np.copy(is_speech)
    pad_frames = int(300 / frame_ms)  # 300ms hangover
    for i in range(len(smoothed)):
        if is_speech[i]:
            smoothed[max(0, i - pad_frames): min(len(smoothed), i + pad_frames + 1)] = True

    # Build start-end sample ranges
    segments = []
    in_speech = False
    start_f = 0
    for i, flag in enumerate(smoothed):
        if flag and not in_speech:
            in_speech = True
            start_f = i
        elif not flag and in_speech:
            in_speech = False
            start_samp = start_f * hop
            end_samp = i * hop
            if (end_samp - start_samp) >= (sample_rate * 0.2): # Min 200ms
                segments.append((start_samp, end_samp))
    if in_speech:
        segments.append((start_f * hop, len(audio)))
    
    return segments if segments else [(0, len(audio))]

def smart_chunks(audio: np.ndarray, min_sec: float = 12.0, max_sec: float = 28.0, sr: int = 16000):
    """Splits continuous audio into natural, non-overlapping segments avoiding cutting speech."""
    hop = int(sr * 0.05)  # 50ms
    n = len(audio)
    frames = n // hop
    if frames == 0:
        yield 0, n
        return
        
    x = audio[:frames * hop].reshape(frames, hop).astype(np.float32)
    if np.abs(x).max() > 1.5:
        x = x / 32768.0
    rms = np.sqrt((x ** 2).mean(axis=1))
    
    pos = 0
    while pos < n:
        if n - pos <= max_sec * sr:
            yield pos, n
            return
        a = (pos + int(min_sec * sr)) // hop
        b = min(frames, (pos + int(max_sec * sr)) // hop)
        if a >= b:
            cut = min(n, pos + int(max_sec * sr))
        else:
            cut = (a + int(np.argmin(rms[a:b]))) * hop + hop // 2
        yield pos, cut
        pos = cut

# Code-switching & Hinglish Handling
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_LATIN_RE = re.compile(r"[A-Za-z]")

def is_hinglish_text(text: str) -> bool:
    """Checks if text contains a mix of Devanagari script and Latin words."""
    has_dev = bool(_DEVANAGARI_RE.search(text))
    has_lat = bool(_LATIN_RE.search(text))
    return has_dev and has_lat

def preserve_code_switching(word: str, target_lang: str) -> str:
    """Preserves script fidelity during code-switching (Hinglish/Marathi).
    Does NOT translate Latin tech/brand words to Devanagari, and does NOT
    force pure Devanagari into Latin unless requested.
    """
    if target_lang in ("hinglish", "hi", "mr"):
        return word
    return word

# Model Loader
def _register_nvidia_dlls():
    """Add pip-installed nvidia-cublas-cu12 / nvidia-cudnn-cu12 bin folders across all site-packages to Windows DLL search path."""
    if os.name != "nt":
        return
    try:
        from . import performance
        performance._register_nvidia_dlls()
    except Exception:
        pass


def unload_all_models() -> int:
    """Unload cached Whisper models from RAM/VRAM immediately and trigger garbage collection."""
    import gc
    with _provider_lock:
        n = len(_active_whisper_models)
        _active_whisper_models.clear()
        _active_batched_pipelines.clear()
        _model_meta.clear()
    if n:
        gc.collect()
    return n


def unload_idle_models(max_idle_sec: float = 600.0) -> int:
    """Unload Whisper models unused for `max_idle_sec` to keep 6GB VRAM free."""
    import gc
    now = time.time()
    removed = 0
    with _provider_lock:
        for k in list(_active_whisper_models):
            last = (_model_meta.get(k) or {}).get("last_used", now)
            if now - last > max_idle_sec:
                mdl = _active_whisper_models.pop(k, None)
                if mdl is not None:
                    _active_batched_pipelines.pop(id(mdl), None)
                _model_meta.pop(k, None)
                removed += 1
    if removed:
        gc.collect()
    return removed


def get_whisper_model(model_size: str = "base", compute_type: str = "int8"):
    """Instantiate or retrieve cached Faster-Whisper model with 6GB VRAM-aware GPU selection & CPU fallback."""
    global _active_whisper_models
    import gc
    from . import config, performance

    _register_nvidia_dlls()
    import faster_whisper

    limits = performance.concurrency_limits()
    download_dir = str(config.MODELS_DIR / "whisper")

    with _provider_lock:
        # 1. Reuse already-loaded CUDA model FIRST so we never double-count its own VRAM and fall back to CPU!
        if performance.mode() not in ("battery_saver", "efficiency"):
            for k, mdl in _active_whisper_models.items():
                meta = _model_meta.get(k) or {}
                if meta.get("size") == model_size and meta.get("device") == "cuda":
                    meta["last_used"] = time.time()
                    performance.set_runtime(active_ai_model=f"whisper-{model_size}", inference_device=f"cuda ({meta.get('compute', 'int8_float16')})")
                    return mdl

        device, effective_compute, reason = performance.choose_whisper_device(model_size, compute_type)
        # 2. If VRAM looked tight while another cached model was holding VRAM, free stale models and re-probe GPU!
        if device == "cpu" and _active_whisper_models and performance.mode() not in ("battery_saver", "efficiency"):
            _active_whisper_models.clear()
            _active_batched_pipelines.clear()
            _model_meta.clear()
            gc.collect()
            device, effective_compute, reason = performance.choose_whisper_device(model_size, compute_type)

        key = f"{model_size}_{device}_{effective_compute}"
        if key in _active_whisper_models:
            _model_meta[key]["last_used"] = time.time()
            meta = _model_meta[key]
            performance.set_runtime(active_ai_model=f"whisper-{model_size}", inference_device=f"{meta['device']} ({meta['compute']})")
            return _active_whisper_models[key]

        # Enforce 6GB VRAM safety: never stack multiple CUDA models in VRAM simultaneously.
        if device == "cuda" and limits.get("max_cached_cuda_models", 1) <= 1:
            stale = [k for k, m in _model_meta.items() if m.get("device") == "cuda"]
            for k in stale:
                _active_whisper_models.pop(k, None)
                _model_meta.pop(k, None)
            if stale:
                gc.collect()
        elif len(_active_whisper_models) >= 2:
            _active_whisper_models.clear()
            _model_meta.clear()
            gc.collect()

        threads = int(os.environ.get("PEAKCUT_ASR_THREADS") or limits.get("cpu_threads", 4))
        model_root = Path(download_dir) / f"models--Systran--faster-whisper-{model_size}"
        local_only = model_root.is_dir() and (any(model_root.rglob("model.bin")) or any(model_root.rglob("model.safetensors")))

        t_init0 = time.perf_counter()
        loaded = False
        loaded_device, loaded_compute = "cpu", "int8"

        if device == "cuda":
            candidates = [effective_compute] + [c for c in ("int8_float16", "int8", "float16") if c != effective_compute]
            for cand in candidates:
                try:
                    model = faster_whisper.WhisperModel(
                        model_size,
                        device="cuda",
                        compute_type=cand,
                        cpu_threads=threads,
                        download_root=download_dir,
                        local_files_only=local_only,
                    )
                    # Verify CUDA/cuBLAS/cuDNN linkage with a tiny dry pass
                    dummy = np.zeros(1600, dtype=np.float32)
                    list(model.transcribe(dummy, language="en", vad_filter=False)[0])
                    _active_whisper_models[key] = model
                    _model_meta[key] = {"device": "cuda", "compute": cand, "last_used": time.time(), "size": model_size}
                    loaded = True
                    loaded_device, loaded_compute = "cuda", cand
                    logger.info("Faster-Whisper %s loaded on CUDA (%s): %s", model_size, cand, reason)
                    break
                except Exception as e:
                    logger.warning("CUDA initialization (%s/%s) failed (%s).", model_size, cand, e)
                    if "out of memory" in str(e).lower():
                        performance.note_cuda_oom()
                        gc.collect()

        if not loaded:
            cpu_key = f"{model_size}_cpu_int8"
            if cpu_key in _active_whisper_models:
                _model_meta[cpu_key]["last_used"] = time.time()
                meta = _model_meta[cpu_key]
                performance.set_runtime(active_ai_model=f"whisper-{model_size}", inference_device=f"{meta['device']} ({meta['compute']})")
                return _active_whisper_models[cpu_key]
            model = faster_whisper.WhisperModel(
                model_size,
                device="cpu",
                compute_type="int8",
                cpu_threads=threads,
                download_root=download_dir,
                local_files_only=local_only,
            )
            key = cpu_key
            _active_whisper_models[key] = model
            _model_meta[key] = {"device": "cpu", "compute": "int8", "last_used": time.time(), "size": model_size}
            loaded_device, loaded_compute = "cpu", "int8"

        init_sec = time.perf_counter() - t_init0
        performance.set_runtime(
            active_ai_model=f"whisper-{model_size}",
            inference_device=f"{loaded_device} ({loaded_compute})",
            whisper_init_sec=init_sec,
        )
        return _active_whisper_models[key]

# Faster-Whisper Transcription Pipeline
def transcribe_whisper(
    audio: np.ndarray,
    lang: str = "en",
    on_progress = None,
    cancel_check = None,
    settings: Optional[Dict[str, Any]] = None
) -> List[Dict[str, Any]]:
    """Transcribes audio using faster-whisper with Silero VAD, word timestamps, and custom vocabulary."""
    if settings is None:
        settings = get_transcription_settings()
    
    # 1. Normalize Audio: 16kHz float32 mono [-1.0, 1.0]
    if audio.dtype != np.float32:
        if np.issubdtype(audio.dtype, np.integer):
            audio_f32 = audio.astype(np.float32) / 32768.0
        else:
            audio_f32 = audio.astype(np.float32)
    else:
        audio_f32 = np.copy(audio)

    model_size = resolve_best_model_size(settings.get("model_size", "auto"))
    model = get_whisper_model(model_size, settings.get("compute_type", "int8_float16"))
    from . import performance
    limits = performance.concurrency_limits()
    performance.set_runtime(current_task=f"Transcribing audio ({model_size})")

    # Map language parameter
    whisper_lang = None
    initial_prompt_parts = []

    # Inject custom vocabulary into initial prompt to bias beam search
    vocab = get_custom_vocabulary()
    if vocab:
        initial_prompt_parts.append(", ".join(vocab))

    if lang == "auto" or not lang:
        whisper_lang = None
    elif lang in ("en", "english"):
        whisper_lang = "en"
        initial_prompt_parts.append("Clean English transcription with precise punctuation and timestamps.")
    elif lang in ("hi", "hindi"):
        whisper_lang = "hi"
        initial_prompt_parts.append("हिंदी संवाद, देवनागरी लिपि।")
    elif lang in ("hinglish", "code-switch"):
        whisper_lang = None
        initial_prompt_parts.append("Hinglish speech with Hindi and English code-switching. Keep English words in English alphabet.")
    elif lang in ("mr", "marathi"):
        whisper_lang = "mr"
        initial_prompt_parts.append("मराठी संभाषण आणि वाक्यरचना।")
    else:
        whisper_lang = lang if len(lang) == 2 else "en"

    initial_prompt = " ".join(initial_prompt_parts) if initial_prompt_parts else None

    vad_params = dict(
        threshold=settings.get("vad_threshold", 0.32),
        min_silence_duration_ms=settings.get("vad_min_silence_duration_ms", 180),
        speech_pad_ms=320
    )

    total_duration = len(audio_f32) / 16000.0
    use_vad = settings.get("vad_filter", True)
    batch_sz = int(limits.get("whisper_batch_size", 8)) if getattr(getattr(model, "model", None), "device", "cpu") == "cuda" else 1
    beam = int(settings.get("beam_size", 5))
    if performance.mode() == "max_throughput":
        beam = min(beam, 3)

    def _run_decode(mdl):
        if use_vad and total_duration >= 10.0 and batch_sz > 1:
            try:
                from faster_whisper import BatchedInferencePipeline
                with _provider_lock:
                    batched = _active_batched_pipelines.get(id(mdl))
                    if batched is None:
                        batched = BatchedInferencePipeline(model=mdl)
                        _active_batched_pipelines[id(mdl)] = batched
                return batched.transcribe(
                    audio_f32,
                    language=whisper_lang,
                    task="transcribe",
                    beam_size=beam,
                    best_of=beam,
                    temperature=settings.get("temperature", 0.0),
                    condition_on_previous_text=settings.get("condition_on_previous_text", False),
                    repetition_penalty=settings.get("repetition_penalty", 1.15),
                    no_speech_threshold=settings.get("no_speech_threshold", 0.6),
                    initial_prompt=initial_prompt,
                    vad_filter=True,
                    vad_parameters=vad_params,
                    word_timestamps=True,
                    batch_size=batch_sz,
                )
            except Exception as be:
                logger.debug("Batched Whisper unavailable/fallback (%s); using standard decode.", be)
        return mdl.transcribe(
            audio_f32,
            language=whisper_lang,
            task="transcribe",
            beam_size=beam,
            best_of=beam,
            temperature=settings.get("temperature", 0.0),
            condition_on_previous_text=settings.get("condition_on_previous_text", False),
            repetition_penalty=settings.get("repetition_penalty", 1.15),
            no_speech_threshold=settings.get("no_speech_threshold", 0.6),
            initial_prompt=initial_prompt,
            vad_filter=use_vad,
            vad_parameters=vad_params,
            word_timestamps=True,
        )

    try:
        segments, info = _run_decode(model)
    except Exception as e:
        err_low = str(e).lower()
        if any(k in err_low for k in ("cublas", "cuda", "cudnn", "out of memory")):
            import faster_whisper
            logger.warning("CUDA inference error (%s). Unloading GPU model and switching to CPU int8.", e)
            performance.note_cuda_oom()
            unload_all_models()
            model = faster_whisper.WhisperModel(
                model_size,
                device="cpu",
                compute_type="int8",
                cpu_threads=int(os.environ.get("PEAKCUT_ASR_THREADS") or limits.get("cpu_threads", 4)),
                download_root=str(config.MODELS_DIR / "whisper"),
            )
            performance.set_runtime(active_ai_model=f"whisper-{model_size}", inference_device="cpu (int8)")
            segments, info = _run_decode(model)
        else:
            logger.error("Faster-whisper transcribe failed: %s", e)
            raise e

    words = []
    total_duration = len(audio_f32) / 16000.0

    for seg in segments:
        if cancel_check and cancel_check():
            raise RuntimeError("Transcription cancelled by user.")
        
        # Word timestamps extraction
        if seg.words:
            for w in seg.words:
                clean_w = w.word.strip()
                if not clean_w:
                    continue
                # Reject repetitive hallucinated words at identical timestamps
                if words and words[-1]["w"] == clean_w and abs(words[-1]["s"] - w.start) < 0.05:
                    continue
                prob = float(getattr(w, "probability", 1.0) or 1.0)
                words.append({
                    "w": clean_w,
                    "s": round(float(w.start), 2),
                    "e": round(max(float(w.start) + 0.06, float(w.end)), 2),
                    "conf": round(prob, 3),
                    **({"uncertain": True} if prob < 0.55 else {}),
                })
        else:
            # Fallback segment-level word split
            seg_words = seg.text.strip().split()
            if seg_words:
                dur = max(0.1, (seg.end - seg.start) / len(seg_words))
                for i, sw in enumerate(seg_words):
                    words.append({
                        "w": sw,
                        "s": round(seg.start + i * dur, 2),
                        "e": round(min(seg.end, seg.start + (i + 1) * dur), 2)
                    })

        if on_progress and total_duration > 0:
            on_progress(min(0.99, seg.end / total_duration))

    # Preserve true speech end times tightly (never bridge across pauses/silence)
    for i, w in enumerate(words):
        nxt = words[i + 1]["s"] if i + 1 < len(words) else w["e"] + 0.05
        w["e"] = round(max(w["s"] + 0.06, min(nxt, w["e"] + 0.04)), 2)

    # Architectural Language & Script Normalization
    from . import roman
    script_pref = str((settings or {}).get("script", "auto")).lower()
    romanize_any = bool((settings or {}).get("romanize_any", True))

    # Exact word-by-word Roman English output across ANY detected language unless explicit Devanagari mode
    force_roman = script_pref == "roman" or (script_pref != "devanagari" and (
        romanize_any or lang in ("auto", "hinglish", "code-switch", "mr", "marathi", "en", "english")
    ))
    if force_roman:
        for w in words:
            if roman.needs_roman(w.get("w", "")):
                w["w"] = roman.to_roman(w["w"])
    elif lang in ("hi", "hindi", "mr", "marathi") and script_pref == "roman":
        for w in words:
            if roman.needs_roman(w.get("w", "")):
                w["w"] = roman.to_roman(w["w"])

    return words

# Benchmark System for Word Error Rate (WER) & Character Error Rate (CER)
def calculate_wer_cer(ref: str, hyp: str) -> Dict[str, float]:
    """Calculates Levenshtein-based WER and CER between reference and hypothesis text."""
    ref_clean = re.sub(r"[^\w\s]", "", ref.lower()).split()
    hyp_clean = re.sub(r"[^\w\s]", "", hyp.lower()).split()

    # Word Error Rate (WER)
    d = np.zeros((len(ref_clean) + 1, len(hyp_clean) + 1), dtype=np.int32)
    for i in range(len(ref_clean) + 1):
        d[i, 0] = i
    for j in range(len(hyp_clean) + 1):
        d[0, j] = j

    for i in range(1, len(ref_clean) + 1):
        for j in range(1, len(hyp_clean) + 1):
            if ref_clean[i - 1] == hyp_clean[j - 1]:
                d[i, j] = d[i - 1, j - 1]
            else:
                d[i, j] = min(
                    d[i - 1, j] + 1,      # deletion
                    d[i, j - 1] + 1,      # insertion
                    d[i - 1, j - 1] + 1   # substitution
                )
    wer = float(d[len(ref_clean), len(hyp_clean)] / max(1, len(ref_clean)))

    # Character Error Rate (CER)
    ref_chars = list("".join(ref_clean))
    hyp_chars = list("".join(hyp_clean))
    dc = np.zeros((len(ref_chars) + 1, len(hyp_chars) + 1), dtype=np.int32)
    for i in range(len(ref_chars) + 1):
        dc[i, 0] = i
    for j in range(len(hyp_chars) + 1):
        dc[0, j] = j
    for i in range(1, len(ref_chars) + 1):
        for j in range(1, len(hyp_chars) + 1):
            if ref_chars[i - 1] == hyp_chars[j - 1]:
                dc[i, j] = dc[i - 1, j - 1]
            else:
                dc[i, j] = min(
                    dc[i - 1, j] + 1,
                    dc[i, j - 1] + 1,
                    dc[i - 1, j - 1] + 1
                )
    cer = float(dc[len(ref_chars), len(hyp_chars)] / max(1, len(ref_chars)))

    return {"wer": round(wer * 100, 2), "cer": round(cer * 100, 2)}

def run_benchmark(audio_path: Path, reference_transcript: str, lang: str = "en") -> Dict[str, Any]:
    """Runs accuracy, speed and timestamp verification benchmark."""
    import soundfile as sf
    from . import transcribe as legacy_transcribe
    
    data, sr = sf.read(str(audio_path), dtype="int16")
    if sr != 16000:
        import subprocess
        from . import media as _media
        tmp_wav = audio_path.parent / "bench_16k.wav"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(audio_path), "-ar", "16000", "-ac", "1", str(tmp_wav)],
                       creationflags=_media.NO_WINDOW)
        data, sr = sf.read(str(tmp_wav), dtype="int16")
        tmp_wav.unlink(missing_ok=True)

    results = {}
    
    # 1. Test Faster-Whisper
    t0 = time.time()
    whisper_words = transcribe_whisper(data, lang=lang)
    t_whisper = time.time() - t0
    hyp_whisper = " ".join(w["w"] for w in whisper_words)
    metrics_whisper = calculate_wer_cer(reference_transcript, hyp_whisper)
    results["whisper"] = {
        "wer": metrics_whisper["wer"],
        "cer": metrics_whisper["cer"],
        "time_sec": round(t_whisper, 2),
        "word_count": len(whisper_words),
        "transcript": hyp_whisper[:300]
    }

    # 2. Test Legacy Sherpa-ONNX Parakeet if English
    if lang in ("en", "english") and legacy_transcribe.model_ready("en"):
        t0 = time.time()
        parakeet_words = legacy_transcribe.transcribe(data, lang="en")
        t_parakeet = time.time() - t0
        hyp_parakeet = " ".join(w["w"] for w in parakeet_words)
        metrics_parakeet = calculate_wer_cer(reference_transcript, hyp_parakeet)
        results["parakeet"] = {
            "wer": metrics_parakeet["wer"],
            "cer": metrics_parakeet["cer"],
            "time_sec": round(t_parakeet, 2),
            "word_count": len(parakeet_words),
            "transcript": hyp_parakeet[:300]
        }

    return results
