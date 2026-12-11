from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QListWidget, QMainWindow, QStackedWidget, QVBoxLayout,
                               QWidget)

from . import APP_NAME
from .pages.base import PlaceholderPage
from .pages.overview import OverviewPage


class MainWindow(QMainWindow):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(APP_NAME)
        self.resize(1040, 700)

        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QWidget(objectName="header")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 10, 16, 10)
        header_layout.addWidget(QLabel(APP_NAME))
        header_layout.addStretch()
        conf = QLabel(ctx.conf_path)
        conf.setStyleSheet("font-size: 9pt; font-weight: normal;")
        header_layout.addWidget(conf)
        outer.addWidget(header)

        body = QHBoxLayout()
        body.setSpacing(0)
        self.nav = QListWidget(objectName="nav")
        self.nav.setFixedWidth(210)
        self.stack = QStackedWidget(objectName="content")
        body.addWidget(self.nav)
        body.addWidget(self.stack, 1)
        outer.addLayout(body, 1)
        self.setCentralWidget(root)

        self.pages = [
            ("Overview", OverviewPage(ctx)),
            ("Configuration", PlaceholderPage(ctx, "Configuration", "Change the synchronization settings step by step.")),
            ("Run synchronization", PlaceholderPage(ctx, "Run synchronization", "Start a delta, full or preview run.")),
            ("History", PlaceholderPage(ctx, "History", "Past runs with their changes and errors.")),
            ("Objects", PlaceholderPage(ctx, "Objects", "Search the objects sent to Microsoft Entra.")),
        ]
        for name, page in self.pages:
            self.nav.addItem(name)
            self.stack.addWidget(page)
        self.nav.currentRowChanged.connect(self._show)
        self.nav.setCurrentRow(0)

    def _show(self, row):
        self.stack.setCurrentIndex(row)
        self.stack.currentWidget().refresh()

    def page(self, name):
        return dict(self.pages)[name]
