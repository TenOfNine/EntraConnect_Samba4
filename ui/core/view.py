"""A copy of azure.conf without secrets, for the overview pages of the interface.

azure.conf holds the password of the account that may replicate all password hashes, so
only root can read it. install.sh, every run and every save write this copy, which the
group entrasync can read. It holds known settings only: no password, no comments (which
may contain an old password) and no credentials inside the proxy address.
"""
import os
import re
import tempfile

from . import config, schema

VIEW_DIR = "/var/lib/entra-sync"


def path_for(conf, view_dir=VIEW_DIR):
    return os.path.join(view_dir, "view-" + os.path.abspath(conf).strip("/").replace("/", "-"))


def redacted(doc):
    """A new ConfigDocument with the settings that are safe to show."""
    result = config.ConfigDocument("[common]\n")
    for f in schema.FIELDS.values():
        if f.kind == "password" or not doc.has(f.key):
            continue
        value = doc.get(f.key)
        if f.key == "proxy":
            value = re.sub(r"^((?:[a-z0-9]+://)?).*@", r"\1", value, flags=re.IGNORECASE)
        result.set(f.key, value)
    return result


def write(conf, view_dir=VIEW_DIR):
    """Write the copy with the group of view_dir. Does nothing where install.sh has not
    created that directory. Returns the path or None."""
    if not os.path.isdir(view_dir):
        return None
    text = redacted(config.ConfigDocument.load(conf)).text()
    path = path_for(conf, view_dir)
    fd, tmp = tempfile.mkstemp(dir=view_dir, prefix=".view.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            os.fchown(f.fileno(), -1, os.stat(view_dir).st_gid)
            os.fchmod(f.fileno(), 0o640)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return path
