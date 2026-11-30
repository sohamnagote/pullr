"""Tests for Caption Model Quality tiers, validation, and API endpoints."""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("PEAKCUT_ACCOUNTS", "0")
os.environ.setdefault("PEAKCUT_AI_KEY", "test-key")
os.environ.setdefault("PEAKCUT_AI_BASE_URL", "http://127.0.0.1:9/v1")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient
from studio import ai, brain, db, server


class TestModelQuality(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()
        cls.client = TestClient(server.app, base_url="http://127.0.0.1:8765", headers={"Origin": "http://127.0.0.1:8765"})

    def test_01_quality_tier_endpoints(self):
        r = self.client.put("/api/ai/caption-quality", json={"tier": "balanced"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["tier"], "balanced")

        r2 = self.client.get("/api/ai/caption-quality")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["tier"], "balanced")

        # Restore maximum
        r3 = self.client.put("/api/ai/caption-quality", json={"tier": "maximum"})
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r3.json()["tier"], "maximum")

    def test_02_mandatory_validation_enforced(self):
        res = brain.generate_social_publishing_captions(
            transcript="When I started my first business I had almost nothing and learned fast.",
            title="Starting a Business",
            platform="reels",
            language="en",
            count=5,
            custom_instructions={
                "creator_name": "Alex",
                "instagram_handle": "alexcreates",
                "include_instagram_handle": True,
                "include_creator_mention": True,
                "include_hashtags": True,
                "custom_hashtags": "#founder #startup",
                "max_hashtags": 3,
            },
        )
        self.assertTrue(res["custom_instructions_applied"])
        self.assertIn(res["validation_status"], ("passed", "corrected"))
        self.assertEqual(len(res["captions"]), 5)
        for c in res["captions"]:
            self.assertIn("@alexcreates", c["main_caption"])
            self.assertLessEqual(len(c["hashtags"]), 3)


if __name__ == "__main__":
    unittest.main()
