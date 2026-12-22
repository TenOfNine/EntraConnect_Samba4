"""Secrets stay out of the readable copy, "%" in values, lock probes, timeouts, dry-run identity."""
import importlib.util
import os
import socket
import stat
import sys
import tempfile
import threading
import unittest
from unittest import mock

from ui.core import config, schema, systemd, view


def libsync():
    """libsync with Samba replaced, unless it is already loaded."""
    names = ("ldb", "samba", "samba.auth", "samba.credentials", "samba.samdb", "samba.dsdb", "samba.getopt",
             "AdAccountReader")
    fakes = {n: mock.MagicMock() for n in names}
    fakes["AADInternals_python"] = mock.MagicMock()
    fakes["AADInternals_python.AADInternals"] = mock.MagicMock()
    with mock.patch.dict(sys.modules, fakes):
        sys.modules.pop("libsync", None)
        import libsync as module
    return module


class ViewTest(unittest.TestCase):
    CONF = ("[common]\n;password_ad = old-secret\npassword_ad = se%%cret\nuser_ad = sync\n"
            "proxy = http://me:p/w@proxy:3128\nbasedn = OU=100%%,DC=x\nunknown_token = abc\n")

    def test_no_secrets(self):
        text = view.redacted(config.ConfigDocument(self.CONF)).text()
        for secret in ("cret", "old", "p/w", "me:", "abc"):
            self.assertNotIn(secret, text)
        doc = config.ConfigDocument(text)
        self.assertEqual((doc.get("user_ad"), doc.get("proxy"), doc.get("basedn")),
                         ("sync", "http://proxy:3128", "OU=100%,DC=x"))

    def test_written_for_group_only(self):
        with tempfile.TemporaryDirectory() as d:
            conf = os.path.join(d, "azure.conf")
            with open(conf, "w") as f:
                f.write(self.CONF)
            path = view.write(conf, d)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o640)
            self.assertIsNone(view.write(conf, os.path.join(d, "missing")))


class PercentTest(unittest.TestCase):
    def doc(self, password):
        return config.ConfigDocument(f"[common]\ndo_delete = True\npassword_ad = {password}\n")

    def test_escaped_value_is_read_like_run_sync_and_kept(self):
        doc = self.doc("a%%b")
        self.assertEqual(doc.get("password_ad"), "a%b")
        schema.apply(doc, schema.FIELDS["password_ad"], "a%b")
        schema.apply(doc, schema.FIELDS["do_delete"], False)
        doc.check()
        self.assertEqual(doc.raw("password_ad"), "a%%b")

    def test_new_value_is_escaped(self):
        doc = self.doc("x")
        schema.apply(doc, schema.FIELDS["password_ad"], "50%(x)s%%")
        doc.check()
        self.assertEqual(doc.get("password_ad"), "50%(x)s%%")

    def test_unreadable_value_is_repaired_on_save(self):
        old = self.doc("a%b")
        with self.assertRaisesRegex(ValueError, "single"):
            old.check()
        new = config.ConfigDocument(old.text())
        schema.apply(new, schema.FIELDS["password_ad"], old.get("password_ad"))
        new.check()
        self.assertEqual(new.get("password_ad"), "a%b")
        self.assertEqual([c[0] for c in old.diff(new)], ["password_ad"])


class DeletionLimitTest(unittest.TestCase):
    def test_warning_when_raised(self):
        old = config.ConfigDocument("[common]\ndo_delete = True\n")
        new = config.ConfigDocument(old.text())
        new.set("max_deletions", 50)
        self.assertIn("from 10 to 50", " ".join(schema.warnings(old, new)))
        self.assertTrue(schema.validate(schema.FIELDS["max_deletions"], "-1"))
        self.assertEqual(schema.validate(schema.FIELDS["max_deletions"], "0"), "")


class LibsyncTest(unittest.TestCase):
    def test_status_probe_does_not_make_a_run_skip(self):
        lib = libsync()
        with tempfile.NamedTemporaryFile() as f:
            stop = threading.Event()
            probe = threading.Thread(target=lambda: [systemd.sync_running(f.name) for _ in iter(stop.is_set, True)])
            probe.start()
            try:
                for _ in range(500):
                    lock = lib.acquire_run_lock(f.name)
                    self.assertIsNotNone(lock)
                    lock.close()
            finally:
                stop.set()
                probe.join()
            with lib.acquire_run_lock(f.name):
                self.assertIsNone(lib.acquire_run_lock(f.name, wait=0.2))

    @unittest.skipIf(importlib.util.find_spec("requests") is None, "requests not installed")
    def test_request_without_timeout_ends(self):
        import requests
        lib = libsync()
        server = socket.create_server(("127.0.0.1", 0))      # accepts, never answers
        self.addCleanup(server.close)
        from requests.adapters import HTTPAdapter
        with mock.patch.object(HTTPAdapter, "send", HTTPAdapter.send), \
                mock.patch.object(lib, "DEFAULT_HTTP_TIMEOUT", (1, 0.3)):
            lib.set_default_http_timeout()
            session = requests.Session()
            session.trust_env = False
            with self.assertRaises(requests.exceptions.ReadTimeout):
                session.get(f"http://127.0.0.1:{server.getsockname()[1]}/")


if __name__ == "__main__":
    unittest.main()
