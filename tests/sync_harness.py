"""Runs run_sync.py with Samba and Microsoft Entra replaced by recorders (see
test_run_sync.py). Arguments: SCENARIO as JSON, then the options of run_sync.py.
Prints the calls that would have changed Entra as JSON on the last line of stderr."""
import json
import os
import runpy
import sys
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for name in ("ldb", "samba", "samba.auth", "samba.credentials", "samba.samdb", "samba.dsdb", "samba.getopt",
             "AADInternals_python", "AADInternals_python.AADInternals", "AdAccountReader"):
    sys.modules[name] = mock.MagicMock()
sys.path.insert(0, REPO)
import libsync  # noqa: E402

scenario = json.loads(sys.argv[1])
if scenario.get("terminal"):
    sys.stdin = mock.Mock(isatty=lambda: True)
calls = []


class Entra:
    tenant_id = "tenant"

    def list_users(self, **_):
        return [{"onPremisesImmutableId": f"u{i}", "onPremisesSyncEnabled": True, "userPrincipalName": f"u{i}@x"}
                for i in range(scenario.get("entra_users", 0))]

    def list_groups(self, **_):
        return []

    def get_syncobjects(self, *_):
        if not scenario.get("dirsync", True):
            raise RuntimeError("Identity synchronization is not yet activated for this company")
        return []

    def set_adsyncenabled(self, **_):
        if not sys.stdin.isatty():
            raise RuntimeError("needs an administrator sign-in in a terminal")
        calls.append("set_adsyncenabled")

    def __getattr__(self, name):
        return lambda *a, **k: calls.append(name)


def connect(self):
    self.az = self.az or Entra()
    calls_retry.append(self.retry)


calls_retry = []
libsync.AdConnect.connect = connect


class Samba:
    domaine = "x.lan"
    samdb_loc = None

    def __init__(self, **_):
        self.dict_all_users_samba = {f"u{i}": {"onPremisesSamAccountName": f"u{i}", "usertype": "User"}
                                     for i in range(scenario.get("samba_users", 0))}
        self.dict_all_group_samba, self.dict_all_device_samba, self.dict_id_hash = {}, {}, {}

    def generate_all_dict(self):
        pass

    def azure_ad_sso_user_exist(self):
        return True

    def azure_ad_sso_user_expire(self):
        return True

    def set_password_azureadssoacc(self, **_):
        calls.append("samba_sso_password")


libsync.SambaInfo = Samba
from ui.core import view  # noqa: E402
view.write = lambda *_: None      # leave the copy of an installed system alone
libsync.certificate_status = lambda _: {"configured": False}
sys.argv = ["run_sync.py", *sys.argv[2:]]
code = 0
try:
    runpy.run_path(os.path.join(REPO, "run_sync.py"), run_name="__main__")
except SystemExit as e:
    code = e.code or 0
except Exception as e:
    code = f"{type(e).__name__}: {e}"
counts = {c: calls.count(c) for c in calls}
print(json.dumps({"calls": counts, "exit": code, "retry": calls_retry[0] if calls_retry else None}), file=sys.stderr)
