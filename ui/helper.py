#!/usr/bin/env python3
"""Tasks of the interface that need root, run through pkexec:

  helper.py read-config CONF          prints {"text": ...}; only root can read the file,
                                      because it holds a password
  helper.py save-config CONF          new file content on stdin; prints {"backup": path}
  helper.py list-ous CONF             configuration text on stdin (may be unsaved); prints
                                      the OUs and top containers of the domain as JSON
  helper.py samba-test CONF           configuration text on stdin; prints a JSON report on
                                      the connection, objects in scope and password access
  helper.py entra-status CONF         prints the state of the Entra application identity
  helper.py entra-action ACTION CONF  runs ui/entra_actions.py ACTION in a pseudo-terminal
                                      (it needs one for device-code sign-in), streaming output

Kept small on purpose: it runs as root after the user authenticated with polkit.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ui.core import config, view  # noqa: E402

MAX_CONFIG_BYTES = 1024 * 1024
# Containers below the domain that hold no users, groups or computers to synchronize.
SYSTEM_CONTAINERS = {"cn=system", "cn=program data", "cn=foreignsecurityprincipals", "cn=managed service accounts",
                     "cn=lostandfound", "cn=infrastructure", "cn=ntds quotas", "cn=keys", "cn=tpm devices"}


def read_config(conf):
    with open(conf, encoding="utf-8") as f:
        text = f.read(MAX_CONFIG_BYTES + 1)
    if len(text) > MAX_CONFIG_BYTES:
        raise SystemExit("configuration too large")
    print(json.dumps({"text": text}))


def save_config(conf):
    if not os.path.isfile(conf):
        raise SystemExit(f"{conf} does not exist; only an existing configuration can be changed")
    text = sys.stdin.read(MAX_CONFIG_BYTES + 1)
    if len(text) > MAX_CONFIG_BYTES:
        raise SystemExit("configuration too large")
    doc = config.ConfigDocument(text, conf)
    backup = doc.save(conf)     # checks the text, keeps mode and owner, writes a backup
    try:
        view.write(conf)
    except OSError as e:        # the next run writes it again
        print(f"overview copy not updated: {e}", file=sys.stderr)
    print(json.dumps({"backup": backup}))


def read_conf_text(conf):
    """Configuration from stdin (the interface sends unsaved values); the path is kept for
    relative defaults only."""
    text = sys.stdin.read(MAX_CONFIG_BYTES + 1)
    if len(text) > MAX_CONFIG_BYTES:
        raise SystemExit("configuration too large")
    return config.ConfigDocument(text, conf)


def connect(doc):
    from samba import param
    from samba.auth import system_session
    from samba.credentials import Credentials
    from samba.samdb import SamDB

    lp = param.LoadParm()
    lp.load(doc.get("pathsmbconf") or "/etc/samba/smb.conf")
    creds = Credentials()
    creds.guess(lp)
    if doc.get("user_ad") or doc.get("password_ad"):
        creds.set_username(doc.get("user_ad"))
        creds.set_password(doc.get("password_ad"))
    samdb = SamDB(url=doc.get("url") or "/var/lib/samba/private/sam.ldb", session_info=system_session(),
                  credentials=creds, lp=lp)
    return samdb, lp, creds


def list_ous(conf):
    import ldb
    samdb, _, _ = connect(read_conf_text(conf))
    base = samdb.get_default_basedn()
    dns = {str(base)}
    for msg in samdb.search(base=base, scope=ldb.SCOPE_SUBTREE, expression="(objectClass=organizationalUnit)",
                            attrs=["dn"]):
        dns.add(str(msg.dn))
    for msg in samdb.search(base=base, scope=ldb.SCOPE_ONELEVEL, expression="(objectClass=container)", attrs=["dn"]):
        if str(msg.dn).split(",")[0].lower() not in SYSTEM_CONTAINERS:
            dns.add(str(msg.dn))
    print(json.dumps(sorted(dns, key=lambda dn: list(reversed(dn.lower().split(","))))))


def synchronizable(msg):
    """libsync skips built-in accounts and groups (S-1-5-32-*, RID below 1000)."""
    from samba.dcerpc import security
    from samba.ndr import ndr_unpack
    if "objectSid" not in msg:
        return False
    sid = str(ndr_unpack(security.dom_sid, msg["objectSid"][0]))
    return not sid.startswith("S-1-5-32-") and int(sid.rsplit("-", 1)[-1]) >= 1000


def samba_test(conf):
    """What run_sync.py would find with this configuration, without changing anything."""
    import ldb
    doc = read_conf_text(conf)
    report = {"url": doc.get("url") or "/var/lib/samba/private/sam.ldb", "connected": False}
    try:
        samdb, lp, creds = connect(doc)
        report["connected"] = True
        report["domain"] = lp.get("realm").lower()
        default = str(samdb.get_default_basedn())

        def bases(key):
            value = doc.get(key) or doc.get("basedn") or default
            return [b.strip() for b in value.split("|") if b.strip()]

        searches = {
            "users": ("basedn_user", "(&(objectClass=user)(!(objectClass=computer))%s)", "custom_filter_user"),
            "groups": ("basedn_group", "(&(objectClass=group)%s)", "custom_filter_group"),
            "computers": ("basedn_computer", "(&(objectClass=computer)%s)", "custom_filter_computer"),
        }
        first_user = None
        for name, (base_key, expression, filter_key) in searches.items():
            count = 0
            try:
                for b in bases(base_key):
                    found = [m for m in samdb.search(base=b, scope=ldb.SCOPE_SUBTREE, attrs=["objectSid"],
                                                     expression=expression % (doc.get(filter_key) or ""))
                             if synchronizable(m)]
                    count += len(found)
                    if name == "users" and first_user is None:
                        first_user = next((str(m.dn) for m in found
                                           if not str(m.dn).lower().startswith("cn=krbtgt,")), None)
                report[name] = count
            except Exception as e:
                report[name] = None
                report[name + "_error"] = f"{type(e).__name__}: {e}"

        report["password_check_account"] = first_user
        if first_user is None:
            report["password_access"] = None
        elif doc.get("user_ad"):
            # Member server: password hashes come through DRS replication, as in libsync.
            from AdAccountReader import AdAccountReader
            url = doc.get("url")
            reader = AdAccountReader(url.split("//")[1].split(":")[0], lp, creds, samdb=samdb)
            try:
                attributes = reader.get_account_attributes(first_user, decrypted=True)
                report["password_access"] = reader.get_unicodePwd(attributes) is not None
            except Exception as e:
                report["password_access"] = False
                report["password_error"] = f"{type(e).__name__}: {e}"
        else:
            found = samdb.search(base=first_user, scope=ldb.SCOPE_BASE, attrs=["unicodePwd"])
            report["password_access"] = bool(found and "unicodePwd" in found[0])
    except Exception as e:
        report["error"] = f"{type(e).__name__}: {e}"
    print(json.dumps(report))


def entra_status(conf):
    from libsync import certificate_status
    doc = config.ConfigDocument.load(conf)
    print(json.dumps(certificate_status(doc.get("entra_aba_dir") or "/root/entra_aba")))


def entra_action(action, conf):
    """Run the action with a pseudo-terminal as its stdin/stdout, copying output to ours."""
    import pty
    import subprocess
    from ui.entra_actions import ACTIONS
    if action not in ACTIONS:
        raise SystemExit(f"unknown action {action}")
    project = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    master, slave = pty.openpty()
    env = dict(os.environ, PYTHONPATH=project, PYTHONUNBUFFERED="1")
    child = subprocess.Popen([sys.executable, "-m", "ui.entra_actions", action, conf], cwd=project, env=env,
                             stdin=slave, stdout=slave, stderr=slave, close_fds=True, start_new_session=True)
    os.close(slave)
    out = sys.stdout.buffer
    try:
        while True:
            try:
                data = os.read(master, 4096)
            except OSError:          # EIO: the child closed the terminal
                break
            if not data:
                break
            out.write(data.replace(b"\r\n", b"\n"))
            out.flush()
    except BrokenPipeError:          # the interface went away: stop the action
        child.terminate()
    finally:
        os.close(master)
    return child.wait()


COMMANDS = {"read-config": read_config, "save-config": save_config, "list-ous": list_ous, "samba-test": samba_test,
            "entra-status": entra_status}


def main(argv):
    if len(argv) == 4 and argv[1] == "entra-action":
        sys.exit(entra_action(argv[2], argv[3]))
    if len(argv) != 3 or argv[1] not in COMMANDS:
        raise SystemExit(__doc__)
    COMMANDS[argv[1]](argv[2])


if __name__ == "__main__":
    try:
        main(sys.argv)
    except SystemExit:
        raise
    except Exception as e:
        raise SystemExit(f"{type(e).__name__}: {e}")
