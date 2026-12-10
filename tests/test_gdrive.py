"""End-to-end tests for Google Drive video URL support: parsing, OAuth, streaming/Range resume, errors, bulk, reuse, and clip rendering."""
from __future__ import annotations

import hashlib
import http.server
import json
import os
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

_TMP = tempfile.mkdtemp(prefix="pullr_gdrive_test_")
os.environ["PEAKCUT_DATA"] = _TMP
os.environ["PULLR_DATA"] = _TMP
os.environ["PEAKCUT_ACCOUNTS"] = "1"
os.environ["PEAKCUT_PUBLIC_URL"] = "http://127.0.0.1:8000"
os.environ["PEAKCUT_VERIFY_EMAIL"] = "0"
os.environ["GOOGLE_CLIENT_ID"] = ""
os.environ["GOOGLE_CLIENT_SECRET"] = ""
os.environ["GOOGLE_CLIENT_FILE"] = ""

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from studio import accounts, auth, bulk, config, ctx, db, gdrive, jobs, media, render, server, sources  # noqa: E402


def _make_1080p_mp4(out_path: Path, duration_sec: float = 8.0) -> Path:
    """Create a real valid 1080p MP4 with motion + audio tone for realistic streaming/Range/render tests."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc2=size=1920x1080:rate=30:duration={duration_sec}",
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={duration_sec}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-b:v", "4500k",
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart",
        str(out_path),
    ]
    subprocess.run(cmd, check=True)
    return out_path


class _MockDriveState:
    video_bytes: bytes = b""
    video_md5: str = ""
    drop_once_ids: set[str] = set()
    issued_token: str = "gd_tok_initial_1"
    refreshed_token: str = "gd_tok_refreshed_2"
    expired_once: bool = False


class _ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def _make_handler(state: _MockDriveState, server_url_fn):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send_json(self, code: int, obj: dict):
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, code: int, html_str: str):
            raw = html_str.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(ln).decode("utf-8", errors="replace")
            if self.path == "/token":
                form = parse_qs(body)
                gt = (form.get("grant_type") or [""])[0]
                if gt == "authorization_code":
                    self._send_json(200, {
                        "access_token": state.issued_token,
                        "refresh_token": "gd_refresh_xyz",
                        "expires_in": 3600,
                    })
                    return
                if gt == "refresh_token":
                    self._send_json(200, {
                        "access_token": state.refreshed_token,
                        "expires_in": 3600,
                    })
                    return
            self._send_json(400, {"error": "unsupported_post"})

        def do_GET(self):
            p = urlparse(self.path)
            qs = parse_qs(p.query)
            base = server_url_fn()

            # Public confirm HTML flow
            if p.path == "/uc":
                fid = (qs.get("id") or [""])[0]
                if fid in ("PUBLIC_VIDEO_ID_12345", "JOB_E2E_VIDEO_ID_12345"):
                    html = (
                        f'<html><body><form id="download-form" action="{base}/download" method="get">'
                        f'<input type="hidden" name="id" value="{fid}">'
                        '<input type="hidden" name="export" value="download">'
                        '<input type="hidden" name="confirm" value="t_confirm_999">'
                        '</form></body></html>'
                    )
                    self._send_html(200, html)
                    return
                if fid == "PRIVATE_VIDEO_ID_12345":
                    self._send_html(403, "<html><body>You need access. Request access from the owner.</body></html>")
                    return
                if fid == "RESUMABLE_VIDEO_ID_123":
                    self.send_response(302)
                    self.send_header("Location", f"{base}/download?id={fid}&export=download&confirm=t")
                    self.end_headers()
                    return
                if fid == "NONVIDEO_PDF_ID_1234":
                    raw = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/pdf")
                    self.send_header("Content-Disposition", 'attachment; filename="report.pdf"')
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                if fid == "CORRUPT_VIDEO_ID_123":
                    raw = b"NOT_ACTUALLY_AN_MP4_STREAM_" * 200
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Content-Disposition", 'attachment; filename="broken.mp4"')
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                self._send_html(404, "<html><body>Sorry, the file you have requested does not exist.</body></html>")
                return

            if p.path == "/download":
                fid = (qs.get("id") or [""])[0]
                conf = (qs.get("confirm") or [""])[0]
                if fid in ("PUBLIC_VIDEO_ID_12345", "RESUMABLE_VIDEO_ID_123", "JOB_E2E_VIDEO_ID_12345") and conf:
                    self._serve_video_stream(fid)
                    return
                self._send_html(403, "<html><body>Access denied.</body></html>")
                return

            if p.path == "/drive/v3/about":
                auth_h = self.headers.get("Authorization") or ""
                if state.issued_token in auth_h or state.refreshed_token in auth_h:
                    self._send_json(200, {
                        "user": {
                            "displayName": "Test Creator",
                            "emailAddress": "creator@example.com",
                            "photoLink": "",
                        }
                    })
                else:
                    self._send_json(401, {"error": {"message": "Invalid Credentials"}})
                return

            m_file = re.fullmatch(r"/drive/v3/files/([^/]+)", p.path)
            if m_file:
                fid = m_file.group(1)
                auth_h = self.headers.get("Authorization") or ""
                if not (state.issued_token in auth_h or state.refreshed_token in auth_h):
                    self._send_json(401, {"error": {"message": "Invalid Credentials"}})
                    return
                if state.expired_once and state.issued_token in auth_h:
                    state.expired_once = False
                    self._send_json(401, {"error": {"message": "Token expired"}})
                    return

                if fid == "QUOTA_FILE_ID_123456":
                    self._send_json(403, {"error": {"message": "Quota exceeded", "errors": [{"reason": "downloadQuotaExceeded"}]}})
                    return
                if fid == "NODOWNLOAD_FILE_ID_12":
                    self._send_json(200, {
                        "id": fid, "name": "locked.mp4", "mimeType": "video/mp4",
                        "size": str(len(state.video_bytes)), "capabilities": {"canDownload": False},
                    })
                    return
                if fid == "PRIVATE_VIDEO_ID_12345":
                    # Validate resource key header if provided
                    rk_hdr = self.headers.get("X-Goog-Drive-Resource-Keys") or ""
                    if (qs.get("alt") or [""])[0] == "media":
                        self._serve_video_stream(fid)
                        return
                    self._send_json(200, {
                        "id": fid,
                        "name": f"private_{'with_rk' if 'rk_' in rk_hdr else 'std'}.mp4",
                        "mimeType": "video/mp4",
                        "size": str(len(state.video_bytes)),
                        "md5Checksum": state.video_md5,
                        "capabilities": {"canDownload": True},
                        "videoMediaMetadata": {"durationMillis": "8000", "width": 1920, "height": 1080},
                    })
                    return
                self._send_json(404, {"error": {"message": "File not found", "errors": [{"reason": "notFound"}]}})
                return

            self._send_html(404, "<html><body>Not found</body></html>")

        def _serve_video_stream(self, fid: str):
            data = state.video_bytes
            total = len(data)
            rng = self.headers.get("Range") or ""
            start = 0
            if rng.startswith("bytes="):
                m_r = re.match(r"bytes=(\d+)-", rng)
                if m_r:
                    start = int(m_r.group(1))
            if start > 0 and start < total:
                chunk = data[start:]
                self.send_response(206)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Disposition", 'attachment; filename="sample_1080p.mp4"')
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{total - 1}/{total}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
                return

            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Disposition", 'attachment; filename="sample_1080p.mp4"')
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(total))
            self.end_headers()
            if fid in state.drop_once_ids:
                state.drop_once_ids.remove(fid)
                cutoff = min(total // 2, 262144)
                self.wfile.write(data[:cutoff])
                self.wfile.flush()
                # Close socket abruptly so client gets IncompleteRead/TransportError and resumes via Range
                return
            self.wfile.write(data)

    return Handler


class TestGoogleDriveSupport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()
        cls.fixture_mp4 = Path(_TMP) / "fixture_1080p.mp4"
        _make_1080p_mp4(cls.fixture_mp4, duration_sec=8.0)
        raw = cls.fixture_mp4.read_bytes()

        cls.state = _MockDriveState()
        cls.state.video_bytes = raw
        cls.state.video_md5 = hashlib.md5(raw).hexdigest()
        cls.state.drop_once_ids = {"RESUMABLE_VIDEO_ID_123"}

        cls.httpd = _ThreadedHTTPServer(("127.0.0.1", 0), _make_handler(cls.state, lambda: cls.base_url))
        port = cls.httpd.server_address[1]
        cls.base_url = f"http://127.0.0.1:{port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

        os.environ["PEAKCUT_GDRIVE_API_BASE"] = cls.base_url + "/drive/v3"
        os.environ["PEAKCUT_GDRIVE_PUBLIC_BASE"] = cls.base_url
        os.environ["PEAKCUT_GDRIVE_USERCONTENT_BASE"] = cls.base_url
        os.environ["PEAKCUT_GOOGLE_OAUTH_TOKEN_URL"] = cls.base_url + "/token"

        u, _ = auth._create("owner@example.com", "owner", password_hash="x")
        with db.engine.begin() as c:
            c.execute(db.users.update().where(db.users.c.id == u.id).values(is_admin=True))
        cls.uid = u.id
        cls.client = TestClient(server.app, base_url="http://127.0.0.1:8000", follow_redirects=False)
        cls.client.cookies.set(auth.COOKIE, auth.start_session(u.id))
        ctx._uid.set(cls.uid)

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def test_01_url_parsing_and_normalization(self):
        fid = "1AbCdEfGhIjKlMnOpQrStUvWxYz987654"
        variants = [
            f"https://drive.google.com/file/d/{fid}/view?usp=sharing",
            f"https://drive.google.com/u/0/file/d/{fid}/preview",
            f"https://drive.google.com/open?id={fid}",
            f"https://drive.google.com/uc?id={fid}&export=download",
            f"https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t",
        ]
        canon = f"https://drive.google.com/file/d/{fid}/view"
        for v in variants:
            self.assertTrue(gdrive.is_gdrive(v))
            self.assertTrue(gdrive.has_file_id(v))
            self.assertEqual(sources.normalize_url(v), canon)
            self.assertEqual(sources.detect_platform(v), "gdrive")
            self.assertTrue(media.site_allowed(v, allow_gdrive=True))
            self.assertFalse(media.site_allowed(v, allow_gdrive=False))

        rk_url = f"https://drive.google.com/file/d/{fid}/view?usp=sharing&resourcekey=0-MySecretKey12"
        self.assertEqual(sources.normalize_url(rk_url), f"{canon}?resourcekey=0-MySecretKey12")

        folder = "https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUvWxYz987654"
        self.assertEqual(gdrive.parse_gdrive_url(folder)["kind"], "folder")
        self.assertFalse(gdrive.has_file_id(folder))

    def test_02_public_download_confirm_html_and_clip_render(self):
        dl_dir = Path(_TMP) / "job_public"
        url = "https://drive.google.com/file/d/PUBLIC_VIDEO_ID_12345/view?usp=sharing"
        progress_seen = []
        out_vid = gdrive.download_video(url, dl_dir, on_progress=progress_seen.append)
        self.assertTrue(out_vid.is_file())
        self.assertEqual(out_vid.stat().st_size, len(self.state.video_bytes))
        self.assertGreaterEqual(progress_seen[-1], 1.0)
        info = media.probe(out_vid)
        self.assertEqual(info["width"], 1920)
        self.assertEqual(info["height"], 1080)

        # Render an actual clip from the downloaded Google Drive video with word-by-word captions
        clip_dir = dl_dir / "clips"
        clip_dir.mkdir(parents=True, exist_ok=True)
        words = [{"w": "Drive", "s": 1.0, "e": 1.8}, {"w": "video", "s": 1.9, "e": 2.6}, {"w": "works", "s": 2.7, "e": 3.5}]
        res_clip = render.render_clip(
            out_vid,
            clip_dir,
            "clip01",
            {"id": "clip01", "start": 0.5, "end": 4.5, "style": "bounce", "layout": "blur", "captions": True},
            words,
            info["width"],
            info["height"],
        )
        clip_out = clip_dir / res_clip["file"]
        self.assertTrue(clip_out.is_file())
        cmeta = media.probe(clip_out)
        self.assertAlmostEqual(cmeta["duration"], 4.0, delta=0.5)

    def test_03_resumable_chunked_download_with_range_recovery(self):
        dl_dir = Path(_TMP) / "job_resume"
        url = "https://drive.google.com/open?id=RESUMABLE_VIDEO_ID_123"
        out_vid = gdrive.download_video(url, dl_dir, chunk_size=65536)
        self.assertTrue(out_vid.is_file())
        self.assertEqual(out_vid.stat().st_size, len(self.state.video_bytes))
        self.assertFalse((dl_dir / "source.mp4.part").exists())

    def test_04_errors_private_quota_disabled_404_nonvideo_corrupt(self):
        with self.assertRaises(gdrive.GDriveError) as e_priv:
            gdrive.info("https://drive.google.com/file/d/PRIVATE_VIDEO_ID_12345/view")
        self.assertIn("restricted", str(e_priv.exception).lower())

        with self.assertRaises(gdrive.GDriveError) as e_missing:
            gdrive.info("https://drive.google.com/file/d/DOES_NOT_EXIST_12345/view")
        self.assertIn("not found", str(e_missing.exception).lower())

        with self.assertRaises(gdrive.GDriveError) as e_pdf:
            gdrive.info("https://drive.google.com/file/d/NONVIDEO_PDF_ID_1234/view")
        self.assertIn("not a video", str(e_pdf.exception).lower())

        with self.assertRaises(gdrive.GDriveError) as e_corr:
            gdrive.download_video("https://drive.google.com/file/d/CORRUPT_VIDEO_ID_123/view", Path(_TMP) / "job_corr")
        self.assertIn("valid playable video", str(e_corr.exception).lower())

    def test_05_oauth_private_video_and_token_refresh(self):
        # Configure Google OAuth app via /api/apps (no secrets returned publicly)
        r = self.client.put(
            "/api/apps",
            json={"platform": "gdrive", "client_id": "gd-client-123.apps", "client_secret": "gd-secret-999"},
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertTrue(self.client.get("/api/status").json()["gdrive_connect"])

        r_start = self.client.get("/oauth/gdrive/start")
        self.assertEqual(r_start.status_code, 303)
        q_start = parse_qs(urlparse(r_start.headers["location"]).query)
        self.assertIn("drive.readonly", q_start["scope"][0])
        state_tok = q_start["state"][0]

        r_cb = self.client.get(f"/oauth/gdrive/callback?code=auth_code_1&state={state_tok}")
        self.assertEqual(r_cb.status_code, 303)
        self.assertIn("connected=gdrive", r_cb.headers["location"])

        st = self.client.get("/api/gdrive/status").json()
        self.assertTrue(st["connected"])
        self.assertEqual(st["accounts"][0]["detail"], "creator@example.com")
        self.assertNotIn("gd_tok", json.dumps(st))
        self.assertNotIn("gd_refresh", json.dumps(st))

        # Force one 401 expiry to verify automatic refresh_token rotation + Bearer + resourcekey download
        self.state.expired_once = True
        priv_url = "https://drive.google.com/file/d/PRIVATE_VIDEO_ID_12345/view?resourcekey=rk_test_77"
        dl_dir = Path(_TMP) / "job_private"
        out_vid = gdrive.download_video(priv_url, dl_dir)
        self.assertTrue(out_vid.is_file())
        self.assertEqual(hashlib.md5(out_vid.read_bytes()).hexdigest(), self.state.video_md5)

        # Quota & canDownload=False via OAuth Drive API
        with self.assertRaises(gdrive.GDriveError) as e_q:
            gdrive.info("https://drive.google.com/file/d/QUOTA_FILE_ID_123456/view")
        self.assertIn("quota", str(e_q.exception).lower())

        with self.assertRaises(gdrive.GDriveError) as e_dl:
            gdrive.info("https://drive.google.com/file/d/NODOWNLOAD_FILE_ID_12/view")
        self.assertIn("disabled", str(e_dl.exception).lower())

        # Clean up OAuth account before test_06
        accounts.remove(st["accounts"][0]["id"])
        self.assertFalse(self.client.get("/api/gdrive/status").json()["connected"])

    def test_06_bulk_import_duplicate_detection_and_source_reuse(self):
        # Seed PUBLIC_VIDEO_ID_12345 from test_02 in Source Library + words.json
        vid_path = Path(_TMP) / "job_public" / "source.mp4"
        words_path = Path(_TMP) / "job_public" / "words.json"
        words_path.write_text(json.dumps([{"w": "Drive", "s": 1.0, "e": 2.0}]), encoding="utf-8")
        src_rec = sources.upsert_source(
            self.uid,
            "https://drive.google.com/open?id=PUBLIC_VIDEO_ID_12345",
            title="Public Drive Fixture",
            local_file_path=str(vid_path),
            duration=8.0,
            words_path=str(words_path),
        )
        self.assertEqual(src_rec["platform"], "gdrive")

        raw = "\n".join([
            "https://drive.google.com/file/d/NEW_DRIVE_ID_111111/view?usp=sharing",
            "https://drive.google.com/open?id=NEW_DRIVE_ID_111111",  # duplicate!
            "https://drive.google.com/file/d/PUBLIC_VIDEO_ID_12345/view",  # already imported!
            "https://drive.google.com/drive/folders/FOLDER_ID_111111111",  # invalid folder!
        ])
        val = bulk.validate_links(self.uid, raw, check_accessibility=False)
        self.assertEqual(val["summary"]["ready"], 1)
        self.assertEqual(val["summary"]["duplicate"], 1)
        self.assertEqual(val["summary"]["already_imported"], 1)
        self.assertEqual(val["summary"]["invalid"], 1)

        more = jobs.create_more_clips_from_source(self.uid, src_rec["id"], options={"count": 2})
        self.assertEqual(more["source"]["type"], "file")
        self.assertTrue(more["options"].get("cached_words"))

    def test_07_full_job_pipeline_drive_download_and_export(self):
        from studio import brain, transcribe
        orig_tr = transcribe.transcribe
        orig_ready = transcribe.model_ready
        orig_fc = brain.find_clips
        try:
            transcribe.model_ready = lambda lang=None: True
            transcribe.transcribe = lambda audio, on_p=None, lang="auto": [
                {"w": "Testing", "s": 0.5, "e": 1.1},
                {"w": "Google", "s": 1.2, "e": 1.9},
                {"w": "Drive", "s": 2.0, "e": 2.7},
                {"w": "clip", "s": 2.8, "e": 3.4},
                {"w": "pipeline", "s": 3.5, "e": 4.2},
                {"w": "works", "s": 4.3, "e": 5.0},
                {"w": "cleanly", "s": 5.1, "e": 5.9},
                {"w": "end", "s": 6.0, "e": 6.6},
                {"w": "to", "s": 6.7, "e": 7.1},
                {"w": "end", "s": 7.2, "e": 7.7},
            ]
            brain.find_clips = lambda bw, db_arr, dur, title, uploader, quota, mn, mx, note_cb, **kw: (
                [{"start": 0.5, "end": 6.5, "title": "Drive Clip Test", "score": 92, "hook": "DRIVE WORKS"}],
                {"model": "test-stub", "tokens": 10},
            )
            job = jobs.create(
                {"type": "url", "url": "https://drive.google.com/uc?id=JOB_E2E_VIDEO_ID_12345&export=download", "name": "Drive Link"},
                {"min_len": 5, "max_len": 10, "max_clips": 2, "style": "podcast", "layout": "center", "dedup_guard": False},
                enqueue=False,
            )
            jobs._run_job(job)
            finished = jobs.get(job["id"])
            self.assertEqual(finished["status"], "done", msg=f"Job error: {finished.get('error')}")
            self.assertTrue(Path(finished["source_path"]).is_file())
            self.assertGreaterEqual(
                len(finished["clips"]), 1,
                msg=f"0 clips; stage={finished.get('stage')} ai={finished.get('ai')} notes={finished.get('error')}",
            )
            done_clip = finished["clips"][0]
            self.assertEqual(done_clip["status"], "done", msg=f"Clip error: {done_clip.get('error')}")
            out_clip_file = Path(finished["dir"]) / "clips" / done_clip["file"]
            self.assertTrue(out_clip_file.is_file())
            self.assertGreater(out_clip_file.stat().st_size, 10000)
        finally:
            transcribe.transcribe = orig_tr
            transcribe.model_ready = orig_ready
            brain.find_clips = orig_fc


if __name__ == "__main__":
    unittest.main(verbosity=2)
