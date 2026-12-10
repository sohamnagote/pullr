"""Isolated tests for PULLR Storage Management, Safe Original Deletion, Exact Calendar-Month Retention & Scheduler."""
from __future__ import annotations

import datetime as _dt
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="pullr_stor_ret_test_")
os.environ["PEAKCUT_DATA"] = _TMP
os.environ["PULLR_DATA"] = _TMP
os.environ["PEAKCUT_ACCOUNTS"] = "0"
os.environ["PEAKCUT_PUBLIC_URL"] = "http://127.0.0.1:8000"

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from studio import config, ctx, db, jobs, server, sources, storage  # noqa: E402


class TestStorageAndRetention(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()
        cls.client = TestClient(server.app, base_url="http://127.0.0.1:8000")
        cls.hdr = {"Origin": "http://127.0.0.1:8000"}
        cls.ext_dir = tempfile.mkdtemp(prefix="pullr_ext_ref_")

    @classmethod
    def tearDownClass(cls):
        storage.stop_scheduler()
        db.engine.dispose()
        shutil.rmtree(_TMP, ignore_errors=True)
        shutil.rmtree(cls.ext_dir, ignore_errors=True)

    def _make_source_with_job(self, tag: str, imported_at: float, size_bytes: int = 25000, managed: bool = True, active: bool = False):
        u_jobs = config.user_dir("u_local") / "jobs"
        jid = f"job_{tag}"
        jdir = u_jobs / jid
        (jdir / "clips").mkdir(parents=True, exist_ok=True)
        if managed:
            src_path = jdir / "source.mp4"
        else:
            src_path = Path(self.ext_dir) / f"{tag}_external.mp4"
        src_path.write_bytes(b"X" * size_bytes)
        clip_path = jdir / "clips" / "clip01.mp4"
        clip_path.write_bytes(b"C" * 12000)
        words_path = jdir / "words.json"
        words_path.write_text('[{"w":"hello","s":0.1,"e":0.5}]', encoding="utf-8")

        jobs._jobs[jid] = {
            "id": jid,
            "user": "u_local",
            "dir": str(jdir),
            "title": f"Test Video {tag}",
            "status": "running" if active else "done",
            "source_path": str(src_path),
            "clips": [{"id": "clip01", "file": "clip01.mp4", "status": "done", "start": 0.0, "end": 5.0}],
        }
        s = sources.upsert_source(
            "u_local", f"https://example.com/{tag}", f"Test Video {tag}",
            platform="gdrive", local_file_path=str(src_path), duration=30.0,
            words_path=str(words_path), file_size_bytes=size_bytes,
            drive_file_id=f"gd_{tag}",
        )
        with db.engine.begin() as c:
            c.execute(db.video_sources.update().where(db.video_sources.c.id == s["id"]).values(
                imported_at=imported_at, last_used_at=imported_at
            ))
        sources.record_batch("u_local", s["id"], jid, clip_count=1, intervals=[[0.0, 5.0]])
        return sources.get_source("u_local", s["id"]), jdir, src_path, clip_path, words_path

    def test_01_calendar_month_arithmetic_and_default_disabled(self):
        storage._retention_file().unlink(missing_ok=True)
        cfg = storage.get_retention_settings()
        self.assertFalse(cfg["enabled"])
        self.assertEqual(cfg["policy"], "never")

        # Jan 31 -> 1 calendar month -> Feb 28 (non-leap 2026) / Feb 29 (leap 2024)
        jan31_2026 = _dt.datetime(2026, 1, 31, 14, 30, 0).timestamp()
        out_1m = storage.add_calendar_months(jan31_2026, 1)
        dt_1m = _dt.datetime.fromtimestamp(out_1m)
        self.assertEqual((dt_1m.year, dt_1m.month, dt_1m.day), (2026, 2, 28))

        out_2m = storage.add_calendar_months(jan31_2026, 2)
        dt_2m = _dt.datetime.fromtimestamp(out_2m)
        self.assertEqual((dt_2m.year, dt_2m.month, dt_2m.day), (2026, 3, 31))

        jan31_2024 = _dt.datetime(2024, 1, 31, 14, 30, 0).timestamp()
        dt_leap = _dt.datetime.fromtimestamp(storage.add_calendar_months(jan31_2024, 1))
        self.assertEqual((dt_leap.year, dt_leap.month, dt_leap.day), (2024, 2, 29))

        self.assertIsNone(storage.calculate_deletion_timestamp(jan31_2026, "never"))
        self.assertAlmostEqual(storage.calculate_deletion_timestamp(1000.0, "1_week"), 1000.0 + 7 * 86400.0, places=2)
        self.assertAlmostEqual(storage.calculate_deletion_timestamp(1000.0, "custom", 10, "days"), 1000.0 + 10 * 86400.0, places=2)
        self.assertAlmostEqual(storage.calculate_deletion_timestamp(1000.0, "custom", 3, "weeks"), 1000.0 + 21 * 86400.0, places=2)

    def test_02_manual_delete_original_preserves_clips_vs_remove_completely(self):
        s, jdir, src_p, clip_p, words_p = self._make_source_with_job("manual1", time.time() - 1000, size_bytes=32000)

        # Manual "Delete Original Video" ONLY removes source binary; keeps clip, words, and source URL metadata
        r_del = self.client.post(f"/api/sources/{s['id']}/delete-original", headers=self.hdr)
        self.assertEqual(r_del.status_code, 200, r_del.text)
        res = r_del.json()
        self.assertTrue(res["ok"])
        self.assertEqual(res["reclaimed_bytes"], 32000)
        self.assertFalse(src_p.exists())
        self.assertTrue(clip_p.is_file())
        self.assertTrue(words_p.is_file())

        s_after = sources.get_source("u_local", s["id"])
        self.assertIsNotNone(s_after)
        self.assertTrue(s_after["original_deleted"])
        self.assertEqual(s_after["url"], "https://example.com/manual1")

        # External by-reference file MUST NOT be deleted from disk
        s_ext, _jd2, ext_p, clip_ext, _wp2 = self._make_source_with_job("extref1", time.time() - 1000, size_bytes=18000, managed=False)
        r_ext = self.client.post(f"/api/sources/{s_ext['id']}/delete-original", headers=self.hdr)
        self.assertEqual(r_ext.status_code, 200)
        self.assertEqual(r_ext.json()["status"], "unlinked_external")
        self.assertTrue(ext_p.is_file(), "External reference file on user disk must NEVER be deleted!")
        self.assertTrue(clip_ext.is_file())

        # Remove completely without delete_clips keeps clip files; with delete_clips removes job folder too
        s_rc1, _jd3, src3, clip3, _wp3 = self._make_source_with_job("rem1", time.time(), size_bytes=15000)
        r_rc1 = self.client.delete(f"/api/sources/{s_rc1['id']}?delete_files=true&delete_clips=false&confirmed=true", headers=self.hdr)
        self.assertEqual(r_rc1.status_code, 200)
        self.assertFalse(src3.exists())
        self.assertTrue(clip3.is_file())
        self.assertIsNone(sources.get_source("u_local", s_rc1["id"]))

        s_rc2, jd4, src4, clip4, _wp4 = self._make_source_with_job("rem2", time.time(), size_bytes=15000)
        r_rc2 = self.client.delete(f"/api/sources/{s_rc2['id']}?delete_files=true&delete_clips=true&confirmed=true", headers=self.hdr)
        self.assertEqual(r_rc2.status_code, 200)
        self.assertFalse(src4.exists())
        self.assertFalse(clip4.exists())

    def test_03_auto_retention_protection_active_job_bulk_and_persistence(self):
        now_t = time.time()
        old_t = now_t - (40 * 86400)  # 40 days old
        warn_t = now_t - (5 * 86400)  # 2 days left under 1_week

        s_due, _, src_due, clip_due, _ = self._make_source_with_job("due1", old_t, size_bytes=40000)
        s_keep, _, src_keep, _, _ = self._make_source_with_job("keep1", old_t, size_bytes=40000)
        s_excl, _, src_excl, _, _ = self._make_source_with_job("excl1", old_t, size_bytes=40000)
        s_act, _, src_act, _, _ = self._make_source_with_job("act1", old_t, size_bytes=40000, active=True)
        s_warn, _, src_warn, _, _ = self._make_source_with_job("warn1", warn_t, size_bytes=20000)
        s_ext, _, src_ext, _, _ = self._make_source_with_job("ext_auto", old_t, size_bytes=20000, managed=False)

        # Protect s_keep and s_excl
        self.assertEqual(self.client.post(f"/api/sources/{s_keep['id']}/protection", json={"keep_forever": True}, headers=self.hdr).status_code, 200)
        self.assertEqual(self.client.post(f"/api/sources/{s_excl['id']}/protection", json={"exclude_auto_delete": True}, headers=self.hdr).status_code, 200)

        # Active job blocked on manual delete too (409 Conflict)
        self.assertEqual(self.client.post(f"/api/sources/{s_act['id']}/delete-original", headers=self.hdr).status_code, 409)

        # Save retention rule via API & test persistence across reload
        r_save = self.client.put("/api/storage/retention", json={
            "enabled": True, "policy": "1_week", "anchor": "imported", "warning_window": "3d", "paused": True,
        }, headers=self.hdr)
        self.assertEqual(r_save.status_code, 200)

        # Paused scheduler skips non-forced run
        r_paused = self.client.post("/api/storage/run-cleanup", json={"force": False}, headers=self.hdr)
        self.assertEqual(r_paused.json().get("skipped"), "paused")
        self.assertTrue(src_due.is_file())

        # Unpause and execute cleanup: s_due is deleted (reclaiming 40000B), protected/active/external untouched, s_warn triggers warning
        self.client.put("/api/storage/retention", json={"paused": False}, headers=self.hdr)
        r_clean = self.client.post("/api/storage/run-cleanup", json={"force": True}, headers=self.hdr)
        self.assertEqual(r_clean.status_code, 200)
        cj = r_clean.json()
        self.assertEqual(cj["deleted"], 1)
        self.assertEqual(cj["reclaimed_bytes"], 40000)
        self.assertGreaterEqual(cj["warned"], 1)
        self.assertFalse(src_due.exists())
        self.assertTrue(clip_due.is_file(), "Auto-delete must NEVER delete generated clips!")
        self.assertTrue(src_keep.is_file())
        self.assertTrue(src_excl.is_file())
        self.assertTrue(src_act.is_file())
        self.assertTrue(src_ext.is_file())
        self.assertTrue(src_warn.is_file())

        # Missing file on disk handled gracefully + Bulk delete test
        src_warn.unlink()
        s_bulk, _, src_bulk, clip_bulk, _ = self._make_source_with_job("bulk1", now_t, size_bytes=22000)
        r_bulk = self.client.post("/api/storage/bulk-delete", json={
            "source_ids": [s_warn["id"], s_bulk["id"]], "mode": "delete_original",
        }, headers=self.hdr)
        self.assertEqual(r_bulk.status_code, 200)
        self.assertEqual(r_bulk.json()["reclaimed_bytes"], 22000)
        self.assertFalse(src_bulk.exists())
        self.assertTrue(clip_bulk.is_file())

        # Dashboard + History verification + restart/re-init persistence check
        r_dash = self.client.get("/api/storage/dashboard")
        self.assertEqual(r_dash.status_code, 200)
        dj = r_dash.json()
        self.assertIn("breakdown", dj)
        self.assertGreater(len(dj["history"]), 0)
        self.assertEqual(dj["retention"]["policy"], "1_week")
        db.init()  # Simulate restart DB migration check -> preserves everything!
        self.assertEqual(storage.get_retention_settings()["policy"], "1_week")
        self.assertGreater(len(storage.list_deletion_history("u_local")), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
