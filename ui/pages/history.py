from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget

from ..core import runlog
from .base import Page, styled_label
from .common import (STATUS_COLOR, STATUS_TEXT, entry_json, entry_kind, entry_name, entry_summary, local_time, make_table,
                     set_rows)

RUN_HEADERS = ["Started", "Mode", "Started by", "Result", "Duration", "Sent", "Deleted", "Hashes", "Errors"]
ENTRY_HEADERS = ["Time", "Action", "Object type", "Object", "Details"]


class HistoryPage(Page):
    title = "History"
    subtitle = "Past runs, newest first. Select a run to see what it did."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.runs = []
        self.shown = []
        self.entries = []

        bar = QHBoxLayout()
        self.show_previews = QCheckBox("Show preview runs")
        self.show_previews.setChecked(True)
        self.show_skipped = QCheckBox("Show skipped runs")
        self.errors_only = QCheckBox("Only runs with errors")
        for box in (self.show_previews, self.show_skipped, self.errors_only):
            box.toggled.connect(self._fill_runs)
            bar.addWidget(box)
        bar.addStretch()
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        bar.addWidget(refresh)
        self.layout_.addLayout(bar)
        self.message = styled_label("", "muted")
        self.layout_.addWidget(self.message)

        self.run_table = make_table(RUN_HEADERS)
        self.run_table.itemSelectionChanged.connect(self._run_selected)
        self.entry_table = make_table(ENTRY_HEADERS)
        self.entry_table.itemSelectionChanged.connect(self._entry_selected)
        self.only_changes = QCheckBox("Hide password hash entries")
        self.only_changes.toggled.connect(self._run_selected)
        self.detail = QPlainTextEdit(readOnly=True)
        self.detail.setPlaceholderText("Select an entry to see all of its data.")

        lower = QWidget()
        lower_layout = QVBoxLayout(lower)
        lower_layout.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        self.run_label = QLabel("")
        self.run_label.setStyleSheet("font-weight: 600;")
        head.addWidget(self.run_label)
        head.addStretch()
        head.addWidget(self.only_changes)
        lower_layout.addLayout(head)
        inner = QSplitter(Qt.Horizontal)
        inner.addWidget(self.entry_table)
        inner.addWidget(self.detail)
        inner.setSizes([620, 380])
        lower_layout.addWidget(inner)

        split = QSplitter(Qt.Vertical)
        split.addWidget(self.run_table)
        split.addWidget(lower)
        split.setSizes([300, 360])
        self.layout_.addWidget(split, 1)

    def refresh(self):
        self.ctx.reload()
        self.runs, bad, error = self.ctx.runs()
        notes = []
        if error:
            notes.append(error)
        if bad:
            notes.append(f"{bad} lines of the log could not be read and are left out.")
        if any(r.legacy for r in self.runs):
            notes.append("Runs logged before run tracking was added are grouped by time; their mode is unknown.")
        self.message.setText(" ".join(notes))
        self.message.setVisible(bool(notes))
        self._fill_runs()

    def _fill_runs(self):
        shown = []
        for r in self.runs:
            if r.dry_run and not self.show_previews.isChecked():
                continue
            if r.status == runlog.SKIPPED and not self.show_skipped.isChecked():
                continue
            if self.errors_only.isChecked() and not r.errors and r.status != runlog.FAILED:
                continue
            shown.append(r)
        self.shown = shown
        rows, colors = [], []
        for r in shown:
            c = r.counts
            text, cls = STATUS_TEXT[r.status]
            mode = "unknown" if r.legacy else r.mode
            rows.append([local_time(r.start), mode, r.trigger if not r.legacy else "", text,
                         f"{r.duration_seconds:.0f} s", c.get("send", 0), c.get("delete", 0),
                         c.get("send_nthash", 0), c.get("error", 0)])
            colors.append({3: STATUS_COLOR[cls]})
        set_rows(self.run_table, rows, colors)
        self.entry_table.setRowCount(0)
        self.detail.clear()
        self.run_label.setText("")
        if shown:
            self.run_table.selectRow(0)

    def _run_selected(self):
        rows = self.run_table.selectionModel().selectedRows()
        if not rows:
            return
        run = self.shown[rows[0].row()]
        entries = [e for e in run.entries if not (self.only_changes.isChecked() and e.get("type") == "send_nthash")]
        self.entries = entries
        preview = " – preview, nothing was changed" if run.dry_run else ""
        self.run_label.setText(f"Run of {local_time(run.start)}{preview}")
        set_rows(self.entry_table, [
            [e["_time"].astimezone().strftime("%H:%M:%S"), e.get("type", ""), entry_kind(e), entry_name(e),
             entry_summary(e)] for e in entries
        ], [{1: STATUS_COLOR["error"]} if e.get("type") == "error" else {} for e in entries])
        self.detail.clear()

    def _entry_selected(self):
        rows = self.entry_table.selectionModel().selectedRows()
        if rows:
            self.detail.setPlainText(entry_json(self.entries[rows[0].row()]))
