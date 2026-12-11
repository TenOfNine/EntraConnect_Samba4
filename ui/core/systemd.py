"""Start runs and read the schedule through systemd, and see whether a run is active.

Units (deploy/install.sh): entra-sync@delta|full|preview.service started from here, and
entra-sync.timer, which starts entra-sync@timer.service.
"""
import fcntl
import shutil
import subprocess

TIMER = "entra-sync.timer"
MODES = ("delta", "full", "preview")


def unit_for(mode):
    if mode not in MODES:
        raise ValueError(mode)
    return f"entra-sync@{mode}.service"


def _systemctl(*args, timeout=10):
    if not shutil.which("systemctl"):
        return 127, "", "systemctl not found"
    p = subprocess.run(["systemctl", *args], capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def next_run():
    """Next timer elapse as text from systemd, or '' if unknown."""
    try:
        code, out, _ = _systemctl("show", TIMER, "--property=NextElapseUSecRealtime", "--value")
    except (OSError, subprocess.SubprocessError):
        return ""
    return out if code == 0 and out and out != "n/a" else ""


def timer_active():
    try:
        code, out, _ = _systemctl("is-active", TIMER)
    except (OSError, subprocess.SubprocessError):
        return False
    return out == "active"


def start_run(mode):
    """Start a run without waiting for it. Returns (ok, message)."""
    try:
        code, out, err = _systemctl("start", "--no-block", unit_for(mode))
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    return code == 0, err or out


def sync_running(lockfile):
    """True while run_sync.py holds its lock. None if the lock file cannot be read."""
    try:
        f = open(lockfile, "r")
    except FileNotFoundError:
        return False
    except OSError:
        return None
    with f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
        return False
