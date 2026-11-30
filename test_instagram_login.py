"""Tests for Instagram API with Instagram Login integration, DPAPI token storage, and Reel publishing."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

app_dir = Path(__file__).resolve().parent
sys.path.insert(0, str(app_dir))

from studio import accounts, config, ctx, posting


class TestInstagramLogin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.orig_data_dir = config.DATA_DIR
        cls.test_dir = Path(tempfile.mkdtemp(prefix="peakcut_ig_test_"))
        config.DATA_DIR = cls.test_dir

    @classmethod
    def tearDownClass(cls):
        import shutil
        config.DATA_DIR = cls.orig_data_dir
        if cls.test_dir.exists():
            shutil.rmtree(cls.test_dir, ignore_errors=True)

    def setUp(self):
        self._ctx = ctx.as_user("local_test")
        self._ctx.__enter__()

    def tearDown(self):
        self._ctx.__exit__(None, None, None)

    def test_01_env_config_and_oauth_url(self):
        env_map = {
            "INSTAGRAM_APP_ID": "1234567890",
            "INSTAGRAM_APP_SECRET": "super_secret_ig_app",
            "INSTAGRAM_REDIRECT_URI": "https://my-tunnel.trycloudflare.com/oauth/instagram/callback",
        }
        with patch.dict(os.environ, env_map, clear=False):
            cid, sec = accounts.app_keys("instagram")
            self.assertEqual(cid, "1234567890")
            self.assertEqual(sec, "super_secret_ig_app")
            self.assertEqual(accounts.redirect_for("instagram"), "https://my-tunnel.trycloudflare.com/oauth/instagram/callback")
            url = accounts.connect_url("instagram")
            self.assertTrue(url.startswith("https://api.instagram.com/oauth/authorize?"))
            self.assertIn("instagram_business_basic", url)
            self.assertIn("instagram_business_content_publish", url)
            self.assertIn("enable_fb_login=false", url)
            # Secret must never appear in connect URL or apps_public()
            self.assertNotIn("super_secret_ig_app", url)
            pub = accounts.apps_public()["instagram"]
            self.assertNotIn("super_secret_ig_app", json.dumps(pub))
            self.assertTrue(pub["https"])

    def test_02_oauth_state_csrf_validation(self):
        with self.assertRaises(ValueError):
            accounts.connect_finish("instagram", "some_code", "invalid_or_missing_state")

        # Valid state for youtube must be rejected for instagram
        yt_state = accounts._new_state("youtube")
        with self.assertRaises(ValueError):
            accounts.connect_finish("instagram", "some_code", yt_state)

    def test_03_callback_creator_account_and_dpapi_storage(self):
        env_map = {
            "INSTAGRAM_APP_ID": "1234567890",
            "INSTAGRAM_APP_SECRET": "super_secret_ig_app",
            "INSTAGRAM_REDIRECT_URI": "https://my-tunnel.trycloudflare.com/oauth/instagram/callback",
        }
        with patch.dict(os.environ, env_map, clear=False):
            st = accounts._new_state("instagram")

            short_resp = MagicMock(status_code=200, json=lambda: {"access_token": "SHORT_TOK", "permissions": "instagram_business_basic,instagram_business_content_publish"})
            long_resp = MagicMock(status_code=200, json=lambda: {"access_token": "LONG_SECRET_TOKEN_XYZ", "expires_in": 5184000})
            me_resp = MagicMock(status_code=200, json=lambda: {
                "user_id": "17841400000123",
                "username": "creator_demo",
                "account_type": "MEDIA_CREATOR",
                "profile_picture_url": "https://cdn.instagram.com/pic.jpg",
            })

            with patch("httpx.post", return_value=short_resp):
                with patch("httpx.get", side_effect=[long_resp, me_resp]):
                    acc = accounts.connect_finish("instagram", "AUTH_CODE_123#_", st)

            self.assertEqual(acc["name"], "@creator_demo")
            self.assertEqual(acc["detail"], "Creator account")
            self.assertEqual(acc["picture"], "https://cdn.instagram.com/pic.jpg")

            # Verify token is DPAPI-encrypted on disk and NOT exposed in list_accounts()
            raw_file = (accounts._dir() / "accounts.json").read_text(encoding="utf-8")
            self.assertNotIn("LONG_SECRET_TOKEN_XYZ", raw_file)
            self.assertIn("DPAPI:", raw_file)

            pub_list = accounts.list_accounts()
            self.assertNotIn("LONG_SECRET_TOKEN_XYZ", json.dumps(pub_list))
            self.assertEqual(pub_list[0]["picture"], "https://cdn.instagram.com/pic.jpg")
            self.assertFalse(pub_list[0]["expired"])

    def test_04_personal_account_rejected(self):
        st = accounts._new_state("instagram")
        short_resp = MagicMock(status_code=200, json=lambda: {"access_token": "SHORT_TOK", "permissions": "instagram_business_basic,instagram_business_content_publish"})
        long_resp = MagicMock(status_code=200, json=lambda: {"access_token": "LONG_TOK", "expires_in": 5184000})
        me_resp = MagicMock(status_code=200, json=lambda: {"user_id": "999", "username": "personal_user", "account_type": "PERSONAL"})
        with patch.dict(os.environ, {"INSTAGRAM_APP_ID": "1234", "INSTAGRAM_APP_SECRET": "sec"}, clear=False):
            with patch("httpx.post", return_value=short_resp):
                with patch("httpx.get", side_effect=[long_resp, me_resp]):
                    with self.assertRaises(ValueError) as ctx_err:
                        accounts.connect_finish("instagram", "CODE", st)
                    self.assertIn("Creator or Business", str(ctx_err.exception))

    def test_05_reel_publishing_and_expired_token(self):
        # Expired token raises clear reconnect error
        expired_acc = {"id": "ig_1", "platform": "instagram", "user_id": "1", "token": "OLD_TOK", "token_time": time.time() - 90 * 86400, "expires": time.time() - 10}
        with self.assertRaises(RuntimeError) as err:
            accounts._ig_token(expired_acc)
        self.assertIn("Reconnect", str(err.exception))

        # Valid token Reel publish workflow (2-step container + media_publish)
        valid_acc = {"id": "ig_1", "platform": "instagram", "user_id": "178414", "token": "VALID_TOK", "token_time": time.time(), "expires": time.time() + 86400}
        clip_path = self.test_dir / "clip.mp4"
        clip_path.write_bytes(b"fake_mp4_bytes")

        box_resp = MagicMock(status_code=200, json=lambda: {"id": "container_777"})
        status_resp = MagicMock(status_code=200, json=lambda: {"status_code": "FINISHED"})
        pub_resp = MagicMock(status_code=200, json=lambda: {"id": "media_888"})
        link_resp = MagicMock(status_code=200, json=lambda: {"permalink": "https://www.instagram.com/reel/XYZ/"})

        with patch.object(config, "PUBLIC_URL", "https://my-tunnel.trycloudflare.com"):
            with patch("httpx.post", side_effect=[box_resp, pub_resp]):
                with patch("httpx.get", side_effect=[status_resp, link_resp]):
                    rid, url = accounts.instagram_upload(valid_acc, clip_path, "Test Reel #viral", job_id="job1")
                    self.assertEqual(rid, "media_888")
                    self.assertEqual(url, "https://www.instagram.com/reel/XYZ/")


if __name__ == "__main__":
    unittest.main()
