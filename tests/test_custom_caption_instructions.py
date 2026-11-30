"""Tests for Custom Caption Instructions & Saved Profiles (all 9 scenarios)."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TEST_DATA = Path(tempfile.mkdtemp(prefix="pk_cci_"))
os.environ["PEAKCUT_DATA"] = str(TEST_DATA)
os.environ["PEAKCUT_ACCOUNTS"] = "0"
os.environ["PEAKCUT_FETCH_MODEL"] = "0"
os.environ["PEAKCUT_UPDATE_CHECK"] = "0"
os.environ["PEAKCUT_AI_PROVIDER"] = "ollama"
os.environ["PEAKCUT_AI_MODELS"] = "test-model"
os.environ["PEAKCUT_AI_BASE_URL"] = "http://127.0.0.1:9/v1"

from fastapi.testclient import TestClient  # noqa: E402
from studio import brain, caption_profiles, db, jobs, server  # noqa: E402


class TestCustomCaptionInstructions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()
        cls.client = TestClient(server.app, base_url="http://127.0.0.1:8765")
        with server.ctx.as_user("u_local"):
            cls.job = jobs.create({"type": "file", "name": "Test Stream"}, {}, enqueue=False)
        cls.job["clips"] = [{
            "id": "clip01", "start": 0.0, "end": 15.0, "title": "Insane Clutch",
            "hook": "Wait for the ending", "status": "done",
        }]
        jobs.save(cls.job)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TEST_DATA, ignore_errors=True)

    def test_01_without_custom_instructions(self):
        r = self.client.post(f"/api/jobs/{self.job['id']}/clips/clip01/social-captions", json={"language": "en", "count": 7})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()["data"]["captions"]), 7)
        self.assertFalse(r.json()["data"].get("custom_instructions_applied"))

    def test_02_with_instagram_handle(self):
        r = self.client.post(f"/api/jobs/{self.job['id']}/clips/clip01/social-captions", json={
            "language": "en", "count": 5,
            "custom_instructions": {"instagram_handle": "kaicenat", "include_instagram_handle": True},
        })
        self.assertEqual(r.status_code, 200)
        caps = r.json()["data"]["captions"]
        self.assertTrue(all("@kaicenat" in c["main_caption"] for c in caps))

    def test_03_with_youtube_channel(self):
        r = self.client.post(f"/api/jobs/{self.job['id']}/clips/clip01/social-captions", json={
            "language": "en", "count": 5,
            "custom_instructions": {"youtube_channel": "Kai Cenat Live", "include_youtube_name": True},
        })
        self.assertEqual(r.status_code, 200)
        self.assertTrue(all("Kai Cenat Live" in c["main_caption"] for c in r.json()["data"]["captions"]))

    def test_04_with_both_ig_and_yt(self):
        r = self.client.post(f"/api/jobs/{self.job['id']}/clips/clip01/social-captions", json={
            "language": "en", "count": 5,
            "custom_instructions": {
                "creator_name": "Kai", "instagram_handle": "@kaicenat", "youtube_channel": "Kai Cenat Live",
                "include_creator_mention": True, "include_instagram_handle": True, "include_youtube_name": True,
            },
        })
        self.assertEqual(r.status_code, 200)
        first = r.json()["data"]["captions"][0]["main_caption"]
        self.assertIn("Kai", first)
        self.assertIn("@kaicenat", first)
        self.assertIn("Kai Cenat Live", first)

    def test_05_custom_hashtags_and_disabled_hashtags(self):
        r1 = self.client.post(f"/api/jobs/{self.job['id']}/clips/clip01/social-captions", json={
            "language": "en", "count": 5,
            "custom_instructions": {"include_hashtags": True, "custom_hashtags": "#kaicenat #twitch", "max_hashtags": 3},
        })
        self.assertEqual(r1.status_code, 200)
        tags = r1.json()["data"]["captions"][0]["hashtags"]
        self.assertLessEqual(len(tags), 3)
        self.assertIn("kaicenat", tags)

        r2 = self.client.post(f"/api/jobs/{self.job['id']}/clips/clip01/social-captions", json={
            "language": "en", "count": 5,
            "custom_instructions": {"include_hashtags": False},
        })
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["data"]["captions"][0]["hashtags"], [])

    def test_06_custom_tone_and_instructions(self):
        r = self.client.post(f"/api/jobs/{self.job['id']}/clips/clip01/social-captions", json={
            "language": "en", "count": 6,
            "custom_instructions": {"tone": "funny", "instructions": "Never mention this is an edited clip."},
        })
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["data"]["custom_instructions_applied"])

    def test_07_and_08_profile_crud_and_persistence(self):
        c = self.client.post("/api/caption-profiles", json={
            "name": "Gaming Creator", "creator_name": "Kai", "instagram_handle": "kaicenat", "tone": "engaging",
        })
        self.assertEqual(c.status_code, 200)
        pid = c.json()["profile"]["id"]
        self.assertEqual(c.json()["profile"]["instagram_handle"], "@kaicenat")

        u = self.client.put(f"/api/caption-profiles/{pid}", json={"youtube_channel": "Kai Live"})
        self.assertEqual(u.status_code, 200)
        self.assertEqual(u.json()["profile"]["youtube_channel"], "Kai Live")

        dup = self.client.post(f"/api/caption-profiles/{pid}/duplicate")
        self.assertEqual(dup.status_code, 200)
        dup_id = dup.json()["profile"]["id"]

        # Simulate restart / re-init DB and verify persistence
        db.init()
        lst = self.client.get("/api/caption-profiles").json()["profiles"]
        self.assertTrue(any(p["id"] == pid for p in lst))
        self.assertTrue(any(p["id"] == dup_id for p in lst))

        d = self.client.delete(f"/api/caption-profiles/{dup_id}")
        self.assertEqual(d.status_code, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
