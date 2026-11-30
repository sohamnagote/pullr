"""End-to-end tests for Bulk Video Link Import, Validation, Batch Queue, and Repaired Source Reuse."""
import json
import os
import tempfile
import unittest
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="pullr_bulk_test_")
os.environ["PEAKCUT_DATA"] = _TMP
os.environ["PULLR_DATA"] = _TMP

from studio import brain, bulk, ctx, db, jobs, sources  # noqa: E402


class TestBulkAndReuse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()
        cls.uid = "u_local"

    def test_01_bulk_validation_duplicates_invalid_and_existing(self):
        # Pre-seed an existing source
        existing = sources.upsert_source(
            self.uid,
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            title="Existing Demo",
            platform="youtube",
            duration=212.0,
        )
        raw = "\n".join([
            "https://www.youtube.com/watch?v=VIDEO000001",
            "https://youtu.be/VIDEO000001",  # canonical duplicate of VIDEO000001
            "https://www.youtube.com/shorts/VIDEO000002",
            "https://www.youtube.com/watch?v=VIDEO000003, https://www.twitch.tv/videos/123456789",
            "https://kick.com/streamer/videos/abc123",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",  # already imported!
            "not-a-valid-url",
            "https://vimeo.com/999999",  # unsupported platform
        ])
        res = bulk.validate_links(self.uid, raw, check_accessibility=False)
        s = res["summary"]
        self.assertEqual(s["total"], 9)
        self.assertEqual(s["ready"], 5)
        self.assertEqual(s["duplicate"], 1)
        self.assertEqual(s["already_imported"], 1)
        self.assertEqual(s["invalid"], 1)
        self.assertEqual(s["unsupported"], 1)

        ex_item = next(x for x in res["items"] if x["validation_status"] == "Already Imported")
        self.assertEqual(ex_item["source_id"], existing["id"])
        self.assertEqual(ex_item["action"], "more_clips")

    def test_02_source_reuse_avoids_previous_intervals_and_preserves_batches(self):
        # Create a temporary cached video + words.json
        src_dir = Path(_TMP) / "cached_vid"
        src_dir.mkdir(parents=True, exist_ok=True)
        vid = src_dir / "source.mp4"
        vid.write_bytes(b"fake-mp4-bytes")
        words = src_dir / "words.json"
        words.write_text(json.dumps([{"w": "hello", "s": 1.0, "e": 1.5}]), encoding="utf-8")

        srec = sources.upsert_source(
            self.uid,
            "https://www.youtube.com/watch?v=REUSE123456",
            title="Reuse Test Video",
            platform="youtube",
            local_file_path=str(vid),
            duration=300.0,
            words_path=str(words),
        )
        # Record Batch 1 intervals
        sources.record_batch(
            self.uid,
            srec["id"],
            "job_batch1",
            clip_count=2,
            options={"max_clips": 2},
            intervals=[[10.0, 40.0], [100.0, 140.0]],
        )
        used = sources.used_intervals(self.uid, srec["id"])
        self.assertEqual(used, [[10.0, 40.0], [100.0, 140.0]])

        # Verify overlap avoidance logic
        self.assertTrue(brain._overlaps_avoid(12.0, 38.0, used))
        self.assertFalse(brain._overlaps_avoid(160.0, 195.0, used))

        # Create Batch 2 via create_more_clips_from_source
        with ctx.as_user(self.uid):
            job2 = jobs.create_more_clips_from_source(
                self.uid,
                srec["id"],
                options={"max_clips": 3, "min_len": 15, "max_len": 45, "focus": "funny reactions"},
            )
        self.assertNotEqual(job2["id"], "job_batch1")
        self.assertEqual(job2["source"]["type"], "file")
        self.assertEqual(job2["source"]["path"], str(vid))
        self.assertEqual(job2["options"].get("avoid_intervals"), [[10.0, 40.0], [100.0, 140.0]])
        self.assertTrue(job2["options"].get("cached_words"))
        self.assertFalse(job2["options"].get("force", False))
        self.assertTrue((Path(job2["dir"]) / "words.json").is_file())

    def test_03_bulk_batch_pause_resume_cancel_and_idempotency(self):
        items = [
            {"raw_url": "https://www.youtube.com/watch?v=BATCH000001", "canonical_url": "https://www.youtube.com/watch?v=BATCH000001", "platform": "youtube", "action": "import", "validation_status": "Ready to Import"},
            {"raw_url": "https://www.youtube.com/watch?v=BATCH000002", "canonical_url": "https://www.youtube.com/watch?v=BATCH000002", "platform": "youtube", "action": "import", "validation_status": "Ready to Import"},
        ]
        with ctx.as_user(self.uid):
            b1 = bulk.create_bulk_batch(self.uid, items, options={"max_clips": 3}, client_token="tok_idem_1")
            b2 = bulk.create_bulk_batch(self.uid, items, options={"max_clips": 3}, client_token="tok_idem_1")
            self.assertEqual(b1["id"], b2["id"])
            self.assertEqual(b1["total"], 2)

            paused = bulk.pause_batch(self.uid, b1["id"])
            self.assertEqual(paused["status"], "paused")

            resumed = bulk.resume_batch(self.uid, b1["id"])
            self.assertEqual(resumed["status"], "running")

            cancelled = bulk.cancel_batch(self.uid, b1["id"])
            self.assertEqual(cancelled["status"], "cancelled")


if __name__ == "__main__":
    unittest.main(verbosity=2)
