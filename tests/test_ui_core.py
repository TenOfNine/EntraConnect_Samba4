import fcntl
import json
import os
import sqlite3
import tempfile
import unittest

from ui.core import config, runlog, state, systemd

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ConfigTest(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(REPO, "azure.conf.exemple"), encoding="utf-8") as f:
            self.original = f.read()
        self.doc = config.ConfigDocument(self.original)

    def test_round_trip_unchanged(self):
        self.assertEqual(self.doc.text(), self.original)

    def test_get_is_case_insensitive(self):
        self.assertEqual(self.doc.get("sourceanchorattr"), "objectGUID")
        self.assertTrue(self.doc.getboolean("dry_run"))
        self.assertIsNone(self.doc.get("basedn"))

    def test_set_keeps_comments_and_spelling(self):
        self.doc.set("dry_run", False)
        self.doc.set("SOURCEANCHORATTR", "objectSID")
        text = self.doc.text()
        self.assertIn("dry_run = False", text)
        self.assertIn("SourceAnchorAttr = objectSID", text)
        self.assertIn('; When dry_run is "True"', text)
        self.assertEqual(len(text.splitlines()), len(self.original.splitlines()))

    def test_set_reenables_commented_line_then_appends(self):
        self.doc.set("token_retry_max", 10)
        self.assertIn("\ntoken_retry_max = 10\n", self.doc.text())
        self.assertNotIn(";token_retry_max", self.doc.text())
        self.doc.set("basedn_user", "OU=A,DC=x|OU=B,DC=x")
        self.assertEqual(self.doc.get("basedn_user"), "OU=A,DC=x|OU=B,DC=x")
        self.doc.check()

    def test_unset_and_diff(self):
        new = config.ConfigDocument(self.doc.text())
        new.unset("proxy")
        new.set("do_delete", False)
        new.set("basedn", "DC=x")
        self.assertEqual(self.doc.diff(new), [("basedn", None, "DC=x"), ("do_delete", "True", "False"), ("proxy", "", None)])
        self.assertIsNone(new.get("proxy"))

    def test_rejects_multiline_values(self):
        with self.assertRaises(ValueError):
            self.doc.set("proxy", "a\nb")

    def test_save_with_backup(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "azure.conf")
            with open(path, "w") as f:
                f.write(self.original)
            os.chmod(path, 0o640)
            doc = config.ConfigDocument.load(path)
            doc.set("dry_run", False)
            backup = doc.save()
            with open(backup) as f:
                self.assertEqual(f.read(), self.original)
            self.assertFalse(config.ConfigDocument.load(path).getboolean("dry_run"))
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o640)


def entry(t, kind, data=None, run_id=None, dry_run=None):
    e = {"type": kind, "timestamp": t}
    if run_id:
        e.update(run_id=run_id, dry_run=dry_run)
    e["data"] = data if data is not None else {}
    return json.dumps(e)


class RunLogTest(unittest.TestCase):
    def runs(self, lines):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("\n".join(lines) + "\n")
        try:
            return runlog.load_runs(f.name)
        finally:
            os.unlink(f.name)

    def test_legacy_entries_split_by_gap(self):
        runs, bad = self.runs([
            entry("2026-12-01 10:00:00.1", "send", {"usertype": "User"}),
            entry("2026-12-01 10:00:05.0", "send_nthash"),
            "not json",
            entry("2026-12-01 10:30:00.0", "delete", {"userPrincipalName": "a@x", "onPremisesImmutableId": "1"}),
            entry("2026-12-01 10:30:01.0", "error", "Traceback ..."),
        ])
        self.assertEqual(bad, 1)
        self.assertEqual(len(runs), 2)
        newest, oldest = runs
        self.assertTrue(newest.legacy)
        self.assertEqual(newest.status, runlog.COMPLETED_WITH_ERRORS)
        self.assertEqual(newest.counts["delete:User"], 1)
        self.assertEqual(oldest.status, runlog.SUCCESS)
        self.assertEqual(oldest.counts, {"send": 1, "send:User": 1, "send_nthash": 1})

    def test_framed_runs(self):
        start = {"trigger": "timer", "mode": "delta"}
        runs, _ = self.runs([
            entry("2026-12-02 10:00:00.0", "run_start", start, "a", False),
            entry("2026-12-02 10:00:01.0", "send", {"usertype": "Device"}, "a", False),
            entry("2026-12-02 10:00:01.5", "run_skipped", {"mode": "full", "trigger": "ui"}, "b", False),
            entry("2026-12-02 10:00:02.0", "run_end", dict(start, status="success", duration_seconds=2.0), "a", False),
            entry("2026-12-02 10:30:00.0", "run_start", dict(start, mode="preview", dry_run=True), "c", True),
            entry("2026-12-02 10:30:01.0", "run_start", start, "d", False),
            entry("2026-12-02 10:30:02.0", "error", "boom", "d", False),
            entry("2026-12-02 10:30:03.0", "run_end", dict(start, status="failed"), "d", False),
        ])
        by_id = {r.run_id: r for r in runs}
        self.assertEqual(by_id["a"].status, runlog.SUCCESS)
        self.assertEqual(by_id["a"].counts, {"send": 1, "send:Device": 1})
        self.assertEqual(by_id["a"].duration_seconds, 2.0)
        self.assertEqual(by_id["b"].status, runlog.SKIPPED)
        self.assertEqual(by_id["c"].status, runlog.INCOMPLETE)
        self.assertTrue(by_id["c"].dry_run)
        self.assertEqual(by_id["c"].mode, "preview")
        self.assertEqual(by_id["d"].status, runlog.FAILED)
        self.assertEqual(runs[0].run_id, "d")


class StateTest(unittest.TestCase):
    def test_counts_and_search(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "db")
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE azureobject (sourceanchor TEXT PRIMARY KEY, object_type TEXT, last_data_send TEXT,"
                        " last_data_send_date TEXT, last_sha256_hashnt_send TEXT, last_send_hashnt_date TEXT)")
            con.execute("INSERT INTO azureobject VALUES ('u1','user',?, '2026-12-01', 'h', '2026-12-01')",
                        (json.dumps({"onPremisesSamAccountName": "alice", "displayName": "Alice"}),))
            con.execute("INSERT INTO azureobject VALUES ('g1','group',?, '2026-12-01', NULL, NULL)",
                        (json.dumps({"displayName": "staff"}),))
            con.commit()
            con.close()
            db = state.StateDatabase(path)
            self.assertEqual(db.counts(), {"user": 1, "group": 1})
            found = db.search("alice")
            self.assertEqual([o.name for o in found], ["alice"])
            self.assertEqual([o.sourceanchor for o in db.search(object_type="group")], ["g1"])


class LockTest(unittest.TestCase):
    def test_sync_running(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "lock")
            self.assertFalse(systemd.sync_running(path))
            with open(path, "a") as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertTrue(systemd.sync_running(path))
            self.assertFalse(systemd.sync_running(path))

    def test_unknown_mode(self):
        with self.assertRaises(ValueError):
            systemd.unit_for("everything")


if __name__ == "__main__":
    unittest.main()
