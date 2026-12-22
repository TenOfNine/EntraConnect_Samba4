from PySide6.QtWidgets import QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QPushButton

from ..core import runlog, systemd
from ..core.schema import FIELDS
from .base import Page, styled_label
from .common import STATUS_TEXT, local_time
from .entra import describe_certificate, latest_certificate_entry, warn_days

FEATURES = [
    ("hash_synchronization", "Password hash synchronization", False),
    ("sync_device", "Device synchronization (hybrid join)", False),
    ("create_service_connection_point", "Service connection point", False),
    ("enable_single_sign_on", "Seamless single sign-on", False),
    ("do_delete", "Delete objects removed on-premises", False),
    ("calculate_deletions_based_on_last_sync", "Calculate deletions from last sync", False),
]


def describe_counts(counts):
    parts = []
    for key, label in (("send", "sent"), ("delete", "deleted"), ("send_nthash", "password hashes"), ("error", "errors")):
        if counts.get(key):
            parts.append(f"{counts[key]} {label}")
    return ", ".join(parts) or "no changes"


class OverviewPage(Page):
    title = "Overview"
    subtitle = "Current configuration and state of the synchronization."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.message = styled_label("", "error")
        self.layout_.addWidget(self.message)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        self.sync_form = self._group(grid, "Synchronization", 0, 0)
        self.last_form = self._group(grid, "Last run", 0, 1)
        self.tenant_form = self._group(grid, "Tenant and directory", 1, 0)
        self.feature_form = self._group(grid, "Optional features", 1, 1)
        self.layout_.addLayout(grid)
        self.layout_.addStretch()

        buttons = QHBoxLayout()
        buttons.addStretch()
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        buttons.addWidget(refresh)
        self.layout_.addLayout(buttons)

    def _group(self, grid, title, row, col):
        box = QGroupBox(title)
        form = QFormLayout(box)
        form.setHorizontalSpacing(18)
        grid.addWidget(box, row, col)
        return form

    @staticmethod
    def _fill(form, rows):
        while form.rowCount():
            form.removeRow(0)
        for label, value, cls in rows:
            form.addRow(label, styled_label(value, cls))

    def refresh(self):
        ctx = self.ctx
        ctx.reload()
        doc = ctx.doc
        messages = [ctx.conf_error] if ctx.conf_error else []

        def flag(key, default=False):
            try:
                return doc.getboolean(key, default)
            except ValueError:
                messages.append(f"{key} has a value that is not True or False.")
                return default

        staging = flag("dry_run")
        running = ctx.sync_running()
        timer = systemd.timer_active()
        self._fill(self.sync_form, [
            ("Staging mode:", "Enabled: runs only show what they would change" if staging else "Disabled",
             "warning" if staging else None),
            ("Run in progress:", {True: "Yes", False: "No", None: "Unknown (lock file not readable)"}[running], None),
            ("Scheduled runs:", "Active" if timer else "Timer not active", None if timer else "warning"),
            ("Next run:", systemd.next_run() or "–", None),
        ])

        runs, bad, error = ctx.runs()
        if error:
            messages.append(error)
        real = [r for r in runs if r.status != runlog.SKIPPED]
        if real:
            last = real[0]
            text, cls = STATUS_TEXT[last.status]
            mode = last.mode if not last.legacy else "unknown (logged before run tracking)"
            self._fill(self.last_form, [
                ("Started:", local_time(last.start), None),
                ("Mode:", mode + (" (preview, nothing changed)" if last.dry_run else ""), None),
                ("Started by:", last.trigger, None),
                ("Result:", text, cls),
                ("Changes:", describe_counts(last.counts), None),
            ])
        else:
            self._fill(self.last_form, [("", "No runs found in " + ctx.paths["logfile"], "muted")])

        try:
            counts = ctx.state().counts()
            synced = ", ".join(f"{n} {kind}{'' if n == 1 else 's'}" for kind, n in sorted(counts.items())) or "none"
            synced_cls = None
        except Exception as e:  # missing, unreadable or not yet created
            synced, synced_cls = f"Cannot read {ctx.paths['dbpath']}: {e}", "error"
        _, cert = latest_certificate_entry(runs)
        cert_rows = describe_certificate(cert, warn_days(doc)) if cert else [("Certificate:", "not logged yet", "muted")]
        self._fill(self.tenant_form, [
            ("Tenant domain:", doc.get("azureadname") or "–", None),
            *[r for r in cert_rows if r[0] in ("Certificate:", "Certificate expires:", "Renewal:")],
            ("Tenant ID:", doc.get("tenant_id") or "determined automatically", None),
            ("Source anchor:", doc.get("SourceAnchorAttr") or "–", None),
            ("Samba database:", doc.get("url") or "/var/lib/samba/private/sam.ldb", None),
            ("Synchronized objects:", synced, synced_cls),
        ])

        self._fill(self.feature_form, [
            (label + ":", "Enabled" if flag(key, default) else "Disabled", None) for key, label, default in FEATURES
        ] + [("Deletion limit per run:", doc.get("max_deletions") or str(FIELDS["max_deletions"].default), None)])

        self.message.setText("\n".join(messages))
        self.message.setVisible(bool(messages))
