# KLYP STUDIO (`klyp-studio`)

**Made by MESH**

Turn long-form videos, Google Drive files and folders, and live streams into native 4K vertical clips with word-accurate captions, ready to post. Runs locally on your own Windows workstation or server with your own AI key.

---

## What's New in v1.2

- **Native 4K Composition & Maximum Quality by Default (`2160x3840`)**
  - Downloads the highest available source resolution and frame rate (`2160p` / `bv*+ba/b`) without style-based downscaling, and preserves original uploaded media untouched.
  - Composes natively at `2160x3840` with proportional scaling for captions, hooks, progress bars, facecam boxes, logos, watermarks, and outros.
  - Uses Lanczos scaling for foreground video, preserves source frame rate and color/HDR metadata, and encodes in a single final pass.
  - Exports **4K H.264 (High profile, CRF 14, yuv420p SDR, AAC 320 kbps, faststart MP4)** first for instant preview and sharing, followed by an optional **true lossless archive master (FFV1 + FLAC MKV)** with disk-space checks and Storage settings controls.
- **True Black Liquid Glass UI & 144 Hz Motion Engine**
  - Pure `#000000` dark surfaces with crisp `1px` translucent white borders (`8–16%`) and specular top highlights, plus `0.85` black modal backdrops.
  - Centralized Liquid Glass tokens with scoped `backdrop-filter` on topbar, sidebar, active dialogs, and floating menus.
  - Interruptible GPU-composited open/close animations (`transform` & `opacity` only), opener-origin dialog transitions, sliding tab indicator, and `content-visibility` on grids for 144 Hz+ responsiveness.
  - **Sharp Per-Monitor DPI UI**: `PerMonitorV2` DPI awareness in the native desktop window, multi-size `.ico` (`16`–`256`), `2x` display-size thumbnails, and clean animation completion so text and `1px` borders stay razor sharp at `100%`, `125%`, and `150%` Windows scaling.
- **Native WebView2 Desktop App & Fast Startup**
  - Runs inside a native Windows WebView2 window (`KLYP-STUDIO.exe`) with matching `AppUserModelID`, single-instance focus, system tray keep-alive, and an optional **Start with Windows** toggle.
  - Instant splash screen on launch, lazy Whisper/font initialization, and **"Open logs"** in the tray menu.
- **Zero Console Windows**
  - Direct `pythonw.exe` backend startup (`UseShellExecute=false`, `CreateNoWindow=true`) with asynchronous stdout/stderr capture into rotating log files (`5 MB` x 3 backups).
  - All background `ffmpeg`, `ffprobe`, `git`, `pip`, and worker subprocesses run with `CREATE_NO_WINDOW` (`NO_WINDOW`).
  - Clean process-tree termination on Quit so no `python` or `ffmpeg` processes remain in Task Manager.
- **Clip-Relative Word Timeline & Focused Clip Editor**
  - `GET/PUT /api/jobs/{jid}/clips/{cid}/transcript` serves and persists clip-relative word timings accurately even for clips deep into multi-hour videos, with a clean two-column clip editor.

---

## Core Capabilities

- **Native 4K Vertical Clipping (`9:16`):** Transcribes audio locally, detects viral moments with your chosen AI provider, frames speakers automatically, and exports native `2160x3840` H.264 CRF 14 MP4s + optional FFV1/FLAC MKV masters.
- **Google Drive Single-File & Recursive Folder Import (`studio/gdrive.py`):** Paste a public or private Google Drive file or folder link, recursively scan nested folders, filter non-video files via MIME + FFprobe validation, detect duplicates, and process batches concurrently.
- **Word-Perfect Captions & Forced Alignment (`studio/engine_transcribe.py`, `studio/forced_align.py`, `studio/caption_sync.py`):** Runs Faster-Whisper (`large-v3` / `small`+) on CUDA or CPU with Silero VAD, clip-relative word timing editor, and Roman Hinglish / Marathi / Hindi / Urdu support.
- **Live Stream Clipping & Multi-Platform Posting:** Records live streams into a rolling buffer (`studio/live.py`) and publishes to YouTube, Instagram, and TikTok (`studio/posting.py`).
- **Storage Management & Retention (`studio/storage.py`):** Delete originals while keeping exported clips, Keep Forever protection, lossless master disk usage tracking, and configurable auto-retention.

---

## Quick Start (Source)

Requirements: **Python 3.10+** and **`ffmpeg`** (`winget install Gyan.FFmpeg` on Windows, `brew install ffmpeg` on macOS, `sudo apt install ffmpeg` on Linux).

```bash
git clone https://github.com/sohamnagote/klyp-studio.git C:\klyp-studio
cd C:\klyp-studio
pip install -r requirements.txt
python -m studio.server
```

Open `http://127.0.0.1:8765`. No sign-in is required on localhost (`KLYP_ACCOUNTS=1` enables multi-user login).

---

## Building & Installing the Windows Desktop App

```powershell
powershell -ExecutionPolicy Bypass -File .\desktop\Build-Distribution.ps1
powershell -ExecutionPolicy Bypass -File .\dist\KLYP-STUDIO\Install-KLYP-STUDIO.ps1
```

This compiles `KLYP-STUDIO.exe` (Per-Monitor DPI-aware native WebView2 shell & system tray), bundles the Python runtime and FFmpeg, creates Desktop and Start Menu shortcuts pointing directly to `KLYP-STUDIO.exe`, and preserves existing user data.

---

**KLYP STUDIO** — Built by **MESH**.
