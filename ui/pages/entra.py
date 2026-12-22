import re

from PySide6.QtCore import QProcess, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QVBoxLayout)

from ..core import privileged
from .base import Page, styled_label
from .common import local_time

WARN_DAYS = 14


def warn_days(doc):
    """Warn when the automatic renewal (a third of the validity, at most 30 days before
    expiry) is clearly overdue: at half of that, at most 14 days."""
    try:
        days = int(doc.get("entra_certificate_days") or 90)
    except ValueError:
        days = 90
    return max(1, min(WARN_DAYS, max(1, min(30, days // 3)) // 2))
URL_RE = re.compile(r"(https://\S*devicelogin\S*?)[.,]?(\s|$)")
CODE_RE = re.compile(r"enter the code\s+([A-Z0-9-]{6,})")

ACTIONS = [
    ("verify", "Verify", "Check that Microsoft issues access tokens for the certificate. Changes nothing.", None),
    ("renew-certificate", "Renew certificate",
     "Renews the certificate if a third of its validity or less is left (at most 30 days). Each run does this on its own; use this when the "
     "overview reports that renewal failed.", None),
    ("enable-dirsync", "Enable directory synchronization",
     "Turns on directory synchronization (and password hash synchronization, if configured) in the tenant. "
     "Needed once, before the first run. Asks you to sign in as Global Administrator.",
     "Turn on directory synchronization in the tenant?"),
    ("renew-sso", "Renew single sign-on password",
     "Sets a new password for the computer account AZUREADSSOACC in Samba and in Microsoft Entra; creates the "
     "account first if needed. Do this every 30 days while seamless single sign-on is enabled. Asks you to "
     "sign in as Global Administrator.",
     "Set a new password for AZUREADSSOACC in Samba and Microsoft Entra?"),
    ("recover-certificate", "Recover expired certificate",
     "Only when the certificate has expired and runs fail: registers a new certificate on the existing "
     "application, replacing the expired ones. Refused while the certificate is valid or while the "
     "application has another valid certificate. Asks you to sign in as Global Administrator.",
     "Register a new certificate on the application, replacing its expired certificates?"),
    ("setup", "Set up application identity",
     "Creates the application and certificate this synchronization signs in with. Needed once per tenant; "
     "not needed when you moved entra_aba_dir from another host. Asks you to sign in as Global Administrator.",
     "Create the application identity in the tenant?"),
]


def latest_certificate_entry(runs):
    """(run, data) of the newest entra_certificate log entry, or (None, None)."""
    for run in runs:
        for entry in reversed(run.entries):
            if entry.get("type") == "entra_certificate" and isinstance(entry.get("data"), dict):
                return run, entry["data"]
    return None, None


def describe_certificate(data, warn=WARN_DAYS):
    """[(label, value, class)] for a certificate status."""
    if data.get("error"):
        return [("Certificate:", "Cannot be read: " + data["error"], "error")]
    if not data.get("configured"):
        return [("Certificate:", "Not set up yet", "warning")]
    rows = [("Application ID:", data.get("app_id") or "–", None), ("Setup status:", data.get("status") or "–", None)]
    if "days_remaining" in data:
        days = data["days_remaining"]
        cls = "error" if days <= 0 else "warning" if days <= warn else None
        text = (f"expired on {data['expires'][:10]}" if days <= 0
                else f"{data['expires'][:10]} ({days:.0f} days left)")
        if cls:
            text += (" – renewal is overdue: use 'Renew certificate' on the Microsoft Entra page" if days > 0
                     else " – use 'Recover expired certificate' on the Microsoft Entra page")
        rows.append(("Certificate expires:", text, cls))
    if data.get("pending_rotation"):
        rows.append(("Renewal:", "Started but not finished; the next run retries it", "warning"))
    return rows


class ActionDialog(QDialog):
    """Runs one Entra action as root and shows its output, with the sign-in code made easy to use."""

    def __init__(self, ctx, action, title, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(680, 460)
        layout = QVBoxLayout(self)
        self.signin = QGroupBox("Sign in")
        sign = QVBoxLayout(self.signin)
        sign.addWidget(styled_label("Open the page, enter the code and sign in as Global Administrator. "
                                    "The code is valid for about 15 minutes."))
        row = QHBoxLayout()
        self.code = QLabel("")
        self.code.setStyleSheet("font-size: 18pt; font-weight: 600; letter-spacing: 2px;")
        row.addWidget(self.code)
        row.addStretch()
        self.copy = QPushButton("Copy code")
        self.copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.code.text()))
        self.open = QPushButton("Open sign-in page")
        self.open.setProperty("primary", True)
        self.open.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.url)))
        row.addWidget(self.copy)
        row.addWidget(self.open)
        sign.addLayout(row)
        self.signin.hide()
        layout.addWidget(self.signin)

        self.output = QPlainTextEdit(readOnly=True)
        self.output.setStyleSheet("font-family: monospace; font-size: 9pt;")
        layout.addWidget(self.output, 1)
        self.state = styled_label("Running…", "muted")
        layout.addWidget(self.state)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.close_button = QPushButton("Cancel")
        self.close_button.clicked.connect(self._close)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

        self.url = ""
        self.text = ""
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._error)
        cmd = privileged.entra_action_command(action, ctx.conf_path)
        self.process.start(cmd[0], cmd[1:])

    def _read(self):
        data = bytes(self.process.readAllStandardOutput()).decode("utf-8", "replace")
        self.text += data
        self.output.insertPlainText(data)
        self.output.ensureCursorVisible()
        url, code = URL_RE.search(self.text), CODE_RE.search(self.text)
        if url and code and code.group(1) != self.code.text():
            self.url = url.group(1)
            self.code.setText(code.group(1))
            self.signin.show()

    def _finished(self, code, _status):
        self.signin.hide()
        if code == 0:
            self.state.setText("Finished.")
            self.state.setProperty("class", "ok")
        elif code in (126, 127) and self.process.program() == "pkexec":
            self.state.setText("Authentication was cancelled or failed.")
            self.state.setProperty("class", "error")
        else:
            self.state.setText(f"Failed (exit code {code}). See the output above.")
            self.state.setProperty("class", "error")
        self.state.style().unpolish(self.state)
        self.state.style().polish(self.state)
        self.close_button.setText("Close")

    def _error(self, error):
        if error == QProcess.FailedToStart:
            self.state.setText("Could not start: " + self.process.errorString())
            self.close_button.setText("Close")

    def _close(self):
        if self.process.state() != QProcess.NotRunning:
            if QMessageBox.question(self, "Cancel", "Stop waiting for this action?") != QMessageBox.Yes:
                return
            # The action runs as root and may not accept our signal; closing its output
            # ends it at its next output at the latest.
            self.process.kill()
            self.process.waitForFinished(2000)
        self.accept()


class EntraPage(Page):
    title = "Microsoft Entra"
    subtitle = ("The application identity this synchronization signs in with, and tasks that need an "
                "administrator sign-in. Each task asks for your password, because it runs as root.")

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.status_box = QGroupBox("Certificate")
        outer = QVBoxLayout(self.status_box)
        self.status_note = styled_label("", "muted")
        outer.addWidget(self.status_note)
        self.status_form = QFormLayout()
        outer.addLayout(self.status_form)
        read = QPushButton("Read current status")
        read.clicked.connect(self._read_status)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(read)
        outer.addLayout(row)
        self.layout_.addWidget(self.status_box)

        tasks = QGroupBox("Tasks")
        grid = QGridLayout(tasks)
        grid.setColumnStretch(0, 1)
        self.buttons = {}
        for i, (action, title, text, confirm) in enumerate(ACTIONS):
            label = QLabel(title)
            label.setStyleSheet("font-weight: 600;")
            grid.addWidget(label, 2 * i, 0)
            grid.addWidget(styled_label(text, "muted"), 2 * i + 1, 0)
            button = QPushButton(title.split()[0])
            button.clicked.connect(lambda _=False, a=action, t=title, c=confirm: self._run(a, t, c))
            grid.addWidget(button, 2 * i, 1, 2, 1)
            self.buttons[action] = button
        self.layout_.addWidget(tasks)
        self.layout_.addStretch()

    def _show(self, rows, note):
        while self.status_form.rowCount():
            self.status_form.removeRow(0)
        for label, value, cls in rows:
            self.status_form.addRow(label, styled_label(value, cls))
        self.status_note.setText(note)

    def refresh(self):
        self.ctx.reload()
        runs, _, _ = self.ctx.runs()
        run, data = latest_certificate_entry(runs)
        if data is None:
            self._show([], "No run has logged the certificate yet. Use 'Read current status'.")
        else:
            self._show(describe_certificate(data, warn_days(self.ctx.doc)),
                       f"As logged by the run of {local_time(run.start)}.")
        try:
            sso = self.ctx.doc.getboolean("enable_single_sign_on", False)
        except ValueError:
            sso = False
        self.buttons["renew-sso"].setEnabled(sso)
        self.buttons["renew-sso"].setToolTip("" if sso else "Seamless single sign-on is disabled in Configuration.")

    def _read_status(self):
        try:
            data = privileged.entra_status(self.ctx.conf_path)
        except (privileged.HelperError, ValueError) as e:
            self._show([], f"Cannot read the status: {e}")
            return
        self._show(describe_certificate(data, warn_days(self.ctx.doc)), "Read just now.")

    def _run(self, action, title, confirm):
        if confirm and QMessageBox.question(self, title, confirm) != QMessageBox.Yes:
            return
        ActionDialog(self.ctx, action, title, self).exec()
        self.refresh()
