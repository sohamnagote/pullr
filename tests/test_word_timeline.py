"""Test clip-relative GET/PUT /api/jobs/{jid}/clips/{cid}/transcript for clips starting after 7:00."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, ".")

os.environ["PEAKCUT_FETCH_MODEL"] = "0"
os.environ["PEAKCUT_UPDATE_CHECK"] = "0"
os.environ["PEAKCUT_ACCOUNTS"] = "0"


def main():
    with tempfile.TemporaryDirectory(prefix="klyp-wt-", ignore_cleanup_errors=True) as tmp:
        os.environ["PEAKCUT_DATA"] = tmp
        os.environ["DATABASE_URL"] = ""
        from fastapi.testclient import TestClient
        from studio import auth, db, jobs, server

        db.init()
        try:
            uid = auth.local_user().id
            jdir = Path(tmp) / "users" / uid / "jobs" / "j_wt_7min_clip"
            jdir.mkdir(parents=True, exist_ok=True)
            # Clip starts at 425.0s (7m05s) -> ends at 455.0s (7m35s)
            (jdir / "words.json").write_text(json.dumps([
                {"w": "Before", "s": 419.0, "e": 419.5},
                {"w": "Hello", "s": 425.5, "e": 426.1},
                {"w": "world", "s": 426.2, "e": 426.9},
            ]), encoding="utf-8")
            job = {
                "id": "j_wt_7min_clip",
                "user": uid,
                "kind": "video",
                "status": "done",
                "title": "Seven minute test",
                "dir": str(jdir),
                "source_path": str(jdir / "source.mp4"),
                "options": {"style": "clean", "layout": "blur"},
                "clips": [{
                    "id": "c01",
                    "start": 425.0,
                    "end": 455.0,
                    "style": "clean",
                    "layout": "blur",
                    "status": "done",
                }],
            }
            with TestClient(server.app, base_url="http://127.0.0.1") as client:
                with jobs._lock:
                    jobs._jobs[job["id"]] = job
                    jobs._by_user.setdefault(uid, {})[job["id"]] = job
                # 1. GET from words.json -> clip-relative times (0.5, 1.1), excluding words before clip start
                r1 = client.get("/api/jobs/j_wt_7min_clip/clips/c01/transcript")
                assert r1.status_code == 200, r1.text
                d1 = r1.json()
                assert d1["source"] == "words.json"
                assert len(d1["words"]) == 2, d1
                assert d1["words"][0]["w"] == "Hello" and d1["words"][0]["s"] == 0.5 and d1["words"][0]["e"] == 1.1, d1["words"]
                assert d1["words"][1]["w"] == "world" and d1["words"][1]["s"] == 1.2 and d1["words"][1]["e"] == 1.9, d1["words"]

                # 2. PUT clip-relative times with apply=true -> saves source times (425.0 + s) & queues render
                r2 = client.put("/api/jobs/j_wt_7min_clip/clips/c01/transcript", json={
                    "words": [
                        {"w": "Namaste", "s": 0.4, "e": 1.0},
                        {"w": "dosto", "s": 1.1, "e": 1.8},
                    ],
                    "apply": True,
                })
                assert r2.status_code == 200, r2.text
                d2 = r2.json()
                assert d2["queued"] is True, d2
                saved_cw = d2["clip"]["custom_words"]
                assert saved_cw[0]["s"] == 425.4 and saved_cw[0]["e"] == 426.0, saved_cw
                assert saved_cw[1]["s"] == 426.1 and saved_cw[1]["e"] == 426.8, saved_cw

                # 3. GET again -> returns custom_words back as clip-relative times
                r3 = client.get("/api/jobs/j_wt_7min_clip/clips/c01/transcript")
                assert r3.status_code == 200, r3.text
                d3 = r3.json()
                assert d3["source"] == "custom"
                assert d3["words"][0]["w"] == "Namaste" and d3["words"][0]["s"] == 0.4 and d3["words"][0]["e"] == 1.0, d3["words"]
        finally:
            db.engine.dispose()

    print("ALL WORD TIMELINE (>7:00) CHECKS PASSED")


if __name__ == "__main__":
    main()
