import json

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget, QTableWidgetItem

from ..core import runlog
from ..core.runlog import object_kind

STATUS_TEXT = {
    runlog.SUCCESS: ("Success", "ok"),
    runlog.COMPLETED_WITH_ERRORS: ("Completed with errors", "warning"),
    runlog.FAILED: ("Failed", "error"),
    runlog.SKIPPED: ("Skipped, another run was active", "muted"),
    runlog.INCOMPLETE: ("Running or interrupted", "warning"),
}
STATUS_COLOR = {"ok": "#107c10", "warning": "#8a5100", "error": "#a4262c", "muted": "#605e5c"}


def local_time(dt):
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _sources(entry):
    data = entry.get("data")
    if not isinstance(data, dict):
        return []
    nested = [data.get(k) for k in ("data_send", "data_delete", "data_send_hashnt")]
    return [data] + [n for n in nested if isinstance(n, dict)]


def entry_name(entry):
    """Best human name of the object a log entry is about."""
    sources = _sources(entry)
    for keys in (("onPremisesSamAccountName", "userPrincipalName", "displayName", "dn"), ("SourceAnchor", "sourceanchor")):
        for source in sources:
            for key in keys:
                if source.get(key):
                    return str(source[key])
    return ""


def entry_kind(entry):
    """User, Group, Device or ''; for errors taken from the data that failed to send."""
    kind = object_kind(entry)
    if kind:
        return kind
    for source in _sources(entry)[1:]:
        if source.get("usertype"):
            return source["usertype"]
    return ""


def entry_summary(entry):
    data = entry.get("data")
    if isinstance(data, str):
        return data.strip().splitlines()[-1] if data.strip() else ""
    if not isinstance(data, dict):
        return ""
    if entry.get("type") == "error":
        tb = data.get("traceback") or ""
        last = tb.strip().splitlines()[-1] if tb.strip() else ""
        return " – ".join(x for x in (data.get("action", ""), last or data.get("message", "")) if x)
    if entry.get("type") in ("run_start", "run_end", "run_skipped"):
        return ", ".join(f"{k}={v}" for k, v in data.items() if k in ("mode", "trigger", "status", "reason", "duration_seconds"))
    return ""


def entry_json(entry):
    shown = {k: v for k, v in entry.items() if k != "_time"}
    return json.dumps(shown, indent=2, ensure_ascii=False)


def make_table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    table.setAlternatingRowColors(True)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    table.horizontalHeader().setStretchLastSection(True)
    return table


def set_rows(table, rows, colors=None):
    """rows: lists of cell texts. colors: optional {column: color} per row (list of dicts)."""
    table.setSortingEnabled(False)
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            item = QTableWidgetItem("" if value is None else str(value))
            if isinstance(value, (int, float)):
                item.setData(Qt.DisplayRole, value)
            if colors and colors[r].get(c):
                item.setForeground(QColor(colors[r][c]))
            table.setItem(r, c, item)
