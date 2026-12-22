import argparse
import sys

from . import APP_NAME
from .core.config import DEFAULT_PATH


def main(argv=None):
    parser = argparse.ArgumentParser(prog="run_ui.sh", description=APP_NAME)
    parser.add_argument("--conf", default=DEFAULT_PATH, help="path to azure.conf")
    args, qt_args = parser.parse_known_args(argv)

    from PySide6.QtWidgets import QApplication

    from .app import MainWindow
    from .context import AppContext
    from .style import STYLESHEET

    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName(APP_NAME)
    app.setStyleSheet(STYLESHEET)
    window = MainWindow(AppContext(args.conf))
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
