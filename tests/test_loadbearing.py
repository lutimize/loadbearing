"""Run: python -m unittest discover -s tests -v   (from the repo root)

Every test loads the example ledger into a fresh temporary Relate store,
so the committed store/ is never touched.
"""

import datetime as dt
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("RELATE_SNAPSHOT_FORMAT", "json")

from loadbearing import graph, hook  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "examples" / "ledger.toml"
DAY = dt.date(2026, 12, 14)  # during the Relate hackathon judging window


class LoadbearingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.store = os.path.join(cls.tmp, "store")
        cls.counts = graph.load(LEDGER, cls.store)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.conn = graph.connect(self.store, read_only=True)

    def tearDown(self):
        self.conn.close()

    def test_store_is_a_json_directory_store(self):
        self.assertTrue(os.path.exists(os.path.join(self.store, "graph.json")))
        self.assertEqual(self.counts["nodes"]["Artifact"], 10)

    def test_shared_database_is_held_through_a_dependency(self):
        res = graph.check(self.conn, "db:autumn-pg", "delete", DAY)
        self.assertEqual(res["verdict"], "BLOCK")
        self.assertEqual(res["safe_from"], "2027-01-16")
        chain_ids = [c.get("id") for c in res["active"][0]["chain"]]
        self.assertEqual(chain_ids, ["binday@civic#0", None, "web:binday", None, "db:autumn-pg"])

    def test_dependency_only_carries_listed_actions(self):
        # Making the database private does not break the demo (carries = delete, stop).
        res = graph.check(self.conn, "db:autumn-pg", "make_private", DAY)
        self.assertEqual(res["verdict"], "SAFE")

    def test_recording_does_not_carry_breakage(self):
        # The demo video is a recording of the site: stopping the site cannot break it,
        # so only the site's own KEEP_RUNNING rule holds it.
        res = graph.check(self.conn, "web:binday", "stop", DAY)
        self.assertEqual({h["kind"] for h in res["active"]}, {"KEEP_RUNNING"})

    def test_finished_contest_frees_its_things(self):
        res = graph.check(self.conn, "web:leafcount", "delete", DAY)
        self.assertEqual(res["verdict"], "SAFE")

    def test_work_level_rule_reaches_every_rendition(self):
        res = graph.check(self.conn, "drive:rain-master", "publish", dt.date(2026, 11, 20))
        self.assertEqual(res["verdict"], "WAIT")
        res = graph.check(self.conn, "drive:rain-master", "publish", DAY)
        self.assertEqual(res["verdict"], "BLOCK")

    def test_lint_finds_all_four_problem_kinds(self):
        kinds = sorted(f["type"] for f in graph.lint(self.conn, DAY))
        self.assertEqual(kinds, ["CLASH", "CONTRADICTION", "EXCLUSIVITY", "LAPSE"])

    def test_lint_is_quiet_after_everything_ends(self):
        self.assertEqual(graph.lint(self.conn, dt.date(2027, 3, 1)), [])

    def test_cleanup_orders_by_safe_date(self):
        rows = graph.cleanup(self.conn, DAY)
        self.assertEqual([r["id"] for r in rows[:2]], ["gh:leafcount", "web:leafcount"])
        self.assertEqual(rows[-1]["id"], "drive:rain-master")

    def test_resolve_by_locator(self):
        self.assertEqual([h["id"] for h in graph.resolve(self.conn, "demo-maker/binday")], ["gh:binday"])

    def _hook(self, command, cwd=""):
        event = {"tool_name": "Bash", "cwd": cwd, "tool_input": {"command": command}}
        return hook.decide(event, self.store, today=DAY)

    def test_hook_denies_hiding_the_hackathon_repo(self):
        out = self._hook("gh repo edit demo-maker/loadbearing --visibility private")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("Relate by Neo4j Hackathon", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_hook_denies_push_to_frozen_repo_from_its_folder(self):
        out = self._hook("git push origin main", cwd="/home/me/projects/binday")
        self.assertIn("FREEZE", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_hook_allows_safe_and_unrelated_commands(self):
        self.assertIsNone(self._hook("gh repo delete demo-maker/leafcount --yes"))
        self.assertIsNone(self._hook("ls -la"))
        self.assertIsNone(self._hook("rm -rf build/"))

    def test_hook_cli_ignores_bad_input(self):
        with mock.patch("sys.stdin", io.StringIO("not json")), \
             mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(hook.main(), 0)
            self.assertEqual(out.getvalue(), "")


class LoadIsAtomicTest(unittest.TestCase):
    def test_failed_reload_keeps_the_old_graph(self):
        tmp = tempfile.mkdtemp()
        try:
            store = os.path.join(tmp, "store")
            graph.load(LEDGER, store)
            broken = graph.LOAD_STATEMENTS + ["THIS IS NOT CYPHER"]
            with mock.patch.object(graph, "LOAD_STATEMENTS", broken):
                with self.assertRaises(Exception):
                    graph.load(LEDGER, store)
            conn = graph.connect(store)
            try:
                n = conn.execute("MATCH (a:Artifact) RETURN count(a) AS n").single()["n"]
            finally:
                conn.close()
            self.assertEqual(n, 10)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_bad_ledger_is_rejected_before_touching_the_store(self):
        tmp = tempfile.mkdtemp()
        try:
            bad = Path(tmp) / "bad.toml"
            bad.write_text('[[contest]]\nid="c"\nname="C"\n[[entry]]\nid="e"\ncontest="c"\n'
                           'title="E"\nshowcases=["nope"]\n', encoding="utf-8")
            with self.assertRaises(graph.LedgerError):
                graph.load(bad, os.path.join(tmp, "store"))
            self.assertFalse(os.path.exists(os.path.join(tmp, "store")))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
