"""Turn the JSON log of run_sync.py into a list of runs.

Entries written since run_sync.py logs run_start/run_end carry a run_id. Older entries
have none; they are split into runs wherever two entries are further apart than a gap.
"""
import datetime
import json
from dataclasses import dataclass, field

LEGACY_GAP_SECONDS = 600
FRAME_TYPES = {"run_start", "run_end", "run_skipped"}

# Statuses, as shown in the history.
SUCCESS = "success"
COMPLETED_WITH_ERRORS = "completed-with-errors"
FAILED = "failed"
SKIPPED = "skipped"
INCOMPLETE = "incomplete"   # no run_end: still running, killed or crashed


def parse_timestamp(text):
    """run_sync.py writes datetime.utcnow() without a zone."""
    return datetime.datetime.fromisoformat(text).replace(tzinfo=datetime.timezone.utc)


def object_kind(entry):
    """User, Group, Device or '' for a send/delete entry."""
    data = entry.get("data")
    if not isinstance(data, dict):
        return ""
    if data.get("usertype"):
        return data["usertype"]
    if "userPrincipalName" in data:          # user deleted: a Graph user
        return "User"
    if set(data) <= {"id", "onPremisesImmutableId"}:   # group deleted: a Graph group
        return "Group"
    return ""


@dataclass
class Run:
    run_id: str
    entries: list = field(default_factory=list)
    legacy: bool = False

    @property
    def start(self):
        return self.entries[0]["_time"]

    @property
    def end(self):
        return self.entries[-1]["_time"]

    def _frame(self, kind):
        for e in self.entries:
            if e.get("type") == kind and isinstance(e.get("data"), dict):
                return e["data"]
        return None

    @property
    def info(self):
        return self._frame("run_end") or self._frame("run_start") or self._frame("run_skipped") or {}

    @property
    def mode(self):
        return self.info.get("mode", "unknown")

    @property
    def trigger(self):
        return self.info.get("trigger", "unknown")

    @property
    def dry_run(self):
        if self.legacy:
            return None
        return bool(self.info.get("dry_run", self.entries[0].get("dry_run")))

    @property
    def duration_seconds(self):
        return self.info.get("duration_seconds", (self.end - self.start).total_seconds())

    @property
    def counts(self):
        """{type: number} of the run's entries, plus 'send:User' etc. for send and delete."""
        result = {}
        for e in self.entries:
            t = e.get("type")
            if t in FRAME_TYPES:
                continue
            result[t] = result.get(t, 0) + 1
            if t in ("send", "delete"):
                key = f"{t}:{object_kind(e) or 'Unknown'}"
                result[key] = result.get(key, 0) + 1
        return result

    @property
    def errors(self):
        return [e for e in self.entries if e.get("type") == "error"]

    @property
    def status(self):
        if self._frame("run_skipped") and not self._frame("run_start"):
            return SKIPPED
        end = self._frame("run_end")
        if not self.legacy and end is None:
            return INCOMPLETE
        if end is not None and end.get("status") == "failed":
            return FAILED
        return COMPLETED_WITH_ERRORS if self.errors else SUCCESS


def read_entries(path):
    """Log entries in file order, each with a parsed '_time'. Lines that are not JSON
    entries are skipped; their number is returned as well."""
    entries, bad = [], 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                entry["_time"] = parse_timestamp(entry["timestamp"])
            except (ValueError, KeyError, TypeError):
                bad += 1
                continue
            entries.append(entry)
    return entries, bad


def group_runs(entries, gap_seconds=LEGACY_GAP_SECONDS):
    """Runs, newest first."""
    runs = {}
    order = []
    legacy = None
    for e in entries:
        run_id = e.get("run_id")
        if run_id:
            if run_id not in runs:
                runs[run_id] = Run(run_id)
                order.append(run_id)
            runs[run_id].entries.append(e)
            continue
        if legacy is None or (e["_time"] - legacy.end).total_seconds() > gap_seconds:
            legacy = Run(f"legacy-{e['_time']:%Y%m%dT%H%M%S}", legacy=True)
            runs[legacy.run_id] = legacy
            order.append(legacy.run_id)
        legacy.entries.append(e)
    result = [runs[r] for r in order]
    result.sort(key=lambda r: r.start, reverse=True)
    return result


def load_runs(path, gap_seconds=LEGACY_GAP_SECONDS):
    entries, bad = read_entries(path)
    return group_runs(entries, gap_seconds), bad
