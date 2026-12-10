"""Comprehensive isolated tests for Google Drive Folder Import, pagination, recursion, filtering, OAuth, Range resume & batch failure isolation."""
from __future__ import annotations

import hashlib
import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

_TMP = tempfile.mkdtemp(prefix="pullr_gdfolder_test_")
os.environ["PEAKCUT_DATA"] = _TMP
os.environ["PULLR_DATA"] = _TMP
os.environ["PEAKCUT_ACCOUNTS"] = "0"
os.environ["PEAKCUT_PUBLIC_URL"] = "http://127.0.0.1:8000"
os.environ["PEAKCUT_VERIFY_EMAIL"] = "0"
os.environ["GOOGLE_CLIENT_ID"] = "mock_gd_client"
os.environ["GOOGLE_CLIENT_SECRET"] = "mock_gd_secret"
os.environ["GOOGLE_CLIENT_FILE"] = ""
os.environ["PEAKCUT_YOUTUBE"] = "0"
os.environ["PEAKCUT_LISTEN"] = "0"

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from studio import accounts, ai, brain, bulk, config, ctx, db, gdrive, jobs, load, media, server, sources, transcribe  # noqa: E402


def _make_speech_mp4(out_path: Path, duration_sec: float = 16.0) -> Path:
    """Create a real playable MP4 video with tone audio for Drive download & clip generation tests."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=30:duration={duration_sec}",
        "-f", "lavfi", "-i", f"sine=frequency=520:sample_rate=44100:duration={duration_sec}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-b:v", "1500k",
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart",
        str(out_path),
    ]
    subprocess.run(cmd, check=True)
    return out_path


class _MockDriveFolderState:
    def __init__(self, mp4_bytes: bytes):
        self.mp4_bytes = mp4_bytes
        self.mp4_md5 = hashlib.md5(mp4_bytes).hexdigest()
        self.issued_token = "tok_folder_1"
        self.refreshed_token = "tok_folder_2"
        self.token_expired_once = False
        self.drop_once_ids: set[str] = set()
        self.last_api_params: list[dict] = []
        self.folders: dict[str, dict] = {}
        self.files: dict[str, dict] = {}
        self.public_html: dict[str, tuple[int, str]] = {}


class _ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def _make_server(state: _MockDriveFolderState):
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

        def _send_html(self, code: int, txt: str):
            raw = txt.encode("utf-8")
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
                if form.get("grant_type") == ["refresh_token"]:
                    return self._send_json(200, {"access_token": state.refreshed_token, "expires_in": 3600})
                return self._send_json(200, {"access_token": state.issued_token, "refresh_token": "gd_ref_tok", "expires_in": 3600})
            if self.path.startswith("/drive/v3/files/") and self.path.endswith("/download"):
                fid = self.path.split("/")[4]
                return self._send_json(200, {"name": f"operations/op_{fid}", "done": True, "response": {"downloadUri": f"/dl/{fid}"}})
            return self._send_json(404, {"error": {"message": "Not found"}})

        def do_GET(self):
            p = urlparse(self.path)
            qs = parse_qs(p.query)

            # Public embeddedfolderview
            if p.path == "/embeddedfolderview":
                fid = (qs.get("id") or [""])[0]
                code, html = state.public_html.get(fid, (404, "<html><title>Not Found</title><body>404</body></html>"))
                return self._send_html(code, html)

            # Public single file probe / download (/uc)
            if p.path == "/uc":
                fid = (qs.get("id") or [""])[0]
                if fid in ("restricted_file",):
                    return self._send_html(200, "<html><title>Sign in</title><form action='https://accounts.google.com/ServiceLogin'></form></html>")
                if fid == "corrupt_file":
                    bad = b"NOT_A_VALID_MP4_FILE_" * 150
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Content-Length", str(len(bad)))
                    self.end_headers()
                    self.wfile.write(bad)
                    return
                if fid in state.files:
                    return self._stream_mp4(fid, state.mp4_bytes)
                return self._send_html(404, "<html><title>404</title></html>")

            # Drive API v3 about endpoint (for OAuth connect_finish)
            if p.path == "/drive/v3/about":
                auth_h = self.headers.get("Authorization") or ""
                if state.issued_token in auth_h or state.refreshed_token in auth_h:
                    return self._send_json(200, {"user": {"displayName": "Folder Test User", "emailAddress": "folder@example.com", "photoLink": ""}})
                return self._send_json(401, {"error": {"message": "Invalid Credentials"}})

            # Drive API v3 list endpoint
            if p.path == "/drive/v3/files":
                auth_h = self.headers.get("Authorization", "")
                if state.token_expired_once and auth_h == f"Bearer {state.issued_token}":
                    state.token_expired_once = False
                    return self._send_json(401, {"error": {"message": "Token expired"}})
                if not auth_h.startswith("Bearer "):
                    return self._send_json(401, {"error": {"message": "Unauthorized"}})
                state.last_api_params.append({k: v[0] for k, v in qs.items()})
                q_str = (qs.get("q") or [""])[0]
                m = re.search(r"'([^']+)' in parents", q_str)
                parent_id = m.group(1) if m else ""
                if parent_id == "forbidden_folder":
                    return self._send_json(403, {"error": {"message": "User does not have permission to read folder."}})
                if parent_id == "missing_folder":
                    return self._send_json(404, {"error": {"message": "File not found."}})
                all_children = state.folders.get(parent_id, {}).get("children", [])
                # Paginate at 80 items per page when > 80 to prove full nextPageToken exhaustion
                pt = int((qs.get("pageToken") or ["0"])[0] or 0)
                page_sz = 80
                sl = all_children[pt: pt + page_sz]
                nxt = str(pt + page_sz) if (pt + page_sz) < len(all_children) else ""
                resp = {"files": sl}
                if nxt:
                    resp["nextPageToken"] = nxt
                return self._send_json(200, resp)

            # Drive API v3 single file/folder metadata OR media download
            if p.path.startswith("/drive/v3/files/"):
                auth_h = self.headers.get("Authorization", "")
                if state.token_expired_once and auth_h == f"Bearer {state.issued_token}":
                    state.token_expired_once = False
                    return self._send_json(401, {"error": {"message": "Token expired"}})
                fid = p.path.split("/")[-1]
                alt = (qs.get("alt") or [""])[0]
                if alt == "media":
                    if fid == "corrupt_file":
                        bad = b"BROKEN_MEDIA_BYTES" * 150
                        self.send_response(200)
                        self.send_header("Content-Type", "video/mp4")
                        self.send_header("Content-Length", str(len(bad)))
                        self.end_headers()
                        self.wfile.write(bad)
                        return
                    if fid in state.files or fid in state.folders:
                        return self._stream_mp4(fid, state.mp4_bytes)
                    return self._send_json(404, {"error": {"message": "File not found."}})
                if fid == "forbidden_folder":
                    return self._send_json(403, {"error": {"message": "The user does not have permission to view this folder."}})
                if fid == "missing_folder":
                    return self._send_json(404, {"error": {"message": "Folder not found."}})
                if fid in state.folders:
                    fobj = state.folders[fid]
                    return self._send_json(200, {
                        "id": fid,
                        "name": fobj["name"],
                        "mimeType": "application/vnd.google-apps.folder",
                    })
                if fid in state.files:
                    return self._send_json(200, state.files[fid])
                return self._send_json(404, {"error": {"message": "File not found."}})

            return self._send_json(404, {"error": {"message": "Unknown route"}})

        def _stream_mp4(self, fid: str, data: bytes):
            tot = len(data)
            rng = self.headers.get("Range")
            start = 0
            if rng and rng.startswith("bytes="):
                start = int(rng.replace("bytes=", "").split("-")[0] or 0)
                payload = data[start:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{tot - 1}/{tot}")
            else:
                payload = data
                self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Content-Disposition", f'attachment; filename="{fid}.mp4"')
            self.end_headers()
            if fid in state.drop_once_ids:
                state.drop_once_ids.discard(fid)
                mid = max(2048, len(payload) // 3)
                self.wfile.write(payload[:mid])
                self.wfile.flush()
                return
            self.wfile.write(payload)

    srv = _ThreadedHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


class TestGDriveFolderImport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()
        cls.sample_mp4 = Path(_TMP) / "sample_gd.mp4"
        _make_speech_mp4(cls.sample_mp4, duration_sec=16.0)
        raw = cls.sample_mp4.read_bytes()
        cls.state = _MockDriveFolderState(raw)
        cls.srv = _make_server(cls.state)
        cls.base_url = f"http://127.0.0.1:{cls.srv.server_address[1]}"

        os.environ["PEAKCUT_GDRIVE_API_BASE"] = f"{cls.base_url}/drive/v3"
        os.environ["PEAKCUT_GDRIVE_PUBLIC_BASE"] = cls.base_url
        os.environ["PEAKCUT_GDRIVE_USERCONTENT_BASE"] = cls.base_url
        os.environ["PEAKCUT_GOOGLE_OAUTH_TOKEN_URL"] = f"{cls.base_url}/token"
        cls._orig_find_clips = brain.find_clips
        cls._orig_transcribe = transcribe.transcribe
        cls._orig_model_ready = transcribe.model_ready
        cls._orig_ai_ready = ai.ready

        jobs.start()
        cls.client = TestClient(server.app, base_url="http://127.0.0.1:8000")
        cls.hdr = {"Origin": "http://127.0.0.1:8000"}

    @classmethod
    def tearDownClass(cls):
        for k in ("PEAKCUT_GDRIVE_API_BASE", "PEAKCUT_GDRIVE_PUBLIC_BASE", "PEAKCUT_GDRIVE_USERCONTENT_BASE", "PEAKCUT_GOOGLE_OAUTH_TOKEN_URL"):
            os.environ.pop(k, None)
        brain.find_clips = cls._orig_find_clips
        transcribe.transcribe = cls._orig_transcribe
        transcribe.model_ready = cls._orig_model_ready
        ai.ready = cls._orig_ai_ready
        db.engine.dispose()
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(_TMP, ignore_errors=True)

    def _connect_oauth(self):
        self._clear_oauth()
        self.client.put("/api/apps", json={"platform": "gdrive", "client_id": "mock_gd_client", "client_secret": "mock_gd_secret"}, headers=self.hdr)
        r_start = self.client.get("/oauth/gdrive/start", follow_redirects=False)
        self.assertEqual(r_start.status_code, 303, r_start.text)
        st_tok = parse_qs(urlparse(r_start.headers["location"]).query)["state"][0]
        r_cb = self.client.get(f"/oauth/gdrive/callback?code=auth_code_1&state={st_tok}", follow_redirects=False)
        self.assertEqual(r_cb.status_code, 303, r_cb.text)

    def _clear_oauth(self):
        with ctx.as_user("u_local"):
            for a in accounts.list_accounts():
                if a.get("platform") == "gdrive":
                    accounts.remove(a["id"])

    def test_01_public_and_error_folder_cases(self):
        self._clear_oauth()
        # 1. Invalid URL
        r_bad = self.client.post("/api/gdrive/folder/preview", json={"url": "https://notdrive.example/abc"}, headers=self.hdr)
        self.assertEqual(r_bad.status_code, 422)

        # 2. Single file link rejected by folder preview
        r_single = self.client.post("/api/gdrive/folder/preview", json={"url": "https://drive.google.com/file/d/fileAAA111222333/view"}, headers=self.hdr)
        self.assertEqual(r_single.status_code, 422)
        self.assertIn("single file", r_single.json()["detail"].lower())

        # 3. Private folder without OAuth -> 403 clear message
        self.state.public_html["priv_pub_check"] = (200, "<html><title>Sign in</title><form action='https://accounts.google.com/ServiceLogin'></form></html>")
        r_priv = self.client.post("/api/gdrive/folder/preview", json={"url": "https://drive.google.com/drive/folders/priv_pub_check"}, headers=self.hdr)
        self.assertEqual(r_priv.status_code, 403)
        self.assertIn("connect google drive", r_priv.json()["detail"].lower())

        # 4. Public folder listing (unauthenticated) filters non-videos & traverses child subfolder
        self.state.public_html["pub_root_folder_1"] = (200, """
        <html><head><title>Podcast Public Root - Google Drive</title></head><body>
          <div id="entry-pubvid0000001"><a href="/file/d/pubvid0000001/view"><div class="flip-entry-title">episode_1.mp4</div></a></div>
          <div id="entry-pubpdf0000001"><a href="/file/d/pubpdf0000001/view"><div class="flip-entry-title">notes.pdf</div></a></div>
          <div id="entry-pubimg0000001"><a href="/file/d/pubimg0000001/view"><div class="flip-entry-title">thumb.png</div></a></div>
          <div id="entry-pubsub_folder_1"><a href="/drive/folders/pubsub_folder_1"><div class="flip-entry-title">Bonus</div></a></div>
        </body></html>""")
        self.state.public_html["pubsub_folder_1"] = (200, """
        <html><head><title>Bonus - Google Drive</title></head><body>
          <div id="entry-pubvid0000002"><a href="/file/d/pubvid0000002/view"><div class="flip-entry-title">bonus_clip.mov</div></a></div>
          <div id="entry-pubaud0000001"><a href="/file/d/pubaud0000001/view"><div class="flip-entry-title">audio_only.mp3</div></a></div>
        </body></html>""")

        r_pub = self.client.post("/api/gdrive/folder/preview", json={"url": "https://drive.google.com/drive/folders/pub_root_folder_1?usp=sharing", "recursive": True}, headers=self.hdr)
        self.assertEqual(r_pub.status_code, 200, r_pub.text)
        data = r_pub.json()
        self.assertEqual(data["folder_name"], "Podcast Public Root")
        self.assertEqual(data["folders_scanned"], 2)
        self.assertEqual(data["eligible_count"], 2)
        self.assertEqual(data["ignored_count"], 3)
        self.assertEqual(data["ignored_breakdown"].get("pdf", 0), 1)
        self.assertEqual(data["ignored_breakdown"].get("image", 0), 1)
        self.assertEqual(data["ignored_breakdown"].get("audio", 0), 1)

        # Recursive=False excludes subfolder video
        r_flat = self.client.post("/api/gdrive/folder/preview", json={"url": "https://drive.google.com/drive/folders/pub_root_folder_1", "recursive": False}, headers=self.hdr)
        self.assertEqual(r_flat.status_code, 200)
        self.assertEqual(r_flat.json()["folders_scanned"], 1)
        self.assertEqual(r_flat.json()["eligible_count"], 1)

    def test_02_oauth_nested_pagination_shared_drive_cycle_and_dups(self):
        self._connect_oauth()
        self.state.token_expired_once = True  # verify transparent 401 refresh!
        sz = len(self.state.mp4_bytes)

        # Build empty folder + non-video folder + nested 3-level hierarchy + cycle + >250 pagination
        self.state.folders["empty_folder"] = {"name": "Empty", "children": []}
        r_empty = self.client.post("/api/gdrive/folder/preview", json={"url": "https://drive.google.com/drive/folders/empty_folder"}, headers=self.hdr)
        self.assertEqual(r_empty.status_code, 200)
        self.assertEqual(r_empty.json()["eligible_count"], 0)
        self.assertEqual(r_empty.json()["ignored_count"], 0)

        # Non-videos only folder
        self.state.folders["nonvid_folder"] = {"name": "Docs Only", "children": [
            {"id": "d1", "name": "a.pdf", "mimeType": "application/pdf", "size": "1024"},
            {"id": "d2", "name": "b.jpg", "mimeType": "image/jpeg", "size": "2048"},
            {"id": "d3", "name": "c.wav", "mimeType": "audio/wav", "size": "4096"},
            {"id": "d4", "name": "d.zip", "mimeType": "application/zip", "size": "8192"},
            {"id": "d5", "name": "e.srt", "mimeType": "application/x-subrip", "size": "256"},
            {"id": "d6", "name": "Specs", "mimeType": "application/vnd.google-apps.document"},
        ]}
        r_nv = self.client.post("/api/gdrive/folder/preview", json={"url": "https://drive.google.com/drive/folders/nonvid_folder"}, headers=self.hdr)
        self.assertEqual(r_nv.status_code, 200)
        self.assertEqual(r_nv.json()["eligible_count"], 0)
        self.assertEqual(r_nv.json()["ignored_count"], 6)

        # Nested + Pagination (210 videos + 50 docs = 260 entries across 4 pages) + shortcut + cycle back to root
        big_children = []
        for i in range(210):
            fid = f"pgvid_{i:03d}"
            item = {
                "id": fid, "name": f"clip_{i:03d}.mp4", "mimeType": "video/mp4",
                "size": str(sz), "modifiedTime": "2026-12-01T10:00:00Z",
                "md5Checksum": self.state.mp4_md5, "capabilities": {"canDownload": True},
            }
            self.state.files[fid] = item
            big_children.append(item)
        for i in range(50):
            big_children.append({"id": f"pgdoc_{i}", "name": f"doc_{i}.pdf", "mimeType": "application/pdf", "size": "100"})
        # Add restricted video (canDownload=False), duplicate video, and child subfolder
        big_children.append({"id": "restr_vid_1", "name": "locked.mp4", "mimeType": "video/mp4", "size": str(sz), "capabilities": {"canDownload": False}})
        big_children.append({"id": "pgvid_000", "name": "clip_000_dup.mp4", "mimeType": "video/mp4", "size": str(sz), "capabilities": {"canDownload": True}})
        big_children.append({"id": "nested_l2", "name": "Season 2", "mimeType": "application/vnd.google-apps.folder"})

        self.state.folders["big_root"] = {"name": "Big Studio Root", "children": big_children}
        self.state.folders["nested_l2"] = {"name": "Season 2", "children": [
            {"id": "nested_vid_1", "name": "season2_ep1.mkv", "mimeType": "video/x-matroska", "size": str(sz), "modifiedTime": "2026-12-02T10:00:00Z", "capabilities": {"canDownload": True}},
            # Shortcut pointing back to big_root -> MUST NOT LOOP INFINITELY
            {"id": "loop_shortcut", "name": "BackToRoot", "mimeType": "application/vnd.google-apps.shortcut",
             "shortcutDetails": {"targetId": "big_root", "targetMimeType": "application/vnd.google-apps.folder"}},
            # Shortcut pointing to a valid video inside nested folder
            {"id": "vid_shortcut", "name": "ShortcutEp2.mp4", "mimeType": "application/vnd.google-apps.shortcut",
             "shortcutDetails": {"targetId": "short_vid_target", "targetMimeType": "video/mp4"}},
        ]}
        self.state.files["nested_vid_1"] = self.state.folders["nested_l2"]["children"][0]
        self.state.files["short_vid_target"] = {
            "id": "short_vid_target", "name": "target_ep2.mp4", "mimeType": "video/mp4",
            "size": str(sz), "modifiedTime": "2026-12-03T00:00:00Z", "capabilities": {"canDownload": True},
        }

        self.state.last_api_params.clear()
        r_big = self.client.post("/api/gdrive/folder/preview", json={"url": "https://drive.google.com/drive/folders/big_root?resourcekey=rk123"}, headers=self.hdr)
        self.assertEqual(r_big.status_code, 200, r_big.text)
        res = r_big.json()
        self.assertEqual(res["folders_scanned"], 2)  # big_root + nested_l2; cycle ignored!
        self.assertEqual(res["eligible_count"], 212)  # 210 + nested_vid_1 + short_vid_target
        self.assertEqual(res["ignored_count"], 50)
        self.assertEqual(res["duplicate_count"], 1)
        self.assertEqual(res["restricted_count"], 1)
        # Verify supportsAllDrives=true & includeItemsFromAllDrives=true were sent
        self.assertTrue(any(p.get("supportsAllDrives") == "true" and p.get("includeItemsFromAllDrives") == "true" for p in self.state.last_api_params))

        # Verify modified file & already-imported detection against DB
        existing_local = Path(_TMP) / "existing_local_copy.mp4"
        shutil.copy2(self.sample_mp4, existing_local)
        sources.upsert_source(
            "u_local", "https://drive.google.com/file/d/pgvid_000/view", "clip_000.mp4",
            platform="gdrive", local_file_path=str(existing_local),
            drive_file_id="pgvid_000", drive_modified_at="2026-12-01T10:00:00Z", file_size_bytes=sz,
        )
        sources.upsert_source(
            "u_local", "https://drive.google.com/file/d/nested_vid_1/view", "season2_ep1.mkv",
            platform="gdrive", local_file_path=str(existing_local),
            drive_file_id="nested_vid_1", drive_modified_at="2026-11-15T00:00:00Z", file_size_bytes=sz,
        )
        r_dup = self.client.post("/api/gdrive/folder/preview", json={"url": "https://drive.google.com/drive/folders/big_root"}, headers=self.hdr)
        self.assertEqual(r_dup.status_code, 200)
        rj = r_dup.json()
        self.assertEqual(rj["already_imported_count"], 1)
        self.assertEqual(rj["modified_count"], 1)
        by_id = {v["file_id"]: v for v in rj["videos"]}
        self.assertEqual(by_id["pgvid_000"]["import_state"], "already_imported")
        self.assertEqual(by_id["nested_vid_1"]["import_state"], "modified")

        # Restricted / missing folders -> clean HTTP errors
        self.assertEqual(self.client.post("/api/gdrive/folder/preview", json={"url": "https://drive.google.com/drive/folders/forbidden_folder"}, headers=self.hdr).status_code, 403)
        self.assertEqual(self.client.post("/api/gdrive/folder/preview", json={"url": "https://drive.google.com/drive/folders/missing_folder"}, headers=self.hdr).status_code, 404)

    def test_03_folder_import_download_resume_failure_isolation_and_clip_export(self):
        self._connect_oauth()
        sz = len(self.state.mp4_bytes)
        self.state.drop_once_ids.add("gd_vid_ok_1")

        self.state.files["gd_vid_ok_1"] = {
            "id": "gd_vid_ok_1", "name": "ok_one.mp4", "mimeType": "video/mp4",
            "size": str(sz), "modifiedTime": "2026-12-05T00:00:00Z", "md5Checksum": self.state.mp4_md5,
            "capabilities": {"canDownload": True},
        }
        self.state.files["corrupt_file"] = {
            "id": "corrupt_file", "name": "corrupt_vid.mp4", "mimeType": "video/mp4",
            "size": str(len(b"BROKEN_MEDIA_BYTES" * 150)), "modifiedTime": "2026-12-05T00:00:00Z",
            "capabilities": {"canDownload": True},
        }
        self.state.folders["batch_folder"] = {
            "name": "Batch Mix",
            "children": [self.state.files["gd_vid_ok_1"], self.state.files["corrupt_file"]],
        }

        r_prev = self.client.post("/api/gdrive/folder/preview", json={"url": "https://drive.google.com/drive/folders/batch_folder"}, headers=self.hdr)
        self.assertEqual(r_prev.status_code, 200)
        videos = r_prev.json()["videos"]
        self.assertEqual(len(videos), 2)

        transcribe.model_ready = lambda lang=None: True
        transcribe.transcribe = lambda aud, on_progress=None, lang="auto": [
            {"w": "Hello", "s": 0.4, "e": 0.85, "conf": 0.99},
            {"w": "world", "s": 0.9, "e": 1.35, "conf": 0.99},
            {"w": "from", "s": 1.4, "e": 1.75, "conf": 0.99},
            {"w": "Drive", "s": 1.8, "e": 2.35, "conf": 0.99},
            {"w": "folder", "s": 2.4, "e": 2.95, "conf": 0.99},
            {"w": "import", "s": 3.0, "e": 3.65, "conf": 0.99},
            {"w": "pipeline", "s": 3.7, "e": 4.45, "conf": 0.99},
            {"w": "works", "s": 4.5, "e": 5.15, "conf": 0.99},
            {"w": "cleanly", "s": 5.2, "e": 5.95, "conf": 0.99},
        ]
        brain.find_clips = lambda *a, **kw: (
            [{"title": "Drive Batch Clip", "start": 0.2, "end": 8.0, "score": 91, "hook": "DRIVE TEST"}],
            {"model": "mock-test", "tokens": 10},
        )

        # Also test import_only mode works without any AI key configured!
        ai.ready = lambda: False
        r_imponly = self.client.post("/api/gdrive/folder/import", json={
            "mode": "import_only",
            "folder_name": "ImportOnly Test",
            "videos": [videos[0]],
        }, headers=self.hdr)
        self.assertEqual(r_imponly.status_code, 200, r_imponly.text)

        # Trigger import_and_clip via folder import endpoint
        ai.ready = lambda: True
        r_imp = self.client.post("/api/gdrive/folder/import", json={
            "mode": "import_and_clip",
            "folder_name": "Batch Mix",
            "videos": videos,
            "options": {"max_clips": 1, "min_len": 4, "max_len": 15, "style": "podcast", "layout": "center", "captions": True, "dedup_guard": False},
        }, headers=self.hdr)
        self.assertEqual(r_imp.status_code, 200, r_imp.text)
        bid = r_imp.json()["batch"]["id"]

        # Wait up to 45s for both items to finish (one corrupt fails, one valid completes & exports clip!)
        deadline = time.time() + 45.0
        final_batch = None
        while time.time() < deadline:
            rb = self.client.get(f"/api/bulk/batches/{bid}")
            self.assertEqual(rb.status_code, 200)
            final_batch = rb.json()["batch"]
            statuses = {it.get("drive_file_id") or it.get("title") or it["id"]: it["status"] for it in final_batch["items"]}
            if all(s in ("done", "error", "failed", "cancelled", "skipped") for s in statuses.values()):
                break
            time.sleep(0.5)

        self.assertIsNotNone(final_batch)
        items_by_name = {it["title"]: it for it in final_batch["items"]}
        self.assertIn(items_by_name["corrupt_vid.mp4"]["status"], ("error", "failed"), f"Expected corrupt to fail: {items_by_name['corrupt_vid.mp4']}")
        self.assertEqual(items_by_name["ok_one.mp4"]["status"], "done", f"Expected ok_one to succeed despite sibling failure: {items_by_name['ok_one.mp4']}")

        ok_jid = items_by_name["ok_one.mp4"]["job_id"]
        rj = self.client.get(f"/api/jobs/{ok_jid}")
        self.assertEqual(rj.status_code, 200, rj.text)
        with ctx.as_user("u_local"):
            job = jobs.get(ok_jid)
        self.assertIsNotNone(job)
        done_clips = [c for c in (job.get("clips") or []) if c.get("status") == "done"]
        self.assertGreaterEqual(len(done_clips), 1)
        out_mp4 = Path(job["dir"]) / "clips" / done_clips[0]["file"]
        self.assertTrue(out_mp4.is_file() and out_mp4.stat().st_size > 10000)
        pr = media.probe(out_mp4)
        self.assertGreater(pr["duration"], 4.0)

        # Verify Range resume actually occurred (drop_once_ids emptied)
        self.assertEqual(len(self.state.drop_once_ids), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
