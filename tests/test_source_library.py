"""Tests for Video Source Library: persistence, URL deduplication, reuse, and batch tracking."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("PEAKCUT_ACCOUNTS", "0")
os.environ.setdefault("PEAKCUT_AI_KEY", "test-key")
os.environ.setdefault("PEAKCUT_AI_BASE_URL", "http://127.0.0.1:9/v1")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio import config, db, sources


class TestSourceLibrary(unittest.TestCase):
    def test_01_upsert_and_dedup_youtube_url(self):
        uid = "u_src_test"
        s1 = sources.upsert_source(uid, "https://youtu.be/dQw4w9WgXcQ", title="Test Video", duration=120.0)
        s2 = sources.upsert_source(uid, "https://www.youtube.com/watch?v=dQw4w9WgXcQ", title="Updated Title")
        self.assertEqual(s1["id"], s2["id"])
        self.assertEqual(s2["title"], "Updated Title")
        self.assertEqual(s2["platform"], "youtube")

        b1 = sources.record_batch(uid, s1["id"], "job_1", clip_count=4)
        b2 = sources.record_batch(uid, s1["id"], "job_2", clip_count=3)
        self.assertEqual(b1["batch_num"], 1)
        self.assertEqual(b2["batch_num"], 2)

        got = sources.get_source(uid, s1["id"])
        self.assertEqual(got["clip_count"], 7)
        self.assertEqual(len(got["batches"]), 2)

        self.assertTrue(sources.delete_source(uid, s1["id"]))
        self.assertIsNone(sources.get_source(uid, s1["id"]))


if __name__ == "__main__":
    db.init()
    unittest.main()
