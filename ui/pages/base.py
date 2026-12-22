from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


class Page(QWidget):
    """A page with a title and subtitle. refresh() is called whenever it is shown."""

    title = ""
    subtitle = ""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(28, 20, 28, 20)
        heading = QLabel(self.title, objectName="pageTitle")
        self.layout_.addWidget(heading)
        if self.subtitle:
            sub = QLabel(self.subtitle, objectName="pageSubtitle")
            sub.setWordWrap(True)
            self.layout_.addWidget(sub)

    def refresh(self):
        pass


def styled_label(text="", cls=None):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextInteractionFlags(label.textInteractionFlags() | label.textInteractionFlags().TextSelectableByMouse)
    if cls:
        label.setProperty("class", cls)
    return label


class PlaceholderPage(Page):
    def __init__(self, ctx, title, subtitle, parent=None):
        self.title, self.subtitle = title, subtitle
        super().__init__(ctx, parent)
        self.layout_.addWidget(styled_label("This page is not built yet.", "muted"))
        self.layout_.addStretch()
