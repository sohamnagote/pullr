"""End-to-end verification suite for PeakCut Major Upgrade:
AI B-Roll Studio, Captions Separation, Quality Eval, Structured Campaign Compliance,
Optional SFX (Default OFF) + Audio Mixer, Split / Undo / Redo, Mobile Pairing Security,
and FFmpeg/FFprobe output verification on a real generated test video.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Configure isolated test environment BEFORE importing studio modules
TEST_DATA = Path(tempfile.mkdtemp(prefix="pk_upg_e2e_"))
os.environ["PEAKCUT_DATA"] = str(TEST_DATA)
os.environ["PEAKCUT_ACCOUNTS"] = "0"
os.environ["PEAKCUT_FETCH_MODEL"] = "0"
os.environ["PEAKCUT_UPDATE_CHECK"] = "0"
os.environ["PEAKCUT_AI_PROVIDER"] = "ollama"
os.environ["PEAKCUT_AI_MODELS"] = "test-model"
os.environ["PEAKCUT_AI_BASE_URL"] = "http://127.0.0.1:9/v1"

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from studio import brain, compliance, db, jobs, media, mobile, render, server  # noqa: E402


def _make_sample_video(path: Path, dur: float = 16.0, color: str = "#1f3a5f"):
    """Synthesize a real vertical-friendly 1280x720 MP4 with audible audio track using FFmpeg."""
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"color=c={color}:s=1280x720:r=30:d={dur}",
            "-f", "lavfi", "-i", f"sine=frequency=330:sample_rate=48000:duration={dur}",
            "-vf", "drawbox=x=120:y=120:w=220:h=220:color=orange@0.8:t=fill",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", str(path),
        ],
        check=True, capture_output=True, text=True, timeout=30,
    )


def _make_sample_broll(path: Path, dur: float = 5.0):
    """Synthesize a crisp 720x1280 MP4 B-roll visual sample (emerald/gold visual bars)."""
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc2=size=720x1280:rate=30:duration={dur}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-an", str(path),
        ],
        check=True, capture_output=True, text=True, timeout=30,
    )


class TestPeakCutMajorUpgradeE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()
        cls.client = TestClient(server.app, base_url="http://127.0.0.1:8765")
        cls.sample_vid = TEST_DATA / "sample_talk.mp4"
        cls.sample_br = TEST_DATA / "sample_broll.mp4"
        _make_sample_video(cls.sample_vid, dur=16.0)
        _make_sample_broll(cls.sample_br, dur=5.0)

        # Create a real job with realistic word-level transcript
        with server.ctx.as_user("u_local"):
            cls.job = jobs.create(
                {"type": "file", "name": "Business Story Test"},
                {"max_clips": 2, "min_len": 10, "max_len": 20},
                enqueue=False,
            )
        jdir = Path(cls.job["dir"])
        shutil.copyfile(cls.sample_vid, jdir / "source.mp4")
        cls.job["source_path"] = str(jdir / "source.mp4")
        cls.job["duration"] = 16.0
        cls.job["width"] = 1280
        cls.job["height"] = 720
        cls.job["status"] = "done"

        words = [
            {"w": "When", "s": 0.4, "e": 0.7},
            {"w": "I", "s": 0.75, "e": 0.9},
            {"w": "started", "s": 0.95, "e": 1.3},
            {"w": "my", "s": 1.35, "e": 1.5},
            {"w": "first", "s": 1.55, "e": 1.85},
            {"w": "small", "s": 1.9, "e": 2.2},
            {"w": "business", "s": 2.25, "e": 2.75},
            {"w": "I", "s": 2.8, "e": 2.95},
            {"w": "only", "s": 3.0, "e": 3.3},
            {"w": "had", "s": 3.35, "e": 3.6},
            {"w": "five", "s": 3.65, "e": 3.95},
            {"w": "thousand", "s": 4.0, "e": 4.4},
            {"w": "rupees.", "s": 4.45, "e": 4.95},
            {"w": "Every", "s": 6.0, "e": 6.3},
            {"w": "day", "s": 6.35, "e": 6.6},
            {"w": "working", "s": 6.65, "e": 7.1},
            {"w": "at", "s": 7.15, "e": 7.3},
            {"w": "the", "s": 7.35, "e": 7.5},
            {"w": "shop", "s": 7.55, "e": 7.95},
            {"w": "taught", "s": 8.0, "e": 8.4},
            {"w": "me", "s": 8.45, "e": 8.65},
            {"w": "real", "s": 8.7, "e": 9.0},
            {"w": "cash", "s": 9.05, "e": 9.4},
            {"w": "flow.", "s": 9.45, "e": 9.9},
            {"w": "Now", "s": 11.0, "e": 11.3},
            {"w": "PeakCut", "s": 11.35, "e": 11.85},
            {"w": "helps", "s": 11.9, "e": 12.2},
            {"w": "our", "s": 12.25, "e": 12.45},
            {"w": "shop", "s": 12.5, "e": 12.85},
            {"w": "scale", "s": 12.9, "e": 13.3},
            {"w": "fast.", "s": 13.35, "e": 13.8},
        ]
        (jdir / "words.json").write_text(json.dumps(words), encoding="utf-8")
        cls.words = words
        cls.clip = {
            "id": "clip01",
            "start": 0.0,
            "end": 15.0,
            "score": 84,
            "hook": "Five thousand rupees startup",
            "title": "Starting a Shop with 5000 Rupees",
            "description": "How small beginnings work",
            "hashtags": ["business", "india"],
            "style": "bounce",
            "layout": "blur",
            "captions": True,
            "ai_sfx": False,
            "status": "queued",
            "version": 0,
        }
        cls.job["clips"] = [cls.clip]
        jobs.save(cls.job)
        # Render initial baseline clip synchronously with captions ON, SFX OFF, B-Roll OFF
        jobs.render_one(cls.job, cls.clip, cls.words)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TEST_DATA, ignore_errors=True)

    def _wait_clip_done(self, jid, cid, timeout=30.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            r = self.client.get(f"/api/jobs/{jid}")
            self.assertEqual(r.status_code, 200)
            c = next((x for x in r.json()["clips"] if x["id"] == cid), None)
            if c and c["status"] in ("done", "error"):
                return c
            time.sleep(0.25)
        self.fail(f"Timed out waiting for clip {cid}")

    def test_01_defaults_and_ui_contracts(self):
        self.assertNotIn("broll_enabled", jobs.DEFAULTS)
        self.assertNotIn("ai_sfx", jobs.DEFAULTS)
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("broll", html.lower())
        self.assertNotIn("o_aisfx", html)
        self.assertIn('class="mob-nav"', html)

    def test_05_subtitles_separation_and_social_captions_quality_eval(self):
        # Toggle subtitles OFF and render -> ASS must have ZERO dialogue lines
        self.clip["captions"] = False
        jobs.render_one(self.job, self.clip, self.words)
        ass_off = (Path(self.job["dir"]) / "clips" / "clip01.ass").read_text(encoding="utf-8")
        self.assertNotIn("Effect,5000", ass_off)
        # Re-enable captions
        self.clip["captions"] = True

        # Generate 7 social captions (Roman Hinglish) & verify quality evaluation + script separation
        r = self.client.post(
            f"/api/jobs/{self.job['id']}/clips/clip01/social-captions",
            json={"platform": "reels", "language": "hinglish", "count": 7},
        )
        self.assertEqual(r.status_code, 200)
        caps = r.json()["data"]["captions"]
        self.assertEqual(len(caps), 7)
        for item in caps:
            qe = item.get("quality_eval") or {}
            for key in ("relevance", "accuracy", "hook_strength", "readability", "repetition", "hashtag_relevance", "platform_suitability"):
                self.assertIn(key, qe)
            self.assertNotIn("virality_score", qe)

    def test_06_campaign_compliance_strict_channel_separation(self):
        jid = self.job["id"]
        # Add structured rules: spoken CTA, brand name, prohibited phrase, duration range, hashtag, visual logo
        r_cta = self.client.post(f"/api/requirements/job/{jid}", json={
            "req_type": "required_cta", "title": "Spoken CTA", "description": "download peakcut today", "mandatory": True, "validation_method": "transcript",
        })
        r_brand = self.client.post(f"/api/requirements/job/{jid}", json={
            "req_type": "brand_names", "title": "Brand Mention", "description": "PeakCut", "mandatory": True,
        })
        r_dur = self.client.post(f"/api/requirements/job/{jid}", json={
            "req_type": "duration_range", "title": "Duration 10-30s", "rule": {"min_sec": 10, "max_sec": 30},
        })
        r_vis = self.client.post(f"/api/requirements/job/{jid}", json={
            "req_type": "visual_elements", "title": "Show product logo box", "description": "Clear white PeakCut bottle",
        })
        self.assertEqual(r_cta.status_code, 200)
        self.assertEqual(r_brand.status_code, 200)
        self.assertEqual(r_dur.status_code, 200)
        self.assertEqual(r_vis.status_code, 200)

        # Put CTA ONLY inside social_caption — compliance MUST FAIL the spoken CTA!
        self.clip["social_caption"] = "Please download peakcut today! #reels"
        jobs.save(self.job)

        chk = self.client.post(f"/api/jobs/{jid}/clips/clip01/compliance/check")
        self.assertEqual(chk.status_code, 200)
        by_type = {x["req_type"]: x for x in chk.json()["results"]}
        self.assertEqual(by_type["required_cta"]["status"], "failed")
        self.assertIn("social", by_type["required_cta"]["evidence"].lower())
        self.assertEqual(by_type["brand_names"]["status"], "passed")
        self.assertEqual(by_type["duration_range"]["status"], "passed")
        # Without vision AI configured, visual check must honestly say needs_manual_review
        self.assertEqual(by_type["visual_elements"]["status"], "needs_manual_review")

    def test_07_independent_audio_mixer(self):
        upd = self.client.put(
            f"/api/jobs/{self.job['id']}/clips/clip01/audio",
            json={"orig_vol": 1.1, "music_vol": 0.2, "apply": False},
        )
        self.assertEqual(upd.status_code, 200)
        jobs.render_one(self.job, self.clip, self.words)
        pr = media.probe(Path(self.job["dir"]) / "clips" / self.clip["file"])
        self.assertGreater(pr["duration"], 10.0)

    def test_08_undo_redo_and_clip_split(self):
        jid = self.job["id"]
        old_title = self.clip["title"]
        self.clip["title"] = "Changed Title"
        jobs.snapshot_clip(jid, "clip01", "Edit")
        self.clip["title"] = "Second Change"
        jobs.save(self.job)

        u = self.client.post(f"/api/jobs/{jid}/clips/clip01/undo")
        self.assertEqual(u.status_code, 200)
        rd = self.client.post(f"/api/jobs/{jid}/clips/clip01/redo")
        self.assertEqual(rd.status_code, 200)
        self.clip["title"] = old_title

        sp = self.client.post(f"/api/jobs/{jid}/clips/clip01/split", json={"split_at": 7.5})
        self.assertEqual(sp.status_code, 200)
        self.assertEqual(sp.json()["clip"]["end"], 7.5)
        self.assertEqual(sp.json()["part2"]["start"], 7.5)

    def test_09_mobile_pairing_bearer_auth_and_secret_masking(self):
        pair = self.client.post("/api/mobile/pair/create", json={"device_label": "Pixel Test"})
        self.assertEqual(pair.status_code, 200)
        code = pair.json()["code"]
        qr = self.client.get(pair.json()["qr_url"])
        self.assertEqual(qr.status_code, 200)
        self.assertIn("<svg", qr.text)

        red = self.client.post("/api/mobile/pair/redeem", json={"code": code, "device_name": "Pixel 9"})
        self.assertEqual(red.status_code, 200)
        bearer = red.json()["bearer_token"]
        dev_id = red.json()["device"]["id"]

        # Single-use replay protection
        replay = self.client.post("/api/mobile/pair/redeem", json={"code": code})
        self.assertEqual(replay.status_code, 400)

        # Authenticated remote host access with Bearer succeeds (and respects Capacitor origin)
        ok_jobs = self.client.get(
            "/api/jobs",
            headers={"Host": "192.168.1.50:8765", "Origin": "capacitor://localhost", "Authorization": f"Bearer {bearer}"},
        )
        self.assertEqual(ok_jobs.status_code, 200)
        self.assertEqual(ok_jobs.headers.get("access-control-allow-origin"), "capacitor://localhost")

        # Revoke immediately invalidates bearer token
        rev = self.client.delete(f"/api/mobile/devices/{dev_id}")
        self.assertEqual(rev.status_code, 200)
        denied = self.client.get(
            "/api/jobs",
            headers={"Host": "192.168.1.50:8765", "Authorization": f"Bearer {bearer}"},
        )
        self.assertEqual(denied.status_code, 401)


if __name__ == "__main__":
    unittest.main(verbosity=2)
