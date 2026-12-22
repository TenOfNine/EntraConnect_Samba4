"""What every page needs: the configuration and the files and services it points to."""
from .core import config, runlog, state, systemd, view


class AppContext:
    """doc is for display: normally the copy without the password (see core/view.py),
    since only root can read the configuration itself. The configuration page loads the
    full file on its own."""

    def __init__(self, conf_path=config.DEFAULT_PATH, view_dir=view.VIEW_DIR):
        self.conf_path = conf_path
        self.view_path = view.path_for(conf_path, view_dir)
        self.doc = None
        self.conf_error = ""
        self.paths = {}
        self.reload()

    def reload(self):
        try:
            self.doc = config.ConfigDocument.load(self.conf_path)
            self.conf_error = ""
        except PermissionError:
            self._load_view()
        except OSError as e:
            self.doc = config.ConfigDocument("", self.conf_path)
            self.conf_error = f"Cannot read {self.conf_path}: {e.strerror or e}"
        self.paths = config.paths_from_config(self.doc)

    def _load_view(self):
        try:
            self.doc = config.ConfigDocument.load(self.view_path)
            self.conf_error = ""
        except OSError as e:
            self.doc = config.ConfigDocument("", self.conf_path)
            self.conf_error = (f"Cannot read {self.view_path}, the copy of the configuration for this page: "
                               f"{e.strerror or e}. Run deploy/install.sh and sign in again.")

    def runs(self):
        """(runs newest first, number of unreadable lines, error text)"""
        try:
            runs, bad = runlog.load_runs(self.paths["logfile"])
            return runs, bad, ""
        except FileNotFoundError:
            return [], 0, ""
        except OSError as e:
            return [], 0, f"Cannot read {self.paths['logfile']}: {e.strerror or e}"

    def state(self):
        return state.StateDatabase(self.paths["dbpath"])

    def sync_running(self):
        return systemd.sync_running(self.paths["lockfile"])
