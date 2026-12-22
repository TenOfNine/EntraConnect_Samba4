"""Safety of run_sync.py: deletion limit, dry runs, first run, lock."""
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CONF = """[common]
azureadname = x
entra_aba_dir = /nonexistent
proxy =
do_delete = True
sync_device = False
create_service_connection_point = False
SourceAnchorAttr = objectGUID
write_msDSConsistencyGuid_if_empty = False
use_msDSConsistencyGuid_if_exist = True
hash_synchronization = True
dry_run = False
dbpath = {dir}/state.db
logfile = {dir}/log
"""


@unittest.skipIf(importlib.util.find_spec("peewee") is None, "peewee not installed")
class RunSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def run_sync(self, *options, conf="", seeded=True, **scenario):
        path = os.path.join(self.dir, "azure.conf")
        with open(path, "w") as f:
            f.write(CONF.format(dir=self.dir) + conf)
        if seeded:
            con = sqlite3.connect(os.path.join(self.dir, "state.db"))
            con.execute("CREATE TABLE IF NOT EXISTS azureobject (sourceanchor VARCHAR(255) PRIMARY KEY, object_type, "
                        "last_data_send, last_data_send_date, last_sha256_hashnt_send, last_send_hashnt_date)")
            con.execute("INSERT OR IGNORE INTO azureobject (sourceanchor, object_type, last_data_send) "
                        "VALUES ('seed', 'other', '{}')")
            con.commit()
            con.close()
        p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "sync_harness.py"), json.dumps(scenario),
                            "--conf", path, *options], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertTrue(p.stderr.strip(), p.stdout)
        result = json.loads(p.stderr.strip().splitlines()[-1])
        with open(os.path.join(self.dir, "log")) as f:
            result["log"] = [json.loads(line) for line in f if line.startswith("{")]
        return result

    def types(self, result, kind):
        return [e for e in result["log"] if e["type"] == kind]

    def test_empty_samba_deletes_nothing(self):
        r = self.run_sync(entra_users=200, samba_users=0)
        self.assertEqual(r["calls"], {})
        self.assertIn("DeletionLimitExceeded", r["exit"])
        [error] = self.types(r, "error")
        self.assertEqual((error["data"]["planned"], error["data"]["max_deletions"]), (200, 10))
        self.assertEqual(self.types(r, "run_end")[0]["data"]["status"], "failed")

    def test_limit_is_inclusive_and_blocks_sending(self):
        self.assertEqual(self.run_sync(entra_users=15, samba_users=5)["calls"],
                         {"remove_azureadoject": 10, "set_azureadobject": 5})
        self.assertEqual(self.run_sync(entra_users=16, samba_users=5)["calls"], {})

    def test_limit_from_configuration_and_option(self):
        self.assertEqual(self.run_sync(conf="max_deletions = 0\n", entra_users=1)["calls"], {})
        self.assertEqual(self.run_sync("--max-deletions", "20", entra_users=20)["calls"], {"remove_azureadoject": 20})

    def test_limit_with_deletions_from_last_sync(self):
        self.run_sync("--max-deletions", "0", samba_users=30)     # records 30 users as sent
        r = self.run_sync(conf="calculate_deletions_based_on_last_sync = True\n", samba_users=0)
        self.assertEqual(r["calls"], {})
        self.assertIn("30 objects would be deleted", r["exit"])

    def test_dry_run_lists_deletions_beyond_the_limit(self):
        r = self.run_sync("--dryrun", entra_users=50)
        self.assertEqual((r["calls"], r["exit"]), ({}, 0))
        self.assertEqual(len(self.types(r, "delete")), 50)
        self.assertEqual(len(self.types(r, "error")), 1)

    def test_dry_run_changes_nothing_in_a_terminal(self):
        r = self.run_sync("--dryrun", conf="enable_single_sign_on = True\n", seeded=False, terminal=True, samba_users=3)
        self.assertEqual((r["calls"], r["exit"]), ({}, 0))

    def test_first_run_without_terminal(self):
        r = self.run_sync(seeded=False, samba_users=2)
        self.assertEqual((r["calls"], r["exit"]), ({"set_sync_features": 1, "set_azureadobject": 2}, 0))

    def test_first_run_without_dirsync_explains(self):
        r = self.run_sync(seeded=False, dirsync=False, samba_users=2)
        self.assertEqual(r["calls"], {})
        self.assertIn("Enable directory synchronization", r["exit"])

    def test_first_run_in_terminal_enables_dirsync(self):
        self.assertEqual(self.run_sync(seeded=False, terminal=True)["calls"],
                         {"set_adsyncenabled": 1, "set_sync_features": 1})

    def test_token_wait_is_bounded_without_terminal(self):
        self.assertEqual(self.run_sync()["retry"], {"max_retries": 10})
        self.assertEqual(self.run_sync(terminal=True)["retry"], {})
        self.assertEqual(self.run_sync(conf="token_retry_max = 3\n")["retry"], {"max_retries": 3})


if __name__ == "__main__":
    unittest.main()
