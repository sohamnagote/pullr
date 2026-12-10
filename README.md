# KLYP STUDIO (`klyp-studio`)

Turn long videos, Google Drive folders, and live streams into captioned vertical clips, ready to post. Free and open source: run locally on your own computer or server with your own AI key.

> **Version & Release History:** `v1.0` (`pullr1.0`, commit `5431616`) is preserved unchanged in Git history and releases. `v2.0.0` introduces the **KLYP STUDIO** identity (`sohamnagote/klyp-studio`), the Apple-inspired **Liquid Glass** UI & Motion System, recursive **Google Drive** file & folder import, **Wav2Vec2 CTC** forced word-level caption alignment, and automated **Storage Management**.

---

## Core Capabilities

- **AI Video Clipping & Rendering (`9:16`):** Transcribes audio locally, detects viral moments with your chosen AI provider, applies Pro Effects & Color Grading (`studio/effects.py`, `pro-studio.js`), and exports up to 4K / lossless (`studio/export_quality.py`).
- **Google Drive Single-File & Recursive Folder Import (`studio/gdrive.py`):** Paste a public or private Google Drive file link or folder link. Recursively scans nested folders with full `nextPageToken` pagination, filters non-video files by MIME + FFprobe validation, previews eligible videos before downloading, detects duplicates by Drive file ID/revision/size, and processes batches through bounded resource-aware queues.
- **Word-Perfect Captions & Forced Alignment (`studio/engine_transcribe.py`, `studio/forced_align.py`, `studio/caption_sync.py`):** Runs Faster-Whisper (`large-v3` / `small`+) on CUDA or CPU with Silero VAD + Wav2Vec2 CTC Viterbi forced alignment, canonical clip-relative word timestamps, a live word-level transcript editor (`PUT /api/jobs/{jid}/clips/{cid}/transcript`), and Roman Hinglish / Marathi / Hindi / Urdu support (`studio/roman.py`, `studio/render.py`).
- **Apple-Inspired Liquid Glass UI & Motion System (`web/liquid-glass.css`, `web/motion-engine.js`):** 4-tier translucent glass hierarchy (`L1`–`L4`), Obsidian & Graphite dark theme with Electric Lime (`#A3E635`) + Electric Blue (`#38BDF8`) accents, dedicated Frosted Pearl light theme, restrained glass-bubble ambient & interactive particles, stage-specific progress animations, adaptive heavy-load throttling, and responsive auto-layout (`1280x720` through ultrawide).
- **Storage Management & Retention (`studio/storage.py`):** Manual delete-original-only (preserving exported clips) or full removal, Keep Forever protection, and configurable calendar-month auto-retention.
- **Live Stream Clipping & Multi-Platform Posting:** Records live streams into a rolling buffer (`studio/live.py`) and publishes to YouTube, Instagram, and TikTok (`studio/posting.py`).

---

## Quick Start

Requirements: **Python 3.10+** and **`ffmpeg`** (`winget install Gyan.FFmpeg` on Windows, `brew install ffmpeg` on macOS, `sudo apt install ffmpeg` on Linux).

```bash
git clone https://github.com/sohamnagote/klyp-studio.git C:\klyp-studio
cd C:\klyp-studio
pip install -r requirements.txt
python -m studio.server
```

Open `http://127.0.0.1:8765`. No sign-in is required on localhost (`KLYP_ACCOUNTS=1` or `PEAKCUT_ACCOUNTS=1` enables multi-user login).

---

## Google Drive OAuth Setup (Optional, for Private Files & Folders)

Publicly shared Google Drive files and folders work without OAuth where download permissions allow. For private Google Drive files, folders, and Shared Drives:

1. Create OAuth 2.0 Client credentials (Web / Desktop app) in Google Cloud Console with the Google Drive API enabled.
2. Add your redirect URI (default: `http://127.0.0.1:8765/oauth/gdrive/callback`).
3. Set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` (or `PEAKCUT_GOOGLE_CLIENT_ID` / `PEAKCUT_GOOGLE_CLIENT_SECRET`) in `.env` or connect via **Settings → Connected apps → Google Drive**.
4. KLYP STUDIO requests read-only Drive scope (`https://www.googleapis.com/auth/drive.readonly`) and never modifies, moves, or deletes your Google Drive files.

---

## Configuration & Backward Compatibility

Environment variables accept `KLYP_*`, `PULLR_*`, or `PEAKCUT_*` prefixes (see [`.env.example`](.env.example)). Existing user data, `peakcut.db`, downloaded Whisper/aligner models, API keys, and generated clips in `%LOCALAPPDATA%\PULLR\data` or `./data` are preserved automatically without migration loss.

---

## Building the Windows Desktop App

```powershell
cd PeakCut
powershell -ExecutionPolicy Bypass -File .\desktop\Build-Distribution.ps1
powershell -ExecutionPolicy Bypass -File .\dist\PULLR\Install-PULLR.ps1
```

This compiles the desktop launcher (`KLYP STUDIO` shortcuts & system tray), bundles the Python runtime and FFmpeg, mirrors `studio/` and `web/`, and preserves all existing user data.
