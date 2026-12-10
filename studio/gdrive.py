"""Google Drive video URL parsing, Drive API v3 metadata, OAuth access, and chunked/resumable download."""
from __future__ import annotations

import hashlib
import html as _html
import os
import re
import time
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from . import config

GDRIVE_HOSTS = (
    "drive.google.com",
    "docs.google.com",
    "drive.usercontent.google.com",
)

VIDEO_MIME_PREFIXES = ("video/",)
VIDEO_MIME_EXACT = {
    "application/mp4",
    "application/x-matroska",
    "application/vnd.rn-realmedia",
    "application/mxf",
    "application/octet-stream",
    "binary/octet-stream",
}
VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".ts", ".flv")

_MIME_TO_EXT = {
    "video/mp4": ".mp4",
    "application/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/x-matroska": ".mkv",
    "application/x-matroska": ".mkv",
    "video/webm": ".webm",
    "video/x-m4v": ".m4v",
    "video/x-msvideo": ".avi",
    "video/avi": ".avi",
    "video/mp2t": ".ts",
    "video/x-flv": ".flv",
}

_FILE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,120}$")
_FOLDER_PATH_RE = re.compile(r"/(?:drive/(?:mobile/|u/\d+/)?)?folders/([A-Za-z0-9_-]{8,120})", re.I)
_FILE_D_PATH_RE = re.compile(r"/(?:u/\d+/)?(?:file/)?d/([A-Za-z0-9_-]{8,120})(?:/|$)", re.I)

_GDRIVE_VIEWS_MIME = "application/vnd.google-apps.vid"
_GDRIVE_FOLDER_MIME = "application/vnd.google-apps.folder"
_GDRIVE_SHORTCUT_MIME = "application/vnd.google-apps.shortcut"

_IGNORED_DOC_MIMES = {
    "application/vnd.google-apps.document": "document",
    "application/vnd.google-apps.spreadsheet": "spreadsheet",
    "application/vnd.google-apps.presentation": "presentation",
    "application/vnd.google-apps.form": "document",
    "application/vnd.google-apps.drawing": "image",
    "application/vnd.google-apps.site": "document",
    "application/vnd.google-apps.script": "document",
}

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class GDriveError(ValueError):
    """User-facing Google Drive import/download error."""


def api_base() -> str:
    return (config.env("PEAKCUT_GDRIVE_API_BASE") or os.environ.get("PEAKCUT_GDRIVE_API_BASE") or "https://www.googleapis.com/drive/v3").rstrip("/")


def public_base() -> str:
    return (config.env("PEAKCUT_GDRIVE_PUBLIC_BASE") or os.environ.get("PEAKCUT_GDRIVE_PUBLIC_BASE") or "https://drive.google.com").rstrip("/")


def usercontent_base() -> str:
    return (config.env("PEAKCUT_GDRIVE_USERCONTENT_BASE") or os.environ.get("PEAKCUT_GDRIVE_USERCONTENT_BASE") or "https://drive.usercontent.google.com").rstrip("/")


def is_gdrive_host(host: str) -> bool:
    h = (host or "").strip().lower()
    return any(h == d or h.endswith("." + d) for d in GDRIVE_HOSTS)


def is_gdrive(url: str) -> bool:
    try:
        p = urlparse(str(url or "").strip())
    except Exception:
        return False
    return p.scheme in ("http", "https") and is_gdrive_host(p.hostname or "")


def parse_gdrive_url(url: str) -> dict:
    """Extract file_id, resource_key, and kind ('file' | 'folder' | 'unknown') from a Google Drive URL."""
    raw = str(url or "").strip()
    if not raw:
        return {"is_gdrive": False, "kind": "unknown", "file_id": "", "resource_key": ""}
    try:
        p = urlparse(raw)
    except Exception:
        return {"is_gdrive": False, "kind": "unknown", "file_id": "", "resource_key": ""}

    if p.scheme not in ("http", "https") or not is_gdrive_host(p.hostname or ""):
        return {"is_gdrive": False, "kind": "unknown", "file_id": "", "resource_key": ""}

    qs = parse_qs(p.query or "", keep_blank_values=False)
    res_key = ""
    for k, vals in qs.items():
        if k.lower() == "resourcekey" and vals:
            rk = str(vals[0]).strip()
            if re.fullmatch(r"[A-Za-z0-9_-]{4,80}", rk):
                res_key = rk
                break

    path = p.path or ""
    if _FOLDER_PATH_RE.search(path):
        fid = _FOLDER_PATH_RE.search(path).group(1)
        return {"is_gdrive": True, "kind": "folder", "file_id": fid, "resource_key": res_key}

    if path.lower().endswith(("embeddedfolderview", "folderview")):
        for qk, vals in qs.items():
            if qk.lower() == "id" and vals and _FILE_ID_RE.fullmatch(str(vals[0]).strip()):
                return {"is_gdrive": True, "kind": "folder", "file_id": str(vals[0]).strip(), "resource_key": res_key}

    m = _FILE_D_PATH_RE.search(path)
    if m and _FILE_ID_RE.fullmatch(m.group(1)):
        # Reject Google Docs/Sheets/Slides editor paths so non-video docs get a clear error
        low_path = path.lower()
        doc_kind = "file"
        if "/document/d/" in low_path or "/spreadsheets/d/" in low_path or "/presentation/d/" in low_path:
            doc_kind = "google_doc"
        return {"is_gdrive": True, "kind": doc_kind, "file_id": m.group(1), "resource_key": res_key}

    for key in ("id", "fileid"):
        for qk, vals in qs.items():
            if qk.lower() == key and vals:
                cand = str(vals[0]).strip()
                if _FILE_ID_RE.fullmatch(cand):
                    return {"is_gdrive": True, "kind": "file", "file_id": cand, "resource_key": res_key}

    return {"is_gdrive": True, "kind": "unknown", "file_id": "", "resource_key": res_key}


def has_file_id(url: str) -> bool:
    info_d = parse_gdrive_url(url)
    return info_d.get("kind") == "file" and bool(info_d.get("file_id"))


def is_folder_url(url: str) -> bool:
    info_d = parse_gdrive_url(url)
    return info_d.get("kind") == "folder" and bool(info_d.get("file_id"))


def normalize_url(url: str) -> str:
    parsed = parse_gdrive_url(url)
    if not parsed.get("is_gdrive"):
        return str(url or "").strip()
    if parsed.get("kind") == "file" and parsed.get("file_id"):
        base = f"https://drive.google.com/file/d/{parsed['file_id']}/view"
        if parsed.get("resource_key"):
            return f"{base}?resourcekey={parsed['resource_key']}"
        return base
    if parsed.get("kind") == "folder" and parsed.get("file_id"):
        base = f"https://drive.google.com/drive/folders/{parsed['file_id']}"
        if parsed.get("resource_key"):
            return f"{base}?resourcekey={parsed['resource_key']}"
        return base
    return str(url or "").strip().split("#", 1)[0].rstrip("/")


def _resource_headers(file_id: str, resource_key: str = "") -> dict:
    if resource_key:
        return {"X-Goog-Drive-Resource-Keys": f"{file_id}/{resource_key}"}
    return {}


def _get_oauth_token() -> Optional[str]:
    try:
        from . import accounts
        return accounts.gdrive_access_token()
    except Exception:
        return None


def _force_refresh_oauth_token() -> Optional[str]:
    try:
        from . import accounts
        return accounts.gdrive_access_token(force_refresh=True)
    except Exception:
        return None


def _decode_filename(content_disposition: str) -> str:
    cd = content_disposition or ""
    m_star = re.search(r"filename\*=(?:UTF-8|utf-8)''([^;\r\n]+)", cd)
    if m_star:
        from urllib.parse import unquote
        return Path(unquote(m_star.group(1)).strip().strip('"')).name
    m_q = re.search(r'filename="([^"\r\n]+)"', cd)
    if m_q:
        return Path(m_q.group(1).strip()).name
    m_plain = re.search(r"filename=([^;\r\n]+)", cd)
    if m_plain:
        return Path(m_plain.group(1).strip().strip('"')).name
    return ""


def _is_video_mime_or_name(mime: str, name: str = "") -> bool:
    m = (mime or "").split(";", 1)[0].strip().lower()
    if m == _GDRIVE_VIEWS_MIME:
        return True
    if m.startswith(VIDEO_MIME_PREFIXES):
        return True
    if m in VIDEO_MIME_EXACT:
        # Strict validation: generic octet-stream MUST have a recognized video extension (do not treat arbitrary binaries as video)
        if m in ("application/octet-stream", "binary/octet-stream"):
            ext = Path(name).suffix.lower() if name else ""
            return ext in VIDEO_EXTS
        return True
    if not m and name and Path(name).suffix.lower() in VIDEO_EXTS:
        return True
    return False


def _non_video_category(mime: str, name: str = "") -> str:
    m = (mime or "").split(";", 1)[0].strip().lower()
    if m in _IGNORED_DOC_MIMES:
        return _IGNORED_DOC_MIMES[m]
    if m == "application/pdf" or (name and name.lower().endswith(".pdf")):
        return "pdf"
    if m.startswith("image/") or (name and Path(name).suffix.lower() in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".heic")):
        return "image"
    if m.startswith("audio/") or (name and Path(name).suffix.lower() in (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac")):
        return "audio"
    if m in ("application/zip", "application/x-zip-compressed", "application/x-rar-compressed", "application/x-7z-compressed", "application/x-tar", "application/gzip") or (
        name and Path(name).suffix.lower() in (".zip", ".rar", ".7z", ".tar", ".gz")
    ):
        return "archive"
    if name and Path(name).suffix.lower() in (".srt", ".vtt", ".ass", ".ssa"):
        return "subtitle"
    if m.startswith("text/") or "word" in m or "document" in m or (name and Path(name).suffix.lower() in (".txt", ".md", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".csv", ".json")):
        return "document"
    return "other"


def _ext_for(mime: str, name: str = "") -> str:
    if name:
        suf = Path(name).suffix.lower()
        if suf in VIDEO_EXTS:
            return suf
    m = (mime or "").split(";", 1)[0].strip().lower()
    return _MIME_TO_EXT.get(m, ".mp4")


def _classify_api_error(status: int, body_text: str) -> GDriveError:
    low = (body_text or "").lower()
    reason = ""
    msg = ""
    try:
        import json
        j = json.loads(body_text or "{}")
        err = j.get("error") or {}
        if isinstance(err, dict):
            msg = str(err.get("message") or "")
            errs = err.get("errors") or []
            if errs and isinstance(errs, list) and isinstance(errs[0], dict):
                reason = str(errs[0].get("reason") or "")
    except Exception:
        pass

    r_low = (reason + " " + msg + " " + low).lower()
    if status == 401:
        return GDriveError("Your Google Drive session expired or was revoked. Reconnect Google Drive in Settings -> Connected apps.")
    if "downloadquotaexceeded" in r_low or "quota" in r_low and status in (403, 429):
        return GDriveError("Google Drive download quota exceeded for this file right now. Try again later or make a copy in your Google Drive.")
    if "cannotdownloadfile" in r_low or "cannot download" in r_low or "exportonly" in r_low:
        return GDriveError("Downloading has been disabled by the owner of this Google Drive file.")
    if status == 403 or "insufficientpermissions" in r_low or "forbidden" in r_low:
        return GDriveError("You do not have permission to access this private Google Drive file.")
    if status == 404 or "notfound" in r_low or "file not found" in r_low:
        return GDriveError("This Google Drive file was not found, was deleted, or its link is invalid.")
    if status == 429 or "ratelimitexceeded" in r_low or "userratelimitexceeded" in r_low:
        return GDriveError("Google Drive rate limit reached. Wait a moment and try again.")
    return GDriveError(f"Google Drive rejected the request (HTTP {status}). {msg[:180]}".strip())


def _api_metadata(file_id: str, resource_key: str, token: str, client: Optional[httpx.Client] = None) -> dict:
    url = f"{api_base()}/files/{file_id}"
    params = {
        "fields": "id,name,mimeType,size,md5Checksum,capabilities(canDownload),thumbnailLink,videoMediaMetadata,webContentLink",
        "supportsAllDrives": "true",
    }
    if resource_key:
        params["resourceKey"] = resource_key
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": _USER_AGENT,
        **_resource_headers(file_id, resource_key),
    }

    own = client is None
    cli = client or httpx.Client(timeout=20.0, follow_redirects=True)
    try:
        r = cli.get(url, params=params, headers=headers)
        if r.status_code == 401:
            fresh = _force_refresh_oauth_token()
            if fresh and fresh != token:
                headers["Authorization"] = f"Bearer {fresh}"
                r = cli.get(url, params=params, headers=headers)
        if r.status_code >= 400:
            raise _classify_api_error(r.status_code, r.text)
        data = r.json()
    finally:
        if own:
            cli.close()

    mime = str(data.get("mimeType") or "")
    name = str(data.get("name") or "")
    if mime == "application/vnd.google-apps.folder":
        raise GDriveError("That Google Drive link points to a folder. Paste a link to a single video file instead.")
    if mime.startswith("application/vnd.google-apps."):
        raise GDriveError(f"This Google Drive item ({mime}) is a Workspace document, not a video file.")
    caps = data.get("capabilities") or {}
    if caps.get("canDownload") is False:
        raise GDriveError("Downloading has been disabled by the owner of this Google Drive file.")
    if mime and not _is_video_mime_or_name(mime, name):
        raise GDriveError(f"This Google Drive file is not a supported video ({mime}). Supported formats: MP4, MOV, MKV, WebM.")

    vmeta = data.get("videoMediaMetadata") or {}
    dur_ms = float(vmeta.get("durationMillis") or 0.0)
    return {
        "id": data.get("id") or file_id,
        "title": name or f"Google Drive video ({file_id[:8]})",
        "uploader": "Google Drive",
        "duration": round(dur_ms / 1000.0, 2) if dur_ms > 0 else 0.0,
        "width": int(vmeta.get("width") or 0),
        "height": int(vmeta.get("height") or 0),
        "mime_type": mime or "video/mp4",
        "size": int(data.get("size") or 0),
        "md5": str(data.get("md5Checksum") or ""),
        "thumbnail": str(data.get("thumbnailLink") or ""),
        "is_live": False,
        "kind": "video",
        "auth_mode": "oauth",
    }


def _read_bounded(resp: httpx.Response, limit: int = 262144) -> str:
    buf = bytearray()
    for ch in resp.iter_bytes():
        need = limit - len(buf)
        if need <= 0:
            break
        buf.extend(ch[:need])
    return bytes(buf).decode("utf-8", errors="replace")


def _classify_html_page(html_text: str, status: int = 200, url_now: str = "") -> Optional[GDriveError]:
    low = (html_text or "").lower()
    u_low = (url_now or "").lower()
    if "accounts.google.com" in u_low or "servicelogin" in u_low or "accounts.google.com/servicelogin" in low or "<title>sign in" in low:
        return GDriveError(
            "This Google Drive video is private. Ask the owner to share it as 'Anyone with the link', "
            "or connect Google Drive in Settings -> Connected apps."
        )
    if "you need access" in low or "request access" in low or "access denied" in low:
        return GDriveError(
            "Access restricted on this Google Drive video. Ask the owner for viewer/download access, "
            "or connect Google Drive in Settings -> Connected apps."
        )
    if "quota exceeded" in low or "too many users have viewed or downloaded this file recently" in low:
        return GDriveError(
            "Google Drive download quota exceeded for this file right now. Try again later or make a copy in your own Google Drive."
        )
    if "only viewers cannot download" in low or "disabled downloading" in low or "cannot download this file" in low:
        return GDriveError("Downloading has been disabled by the owner of this Google Drive file.")
    if status == 404 or "sorry, the file you have requested does not exist" in low or "url was not found on this server" in low:
        return GDriveError("This Google Drive file was not found, was deleted, or its link is invalid.")
    if status == 429:
        return GDriveError("Google Drive rate limit reached. Wait a moment and try again.")
    if status in (401, 403):
        return GDriveError("This Google Drive file cannot be downloaded with your current permissions (HTTP %d)." % status)
    return None


def _extract_confirm_download_url(html_text: str, current_url: str, file_id: str, resource_key: str = "") -> Optional[str]:
    """Parse Drive's virus-scan/large-file confirmation HTML form or confirm token without scraping private creds."""
    # Case 1: Official download-form (drive.usercontent.google.com/download) with hidden inputs
    m_form = re.search(r'<form[^>]+id=["\']download-form["\'][^>]*action=["\']([^"\']+)["\'][^>]*>(.*?)</form>', html_text, re.I | re.S)
    if not m_form:
        m_form = re.search(r'<form[^>]+action=["\']([^"\']*usercontent\.google\.com/download[^"\']*|[^"\']*/uc[^"\']*)["\'][^>]*>(.*?)</form>', html_text, re.I | re.S)
    if m_form:
        action = _html.unescape(m_form.group(1)).strip()
        if action.startswith("/"):
            p = urlparse(current_url)
            action = f"{p.scheme}://{p.netloc}{action}"
        body = m_form.group(2)
        params = {}
        for tag in re.finditer(r"<input\b([^>]+)>", body, re.I):
            attrs = tag.group(1)
            nm = re.search(r'name=["\']([^"\']+)["\']', attrs, re.I)
            vl = re.search(r'value=["\']([^"\']*)["\']', attrs, re.I)
            if nm:
                params[nm.group(1)] = _html.unescape(vl.group(1)) if vl else ""
        if "id" not in params:
            params["id"] = file_id
        if "export" not in params:
            params["export"] = "download"
        if resource_key and "resourcekey" not in params:
            params["resourcekey"] = resource_key
        sep = "&" if "?" in action else "?"
        return action + sep + urlencode(params)

    # Case 2: confirm= token embedded in link or HTML
    m_href = re.search(r'href=["\']([^"\']*export=download[^"\']*confirm=[^"\']+)["\']', html_text, re.I)
    if m_href:
        href = _html.unescape(m_href.group(1))
        if href.startswith("/"):
            p = urlparse(current_url)
            href = f"{p.scheme}://{p.netloc}{href}"
        return href

    m_tok = re.search(r'name=["\']confirm["\']\s+value=["\']([^"\']+)["\']', html_text, re.I)
    if not m_tok:
        m_tok = re.search(r'confirm=([0-9A-Za-z_-]{2,80})', html_text)
    if m_tok:
        tok = m_tok.group(1)
        q = {"id": file_id, "export": "download", "confirm": tok}
        if resource_key:
            q["resourcekey"] = resource_key
        return f"{usercontent_base()}/download?{urlencode(q)}"

    return None


def _read_public_probe(file_id: str, resource_key: str, client: httpx.Client) -> dict:
    """Resolve direct binary download URL and metadata for a publicly shared Google Drive file."""
    q = {"export": "download", "id": file_id}
    if resource_key:
        q["resourcekey"] = resource_key
    probe_urls = [
        f"{public_base()}/uc?{urlencode(q)}",
        f"{usercontent_base()}/download?{urlencode({**q, 'confirm': 't'})}",
    ]

    last_err: Optional[GDriveError] = None
    for idx, candidate in enumerate(probe_urls):
        for hop in range(3):
            r = client.stream("GET", candidate, headers={"User-Agent": _USER_AGENT})
            with r as resp:
                url_now = str(resp.url)
                ctype = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                cdisp = resp.headers.get("Content-Disposition") or ""
                clen = resp.headers.get("Content-Length") or "0"
                accept_ranges = (resp.headers.get("Accept-Ranges") or "").lower()

                if resp.status_code in (401, 403, 404, 429):
                    raw_preview = _read_bounded(resp, 65536) if "html" in ctype or not ctype else ""
                    err = _classify_html_page(raw_preview, resp.status_code, url_now)
                    raise err or GDriveError(f"Google Drive returned HTTP {resp.status_code} for this link.")

                if resp.status_code >= 400:
                    raise GDriveError(f"Google Drive returned HTTP {resp.status_code}.")

                if ctype and "text/html" not in ctype and not ctype.startswith("text/"):
                    fname = _decode_filename(cdisp)
                    if not _is_video_mime_or_name(ctype, fname):
                        raise GDriveError(f"This Google Drive file is not a video ({ctype}). Supported: MP4, MOV, MKV, WebM.")
                    size_int = int(clen) if clen.isdigit() else 0
                    return {
                        "id": file_id,
                        "title": fname or f"Google Drive video ({file_id[:8]})",
                        "uploader": "Google Drive",
                        "duration": 0.0,
                        "width": 0,
                        "height": 0,
                        "mime_type": ctype or "video/mp4",
                        "size": size_int,
                        "md5": "",
                        "thumbnail": "",
                        "is_live": False,
                        "kind": "video",
                        "auth_mode": "public",
                        "direct_url": url_now,
                        "accept_ranges": "bytes" in accept_ranges,
                    }

                # HTML returned (preview/virus scan confirmation/restriction page)
                html_body = _read_bounded(resp, 262144)
                err = _classify_html_page(html_body, resp.status_code, url_now)
                if err:
                    # If first URL hit a restricted page only because no OAuth/confirm, remember and continue if there is another route
                    last_err = err
                    break
                next_url = _extract_confirm_download_url(html_body, url_now, file_id, resource_key)
                if next_url and next_url != candidate:
                    candidate = next_url
                    continue
                last_err = GDriveError(
                    "Google Drive returned a web page instead of a downloadable video file. "
                    "Verify the file is a shared video with download permission enabled."
                )
                break

    if last_err:
        raise last_err
    raise GDriveError("Could not resolve a downloadable video stream from that Google Drive link.")


def _view_og_meta(file_id: str, resource_key: str, client: httpx.Client) -> dict:
    """Best-effort og:title / og:image from /file/d/<id>/view when public binary header lacks filename."""
    try:
        u = f"{public_base()}/file/d/{file_id}/view"
        if resource_key:
            u += "?" + urlencode({"resourcekey": resource_key})
        r = client.get(u, headers={"User-Agent": _USER_AGENT}, timeout=10.0)
        if r.status_code >= 400:
            return {}
        txt = r.text[:150000]
        title = ""
        thumb = ""
        mt = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', txt, re.I)
        if not mt:
            mt = re.search(r'<title>([^<]+)</title>', txt, re.I)
        if mt:
            title = _html.unescape(mt.group(1)).strip()
            title = re.sub(r"\s*-\s*Google Drive\s*$", "", title, flags=re.I).strip()
        mi = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', txt, re.I)
        if mi:
            thumb = _html.unescape(mi.group(1)).strip()
        return {"title": title, "thumbnail": thumb}
    except Exception:
        return {}


def info(url: str) -> dict:
    """Validate Drive URL, check access/MIME/permissions, and return KLYP STUDIO media info dict."""
    parsed = parse_gdrive_url(url)
    if not parsed.get("is_gdrive"):
        raise GDriveError("Not a Google Drive link.")
    if parsed.get("kind") == "folder":
        raise GDriveError("That is a Google Drive folder link. Paste a direct link to a single video file.")
    if parsed.get("kind") == "google_doc":
        raise GDriveError("That is a Google Docs/Slides/Sheets link, not a video file.")
    file_id = parsed.get("file_id") or ""
    if not file_id:
        raise GDriveError("Could not find a Google Drive file ID in that link. Copy the file's Share link and try again.")
    resource_key = parsed.get("resource_key") or ""

    token = _get_oauth_token()
    with httpx.Client(timeout=20.0, follow_redirects=True) as client:
        if token:
            try:
                return _api_metadata(file_id, resource_key, token, client=client)
            except GDriveError as api_err:
                # If the user connected Google Drive OAuth cleanly, 403/404/quota from the API is authoritative —
                # unless it's a public file when token wasn't accepted for an unrelated scope/user issue.
                if "quota" in str(api_err).lower() or "disabled" in str(api_err).lower() or "not found" in str(api_err).lower() or "permission" in str(api_err).lower():
                    raise
                # For expired token error or fallback, raise directly if still public fails too
                try:
                    pub = _read_public_probe(file_id, resource_key, client)
                    return pub
                except Exception:
                    raise api_err
        pub = _read_public_probe(file_id, resource_key, client)
        if pub["title"].startswith("Google Drive video (") or not pub.get("thumbnail"):
            og = _view_og_meta(file_id, resource_key, client)
            if og.get("title") and pub["title"].startswith("Google Drive video ("):
                pub["title"] = og["title"]
            if og.get("thumbnail") and not pub.get("thumbnail"):
                pub["thumbnail"] = og["thumbnail"]
        return pub


def _api_download_longrunning_vids(file_id: str, resource_key: str, token: str, client: httpx.Client) -> Optional[str]:
    """Handle Google Vids long-running download operation if supported by the Drive API."""
    url = f"{api_base()}/files/{file_id}/download"
    params = {"mimeType": "video/mp4"}
    if resource_key:
        params["resourceKey"] = resource_key
    headers = {"Authorization": f"Bearer {token}", "User-Agent": _USER_AGENT, **_resource_headers(file_id, resource_key)}
    r = client.post(url, params=params, headers=headers, timeout=30.0)
    if r.status_code >= 400:
        raise _classify_api_error(r.status_code, r.text)
    op = r.json()
    op_name = str(op.get("name") or "")
    for _ in range(30):
        if op.get("done"):
            if op.get("error"):
                raise GDriveError(f"Google Vids export failed: {op['error'].get('message') or 'unknown error'}")
            dl = (op.get("response") or {}).get("downloadUri")
            if dl:
                return str(dl)
            break
        if not op_name:
            break
        time.sleep(1.5)
        pr = client.get(f"{api_base()}/{op_name}", headers=headers, timeout=20.0)
        if pr.status_code >= 400:
            break
        op = pr.json()
    return None


def download_video(
    url: str,
    job_dir: Path,
    on_progress: Optional[Callable[[float], None]] = None,
    on_status: Optional[Callable[[float, float, int, int], None]] = None,
    max_retries: int = 4,
    chunk_size: int = 524288,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Path:
    """Download a public or OAuth-authorized Google Drive video using streaming + Range resume, and verify it."""
    from . import load, media, performance

    parsed = parse_gdrive_url(url)
    if not parsed.get("is_gdrive") or parsed.get("kind") != "file" or not parsed.get("file_id"):
        if parsed.get("kind") == "folder":
            raise GDriveError("That is a Google Drive folder link. Open Folder Import Preview or paste a single video link.")
        raise GDriveError("Could not find a valid Google Drive file ID in that link.")

    file_id = parsed["file_id"]
    resource_key = parsed.get("resource_key") or ""
    job_dir = Path(job_dir)
    job_dir.mkdir(parents=True, exist_ok=True)

    token = _get_oauth_token()
    meta = info(url)
    expected_size = int(meta.get("size") or 0)
    expected_md5 = str(meta.get("md5") or "").strip().lower()
    mime = str(meta.get("mime_type") or "video/mp4")
    ext = _ext_for(mime, meta.get("title") or "")
    final_path = job_dir / f"source{ext}"
    part_path = job_dir / f"source{ext}.part"

    # Check disk space before starting a large download
    try:
        import shutil as _shutil
        free_bytes = _shutil.disk_usage(job_dir).free
        reserve_bytes = int(max(0.5, float(getattr(load, "MIN_FREE_DISK_GB", 2.0))) * 1_000_000_000)
        needed = max(expected_size, 50_000_000)
        if free_bytes < needed + (0 if expected_size > 0 and free_bytes > expected_size * 1.15 else reserve_bytes):
            if free_bytes < expected_size:
                raise GDriveError(
                    f"Insufficient disk space for {meta.get('title') or 'video'}: needs {expected_size / 1e9:.2f} GB, only {free_bytes / 1e9:.2f} GB free."
                )
    except GDriveError:
        raise
    except Exception:
        pass

    if mime == _GDRIVE_VIEWS_MIME:
        if not token:
            raise GDriveError("Google Vids files require Google Drive OAuth authorization to export and download.")
        with httpx.Client(timeout=30.0, follow_redirects=True) as vcli:
            vdl = _api_download_longrunning_vids(file_id, resource_key, token, vcli)
            if not vdl:
                raise GDriveError("Could not obtain downloadable stream for Google Vids file.")
            dl_url = vdl
            use_bearer = True
    elif meta.get("auth_mode") == "oauth" and token:
        dl_url = f"{api_base()}/files/{file_id}?alt=media&supportsAllDrives=true&acknowledgeAbuse=true"
        if resource_key:
            dl_url += "&" + urlencode({"resourceKey": resource_key})
        use_bearer = True
    else:
        dl_url = meta.get("direct_url") or f"{usercontent_base()}/download?{urlencode({'id': file_id, 'export': 'download', 'confirm': 't'})}"
        use_bearer = False

    # If a complete matching file is already sitting in final_path, validate and return immediately
    if final_path.is_file() and expected_size > 0 and final_path.stat().st_size == expected_size:
        return media._verify_video(final_path)

    with httpx.Client(timeout=httpx.Timeout(connect=20.0, read=60.0, write=20.0, pool=20.0), follow_redirects=True) as client:
        attempt = 0
        while True:
            if cancel_check and cancel_check():
                part_path.unlink(missing_ok=True)
                raise GDriveError("Download cancelled.")
            attempt += 1
            existing = part_path.stat().st_size if part_path.is_file() else 0
            headers = {"User-Agent": _USER_AGENT, **_resource_headers(file_id, resource_key)}
            if use_bearer:
                tok_now = _get_oauth_token() or token
                if tok_now:
                    headers["Authorization"] = f"Bearer {tok_now}"
            if existing > 0 and (expected_size <= 0 or existing < expected_size):
                headers["Range"] = f"bytes={existing}-"

            try:
                t_start = time.monotonic()
                t_last_ui = t_start
                bytes_this_attempt = 0
                with client.stream("GET", dl_url, headers=headers) as resp:
                    if resp.status_code == 401 and use_bearer and attempt < max_retries:
                        refreshed = _force_refresh_oauth_token()
                        if refreshed:
                            token = refreshed
                            continue

                    if resp.status_code in (429, 500, 502, 503, 504) and attempt < max_retries:
                        time.sleep(min(8.0, 1.5 * (2 ** (attempt - 1))))
                        continue

                    if resp.status_code >= 400:
                        if use_bearer:
                            err_txt = _read_bounded(resp, 65536)
                            raise _classify_api_error(resp.status_code, err_txt)
                        html_txt = _read_bounded(resp, 65536)
                        raise _classify_html_page(html_txt, resp.status_code, str(resp.url)) or GDriveError(
                            f"Google Drive download failed (HTTP {resp.status_code})."
                        )

                    ctype = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                    if "text/html" in ctype or ctype.startswith("text/"):
                        html_txt = _read_bounded(resp, 262144)
                        err = _classify_html_page(html_txt, resp.status_code, str(resp.url))
                        if err:
                            raise err
                        if not use_bearer:
                            nxt = _extract_confirm_download_url(html_txt, str(resp.url), file_id, resource_key)
                            if nxt and nxt != dl_url and attempt < max_retries:
                                dl_url = nxt
                                continue
                        raise GDriveError("Google Drive returned a webpage instead of the video binary.")

                    # Determine open mode ('ab' if server honored 206 Partial Content, else 'wb')
                    is_partial = resp.status_code == 206 and existing > 0
                    if is_partial:
                        cr = resp.headers.get("Content-Range") or ""
                        m_cr = re.search(r"/(\d+)$", cr)
                        if m_cr:
                            expected_size = int(m_cr.group(1))
                        open_mode = "ab"
                        dl_so_far = existing
                    else:
                        if part_path.is_file() and existing > 0:
                            existing = 0
                        open_mode = "wb"
                        dl_so_far = 0
                        cl = resp.headers.get("Content-Length") or ""
                        if cl.isdigit() and int(cl) > 0:
                            expected_size = int(cl)

                    first_chunk = True
                    with part_path.open(open_mode) as fh:
                        for chunk in resp.iter_bytes(chunk_size=chunk_size):
                            if cancel_check and cancel_check():
                                fh.close()
                                part_path.unlink(missing_ok=True)
                                raise GDriveError("Download cancelled.")
                            if not chunk:
                                continue
                            if first_chunk and not is_partial:
                                first_chunk = False
                                head_low = chunk[:256].lstrip().lower()
                                if head_low.startswith(b"<!doctype html") or head_low.startswith(b"<html"):
                                    raise GDriveError("Google Drive returned an HTML error page instead of a video stream.")
                            fh.write(chunk)
                            dl_so_far += len(chunk)
                            bytes_this_attempt += len(chunk)
                            now_m = time.monotonic()
                            if now_m - t_last_ui >= 0.2 or (expected_size > 0 and dl_so_far >= expected_size):
                                elapsed = max(0.001, now_m - t_start)
                                spd = float(bytes_this_attempt) / elapsed
                                performance.set_network_speed(spd)
                                frac = (dl_so_far / expected_size) if expected_size > 0 else 0.0
                                if on_progress and expected_size > 0:
                                    on_progress(min(1.0, frac))
                                if on_status:
                                    on_status(min(1.0, frac), spd, dl_so_far, expected_size)
                                t_last_ui = now_m
                break
            except GDriveError:
                raise
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                if attempt >= max_retries:
                    raise GDriveError(
                        f"Google Drive download was interrupted after {max_retries} attempts: {exc}"
                    ) from exc
                time.sleep(min(8.0, 1.5 * (2 ** (attempt - 1))))

    if not part_path.is_file() or part_path.stat().st_size < 1024:
        part_path.unlink(missing_ok=True)
        raise GDriveError("Downloaded Google Drive file is empty or incomplete.")

    actual_size = part_path.stat().st_size
    if expected_size > 0 and actual_size != expected_size:
        raise GDriveError(
            f"Downloaded file size mismatch ({actual_size} of {expected_size} bytes received). Please retry."
        )

    if expected_md5:
        h = hashlib.md5()
        with part_path.open("rb") as fh:
            for blk in iter(lambda: fh.read(1048576), b""):
                h.update(blk)
        if h.hexdigest().lower() != expected_md5:
            part_path.unlink(missing_ok=True)
            raise GDriveError("Google Drive file integrity check (MD5) failed. Please retry the download.")

    if final_path.exists():
        final_path.unlink(missing_ok=True)
    part_path.replace(final_path)

    if on_progress:
        on_progress(1.0)
    if on_status:
        on_status(1.0, 0.0, actual_size, actual_size)

    try:
        return media._verify_video(final_path)
    except Exception as e:
        final_path.unlink(missing_ok=True)
        raise GDriveError(f"Downloaded Google Drive file is not a valid playable video: {e}") from e


def _api_list_folder_page(folder_id: str, resource_key: str, token: str, page_token: str, client: httpx.Client) -> dict:
    url = f"{api_base()}/files"
    params = {
        "q": f"'{folder_id}' in parents and trashed = false",
        "fields": "nextPageToken,files(id,name,mimeType,size,modifiedTime,md5Checksum,resourceKey,capabilities(canDownload),thumbnailLink,videoMediaMetadata,shortcutDetails)",
        "pageSize": 1000,
        "supportsAllDrives": "true",
        "includeItemsFromAllDrives": "true",
    }
    if page_token:
        params["pageToken"] = page_token
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": _USER_AGENT,
        **_resource_headers(folder_id, resource_key),
    }
    r = client.get(url, params=params, headers=headers, timeout=25.0)
    if r.status_code == 401:
        fresh = _force_refresh_oauth_token()
        if fresh and fresh != token:
            headers["Authorization"] = f"Bearer {fresh}"
            r = client.get(url, params=params, headers=headers, timeout=25.0)
    if r.status_code >= 400:
        raise _classify_api_error(r.status_code, r.text)
    return r.json()


def _public_list_folder_entries(folder_id: str, resource_key: str, client: httpx.Client) -> tuple[str, list[dict]]:
    """Parse entries from Drive's public embedded folder listing when user is not OAuth-connected."""
    q = {"id": folder_id}
    if resource_key:
        q["resourcekey"] = resource_key
    url = f"{public_base()}/embeddedfolderview?{urlencode(q)}"
    r = client.get(url, headers={"User-Agent": _USER_AGENT}, timeout=20.0)
    url_now = str(r.url)
    html_txt = r.text
    err = _classify_html_page(html_txt, r.status_code, url_now)
    if err:
        raise GDriveError(
            "This Google Drive folder is private or restricted. Connect Google Drive in Settings -> Connected apps, "
            "or change folder sharing to 'Anyone with the link'."
        )
    if r.status_code == 404:
        raise GDriveError("This Google Drive folder was not found or was deleted.")
    if r.status_code >= 400:
        raise GDriveError(f"Google Drive folder request failed (HTTP {r.status_code}).")

    fname = f"Google Drive Folder ({folder_id[:8]})"
    mt = re.search(r"<title>([^<]+)</title>", html_txt, re.I)
    if mt:
        cand = _html.unescape(mt.group(1)).strip()
        cand = re.sub(r"\s*-\s*Google Drive\s*$", "", cand, flags=re.I).strip()
        if cand:
            fname = cand

    entries: list[dict] = []
    seen_ids: set[str] = set()
    entry_matches = list(re.finditer(r'id=["\']entry-([A-Za-z0-9_-]{8,120})["\'][^>]*>', html_txt, re.I))
    for idx_m, m in enumerate(entry_matches):
        eid = m.group(1)
        end_pos = entry_matches[idx_m + 1].start() if idx_m + 1 < len(entry_matches) else len(html_txt)
        blk = html_txt[m.end():end_pos]
        if eid in seen_ids:
            continue
        seen_ids.add(eid)
        title_m = re.search(r'class=["\']flip-entry-title["\'][^>]*>([^<]+)<', blk, re.I)
        ename = _html.unescape(title_m.group(1)).strip() if title_m else eid
        is_dir = "/folders/" in blk
        mime = _GDRIVE_FOLDER_MIME if is_dir else ""
        if not is_dir and Path(ename).suffix.lower() in VIDEO_EXTS:
            mime = "video/mp4"
            for mk, ext in _MIME_TO_EXT.items():
                if ext == Path(ename).suffix.lower() and mk.startswith("video/"):
                    mime = mk
                    break
        entries.append({
            "id": eid,
            "name": ename,
            "mimeType": mime or "application/octet-stream",
            "size": 0,
            "modifiedTime": "",
            "resourceKey": resource_key,
            "capabilities": {"canDownload": True},
        })
    if not entries:
        for m in re.finditer(r'href=["\'][^"\']*(/folders/|/file/d/)([A-Za-z0-9_-]{10,120})[^"\']*["\'][^>]*>([^<]*)<', html_txt, re.I):
            kind_p, eid, label = m.group(1).lower(), m.group(2), _html.unescape(m.group(3)).strip()
            if eid == folder_id or eid in seen_ids:
                continue
            seen_ids.add(eid)
            is_dir = "/folders/" in kind_p
            entries.append({
                "id": eid,
                "name": label or eid,
                "mimeType": _GDRIVE_FOLDER_MIME if is_dir else ("video/mp4" if Path(label).suffix.lower() in VIDEO_EXTS else "application/octet-stream"),
                "size": 0,
                "modifiedTime": "",
                "resourceKey": resource_key,
                "capabilities": {"canDownload": True},
            })
    return fname, entries


def list_folder(
    url: str,
    recursive: bool = True,
    uid: str = "u_local",
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict:
    """Inspect a Google Drive folder (with optional recursive subfolders & full pagination) and build an import preview."""
    from . import load, sources

    parsed = parse_gdrive_url(url)
    if not parsed.get("is_gdrive") or not parsed.get("file_id"):
        raise GDriveError("Invalid Google Drive folder link. Paste a valid Google Drive /folders/<ID> URL.")
    if parsed.get("kind") != "folder":
        raise GDriveError("That link points to a single file rather than a Google Drive folder.")

    root_id = parsed["file_id"]
    root_rk = parsed.get("resource_key") or ""
    token = _get_oauth_token()

    visited_folders: set[str] = set()
    seen_file_ids: set[str] = set()
    folders_scanned = 0
    total_discovered = 0
    ignored_count = 0
    duplicate_count = 0
    restricted_count = 0
    already_imported_count = 0
    modified_count = 0
    total_download_bytes = 0
    ignored_breakdown: dict[str, int] = {}
    videos: list[dict] = []
    root_name = f"Google Drive Folder ({root_id[:8]})"

    with httpx.Client(timeout=25.0, follow_redirects=True) as client:
        if token:
            try:
                rmeta = client.get(
                    f"{api_base()}/files/{root_id}",
                    params={"fields": "id,name,mimeType,resourceKey", "supportsAllDrives": "true"},
                    headers={"Authorization": f"Bearer {token}", "User-Agent": _USER_AGENT, **_resource_headers(root_id, root_rk)},
                )
                if rmeta.status_code == 401:
                    fresh = _force_refresh_oauth_token()
                    if fresh:
                        token = fresh
                        rmeta = client.get(
                            f"{api_base()}/files/{root_id}",
                            params={"fields": "id,name,mimeType,resourceKey", "supportsAllDrives": "true"},
                            headers={"Authorization": f"Bearer {token}", "User-Agent": _USER_AGENT, **_resource_headers(root_id, root_rk)},
                        )
                if rmeta.status_code >= 400:
                    raise _classify_api_error(rmeta.status_code, rmeta.text)
                rj = rmeta.json()
                if rj.get("mimeType") and rj.get("mimeType") != _GDRIVE_FOLDER_MIME:
                    raise GDriveError("That Google Drive ID does not belong to a folder.")
                root_name = str(rj.get("name") or root_name)
                if rj.get("resourceKey") and not root_rk:
                    root_rk = str(rj["resourceKey"])
            except GDriveError:
                raise
            except Exception as e:
                raise GDriveError(f"Could not inspect Google Drive folder: {e}") from e

        queue: list[tuple[str, str, str]] = [(root_id, root_rk, "")]
        while queue:
            if cancel_check and cancel_check():
                raise GDriveError("Folder scan cancelled.")
            cur_id, cur_rk, cur_path = queue.pop(0)
            if cur_id in visited_folders:
                continue
            visited_folders.add(cur_id)
            folders_scanned += 1

            raw_items: list[dict] = []
            if token:
                pt = ""
                while True:
                    page = _api_list_folder_page(cur_id, cur_rk, token, pt, client)
                    raw_items.extend(page.get("files") or [])
                    pt = str(page.get("nextPageToken") or "")
                    if not pt:
                        break
            else:
                pub_name, pub_entries = _public_list_folder_entries(cur_id, cur_rk, client)
                if cur_id == root_id and pub_name:
                    root_name = pub_name
                raw_items.extend(pub_entries)

            for item in raw_items:
                fid = str(item.get("id") or "")
                fname = str(item.get("name") or fid)
                mime = str(item.get("mimeType") or "")
                rk = str(item.get("resourceKey") or cur_rk or "")

                # Safely dereference shortcuts
                if mime == _GDRIVE_SHORTCUT_MIME:
                    sd = item.get("shortcutDetails") or {}
                    t_id = str(sd.get("targetId") or "")
                    t_mime = str(sd.get("targetMimeType") or "")
                    t_rk = str(sd.get("targetResourceKey") or rk or "")
                    if not t_id:
                        continue
                    fid, mime, rk = t_id, t_mime, t_rk

                if mime == _GDRIVE_FOLDER_MIME:
                    if recursive and fid and fid not in visited_folders:
                        sub_path = f"{cur_path}/{fname}" if cur_path else fname
                        queue.append((fid, rk, sub_path))
                    continue

                total_discovered += 1

                # Strict video classification
                if not _is_video_mime_or_name(mime, fname):
                    ignored_count += 1
                    cat = _non_video_category(mime, fname)
                    ignored_breakdown[cat] = ignored_breakdown.get(cat, 0) + 1
                    continue

                if fid in seen_file_ids:
                    duplicate_count += 1
                    continue
                seen_file_ids.add(fid)

                caps = item.get("capabilities") or {}
                can_dl = caps.get("canDownload", True) is not False
                if not can_dl:
                    restricted_count += 1
                    continue

                size_b = int(item.get("size") or 0)
                mod_t = str(item.get("modifiedTime") or "")
                canon_file_url = f"https://drive.google.com/file/d/{fid}/view" + (f"?resourcekey={rk}" if rk else "")

                # Check existing KLYP STUDIO Source Library by drive_file_id OR canonical URL
                existing = sources.find_by_drive_or_url(uid, fid, canon_file_url)
                file_ready = bool(existing and existing.get("local_file_path") and Path(existing["local_file_path"]).is_file())
                words_ready = bool(existing and existing.get("words_path") and Path(existing["words_path"]).is_file())
                is_modified = False
                if existing:
                    ex_mod = str(existing.get("drive_modified_at") or "")
                    ex_size = int(existing.get("file_size_bytes") or 0)
                    if (mod_t and ex_mod and mod_t != ex_mod) or (size_b > 0 and ex_size > 0 and size_b != ex_size):
                        is_modified = True

                if existing and not is_modified and file_ready:
                    import_state = "already_imported"
                    action = "more_clips"
                    already_imported_count += 1
                elif existing and is_modified:
                    import_state = "modified"
                    action = "import"
                    modified_count += 1
                    total_download_bytes += size_b
                else:
                    import_state = "new"
                    action = "import"
                    total_download_bytes += size_b

                vmeta = item.get("videoMediaMetadata") or {}
                dur_sec = round(float(vmeta.get("durationMillis") or 0.0) / 1000.0, 2)
                videos.append({
                    "file_id": fid,
                    "resource_key": rk,
                    "name": fname,
                    "mime_type": mime or "video/mp4",
                    "size_bytes": size_b,
                    "modified_time": mod_t,
                    "duration": dur_sec,
                    "thumbnail_url": str(item.get("thumbnailLink") or ""),
                    "folder_path": cur_path or root_name,
                    "canonical_url": canon_file_url,
                    "import_state": import_state,
                    "action": action,
                    "source_id": existing["id"] if existing else "",
                    "file_ready": file_ready,
                    "transcript_ready": words_ready,
                })

    try:
        import shutil as _shutil
        free_disk_bytes = int(_shutil.disk_usage(config.DATA_DIR).free)
    except Exception:
        free_disk_bytes = 0
    reserve_bytes = int(float(getattr(load, "MIN_FREE_DISK_GB", 2.0)) * 1_000_000_000)
    insufficient_disk = bool(free_disk_bytes and total_download_bytes > 0 and free_disk_bytes < (total_download_bytes + reserve_bytes))

    return {
        "ok": True,
        "folder_id": root_id,
        "folder_name": root_name,
        "folder_url": normalize_url(url),
        "auth_connected": bool(token),
        "recursive": bool(recursive),
        "folders_scanned": folders_scanned,
        "total_discovered": total_discovered,
        "eligible_count": len(videos),
        "ignored_count": ignored_count,
        "ignored_breakdown": ignored_breakdown,
        "duplicate_count": duplicate_count,
        "restricted_count": restricted_count,
        "already_imported_count": already_imported_count,
        "modified_count": modified_count,
        "total_download_bytes": total_download_bytes,
        "free_disk_bytes": free_disk_bytes,
        "insufficient_disk": insufficient_disk,
        "videos": videos,
    }
