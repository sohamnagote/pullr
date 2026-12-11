"""Getting video in: link download, probing, audio extraction, loudness."""
import json
import re
import subprocess
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from . import config

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# ---------------------------------------------------------------- when YouTube refuses this server
# YouTube sometimes refuses a server's downloads altogether ("sign in to confirm you're not a bot"). It is a
# refusal of one way of asking from one address, not of the video. So YouTube is asked in several ways, in order:
# straight from this machine; from this machine as another YouTube app (YouTube often still answers those); then
# through each address in PEAKCUT_YT_PROXIES, if you set any (optional: proxies of your own, comma-separated). A way
# that was refused is skipped for a few minutes. Only when every way is refused is the link turned away, with a
# clear message. Saved YouTube cookies (Settings, Connected apps) are sent on every way.
YT_PAUSE = 120
_yt_refused_until = 0.0
_ROUTE_REFUSED: dict = {}           # route name -> refused until
_ROUTE_LAST = ""                    # the last route that worked: tried first next time


def _routes() -> list:
    out = [("direct", {}), ("apps", {"extractor_args": {"youtube": {"player_client": ["tv", "web_safari", "mweb"]}}})]
    for n, p in enumerate(config.YT_PROXIES):
        out.append((f"via{n}", {"proxy": p}))
        out.append((f"via{n}-apps", {"proxy": p, "extractor_args": {"youtube": {"player_client": ["tv", "web_safari", "mweb"]}}}))
    if _ROUTE_LAST:
        out.sort(key=lambda r: r[0] != _ROUTE_LAST)
    return out


_PRIVATE_VIDEO = re.compile(r"private video|this video is private", re.I)
_UNAVAILABLE_VIDEO = re.compile(
    r"video unavailable|this video is unavailable|this video has been removed|account associated with this video has been terminated|"
    r"does not exist|copyright|blocked it in your country|not available in your country|"
    r"members-only|join this channel|premieres in|live event will begin",
    re.I,
)
_AGE_RESTRICTED = re.compile(r"confirm your age|age-restricted|age restricted", re.I)
_RATE_LIMITED = re.compile(r"HTTP Error 429|Too Many Requests|rate limit", re.I)
_NETWORK_ERR = re.compile(
    r"timed out|timeout|ConnectionError|ConnectionReset|IncompleteRead|RemoteDisconnected|"
    r"urlopen error|SSLError|NameResolutionError|Failed to resolve|getaddrinfo failed|TransportError|"
    r"Temporary failure in name resolution|Network is unreachable|EOF occurred",
    re.I,
)
_FFMPEG_ERR = re.compile(r"ffmpeg exited with code (?!8\b)|Postprocessing|Conversion failed|Error opening output|Invalid data found", re.I)
_PROXY_DOWN = re.compile(r"Unable to connect to proxy|ProxyError|Tunnel connection failed|Connection refused", re.I)
YT_BLOCKED = ("YouTube isn't letting KLYP STUDIO download videos right now. Upload the video file instead, or use a "
              "Twitch or Kick link. An admin can fix this by adding YouTube cookies under Settings, Connected apps. "
              "YouTube links will be tried again in a few minutes.")
_BOT_CHECK = re.compile(r"not a bot|confirm you.?re not|sign in to confirm(?! your age)", re.I)
_DATA_REFUSED = re.compile(r"HTTP Error 403|403: Forbidden|ffmpeg exited with code 8", re.I)


def _classify_yt_error(err: Exception) -> tuple[str, str]:
    """Return (kind, user_message) for a YouTube download/extraction error."""
    msg = str(err)
    if _PRIVATE_VIDEO.search(msg):
        return "private", "This YouTube video is private and cannot be downloaded."
    if _AGE_RESTRICTED.search(msg):
        return "age", "This YouTube video is age-restricted. Add signed-in YouTube cookies under Settings → Connected apps."
    if _UNAVAILABLE_VIDEO.search(msg):
        return "unavailable", "This YouTube video is unavailable, removed, region-locked, or members-only."
    if _BOT_CHECK.search(msg):
        return "bot", YT_BLOCKED
    if _RATE_LIMITED.search(msg):
        return "rate_limit", "YouTube rate-limited requests temporarily (HTTP 429). Wait a moment and press Retry."
    if _DATA_REFUSED.search(msg):
        return "forbidden", "YouTube refused the video stream (HTTP 403 Forbidden). Press Retry, or add YouTube cookies under Settings → Connected apps."
    if _NETWORK_ERR.search(msg):
        return "network", "Network connection was interrupted while reaching YouTube. Check your connection and press Retry."
    if _FFMPEG_ERR.search(msg):
        return "ffmpeg", "FFmpeg failed while downloading or merging the video stream. Press Retry to try again."
    return "extract", f"YouTube download failed: {msg[:220]}"


def _yt(url, work):
    """work(extra yt-dlp options) for a link. For YouTube, handles retries, backoff, and route fallback."""
    global _yt_refused_until, _ROUTE_LAST
    if not is_youtube(url):
        return work({})
    check_youtube(url)
    now = time.time()
    last_kind, last_msg, last_err = "extract", "", None
    saw_bot_check = False
    for name, extra in _routes():
        if _ROUTE_REFUSED.get(name, 0) > now:
            continue
        for attempt, delay in enumerate((0, 2, 5)):
            if delay:
                time.sleep(delay)
            try:
                got = work(extra)
                _ROUTE_LAST = name
                _yt_refused_until = 0.0
                return got
            except Exception as e:  # noqa: BLE001
                last_err = e
                kind, msg = _classify_yt_error(e)
                last_kind, last_msg = kind, msg
                if kind in ("private", "age", "unavailable"):
                    raise RuntimeError(msg) from e
                if extra.get("proxy") and _PROXY_DOWN.search(str(e)):
                    _ROUTE_REFUSED[name] = time.time() + YT_PAUSE
                    break
                if kind == "bot":
                    saw_bot_check = True
                    _ROUTE_REFUSED[name] = time.time() + YT_PAUSE
                    break
                if kind in ("network", "rate_limit", "forbidden") and attempt < 2:
                    continue
                if kind == "forbidden":
                    _ROUTE_REFUSED[name] = time.time() + 60
                    break
                raise RuntimeError(msg) from e
    if saw_bot_check:
        _yt_refused_until = time.time() + YT_PAUSE
        raise YouTubeBlocked(YT_BLOCKED) from last_err
    if last_kind == "forbidden":
        raise YouTubeBlocked(last_msg) from last_err
    raise RuntimeError(last_msg or "YouTube download failed. Press Retry to try again.") from last_err   # a stretch of a video comes through ffmpeg, which reports the same refusal this way


class YouTubeBlocked(RuntimeError):
    pass


def is_youtube(url: str) -> bool:
    from urllib.parse import urlparse
    host = (urlparse((url or "").strip()).hostname or "").lower()
    return host in ("youtube.com", "youtu.be") or host.endswith((".youtube.com", ".youtu.be"))


def youtube_paused() -> bool:
    return time.time() < _yt_refused_until


def check_youtube(url: str):
    """Raise YouTubeBlocked straight away if YouTube is refusing this server right now."""
    if is_youtube(url) and youtube_paused():
        raise YouTubeBlocked(YT_BLOCKED)


def note_refusal(url: str, err) -> bool:
    """Is this error YouTube refusing the server? (The routes in _yt are already tried by then.)"""
    return bool(is_youtube(url) and (_BOT_CHECK.search(str(err)) or _DATA_REFUSED.search(str(err))))


_GDRIVE_DOMAINS = ("drive.google.com", "docs.google.com", "drive.usercontent.google.com")


def is_gdrive(url: str) -> bool:
    from . import gdrive
    return gdrive.is_gdrive(url)


def site_allowed(url: str, allow_gdrive: bool = True) -> bool:
    """Links are fetched by the server, so only known video sites are accepted (never arbitrary addresses)."""
    from urllib.parse import urlparse
    try:
        u = urlparse(url.strip())
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    if not (u.scheme in ("http", "https") and host):
        return False
    if any(host == s or host.endswith("." + s) for s in config.ALLOWED_SITES):
        return True
    if allow_gdrive and any(host == s or host.endswith("." + s) for s in _GDRIVE_DOMAINS):
        return True
    return False


def run(cmd, cwd=None, timeout=3600):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=NO_WINDOW, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{Path(str(cmd[0])).name} took too long and was stopped.")
    if p.returncode != 0:
        raise RuntimeError(f"{Path(str(cmd[0])).name} failed: {p.stderr[-1500:]}")
    return p.stdout


class _Quiet:
    def debug(self, m): pass
    def info(self, m): pass
    def warning(self, m): pass
    def error(self, m): pass


def _cookie_meta_path() -> Path:
    return config.YT_COOKIES.with_suffix(".meta.json")


def cookies_enabled() -> bool:
    """Whether saved YouTube cookies are currently enabled."""
    if not config.YT_COOKIES.is_file():
        return False
    meta = _cookie_meta_path()
    if meta.is_file():
        try:
            return bool(json.loads(meta.read_text(encoding="utf-8")).get("enabled", True))
        except (OSError, ValueError):
            return True
    return True


def set_cookies_enabled(enabled: bool):
    meta = _cookie_meta_path()
    if not config.YT_COOKIES.is_file():
        meta.unlink(missing_ok=True)
        return
    data = {"enabled": bool(enabled), "updated": int(config.YT_COOKIES.stat().st_mtime)}
    meta.write_text(json.dumps(data), encoding="utf-8")


def cookie_opts() -> dict:
    """The YouTube cookies an admin saved (Settings, Connected apps), if enabled. yt-dlp only sends them to YouTube."""
    return {"cookiefile": str(config.YT_COOKIES)} if cookies_enabled() else {}


def _js_opts() -> dict:
    """Provide JavaScript runtime and challenge solvers for modern YouTube bot/signature checks."""
    import shutil
    opts = {"remote_components": ["ejs:github"]}
    node_bin = shutil.which("node") or shutil.which("deno")
    if node_bin:
        runtime_name = "node" if "node" in Path(node_bin).stem.lower() else "deno"
        opts["js_runtimes"] = {runtime_name: {"path": str(node_bin)}}
    return opts


def _ydl(opts):
    import os
    import yt_dlp
    # a channel or playlist link is answered as "a list" straight away, never walked video by video
    base = {
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "logger": _Quiet(),
        "extract_flat": "in_playlist",
        "playlistend": 1,
        "socket_timeout": 20,
        "retries": 3,
        "fragment_retries": 3,
        "continuedl": True,
        "concurrent_fragment_downloads": 24,
        "http_chunk_size": 10485760,
        **_js_opts(),
        **cookie_opts(),
        **opts,
    }
    if not base.get("proxy") and os.environ.get("PEAKCUT_YT_IPV4", "1") != "0":
        base.setdefault("source_address", "0.0.0.0")
    return yt_dlp.YoutubeDL(base)


def _video_format(height=None):
    if height and int(height) < 2160:
        return f"bv*[height<={height}]+ba/b[height<={height}]/bv*+ba/b"
    return "bv*+ba/b"


def _biggest(job_dir: Path, stem: str) -> Path:
    files = sorted((p for p in job_dir.glob(stem + ".*") if p.suffix not in (".part", ".ytdl")),
                   key=lambda p: p.stat().st_size, reverse=True)
    if not files:
        raise RuntimeError("Download finished but no file was produced.")
    return files[0]


def info(url: str) -> dict:
    """Title, channel and length, without downloading anything."""
    if is_gdrive(url):
        from . import gdrive
        return gdrive.info(url)
    def work(x):
        with _ydl(x) as ydl:
            return ydl.extract_info(url, download=False)
    i = _yt(url, work)
    return {"title": i.get("title") or "", "uploader": i.get("uploader") or i.get("channel") or "",
            "duration": float(i.get("duration") or 0), "is_live": bool(i.get("is_live")),
            "thumbnail": i.get("thumbnail") or "", "kind": i.get("_type") or "video"}


def youtube_words(url: str):
    """YouTube's own transcript of a video, word by word: ([{'w', 's', 'e'}, ...], language), or None if the video
    has none. Only the transcript in the language that was spoken is used, never a translation."""
    if not is_youtube(url):
        return None
    import json
    def work(x):
        with _ydl(x) as ydl:
            i = ydl.extract_info(url, download=False)
            auto = i.get("automatic_captions") or {}
            # the track in the language that was spoken: never YouTube's translation of it into English
            lang = str(i.get("language") or "").strip().lower()
            base = lang.split("-")[0] if lang else ""
            candidates = [f"{lang}-orig", lang, f"{base}-orig", base]
            key = next((c for c in candidates if c and c in auto), None)
            if not key:
                key = next((k for k in auto if k.endswith("-orig")), None)
            track = next((f for f in auto.get(key) or [] if f.get("ext") == "json3" and f.get("url")), None) if key else None
            if not track:
                return None
            return ydl.urlopen(track["url"]).read(40_000_000), key
    got = _yt(url, work)
    if not got:
        return None
    raw, key = got
    return _caption_words(json.loads(raw)), key.replace("-orig", "")


def youtube_english_words(url: str):
    """YouTube's English captions of a video spoken in another language: ones a person wrote if there are any,
    otherwise YouTube's own translation of its transcript. Word list like youtube_words, or None."""
    if not is_youtube(url):
        return None
    import json
    def work(x):
        with _ydl(x) as ydl:
            i = ydl.extract_info(url, download=False)
            tracks = []
            for group in (i.get("subtitles") or {}, i.get("automatic_captions") or {}):
                for k in ("en", "en-US", "en-GB"):
                    tracks.append(next((f for f in group.get(k) or [] if f.get("ext") == "json3" and f.get("url")), None))
            track = next((t for t in tracks if t), None)
            return ydl.urlopen(track["url"]).read(40_000_000) if track else None
    raw = _yt(url, work)
    if not raw:
        return None
    words = _caption_words(json.loads(raw))
    return words or None


def _caption_words(data: dict) -> list:
    out = []
    for ev in data.get("events") or []:
        segs = [x for x in ev.get("segs") or [] if (x.get("utf8") or "").strip()]
        if not segs:
            continue
        t0, dur = float(ev.get("tStartMs") or 0), float(ev.get("dDurationMs") or 0)
        timed = len(segs) > 1 or "tOffsetMs" in segs[0]
        for x in segs:
            parts = x["utf8"].split()
            for n, w in enumerate(parts):
                if re.fullmatch(r"[\[(].*[\])]", w) or w in ("[", "]", "__"):
                    continue                      # [Music], [Applause], and words YouTube blanked out
                # a line with no word timings: its words are spread evenly over the time the line was on screen
                at = t0 + float(x.get("tOffsetMs") or 0) if timed else t0 + dur * n / max(1, len(parts))
                out.append({"w": w, "s": round(at / 1000, 2)})
    out.sort(key=lambda w: w["s"])
    for n, w in enumerate(out):
        nxt = out[n + 1]["s"] if n + 1 < len(out) else w["s"] + 0.4
        w["e"] = round(max(w["s"] + 0.08, min(nxt, w["s"] + 0.6)), 2)
    return out


_PREVIEWS: dict = {}


def _oembed(url: str) -> dict:
    """YouTube's public oEmbed answer for a video: title, channel and picture, without asking its player. Empty if
    it has none (a channel, a private video...)."""
    import urllib.parse
    import urllib.request
    try:
        q = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(url, safe="")
        with urllib.request.urlopen(urllib.request.Request(q, headers={"User-Agent": "Mozilla/5.0"}), timeout=8) as r:
            d = json.loads(r.read(200_000))
    except Exception:  # noqa: BLE001
        return {}
    if not d.get("title"):
        return {}
    return {"title": d["title"], "uploader": d.get("author_name") or "", "duration": 0.0, "kind": "video",
            "is_live": "/live/" in urllib.parse.urlparse(url).path, "thumbnail": d.get("thumbnail_url") or ""}


def preview(url: str, deep: bool = True) -> dict:
    """What the user will get from a link, checked before any work starts. The thumbnail comes back inline
    (the page may only load images from this site). Cached, so retyping a link costs nothing. A YouTube link is
    looked up through oEmbed, never YouTube's player; with deep=False nothing else is ever asked."""
    url = url.strip()
    if url in _PREVIEWS:
        return _PREVIEWS[url]
    i = _oembed(url) if is_youtube(url) else {}
    if not i:
        if is_youtube(url) and not deep:
            raise ValueError("Couldn't open that video. Check the link is public and complete.")
        i = info(url)
    if i["kind"] != "video" or not i["title"]:
        raise ValueError("That link is a channel or playlist, not a single video.")
    thumb = ""
    t = i.get("thumbnail") or ""
    if t.startswith("https://"):
        import base64
        import urllib.request
        try:
            req = urllib.request.Request(t, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as r:
                ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip()
                data = r.read(600_000 + 1)
            if ctype in ("image/jpeg", "image/png", "image/webp") and len(data) <= 600_000:
                thumb = f"data:{ctype};base64," + base64.b64encode(data).decode()
        except Exception:
            thumb = ""
    out = {"title": i["title"][:200], "uploader": i["uploader"][:120], "duration": i["duration"],
           "is_live": i["is_live"], "thumb": thumb}
    if len(_PREVIEWS) > 300:
        _PREVIEWS.pop(next(iter(_PREVIEWS)))
    _PREVIEWS[url] = out
    return out


def save_thumb(job_dir: Path, url: str = "", video: Path = None) -> bool:
    """A small picture for the video list: the link's own thumbnail, or a frame from an uploaded file."""
    import base64
    out = Path(job_dir) / "clips" / "thumb.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        if url:
            p = _PREVIEWS.get(url.strip()) or preview(url)
            if not p.get("thumb"):
                return False
            out.write_bytes(base64.b64decode(p["thumb"].split(",", 1)[1]))
            return True
        if video:
            d = probe(video).get("duration") or 0
            run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{min(3.0, d / 3):.2f}", "-i", str(video),
                 "-frames:v", "1", "-vf", "scale=960:-2:flags=lanczos", "-q:v", "3", str(out)])
            return out.is_file()
    except Exception:
        return False
    return False


def _progress_hook(on_progress=None, on_status=None):
    from . import performance
    def hook(d):
        if d.get("status") != "downloading":
            return
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        dl = d.get("downloaded_bytes") or 0
        spd = float(d.get("speed") or 0.0)
        if spd > 0:
            performance.set_network_speed(spd)
        frac = (dl / total) if total else 0.0
        if on_progress and total:
            on_progress(frac)
        if on_status:
            on_status(frac, spd, dl, total)
    return hook


def _verify_audio(path: Path) -> Path:
    if not path.is_file() or path.stat().st_size < 1024:
        raise RuntimeError("Downloaded audio file is empty or incomplete.")
    out = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(path)])
    data = json.loads(out)
    if not any(s.get("codec_type") == "audio" for s in data.get("streams") or []):
        raise RuntimeError("Downloaded audio file has no valid audio stream.")
    return path


def _verify_video(path: Path) -> Path:
    if not path.is_file() or path.stat().st_size < 1024:
        raise RuntimeError("Downloaded video file is empty or incomplete.")
    probe(path)
    return path


def download_audio(url: str, job_dir: Path, on_progress=None, on_status=None) -> Path:
    """Audio only: a few seconds even for long videos, and all the AI needs to pick clips."""
    if is_gdrive(url):
        from . import gdrive
        vid = gdrive.download_video(url, job_dir, on_progress=on_progress, on_status=on_status)
        wav = Path(job_dir) / "audio_src.wav"
        extract_audio(vid, wav)
        return _verify_audio(wav)
    hook = _progress_hook(on_progress=on_progress, on_status=on_status)

    def work(x):
        with _ydl({"format": "ba[ext=m4a]/ba/worst", "outtmpl": str(job_dir / "audio_src.%(ext)s"),
                   "progress_hooks": [hook], **x}) as ydl:
            ydl.download([url])
    _yt(url, work)
    return _verify_audio(_biggest(job_dir, "audio_src"))


def download(url: str, job_dir: Path, height=2160, on_progress=None, on_status=None, cancel_check=None) -> Path:
    """The whole video. Used for shorter videos, where this is quicker than fetching pieces."""
    if is_gdrive(url):
        from . import gdrive
        return gdrive.download_video(url, job_dir, on_progress=on_progress, on_status=on_status, cancel_check=cancel_check)
    hook = _progress_hook(on_progress=on_progress, on_status=on_status)

    def work(x):
        with _ydl({"format": _video_format(height), "merge_output_format": "mp4",
                   "outtmpl": str(job_dir / "source.%(ext)s"), "progress_hooks": [hook], **x}) as ydl:
            ydl.download([url])
    _yt(url, work)
    return _verify_video(_biggest(job_dir, "source"))


def download_section(url: str, out_dir: Path, stem: str, start: float, end: float, height=2160, exact=False,
                     on_progress=None, on_status=None) -> Path:
    """Just one stretch of the video. The cut lands on a keyframe, so find_offset() pins the true start; with
    exact=True the cut is made at exactly `start` instead (slower), for when there is nothing to match against."""
    from yt_dlp.utils import download_range_func
    out_dir.mkdir(parents=True, exist_ok=True)
    hook = _progress_hook(on_progress=on_progress, on_status=on_status)
    opts = {"format": _video_format(height), "merge_output_format": "mp4", "outtmpl": str(out_dir / (stem + ".%(ext)s")),
            "download_ranges": download_range_func(None, [(max(0.0, start), end)]), "progress_hooks": [hook]}
    if exact:
        opts["force_keyframes_at_cuts"] = True

    def work(x):
        with _ydl({**opts, **x}) as ydl:
            ydl.download([url])
    _yt(url, work)
    return _verify_video(_biggest(out_dir, stem))


def find_offset(full: np.ndarray, part: np.ndarray, expected: float, search=20.0) -> float:
    """Where in the full audio (seconds) a downloaded piece really begins, by matching the sound itself."""
    n = min(len(part), 30 * 16000)
    a0 = max(0, int((expected - search) * 16000))
    hay = full[a0: int((expected + search) * 16000) + n].astype(np.float32)
    needle = part[:n].astype(np.float32)
    if n < 16000 or len(hay) < n or float(np.abs(needle).mean()) < 20:
        return expected  # too short or silent to match: trust the requested time
    size = 1 << (len(hay) + n).bit_length()
    corr = np.fft.irfft(np.fft.rfft(hay, size) * np.conj(np.fft.rfft(needle, size)), size)[: len(hay) - n + 1]
    return (a0 + int(np.argmax(corr))) / 16000


def probe(path: Path) -> dict:
    out = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    data = json.loads(out)
    v = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    if not v:
        raise RuntimeError("This file has no video track.")
    if not any(s["codec_type"] == "audio" for s in data["streams"]):
        raise RuntimeError("This file has no audio track, so there is nothing to transcribe.")
    w, h = int(v["width"]), int(v["height"])
    if w * h > 3840 * 2160 or w < 16 or h < 16:
        raise RuntimeError("This video's resolution isn't supported (4K is the largest).")
    rot = str((v.get("side_data_list") or [{}])[0].get("rotation", "0"))
    if rot.lstrip("-") in ("90", "270"):
        w, h = h, w
    return {"width": w, "height": h, "duration": float(data["format"]["duration"])}


def extract_audio(src: Path, wav: Path):
    # first_pts=0 pads any gap before the audio starts, so second 0 of the wav is second 0 of the file
    # -t: never more audio than the longest video allowed, whatever the file claims about itself
    run(["ffmpeg", "-y", "-v", "error", "-threads", "0", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", "-t", str(int(config.MAX_VIDEO_HOURS * 3600) + 60),
         "-af", "aresample=async=1:first_pts=0", "-c:a", "pcm_s16le", str(wav)])


def load_audio(wav: Path) -> np.ndarray:
    data, sr = sf.read(str(wav), dtype="int16")
    assert sr == 16000
    return data


LOUDNESS_PIECE = 600       # seconds of audio worked out at a time


def loudness_per_second(audio: np.ndarray) -> np.ndarray:
    """RMS level in dB for each second of audio.

    Worked out ten minutes at a time. All at once, a day-long video needs a table of several gigabytes (one
    float per sample), which most computers cannot find room for; this way it needs about 40 MB, whatever the length."""
    n = len(audio) // 16000
    if n == 0:
        return np.zeros(1, dtype=np.float32)
    out = np.empty(n, dtype=np.float32)
    for a in range(0, n, LOUDNESS_PIECE):
        b = min(n, a + LOUDNESS_PIECE)
        x = audio[a * 16000: b * 16000].reshape(b - a, 16000).astype(np.float32) / 32768.0
        out[a:b] = 20 * np.log10(np.sqrt((x ** 2).mean(axis=1) + 1e-10))
    return out
