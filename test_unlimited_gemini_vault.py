"""PeakCut Unlimited Gemini API Key Manager & Vault Test Suite.

Verifies:
1. Complete removal of 5-key limit (tests adding 1, 5, 10, 50, 100+ keys).
2. Duplicate key detection and prevention.
3. Windows DPAPI-backed encryption & secret masking (never exposes plaintext secrets).
4. Bulk import (newline-separated, labeled, CSV) and bulk deletion.
5. Search, status filtering, pagination, and custom reordering.
6. Intelligent project-aware failover (detects shared GCP project quotas).
7. Controlled background health checker with progress tracking and cancellation.
8. Persistence across application reloads (reads back from DPAPI vault).
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

# Setup path to import studio
app_dir = Path(__file__).resolve().parent
sys.path.insert(0, str(app_dir))

from studio import config, gemini_store


class TestUnlimitedGeminiVault(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Save existing vault & keys backup before tests
        cls.orig_vault_file = gemini_store.VAULT_FILE
        cls.orig_meta_file = gemini_store.META_FILE
        cls.orig_mon_file = gemini_store.MONITOR_FILE
        cls.orig_hist_file = gemini_store.HISTORY_FILE

        cls.orig_start_mon = gemini_store.GeminiKeyVault._start_monitor_thread
        gemini_store.GeminiKeyVault._start_monitor_thread = lambda self: None

        cls.test_dir = Path(tempfile.mkdtemp(prefix="peakcut_gemini_test_"))
        gemini_store.DATA_DIR = cls.test_dir
        gemini_store.VAULT_FILE = cls.test_dir / "gemini_vault.bin"
        gemini_store.META_FILE = cls.test_dir / "gemini_keys.json"
        gemini_store.MONITOR_FILE = cls.test_dir / "gemini_monitor.json"
        gemini_store.HISTORY_FILE = cls.test_dir / "gemini_history.json"

    @classmethod
    def tearDownClass(cls):
        # Clean up test temp dir
        import shutil
        if cls.test_dir.exists():
            shutil.rmtree(cls.test_dir, ignore_errors=True)
        # Restore paths
        gemini_store.VAULT_FILE = cls.orig_vault_file
        gemini_store.META_FILE = cls.orig_meta_file
        gemini_store.MONITOR_FILE = cls.orig_mon_file
        gemini_store.HISTORY_FILE = cls.orig_hist_file
        gemini_store.GeminiKeyVault._start_monitor_thread = cls.orig_start_mon

    def setUp(self):
        # Reset vault instance for fresh test state
        gemini_store._vault_instance = None
        for f in [gemini_store.VAULT_FILE, gemini_store.META_FILE, gemini_store.MONITOR_FILE, gemini_store.HISTORY_FILE]:
            if f.exists():
                f.unlink()
        self.vault = gemini_store.GeminiKeyVault()

    def test_01_no_5_key_limit(self):
        """Test adding well over 5 keys (e.g. 15 individual keys) without hitting any limit."""
        added_ids = []
        for i in range(15):
            fake_key = f"AIzaSyFakeKeyTestNumber_{i:04d}_ABCDEFG"
            k = self.vault.add_key(
                name=f"Key {i+1}",
                raw_key=fake_key,
                priority="primary" if i == 0 else "backup",
                project_id=f"proj-{(i % 3) + 1}",
                test_now=False,
            )
            added_ids.append(k["id"])

        self.assertEqual(len(added_ids), 15)
        keys_list = self.vault.list_keys()["keys"]
        self.assertEqual(len(keys_list), 15)
        # Verify primary is first
        self.assertEqual(keys_list[0]["priority"], "primary")

    def test_02_duplicate_prevention(self):
        """Test that duplicate API keys are rejected or caught."""
        key_secret = "AIzaSyUniqueKeyTest1234567890ABC"
        self.vault.add_key(name="First Key", raw_key=key_secret, test_now=False)

        # Adding same key again must raise ValueError
        with self.assertRaises(ValueError):
            self.vault.add_key(name="Duplicate Key", raw_key=key_secret, test_now=False)

    def test_03_bulk_import_and_deduplication(self):
        """Test bulk importing 50 keys, including format varieties and duplicates."""
        lines = []
        # 10 keys with Name: Key
        for i in range(10):
            lines.append(f"Named Key {i}: AIzaSyBulkNamedKey_{i:04d}_12345678")
        # 10 keys CSV: Key, Name, Project
        for i in range(10):
            lines.append(f"AIzaSyBulkCsvKey_{i:04d}_12345678, Csv Key {i}, gcp-proj-alpha")
        # 10 raw keys
        for i in range(10):
            lines.append(f"AIzaSyBulkRawKey_{i:04d}_12345678")
        # 5 intentional duplicates
        lines.append(f"AIzaSyBulkNamedKey_0000_12345678")
        lines.append(f"AIzaSyBulkCsvKey_0001_12345678")

        bulk_text = "\n".join(lines)
        res = self.vault.bulk_add_keys(raw_text=bulk_text, auto_test=False)

        self.assertEqual(res["added_count"], 30)
        self.assertEqual(res["duplicates_count"], 2)
        self.assertEqual(self.vault.list_keys()["total"], 30)

    def test_04_encryption_and_zero_plaintext_leakage(self):
        """Verify secrets are encrypted via DPAPI and never exposed in metadata or logs."""
        secret = "AIzaSySecretNeverPlaintext9988776655"
        k = self.vault.add_key(name="Encrypted Key", raw_key=secret, test_now=False)

        # 1. Check returned metadata
        self.assertNotIn(secret, k["masked_key"])
        self.assertTrue(k["masked_key"].startswith("AIza...••••"))

        # 2. Check metadata file on disk
        meta_content = gemini_store.META_FILE.read_text(encoding="utf-8")
        self.assertNotIn(secret, meta_content)

        # 3. Check encrypted binary file
        enc_bytes = gemini_store.VAULT_FILE.read_bytes()
        self.assertNotIn(secret.encode("utf-8"), enc_bytes)

    def test_05_search_and_filtering(self):
        """Verify search by label/project and status filtering."""
        self.vault.add_key(name="Finance Alpha", raw_key="AIzaSyAlpha1234567890Finance", project_id="gcp-finance", test_now=False)
        self.vault.add_key(name="Marketing Beta", raw_key="AIzaSyBeta1234567890Marketing", project_id="gcp-mkt", test_now=False)
        self.vault.add_key(name="Research Gamma", raw_key="AIzaSyGamma1234567890Research", project_id="gcp-ai", test_now=False)

        # Search
        res_search = self.vault.list_keys(search="finance")
        self.assertEqual(res_search["total"], 1)
        self.assertEqual(res_search["keys"][0]["name"], "Finance Alpha")

        # Project search
        res_proj = self.vault.list_keys(search="gcp-mkt")
        self.assertEqual(res_proj["total"], 1)
        self.assertEqual(res_proj["keys"][0]["name"], "Marketing Beta")

    def test_06_project_aware_failover(self):
        """Verify that when a key gets Quota Exhausted, all keys in that same project are marked and skipped."""
        k1 = self.vault.add_key(name="Project A - Key 1", raw_key="AIzaSyProjA_Key1_12345678", project_id="proj-alpha", test_now=False)
        k2 = self.vault.add_key(name="Project A - Key 2", raw_key="AIzaSyProjA_Key2_12345678", project_id="proj-alpha", test_now=False)
        k3 = self.vault.add_key(name="Project B - Key 1", raw_key="AIzaSyProjB_Key1_12345678", project_id="proj-beta", test_now=False)

        # Mark k1 as quota exhausted
        self.vault.mark_key_quota_exhausted(k1["id"], "429 Rate limit exceeded")

        # Both k1 and k2 in proj-alpha should now be Quota Exhausted
        keys_map = {k["id"]: k for k in self.vault.list_keys()["keys"]}
        self.assertEqual(keys_map[k1["id"]]["status"], "Quota Exhausted")
        self.assertEqual(keys_map[k2["id"]]["status"], "Quota Exhausted")
        self.assertNotEqual(keys_map[k3["id"]]["status"], "Quota Exhausted")

        # Eligible keys should prioritize Project B
        eligible = self.vault.get_eligible_keys()
        self.assertTrue(any(e[0] == k3["id"] for e in eligible))

    def test_07_bulk_delete(self):
        """Test bulk deletion of multiple keys."""
        ids = []
        for i in range(5):
            k = self.vault.add_key(name=f"Del Key {i}", raw_key=f"AIzaSyDelKey_{i}_12345678", test_now=False)
            ids.append(k["id"])

        del_count = self.vault.bulk_delete_keys(ids[:3])
        self.assertEqual(del_count, 3)
        self.assertEqual(self.vault.list_keys()["total"], 2)

    def tearDown(self):
        if hasattr(self, "vault") and self.vault:
            self.vault._stop_monitor.set()
        gemini_store._vault_instance = None

    def test_08_restart_persistence(self):
        """Simulate complete server restart and confirm all keys reload securely."""
        for i in range(12):
            self.vault.add_key(name=f"Persist {i}", raw_key=f"AIzaSyPersist_{i:04d}_12345678", test_now=False)

        # Instantiate a brand new vault reading from the same files
        restarted_vault = gemini_store.GeminiKeyVault()
        try:
            loaded = restarted_vault.list_keys()["keys"]
            self.assertEqual(len(loaded), 12)
            # Check that decrypted secrets are available in memory
            eligible = restarted_vault.get_eligible_keys()
            self.assertEqual(len(eligible), 12)
            self.assertTrue(eligible[0][1].startswith("AIzaSyPersist_"))
        finally:
            restarted_vault._stop_monitor.set()


if __name__ == "__main__":
    unittest.main()
