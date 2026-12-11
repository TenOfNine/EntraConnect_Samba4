import json
import os

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
                               QRadioButton, QVBoxLayout)

from ..core import systemd
from ..core.runlog import parse_timestamp
from .base import Page, styled_label
from .common import entry_kind, entry_name, entry_summary

MODES = [
    ("delta", "Delta synchronization",
     "Sends only what changed since the last run. This is what the scheduled runs do."),
    ("full", "Full synchronization",
     "Sends all users, groups, devices and password hashes again (--force). Takes longer; use it after "
     "resolving conflicts or when objects were changed in Microsoft Entra by hand."),
    ("preview", "Preview",
     "Runs a delta synchronization that changes nothing and logs what it would do (--dryrun)."),
]
POLL_MS = 2000


class RunPage(Page):
    title = "Run synchronization"
    subtitle = "Start a run in addition to the scheduled ones. Only one run can be active at a time."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.staging = styled_label("", "warning")
        self.layout_.addWidget(self.staging)

        self.group = QButtonGroup(self)
        for i, (mode, label, text) in enumerate(MODES):
            radio = QRadioButton(label)
            radio.setStyleSheet("font-weight: 600; margin-top: 8px;")
            radio.setProperty("mode", mode)
            self.group.addButton(radio, i)
            self.layout_.addWidget(radio)
            desc = styled_label(text, "muted")
            desc.setContentsMargins(24, 0, 0, 0)
            self.layout_.addWidget(desc)
        self.group.button(0).setChecked(True)

        bar = QHBoxLayout()
        self.status = QLabel("")
        bar.addWidget(self.status, 1)
        self.start = QPushButton("Start")
        self.start.setProperty("primary", True)
        self.start.clicked.connect(self._start)
        bar.addWidget(self.start)
        self.layout_.addSpacing(10)
        self.layout_.addLayout(bar)
        self.result = styled_label("", "error")
        self.layout_.addWidget(self.result)

        self.layout_.addWidget(QLabel("Log of runs since this page was opened:"))
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setStyleSheet("font-family: monospace; font-size: 9pt;")
        self.layout_.addWidget(self.log, 1)

        self.offset = None
        self.timer = QTimer(self)
        self.timer.setInterval(POLL_MS)
        self.timer.timeout.connect(self._poll)

    def refresh(self):
        self.ctx.reload()
        try:
            staging = self.ctx.doc.getboolean("dry_run", False)
        except ValueError:
            staging = False
        self.staging.setText("Staging mode is enabled (dry_run = True): delta and full runs also change nothing "
                             "until it is turned off in Configuration." if staging else "")
        self.staging.setVisible(staging)
        if self.offset is None:
            try:
                self.offset = os.path.getsize(self.ctx.paths["logfile"])
            except OSError:
                self.offset = 0
        self._poll()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def _poll(self):
        running = self.ctx.sync_running()
        self.status.setText({True: "A run is in progress.", False: "No run in progress.",
                             None: "Cannot tell whether a run is in progress (lock file not readable)."}[running])
        self.start.setEnabled(running is not True)
        self._read_new_lines()

    def _read_new_lines(self):
        path = self.ctx.paths["logfile"]
        try:
            size = os.path.getsize(path)
            if size < (self.offset or 0):     # log was rotated
                self.offset = 0
            with open(path, encoding="utf-8", errors="replace") as f:
                f.seek(self.offset or 0)
                chunk = f.read()
                self.offset = f.tell()
        except OSError:
            return
        lines = chunk.splitlines(keepends=True)
        if lines and not lines[-1].endswith("\n"):   # incomplete line: read again next time
            self.offset -= len(lines.pop().encode("utf-8"))
        for line in lines:
            try:
                entry = json.loads(line)
                time = parse_timestamp(entry["timestamp"]).astimezone().strftime("%H:%M:%S")
            except (ValueError, KeyError, TypeError):
                continue
            preview = " [preview]" if entry.get("dry_run") else ""
            parts = [time, f"{entry.get('type', ''):<12}", f"{entry_kind(entry):<6}", entry_name(entry), entry_summary(entry)]
            self.log.appendPlainText("  ".join(parts).rstrip() + preview)

    def _start(self):
        mode = self.group.checkedButton().property("mode")
        if mode == "full":
            answer = QMessageBox.question(
                self, "Full synchronization",
                "Send all objects and password hashes to Microsoft Entra again?\n\nThis can take a while.")
            if answer != QMessageBox.Yes:
                return
        ok, message = systemd.start_run(mode)
        if ok:
            self.result.setProperty("class", "ok")
            self.result.setText(f"Started {systemd.unit_for(mode)}. Its entries appear below.")
        else:
            self.result.setProperty("class", "error")
            self.result.setText(f"Could not start {systemd.unit_for(mode)}: {message or 'unknown error'}\n"
                                "The systemd units and the permission to start them are set up by the installation.")
        self.result.style().unpolish(self.result)
        self.result.style().polish(self.result)
        self._poll()
