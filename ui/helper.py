#!/usr/bin/env python3
"""Tasks of the interface that need root, run through pkexec:

  helper.py save-config CONF    new file content on stdin; prints {"backup": path}
  helper.py list-ous CONF       prints the OUs and top containers of the domain as JSON

Kept small on purpose: it runs as root after the user authenticated with polkit.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ui.core import config  # noqa: E402

MAX_CONFIG_BYTES = 1024 * 1024
# Containers below the domain that hold no users, groups or computers to synchronize.
SYSTEM_CONTAINERS = {"cn=system", "cn=program data", "cn=foreignsecurityprincipals", "cn=managed service accounts",
                     "cn=lostandfound", "cn=infrastructure", "cn=ntds quotas", "cn=keys", "cn=tpm devices"}


def save_config(conf):
    if not os.path.isfile(conf):
        raise SystemExit(f"{conf} does not exist; only an existing configuration can be changed")
    text = sys.stdin.read(MAX_CONFIG_BYTES + 1)
    if len(text) > MAX_CONFIG_BYTES:
        raise SystemExit("configuration too large")
    doc = config.ConfigDocument(text, conf)
    backup = doc.save(conf)     # checks the text, keeps mode and owner, writes a backup
    print(json.dumps({"backup": backup}))


def list_ous(conf):
    import ldb
    from samba import param
    from samba.auth import system_session
    from samba.credentials import Credentials
    from samba.samdb import SamDB

    doc = config.ConfigDocument.load(conf)
    lp = param.LoadParm()
    lp.load(doc.get("pathsmbconf") or "/etc/samba/smb.conf")
    creds = Credentials()
    creds.guess(lp)
    if doc.get("user_ad") or doc.get("password_ad"):
        creds.set_username(doc.get("user_ad"))
        creds.set_password(doc.get("password_ad"))
    samdb = SamDB(url=doc.get("url") or "/var/lib/samba/private/sam.ldb", session_info=system_session(),
                  credentials=creds, lp=lp)
    base = samdb.get_default_basedn()
    dns = {str(base)}
    for msg in samdb.search(base=base, scope=ldb.SCOPE_SUBTREE, expression="(objectClass=organizationalUnit)",
                            attrs=["dn"]):
        dns.add(str(msg.dn))
    for msg in samdb.search(base=base, scope=ldb.SCOPE_ONELEVEL, expression="(objectClass=container)", attrs=["dn"]):
        if str(msg.dn).split(",")[0].lower() not in SYSTEM_CONTAINERS:
            dns.add(str(msg.dn))
    print(json.dumps(sorted(dns, key=lambda dn: list(reversed(dn.lower().split(","))))))


def main(argv):
    if len(argv) != 3 or argv[1] not in ("save-config", "list-ous"):
        raise SystemExit(__doc__)
    {"save-config": save_config, "list-ous": list_ous}[argv[1]](argv[2])


if __name__ == "__main__":
    try:
        main(sys.argv)
    except SystemExit:
        raise
    except Exception as e:
        raise SystemExit(f"{type(e).__name__}: {e}")
