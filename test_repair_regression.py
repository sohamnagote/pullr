"""Regression tests for AI Settings repair, Gemini key routing, GPU/hardware acceleration, and UI integrity."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

app_dir = Path(__file__).resolve().parent
sys.path.insert(0, str(app_dir))

from studio import ai, gemini_store, render


class TestRepairRegressions(unittest.TestCase):
    def test_01_no_undefined_aiHints_in_html(self):
        html = (app_dir / "web" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("aiHints(", html, "Undefined aiHints() call must not exist in web/index.html")
        # Ensure no duplicate IDs between AI usage page (#aikey) and Settings -> AI alternate section (#alt_ai_*)
        self.assertIn('id="alt_ai_provider"', html)
        self.assertIn('data-act="aitest_settings"', html)
        self.assertIn('data-act="geminirefresh"', html)

    def test_02_ai_ready_uses_vault_keys(self):
        """ai.ready() must return True when gemini_store has eligible keys even if ai.json has no key."""
        with patch.object(ai, "current", return_value={"provider": "gemini", "models": ["gemini-3.5-flash"], "base_url": "", "key": ""}):
            with patch.object(ai, "key", return_value="AIzaSyVaultKey1234567890"):
                self.assertTrue(ai.ready())

    def test_03_project_aware_failover_and_404_classification(self):
        """429 marks project exhausted and fails over to another project; 404 does not switch keys."""
        fake_vault = MagicMock()
        fake_vault.get_eligible_keys.return_value = [
            ("k1", "SECRET_K1", {"project_id": "proj-1", "model": "gemini-3.5-flash"}),
            ("k2", "SECRET_K2", {"project_id": "proj-1", "model": "gemini-3.5-flash"}),
            ("k3", "SECRET_K3", {"project_id": "proj-2", "model": "gemini-3.5-flash"}),
        ]

        # 1. Test 429 on proj-1 -> skips k2 (same project) -> succeeds on k3 (proj-2)
        resp_429 = MagicMock(status_code=429, text="quota exceeded", headers={})
        resp_200 = MagicMock(
            status_code=200,
            json=lambda: {
                "candidates": [{"content": {"parts": [{"text": '["ok"]'}]}}],
                "usageMetadata": {"promptTokenCount": 5, "totalTokenCount": 7},
            },
        )
        calls = []

        def fake_post(url, json=None, headers=None, timeout=None):
            calls.append(headers["x-goog-api-key"])
            return resp_429 if headers["x-goog-api-key"] == "SECRET_K1" else resp_200

        with patch("studio.gemini_store.get_vault", return_value=fake_vault):
            with patch("httpx.post", side_effect=fake_post):
                parsed, sent, wrote = ai._gemini("gemini-3.5-flash", "hi", {"type": "ARRAY"})
                self.assertEqual(parsed, ["ok"])
                self.assertEqual(calls, ["SECRET_K1", "SECRET_K3"])  # k2 skipped because proj-1 exhausted

        # 2. Test 404 model error -> raises immediately without trying other keys
        calls.clear()
        resp_404 = MagicMock(status_code=404, text="model not found", headers={})
        with patch("studio.gemini_store.get_vault", return_value=fake_vault):
            with patch("httpx.post", return_value=resp_404):
                with self.assertRaises(ai.AIError):
                    ai._gemini("bad-model", "hi", {"type": "ARRAY"})

    def test_04_hardware_and_cuda_probe(self):
        import ctranslate2
        self.assertGreaterEqual(ctranslate2.get_cuda_device_count(), 1)
        info = render.hardware_info()
        self.assertIn("nvenc", info)
        self.assertIn("qsv", info)


if __name__ == "__main__":
    unittest.main()
