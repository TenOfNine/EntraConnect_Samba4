import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton, QSplitter

from .base import Page, styled_label
from .common import make_table, set_rows

HEADERS = ["Type", "Name", "Display name", "Source anchor", "Last sent", "Last password hash"]
TYPES = [("All types", None), ("Users", "user"), ("Groups", "group"), ("Devices", "device")]
LIMIT = 1000


class ObjectsPage(Page):
    title = "Objects"
    subtitle = ("Objects this synchronization has sent to Microsoft Entra, as stored in its state database: "
                "the data last sent and when.")

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.objects = []
        bar = QHBoxLayout()
        self.text = QLineEdit(placeholderText="Search name, attribute value or source anchor")
        self.text.returnPressed.connect(self.refresh)
        self.kind = QComboBox()
        for label, value in TYPES:
            self.kind.addItem(label, value)
        self.kind.currentIndexChanged.connect(self.refresh)
        search = QPushButton("Search")
        search.setProperty("primary", True)
        search.clicked.connect(self.refresh)
        bar.addWidget(self.text, 1)
        bar.addWidget(self.kind)
        bar.addWidget(search)
        self.layout_.addLayout(bar)
        self.message = styled_label("", "muted")
        self.layout_.addWidget(self.message)

        self.table = make_table(HEADERS)
        self.table.itemSelectionChanged.connect(self._selected)
        self.detail = QPlainTextEdit(readOnly=True)
        self.detail.setPlaceholderText("Select an object to see the data last sent.")
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.table)
        split.addWidget(self.detail)
        split.setSizes([380, 260])
        self.layout_.addWidget(split, 1)

    def refresh(self):
        self.ctx.reload()
        try:
            self.objects = self.ctx.state().search(self.text.text().strip(), self.kind.currentData(), LIMIT)
        except Exception as e:
            self.objects = []
            self.message.setProperty("class", "error")
            self.message.setText(f"Cannot read {self.ctx.paths['dbpath']}: {e}")
        else:
            self.message.setProperty("class", "muted")
            more = f" (only the first {LIMIT} are shown)" if len(self.objects) == LIMIT else ""
            self.message.setText(f"{len(self.objects)} objects{more}.")
        self.message.style().unpolish(self.message)
        self.message.style().polish(self.message)
        set_rows(self.table, [[o.object_type, o.name, o.display_name, o.sourceanchor, o.last_data_send_date[:19],
                               o.last_send_hashnt_date[:19]] for o in self.objects])
        self.detail.clear()

    def _selected(self):
        rows = self.table.selectionModel().selectedRows()
        if rows:
            obj = self.objects[rows[0].row()]
            self.detail.setPlainText(json.dumps(obj.data, indent=2, ensure_ascii=False))
