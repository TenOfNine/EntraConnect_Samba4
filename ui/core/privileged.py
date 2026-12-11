"""Run ui/helper.py, through pkexec unless this process may do the task itself."""
import json
import os
import subprocess
import sys

HELPER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "helper.py")
TIMEOUT = 300


class HelperError(Exception):
    pass


def _run(command, conf, input_text=None):
    cmd = [sys.executable, HELPER, command, os.path.abspath(conf)]
    if os.geteuid() != 0:
        cmd = ["pkexec", *cmd]
    try:
        p = subprocess.run(cmd, input=input_text, capture_output=True, text=True, timeout=TIMEOUT)
    except FileNotFoundError:
        raise HelperError("pkexec is not installed (package pkexec or policykit-1).")
    except subprocess.TimeoutExpired:
        raise HelperError("The helper did not finish in time.")
    if p.returncode in (126, 127) and cmd[0] == "pkexec":
        raise HelperError("Authentication was cancelled or failed.")
    if p.returncode != 0:
        raise HelperError((p.stderr or p.stdout).strip() or f"helper exited with code {p.returncode}")
    return json.loads(p.stdout)


def save_config(doc, conf):
    """Save doc to conf. Returns the backup path."""
    doc.check()
    if os.access(conf, os.W_OK) and os.access(os.path.dirname(os.path.abspath(conf)), os.W_OK):
        return doc.save(conf)
    return _run("save-config", conf, doc.text())["backup"]


def list_ous(conf):
    return _run("list-ous", conf)
