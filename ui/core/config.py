"""Read and change azure.conf without losing comments, blank lines or key spelling.

configparser drops comments when it writes a file, so changes are made line by line on
the original text. Keys are matched case-insensitively, as configparser reads them. Values are
handed out as run_sync.py sees them: configparser reads "%%" as "%", so a "%" is doubled
when a value is written.
"""
import configparser
import datetime
import os
import re
import tempfile

DEFAULT_PATH = "/etc/azureconf/azure.conf"
SECTION = "common"

_SECTION_RE = re.compile(r"^\s*\[(?P<name>[^\]]+)\]\s*$")
_OPTION_RE = re.compile(r"^(?P<indent>\s*)(?P<key>[^=:;#\s][^=:]*?)\s*(?P<sep>[=:])\s*(?P<value>.*?)\s*$")
_COMMENTED_OPTION_RE = re.compile(r"^\s*[;#]\s*(?P<key>[A-Za-z_][\w\-]*)\s*[=:]")

TRUE_VALUES = {"1", "yes", "true", "on"}
FALSE_VALUES = {"0", "no", "false", "off"}


class ConfigDocument:
    """An INI file kept as its original lines."""

    def __init__(self, text="", path=None):
        self.path = path
        self.lines = text.splitlines()
        self._trailing_newline = text.endswith("\n") or not text

    @classmethod
    def load(cls, path=DEFAULT_PATH):
        with open(path, encoding="utf-8") as f:
            return cls(f.read(), path)

    def text(self):
        return "\n".join(self.lines) + ("\n" if self._trailing_newline else "")

    # Reading

    def _section_range(self, section):
        """(first line after the header, end) of a section, or None."""
        start = None
        for i, line in enumerate(self.lines):
            m = _SECTION_RE.match(line)
            if not m:
                continue
            if start is not None:
                return start, i
            if m.group("name").strip() == section:
                start = i + 1
        return (start, len(self.lines)) if start is not None else None

    def _find(self, key, section):
        rng = self._section_range(section)
        if not rng:
            return None
        for i in range(*rng):
            m = _OPTION_RE.match(self.lines[i])
            if m and m.group("key").strip().lower() == key.lower():
                return i, m
        return None

    def raw(self, key, default=None, section=SECTION):
        """The value as written in the file."""
        found = self._find(key, section)
        return found[1].group("value") if found else default

    def _parser(self):
        parser = configparser.ConfigParser()
        parser.read_string(self.text())
        return parser

    def get(self, key, default=None, section=SECTION):
        """The value run_sync.py gets; the raw text where configparser refuses it."""
        value = self.raw(key, None, section)
        if value is None:
            return default
        if "%" in value:
            try:
                return self._parser().get(section, key)
            except configparser.Error:
                return value
        return value

    def readable(self, key, section=SECTION):
        """False if run_sync.py would fail on this option (a single "%")."""
        if "%" not in self.raw(key, "", section):
            return True
        try:
            self._parser().get(section, key)
        except configparser.InterpolationError:
            return False
        return True

    def has(self, key, section=SECTION):
        return self._find(key, section) is not None

    def getboolean(self, key, default=None, section=SECTION):
        value = self.get(key, None, section)
        if value is None:
            return default
        if value.lower() in TRUE_VALUES:
            return True
        if value.lower() in FALSE_VALUES:
            return False
        raise ValueError(f"{key} = {value!r} is not a boolean")

    def options(self, section=SECTION):
        """All active options of a section as {key: raw value}, keys as written in the file."""
        rng = self._section_range(section)
        result = {}
        if rng:
            for i in range(*rng):
                m = _OPTION_RE.match(self.lines[i])
                if m:
                    result[m.group("key").strip()] = m.group("value")
        return result

    # Changing

    def set(self, key, value, section=SECTION):
        """Set a value. Replaces the active line, else re-enables a commented-out line for
        the same key (as in azure.conf.exemple), else appends to the section."""
        if isinstance(value, bool):
            value = "True" if value else "False"
        value = str(value)
        if "\n" in value or "\r" in value:
            raise ValueError("values cannot span lines")
        value = value.replace("%", "%%")
        found = self._find(key, section)
        if found:
            i, m = found
            self.lines[i] = f"{m.group('indent')}{m.group('key').strip()} {m.group('sep')} {value}".rstrip()
            return
        rng = self._section_range(section)
        if rng is None:
            if self.lines and self.lines[-1].strip():
                self.lines.append("")
            self.lines.append(f"[{section}]")
            self.lines.append(f"{key} = {value}".rstrip())
            return
        for i in range(*rng):
            m = _COMMENTED_OPTION_RE.match(self.lines[i])
            if m and m.group("key").lower() == key.lower():
                self.lines[i] = f"{m.group('key')} = {value}".rstrip()
                return
        end = rng[1]
        while end > rng[0] and not self.lines[end - 1].strip():
            end -= 1
        self.lines.insert(end, f"{key} = {value}".rstrip())

    def unset(self, key, section=SECTION):
        """Comment out an option, so the script uses its default. The line stays visible."""
        found = self._find(key, section)
        if found:
            i, _ = found
            self.lines[i] = ";" + self.lines[i].lstrip()

    def diff(self, other, section=SECTION):
        """[(key, old value or None, new value or None)] from self to other. An option that
        run_sync.py could not read before is listed even if its value looks the same."""
        old = {k.lower(): (k, v) for k, v in self.options(section).items()}
        new = {k.lower(): (k, v) for k, v in other.options(section).items()}
        changes = []
        for low in sorted(set(old) | set(new)):
            o, n = old.get(low), new.get(low)
            if (o[1] if o else None) != (n[1] if n else None):
                changes.append(((n or o)[0], self.get(low, None, section), other.get(low, None, section)))
        return changes

    def check(self):
        """Raise if configparser, as used by run_sync.py, would read this text differently."""
        parser = self._parser()
        for key, value in self.options().items():
            if parser.get(SECTION, key, raw=True) != value:
                raise ValueError(f"{key} would be read differently by run_sync.py")
            try:
                parser.get(SECTION, key)
            except configparser.InterpolationError:
                raise ValueError(f'{key} contains a single "%"; write it as "%%"') from None

    def save(self, path=None, backup=True):
        """Write atomically, keeping mode and owner. Returns the backup path, if any."""
        path = path or self.path
        self.check()
        backup_path = None
        st = os.stat(path) if os.path.exists(path) else None
        if backup and st:
            backup_path = f"{path}.bak-{datetime.datetime.now():%Y%m%d-%H%M%S}"
            # Private from the start: the file holds a password.
            fd = os.open(backup_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with open(path, "rb") as src, os.fdopen(fd, "wb") as dst:
                dst.write(src.read())
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=".azure.conf.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(self.text())
            if st:
                os.chmod(tmp, st.st_mode & 0o777)
                if os.geteuid() == 0:
                    os.chown(tmp, st.st_uid, st.st_gid)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        self.path = path
        return backup_path


def paths_from_config(doc):
    """Files the interface reads, with run_sync.py's defaults."""
    dbpath = doc.get("dbpath") or "/root/last_send_azuread.db"
    return {
        "logfile": doc.get("logfile") or "/var/log/azure_ad_sync",
        "dbpath": dbpath,
        "lockfile": doc.get("lockfile") or dbpath + ".lock",
    }
