"""PeakCut Standalone Server Runner & Process Supervisor.

Runs the PeakCut server in the background, handles stdout/stderr logging,
and manages the PID file lifecycle safely.
"""
import os
import sys
from pathlib import Path

# Resolve application directory
app_dir = Path(__file__).resolve().parent.parent
os.chdir(app_dir)
sys.path.insert(0, str(app_dir))

# Ensure data directory exists
data_dir = app_dir / "data"
data_dir.mkdir(parents=True, exist_ok=True)

# Prepare logs
log_dir = data_dir / "logs"
log_dir.mkdir(parents=True, exist_ok=True)

out_log = log_dir / "peakcut.log"
err_log = log_dir / "peakcut_error.log"

# Open log files with append and UTF-8
stdout_f = open(out_log, "a", encoding="utf-8", buffering=1)
stderr_f = open(err_log, "a", encoding="utf-8", buffering=1)

sys.stdout = stdout_f
sys.stderr = stderr_f

# Save PID
pid_file = data_dir / "peakcut.pid"
pid_file.write_text(str(os.getpid()), encoding="utf-8")

try:
    print(f"=== PeakCut Server Starting (PID {os.getpid()}) ===", flush=True)
    from studio import server
    server.main()
except Exception as e:
    import traceback
    traceback.print_exc(file=sys.stderr)
    sys.stderr.flush()
finally:
    print(f"=== PeakCut Server Stopped (PID {os.getpid()}) ===", flush=True)
    try:
        stdout_f.close()
        stderr_f.close()
    except Exception:
        pass
    if pid_file.exists():
        try:
            pid_file.unlink()
        except OSError:
            pass
