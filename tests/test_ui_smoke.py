"""Starts the window without a screen. Skipped where PySide6 is not installed."""
import os
import unittest

try:
    import PySide6  # noqa: F401
except ImportError:
    PySide6 = None

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@unittest.skipIf(PySide6 is None, "PySide6 not installed")
class SmokeTest(unittest.TestCase):
    def test_all_pages_open(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        from ui.app import MainWindow
        from ui.context import AppContext

        app = QApplication.instance() or QApplication([])
        window = MainWindow(AppContext(os.path.join(REPO, "azure.conf.exemple")))
        for row in range(window.nav.count()):
            window.nav.setCurrentRow(row)
            app.processEvents()
        window.close()


if __name__ == "__main__":
    unittest.main()
