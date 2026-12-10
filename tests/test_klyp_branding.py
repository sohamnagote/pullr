"""Verify KLYP STUDIO branding, assets, config env precedence, and V1.0 tag preservation."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, ".")


def main():
    root = Path(__file__).resolve().parent.parent
    assert (root / "VERSION").read_text(encoding="utf-8").strip() == "1.1.0"

    # GitHub v1.0 tag preserved cleanly
    tag_sha = subprocess.check_output(["git", "rev-parse", "v1.0"], cwd=str(root), text=True).strip()
    assert tag_sha == "54316161dec3a950646eeb815d588147185db01a", f"v1.0 altered: {tag_sha}"
    remote_url = subprocess.check_output(["git", "remote", "get-url", "origin"], cwd=str(root), text=True).strip()
    assert "klyp-studio" in remote_url, f"Remote not updated: {remote_url}"

    # Brand assets & manifest
    manifest = json.loads((root / "web" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["short_name"] == "KLYP STUDIO"
    assert "KLYP STUDIO" in manifest["name"]
    for rel in ("favicon.svg", "logo.svg", "logo-light.svg", "icon-192.png", "icon-512.png", "klyp-studio.ico"):
        p = root / "web" / "brand" / rel
        assert p.is_file() and p.stat().st_size > 100, f"Missing brand asset: {p}"
    assert (root / "klyp-studio.ico").is_file()

    # HTML pages rebranded
    for pg in ("index.html", "landing.html", "auth.html", "admin.html", "legal.html", "reset.html"):
        html = (root / "web" / pg).read_text(encoding="utf-8")
        assert "KLYP STUDIO" in html, f"KLYP STUDIO missing in {pg}"

    # Liquid glass + motion assets present
    assert (root / "web" / "liquid-glass.css").is_file()
    assert (root / "web" / "motion-engine.js").is_file()

    os.environ["PEAKCUT_FETCH_MODEL"] = "0"
    os.environ["PEAKCUT_UPDATE_CHECK"] = "0"
    with tempfile.TemporaryDirectory(prefix="klyp-brand-", ignore_cleanup_errors=True) as tmp:
        os.environ["PEAKCUT_DATA"] = tmp
        os.environ["DATABASE_URL"] = ""
        os.environ["PEAKCUT_ACCOUNTS"] = "0"
        from fastapi.testclient import TestClient
        from studio import config, db, server, updates

        db.init()
        try:
            assert updates.REPO == "sohamnagote/klyp-studio"

            os.environ["PEAKCUT_TEST_KEY"] = "from_peakcut"
            os.environ["PULLR_TEST_KEY"] = "from_pullr"
            os.environ["KLYP_TEST_KEY"] = "from_klyp"
            assert config.env("PEAKCUT_TEST_KEY") == "from_klyp"
            os.environ.pop("KLYP_TEST_KEY")
            assert config.env("PEAKCUT_TEST_KEY") == "from_pullr"
            os.environ.pop("PULLR_TEST_KEY")
            assert config.env("PEAKCUT_TEST_KEY") == "from_peakcut"
            os.environ.pop("PEAKCUT_TEST_KEY")

            with TestClient(server.app, base_url="http://127.0.0.1") as client:
                hz = client.get("/healthz").json()
                assert hz.get("ok") is True and hz.get("app") == "klyp-studio", hz
        finally:
            db.engine.dispose()

    print("ALL KLYP STUDIO BRANDING CHECKS PASSED")


if __name__ == "__main__":
    main()
