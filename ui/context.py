"""What every page needs: the configuration and the files and services it points to."""
from .core import config, runlog, state, systemd


class AppContext:
    def __init__(self, conf_path=config.DEFAULT_PATH):
        self.conf_path = conf_path
        self.doc = None
        self.conf_error = ""
        self.paths = {}
        self.reload()

    def reload(self):
        try:
            self.doc = config.ConfigDocument.load(self.conf_path)
            self.conf_error = ""
        except OSError as e:
            self.doc = config.ConfigDocument("", self.conf_path)
            self.conf_error = f"Cannot read {self.conf_path}: {e.strerror or e}"
        self.paths = config.paths_from_config(self.doc)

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
