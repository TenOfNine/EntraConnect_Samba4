from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QScrollArea,
                               QStackedWidget, QVBoxLayout, QWidget)

from ..core import config, privileged, schema
from .base import Page, styled_label
from .common import make_table, set_rows


class OuDialog(QDialog):
    """Pick OUs from the domain; returns them joined by |, as basedn_* expects."""

    def __init__(self, dns, selected, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Select organizational units")
        self.resize(560, 480)
        layout = QVBoxLayout(self)
        layout.addWidget(styled_label("Objects in the checked containers and everything below them are "
                                      "synchronized. Check none to use the default.", "muted"))
        self.list = QListWidget()
        chosen = {s.strip().lower() for s in selected}
        base_depth = min(len(dn.split(",")) for dn in dns) if dns else 0
        for dn in dns:
            item = QListWidgetItem("    " * (len(dn.split(",")) - base_depth) + dn.split(",")[0] + f"   ({dn})")
            item.setData(Qt.UserRole, dn)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if dn.lower() in chosen else Qt.Unchecked)
            self.list.addItem(item)
        layout.addWidget(self.list)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def value(self):
        items = (self.list.item(i) for i in range(self.list.count()))
        return "|".join(i.data(Qt.UserRole) for i in items if i.checkState() == Qt.Checked)


class ConfigurationPage(Page):
    title = "Configuration"
    subtitle = ("Change the synchronization settings step by step. Nothing is written until you save on the "
                "last step; the previous file is kept as a backup.")

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.widgets = {}
        self.loaded = False
        self.asked = False
        self.doc = config.ConfigDocument("", ctx.conf_path)     # the full file, unlike ctx.doc
        self.ous = None

        # Shown instead of the steps until the file has been read.
        self.locked = QWidget()
        locked = QVBoxLayout(self.locked)
        self.locked_text = styled_label("")
        locked.addWidget(self.locked_text)
        unlock = QPushButton("Open configuration…")
        unlock.clicked.connect(self._load)
        row = QHBoxLayout()
        row.addWidget(unlock)
        row.addStretch()
        locked.addLayout(row)
        locked.addStretch()
        self.layout_.addWidget(self.locked, 1)
        self.editor = QWidget()
        editor = QVBoxLayout(self.editor)
        editor.setContentsMargins(0, 0, 0, 0)
        self.layout_.addWidget(self.editor, 1)
        self.editor.hide()

        body = QHBoxLayout()
        self.steps = QListWidget(objectName="steps")
        self.steps.setFixedWidth(230)
        self.steps.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.stack = QStackedWidget()
        body.addWidget(self.steps)
        body.addWidget(self.stack, 1)
        editor.addLayout(body, 1)

        for step in schema.STEPS:
            self.steps.addItem(step.title)
            self.stack.addWidget(self._step_page(step))
        self.steps.addItem("Ready to save")
        self.stack.addWidget(self._summary_page())
        self.steps.currentRowChanged.connect(self._go)

        self.error = styled_label("", "error")
        editor.addWidget(self.error)
        bar = QHBoxLayout()
        self.discard = QPushButton("Discard changes")
        self.discard.clicked.connect(self._discard)
        bar.addWidget(self.discard)
        bar.addStretch()
        self.prev = QPushButton("Previous")
        self.prev.clicked.connect(lambda: self.steps.setCurrentRow(self.steps.currentRow() - 1))
        self.next = QPushButton("Next")
        self.next.setProperty("primary", True)
        self.next.clicked.connect(self._next)
        bar.addWidget(self.prev)
        bar.addWidget(self.next)
        editor.addLayout(bar)

    # Building

    def _step_page(self, step):
        inner = QWidget()
        layout = QVBoxLayout(inner)
        title = QLabel(step.title)
        title.setStyleSheet("font-size: 13pt; font-weight: 600;")
        layout.addWidget(title)
        layout.addWidget(styled_label(step.description, "muted"))
        form = QFormLayout()
        form.setVerticalSpacing(4)
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        for f in step.fields:
            widget, editor = self._editor(f)
            self.widgets[f.key] = editor
            box = QVBoxLayout()
            box.setSpacing(1)
            box.addWidget(widget)
            if f.help:
                box.addWidget(styled_label(f.help, "muted"))
            form.addRow(f.label + ":" if f.kind != "bool" else "", box)
        layout.addLayout(form)
        if step.title == "Connect to Samba":
            row = QHBoxLayout()
            test = QPushButton("Test connection")
            test.clicked.connect(self._test_samba)
            row.addWidget(test)
            row.addStretch()
            layout.addLayout(row)
            self.samba_result = styled_label("Checks the settings above, including unsaved changes, and counts "
                                             "what would be synchronized with the current filters.", "muted")
            layout.addWidget(self.samba_result)
        layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner.setObjectName("stepPage")
        scroll.setStyleSheet("QScrollArea, #stepPage { background: #ffffff; }")
        scroll.setWidget(inner)
        return scroll

    def _editor(self, f):
        if f.kind == "bool":
            box = QCheckBox(f.label)
            return box, box
        if f.kind == "choice":
            combo = QComboBox()
            combo.setEditable(True)
            combo.addItems(f.choices)
            return combo, combo
        line = QLineEdit()
        if f.kind == "password":
            line.setEchoMode(QLineEdit.Password)
        if f.default not in (None, ""):
            line.setPlaceholderText(f"Default: {f.default}")
        if f.kind != "dnlist":
            return line, line
        line.setPlaceholderText("Default: the whole domain")
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(line, 1)
        browse = QPushButton("Browse…")
        browse.clicked.connect(lambda: self._browse(line))
        h.addWidget(browse)
        return row, line

    def _summary_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        title = QLabel("Ready to save")
        title.setStyleSheet("font-size: 13pt; font-weight: 600;")
        layout.addWidget(title)
        self.summary_note = styled_label("", "muted")
        layout.addWidget(self.summary_note)
        self.warnings = styled_label("", "warning")
        layout.addWidget(self.warnings)
        self.changes = make_table(["Setting", "Current value", "New value"])
        layout.addWidget(self.changes, 1)
        return page

    # Values

    def _get(self, f):
        w = self.widgets[f.key]
        if f.kind == "bool":
            return w.isChecked()
        if f.kind == "choice":
            return w.currentText()
        return w.text()

    def _set(self, f, value):
        w = self.widgets[f.key]
        if f.kind == "bool":
            w.setChecked(bool(value))
        elif f.kind == "choice":
            w.setCurrentText(value or (f.default or ""))
        else:
            w.setText(value)

    def _load(self):
        try:
            self.doc = privileged.read_config(self.ctx.conf_path)
        except (privileged.HelperError, OSError, ValueError) as e:
            self.loaded = False
            self.editor.hide()
            self.locked.show()
            self.locked_text.setText(f"The configuration was not opened: {e}")
            return
        self.locked.hide()
        self.editor.show()
        for f in schema.FIELDS.values():
            self._set(f, schema.current_value(self.doc, f))
        self.loaded = True
        self.steps.setCurrentRow(0)
        self._go(0)

    def _new_doc(self):
        doc = config.ConfigDocument(self.doc.text(), self.ctx.conf_path)
        for f in schema.FIELDS.values():
            schema.apply(doc, f, self._get(f))
        return doc

    def _errors(self, steps):
        return [e for step in steps for f in step.fields for e in [schema.validate(f, self._get(f))] if e]

    # Navigation

    def refresh(self):
        if self.loaded or self.asked:
            return
        self.asked = True
        self.locked_text.setText("The configuration holds the password of the Samba account, so only root can "
                                 "read it. Opening it asks for your password.")
        QTimer.singleShot(0, self._load)    # show the page before the password prompt

    def _go(self, row):
        self.stack.setCurrentIndex(row)
        last = row == len(schema.STEPS)
        self.prev.setEnabled(row > 0)
        self.next.setText("Save" if last else "Next")
        self.error.setText("")
        if last:
            self._fill_summary()

    def _next(self):
        row = self.steps.currentRow()
        if row < len(schema.STEPS):
            errors = self._errors([schema.STEPS[row]])
            if errors:
                self.error.setText(" ".join(errors))
                return
            self.steps.setCurrentRow(row + 1)
        else:
            self._save()

    def _fill_summary(self):
        errors = self._errors(schema.STEPS)
        new = self._new_doc()
        diff = self.doc.diff(new)
        hidden = {"password_ad"}
        set_rows(self.changes, [[key, "••••" if key in hidden and old else old if old is not None else "(not set)",
                                 "••••" if key in hidden and value else value if value is not None else "(not set)"]
                                for key, old, value in diff])
        warn = schema.warnings(self.doc, new)
        self.warnings.setText("\n".join("⚠ " + w for w in warn))
        self.warnings.setVisible(bool(warn))
        if errors:
            self.summary_note.setText("Fix these first: " + " ".join(errors))
        elif not diff:
            self.summary_note.setText("Nothing has changed.")
        else:
            self.summary_note.setText(f"{len(diff)} settings change in {self.ctx.conf_path}. Saving asks for "
                                      "your password.")
        self.next.setEnabled(bool(diff) and not errors)

    def _save(self):
        new = self._new_doc()
        warn = schema.warnings(self.doc, new)
        if warn and QMessageBox.warning(self, "Save configuration", "\n\n".join(warn) + "\n\nSave anyway?",
                                        QMessageBox.Save | QMessageBox.Cancel) != QMessageBox.Save:
            return
        try:
            backup = privileged.save_config(new, self.ctx.conf_path)
        except (privileged.HelperError, OSError, ValueError) as e:
            self.error.setText(f"Not saved: {e}")
            return
        QMessageBox.information(self, "Configuration saved",
                                f"Saved {self.ctx.conf_path}." + (f"\nPrevious version: {backup}" if backup else "")
                                + "\n\nThe next run uses the new settings.")
        self.doc = new      # what was just written; no need to ask for the password again
        self.steps.setCurrentRow(0)
        self.next.setEnabled(True)

    def _discard(self):
        if QMessageBox.question(self, "Discard changes", "Reload the settings from the file?") == QMessageBox.Yes:
            self._load()

    def _test_samba(self):
        self.samba_result.setProperty("class", "muted")
        self.samba_result.setText("Testing…")
        self.samba_result.repaint()
        try:
            r = privileged.samba_test(self._new_doc(), self.ctx.conf_path)
        except (privileged.HelperError, ValueError) as e:
            r = {"connected": False, "error": str(e)}
        if not r.get("connected"):
            text, cls = f"Connection failed: {r.get('error', 'unknown error')}", "error"
        else:
            lines = [f"Connected to {r.get('domain', '')} ({r.get('url')})."]
            for kind in ("users", "groups", "computers"):
                if r.get(kind) is None:
                    lines.append(f"{kind.capitalize()}: search failed: {r.get(kind + '_error')}")
                else:
                    lines.append(f"{kind.capitalize()} found with the current filters: {r[kind]}")
            access = r.get("password_access")
            if access is None:
                lines.append("Password hashes: not checked, no user found.")
            elif access:
                lines.append(f"Password hashes: readable (checked with {r['password_check_account']}).")
            else:
                lines.append(f"Password hashes: NOT readable with this account ({r.get('password_error', 'no value')}). "
                             "Password hash synchronization needs the right to replicate directory changes.")
            failed = access is False or any(r.get(k) is None for k in ("users", "groups", "computers"))
            text, cls = "\n".join(lines), "warning" if failed else "ok"
        self.samba_result.setProperty("class", cls)
        self.samba_result.setText(text)
        self.samba_result.style().unpolish(self.samba_result)
        self.samba_result.style().polish(self.samba_result)

    def _browse(self, line):
        key = (self._get(schema.FIELDS["url"]), self._get(schema.FIELDS["user_ad"]),
               self._get(schema.FIELDS["password_ad"]), self._get(schema.FIELDS["pathsmbconf"]))
        if getattr(self, "ous_key", None) != key:
            self.ous, self.ous_key = None, key
        if self.ous is None:
            try:
                self.ous = privileged.list_ous(self._new_doc(), self.ctx.conf_path)
            except (privileged.HelperError, ValueError) as e:
                self.error.setText(f"Cannot read the organizational units: {e}")
                return
        dialog = OuDialog(self.ous, [s for s in line.text().split("|") if s.strip()], self)
        if dialog.exec() == QDialog.Accepted:
            line.setText(dialog.value())
