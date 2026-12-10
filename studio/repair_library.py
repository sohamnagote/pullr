"""
KLYP STUDIO Library Repair & Data Reconciliation Utility
Safely inspects existing jobs on disk, reconciles rendered clips, recovers missing thumbnails,
and fixes stale running jobs.
"""

import sys
import os
import json
from pathlib import Path

# Ensure repo root is on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from studio import config, media, render

def repair_all_jobs():
    print("=" * 60)
    print("  PEAKCUT LIBRARY REPAIR & RECONCILIATION")
    print("=" * 60)
    
    users_dir = config.USERS_DIR
    recovered_clips = 0
    generated_thumbs = 0
    repaired_jobs = 0

    for user_dir in users_dir.iterdir():
        if not user_dir.is_dir():
            continue
        jobs_dir = user_dir / "jobs"
        if not jobs_dir.is_dir():
            continue

        for jdir in sorted(jobs_dir.iterdir()):
            if not jdir.is_dir():
                continue
            job_file = jdir / "job.json"
            if not job_file.is_file():
                continue

            try:
                job = json.loads(job_file.read_text(encoding="utf-8"))
            except Exception as e:
                print(f"[WARN] Failed to read {job_file}: {e}")
                continue

            jid = job.get("id", jdir.name)
            clips_dir = jdir / "clips"
            dirty = False

            print(f"\nProcessing Job: {jid} ({job.get('title', 'Untitled')})")
            print(f"  Current Status: {job.get('status')} | Stage: {job.get('stage')}")

            # Reconcile clips
            clips = job.get("clips", [])
            for c in clips:
                cid = c.get("id")
                mp4 = clips_dir / f"{cid}.mp4"
                jpg = clips_dir / f"{cid}.jpg"

                if mp4.is_file() and mp4.stat().st_size > 1000:
                    try:
                        probe_res = media.probe(mp4)
                        dur = probe_res.get("duration", 0)
                        if dur > 0:
                            if c.get("status") != "done" or c.get("file") != f"{cid}.mp4":
                                print(f"  [RECOVER] {cid}: MP4 verified ({mp4.stat().st_size} bytes, {dur}s). Marking as DONE.")
                                c["status"] = "done"
                                c["file"] = f"{cid}.mp4"
                                c["error"] = None
                                dirty = True
                                recovered_clips += 1

                            # Ensure thumbnail exists
                            if not jpg.is_file() or jpg.stat().st_size < 100:
                                print(f"  [THUMB] Generating missing thumbnail for {cid}")
                                render.run(["ffmpeg", "-y", "-v", "error", "-ss", "0.5", "-i", str(mp4), "-frames:v", "1", "-q:v", "3", str(jpg)])
                                if jpg.is_file():
                                    c["cover"] = f"{cid}.jpg"
                                    dirty = True
                                    generated_thumbs += 1
                            else:
                                c["cover"] = f"{cid}.jpg"
                    except Exception as pe:
                        print(f"  [ERROR] Probe failed on {mp4}: {pe}")
                elif c.get("status") == "rendering":
                    # Rendering was interrupted
                    c["status"] = "error"
                    c["error"] = "Rendering was interrupted when KLYP STUDIO restarted. Click Retry to re-make."
                    dirty = True

            # If all clips are done, finalize job
            if clips and all(c.get("status") == "done" for c in clips):
                if job.get("status") != "done":
                    print(f"  [JOB DONE] All {len(clips)} clips verified. Updating job status to DONE.")
                    job["status"] = "done"
                    job["stage"] = "Done"
                    job["progress"] = 1.0
                    dirty = True
            elif job.get("status") == "running":
                # Stale running job
                print("  [FIX STALE] Marking interrupted running job as error with retry.")
                job["status"] = "error"
                job["stage"] = "Interrupted by restart"
                job["error"] = "Processing was interrupted when KLYP STUDIO restarted. Click 'Retry' to finish processing."
                dirty = True

            if dirty:
                job_file.write_text(json.dumps(job, indent=1), encoding="utf-8")
                repaired_jobs += 1
                print(f"  [SAVED] Updated {job_file.name}")

    print("\n" + "=" * 60)
    print(f"REPAIR SUMMARY: {repaired_jobs} jobs updated, {recovered_clips} clips recovered, {generated_thumbs} thumbs created.")
    print("=" * 60)

if __name__ == "__main__":
    repair_all_jobs()
