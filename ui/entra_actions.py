"""Microsoft Entra maintenance that needs an administrator sign-in or root. Run as root,
in a terminal or under the pseudo-terminal of ui/helper.py:

  python3 -m ui.entra_actions ACTION CONF

  setup              create the application identity in entra_aba_dir (device-code sign-in)
  verify             check that Microsoft issues access tokens for the certificate
  renew-certificate  renew the certificate if it is due (normally done by each run)
  enable-dirsync     turn on directory synchronization (and password hash sync if
                     configured) in the tenant (device-code sign-in)
  renew-sso          set a new password for AZUREADSSOACC (device-code sign-in)
"""
import fcntl
import logging
import os
import sys
import time
import uuid

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_DIR)

from ui.core import config  # noqa: E402

ACTIONS = ("setup", "verify", "renew-certificate", "enable-dirsync", "renew-sso")
EXIT_LOCKED = 75


def say(text=""):
    print(text, flush=True)


class Settings:
    """azure.conf read the way run_sync.py reads it."""

    def __init__(self, path):
        self.doc = config.ConfigDocument.load(path)
        get = self.doc.get
        self.entra_aba_dir = get("entra_aba_dir") or "/root/entra_aba"
        self.proxies = {"http": get("proxy"), "https": get("proxy")} if get("proxy") else {}
        verify = get("verify")
        if verify is None or verify.lower() in ("true", "1"):
            self.verify = True
        elif verify.lower() in ("false", "0"):
            self.verify = False
        else:
            self.verify = verify
        self.retry = {}
        for option, keyword in (("token_retry_max", "max_retries"), ("token_retry_sleep", "sleep_retry_time"),
                                ("token_retry_sleep_increment_by", "sleep_increment_by"),
                                ("token_retry_sleep_multiplier", "sleep_increment_multiplier")):
            if get(option):
                self.retry[keyword] = int(get(option))
        self.tenant_id = get("tenant_id") or None
        self.domain = get("azureadname") or None
        self.paths = config.paths_from_config(self.doc)

    def tenant(self):
        if self.tenant_id:
            return self.tenant_id
        import requests
        say(f"Looking up the tenant ID of {self.domain} ...")
        data = requests.get(f"https://login.microsoftonline.com/{self.domain}/.well-known/openid-configuration",
                            proxies=self.proxies, verify=self.verify, timeout=30).json()
        if "token_endpoint" not in data:
            raise RuntimeError(data.get("error_description") or f"No tenant found for {self.domain}")
        return data["token_endpoint"].split("https://login.microsoftonline.com/")[1].split("/")[0]

    def adconnect(self):
        from libsync import AdConnect
        azure = AdConnect(entra_aba_dir=self.entra_aba_dir)
        azure.dry_run = False
        azure.proxiesconf = self.proxies
        azure.verify = self.verify
        azure.retry = self.retry
        azure.tenant_id = self.tenant_id
        azure.domain = self.domain
        azure.use_get_syncobjects = True
        return azure

    def samba(self):
        from libsync import SambaInfo
        get = self.doc.get
        smb = SambaInfo(smbconf=get("pathsmbconf") or "/etc/samba/smb.conf",
                        url=get("url") or "/var/lib/samba/private/sam.ldb",
                        SourceAnchorAttr=get("SourceAnchorAttr"),
                        user=get("user_ad"), password=get("password_ad"))
        smb.dry_run = False
        return smb


def setup(s):
    from pathlib import Path
    from AADInternals_python import _aad_certificate_manager as acm
    base = Path(s.entra_aba_dir).expanduser().resolve()
    state = acm.read_state(base)
    if state and state.get("status") == "ready":
        say(f"The application identity in {base} is already set up (application {state.get('app_id')}).")
        say("Nothing to do. Use 'Verify' to check it.")
        return
    tenant = s.tenant()
    say(f"Setting up the application identity for tenant {tenant} in {base}.")
    say("Sign in with an account that may create applications and grant permissions (Global Administrator).")
    acm.bootstrap(base, tenant, "Samba4-Python-Entra-Sync", acm.ADMIN_CLIENT_ID, 90,
                  proxies=s.proxies, verify=s.verify)


def require_identity(s):
    """Without this check, a missing identity would start the setup sign-in (we run in a terminal)."""
    from libsync import certificate_status
    status = certificate_status(s.entra_aba_dir)
    if status.get("status") != "ready":
        raise RuntimeError(f"The application identity in {s.entra_aba_dir} is not set up. Use 'Set up' first.")


def verify(s):
    require_identity(s)
    from AADInternals_python.AADInternals import GRAPH_SCOPE
    azure = s.adconnect()
    azure.connect()
    say("OK: Microsoft issued a synchronization access token.")
    azure.az.get_token(scopes=[GRAPH_SCOPE])
    say("OK: Microsoft issued a Microsoft Graph access token.")
    say(f"Tenant: {azure.tenant_id}")


def renew_certificate(s):
    require_identity(s)
    from pathlib import Path
    from AADInternals_python import _aad_certificate_manager as acm
    acm.rotate(Path(s.entra_aba_dir).expanduser().resolve(), threshold=30, days=90, force=False,
               proxies=s.proxies, verify=s.verify, retry=s.retry or None)


def enable_dirsync(s):
    from libsync import write_log_json_data
    require_identity(s)
    azure = s.adconnect()
    say("Turning on directory synchronization. Sign in as Global Administrator when asked.")
    azure.enable_ad_sync()
    write_log_json_data("enable_ad_sync", {"EnableDirSync": True})
    say("Directory synchronization is on.")
    if s.doc.getboolean("hash_synchronization", False):
        azure.enable_password_hash_sync()
        write_log_json_data("enable_password_hash_sync", {"PasswordHashSync": True})
        say("Password hash synchronization is on.")


def renew_sso(s):
    from libsync import generate_password, write_log_json_data
    if not s.doc.getboolean("enable_single_sign_on", False):
        raise RuntimeError("Seamless single sign-on is disabled in the configuration (enable_single_sign_on).")
    require_identity(s)
    smb = s.samba()
    exists = smb.azure_ad_sso_user_exist()
    azure = s.adconnect()
    password = generate_password()
    say("Sign in as Global Administrator when asked.")
    if not exists:
        azure.set_desktop_sso_enabled()
        write_log_json_data("enable_sso", {"enable_sso": True})
        say("Seamless single sign-on is enabled in the tenant.")
    azure.set_desktop_sso(domain_name=smb.domaine, password=password)
    write_log_json_data("set_password_sso", {"domain_name": smb.domaine})
    say(f"Microsoft Entra has the new password for {smb.domaine}.")
    if not exists:
        smb.create_azureadssoacc()
        say("Created the computer account AZUREADSSOACC.")
    smb.set_password_azureadssoacc(password=password)
    say("Set the new password on AZUREADSSOACC.")


HANDLERS = {"setup": setup, "verify": verify, "renew-certificate": renew_certificate,
            "enable-dirsync": enable_dirsync, "renew-sso": renew_sso}


def main(argv):
    if len(argv) != 3 or argv[1] not in ACTIONS:
        raise SystemExit(__doc__)
    action, conf = argv[1], argv[2]
    s = Settings(conf)

    import libsync
    handlers = []
    try:
        handlers.append(logging.FileHandler(s.paths["logfile"]))
    except OSError:
        pass
    logging.basicConfig(level=logging.WARNING, format="%(message)s", handlers=handlers or None, force=True)

    # Same lock as run_sync.py: no maintenance while a run is active, and no run meanwhile.
    lock = open(s.paths["lockfile"], "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        say("A synchronization is running. Try again when it has finished.")
        return EXIT_LOCKED

    logged = action != "verify"
    libsync.log_context.clear()
    libsync.log_context.update({"run_id": str(uuid.uuid4()), "dry_run": False})
    libsync.log_counters.clear()
    info = {"trigger": "manual", "mode": action, "force": False, "dry_run": False, "pid": os.getpid()}
    if logged:
        libsync.write_log_json_data("run_start", info)
    start, status = time.monotonic(), "success"
    try:
        HANDLERS[action](s)
    except BaseException as e:
        status = "failed"
        if logged:
            import traceback
            libsync.write_log_json_data("error", {"action": action, "traceback": traceback.format_exc()})
        if isinstance(e, KeyboardInterrupt):
            say("Cancelled.")
            return 130
        say(f"FAILED: {type(e).__name__}: {e}")
        return 1
    finally:
        if logged:
            counts = dict(libsync.log_counters)
            counts.pop("run_start", None)
            libsync.write_log_json_data("run_end", dict(info, status=status, counts=counts,
                                                         duration_seconds=round(time.monotonic() - start, 1)))
        lock.close()
    say("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
