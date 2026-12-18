import json
import sys
from types import SimpleNamespace
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / ".github"), *sys.path]):
    import catalog_trial as lab


class CatalogTests(unittest.TestCase):
    def test_activity_timeout_retains_other_metrics_and_fails_after_two_restorations(self):
        events = []
        def shell(*args):
            if args[0] == "am" and args[1] == "start":
                mode, nonce = args[-4], args[-1]
                events.append(mode)
                if mode in ("plain", "indexed"):
                    shell.message = f"{nonce} {mode} 1000 500 {len(events)} 123"
                else:
                    shell.message = f"{nonce} {mode} abc {10 if mode == 'enable' else 0} 4"
                return SimpleNamespace(stdout="Status: timeout")
            return SimpleNamespace(stdout=shell.message if args[0] == "logcat" else "")
        with patch("builtins.print") as output, self.assertRaisesRegex(ValueError, "ActivityManager"):
            lab.run(shell, 21, {"crc": "123", "sha": "abc", "bytes": 5}, lambda: None)
        self.assertEqual(events.count("restore"), 2)
        self.assertEqual(events.count("plain"), 24)
        report = json.loads(output.call_args_list[-1].args[1])
        self.assertNotIn("activity_ms", report["metrics"])
        self.assertEqual(len(report["metrics"]["query_batch_us"]["rounds"]), 2)

    def test_inventory_must_include_control_package(self):
        baseline = "package:android\r\npackage:com.android.settings\r\n"
        self.assertFalse(lab.installed(baseline))
        self.assertFalse(lab.installed(baseline.replace("\r\n", "\n\n")))
        self.assertTrue(lab.installed(baseline + "\npackage:" + lab.PACKAGE + "\n\n"))
        self.assertTrue(lab.installed(baseline + "package:" + lab.PACKAGE))
        for bad in ("", "Error: manager stopped", "package:android", baseline + "unexpected"):
            with self.assertRaises(ValueError):
                lab.installed(bad)

    def test_lost_install_reply_and_changed_guest(self):
        for changed in (False, True):
            events = []
            def guard():
                if changed and events:
                    raise ValueError("different guest")
            def install():
                events.append("installed")
                raise RuntimeError("reply lost")
            def remove():
                events.append("uninstalled")
            with self.assertRaises(ValueError if changed else RuntimeError):
                with lab.fixture(guard, lambda: events == ["installed"], install, remove):
                    self.fail("uncertain installation must stop timing")
            self.assertEqual(events, ["installed"] if changed else ["installed", "uninstalled"])

    def test_wrong_boot_blocks_index_recovery(self):
        actions = []
        def guarded(mode):
            if mode == "indexed":
                raise RuntimeError("boot changed")
            actions.append(mode)
        def guard():
            if actions:
                raise ValueError("different guest")
        with self.assertRaisesRegex(ValueError, "different guest"):
            lab.indexed_phase(guarded, guard)
        self.assertEqual(actions, ["enable"])

    def test_same_shelves_and_results_after_index(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "media.db"
            lab.create_catalog(path)
            db = sqlite3.connect(path)
            try:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM tracks").fetchone()[0], 65536)
                initial = lab.results(db)
                self.assertEqual(len(initial.splitlines()), 12 * 8)
                self.assertNotIn("shelf_played", str(db.execute("EXPLAIN QUERY PLAN " + lab.QUERY, (7,)).fetchall()))
                db.execute(lab.CREATE_INDEX)
                self.assertIn("shelf_played", str(db.execute("EXPLAIN QUERY PLAN " + lab.QUERY, (7,)).fetchall()))
                self.assertEqual(lab.results(db), initial)
            finally:
                db.close()

    def test_bad_launch_or_sample_rejected(self):
        start = "Status: ok\nActivity: org.androbolic.catalog/.Catalog\nTotalTime: 230\n"
        self.assertEqual(lab.launch_time(start), 230)
        for bad in (start + start, start.replace("ok", "timeout"), start.replace(".Catalog", ".Home"),
                    "Warning: existing task\n" + start, start.replace("230", "0")):
            with self.assertRaises(ValueError):
                lab.launch_time(bad)
        entry = "a" * 32 + " plain 42001 12004 101 123"
        self.assertEqual(lab.sample(entry, "a" * 32, "plain", "123")[:2], (42001, 12004))
        for bad in (entry + "\n" + entry, entry.replace("plain", "indexed"), entry.replace("123", "124"),
                    entry.replace("42001", "0"), entry.replace("a", "z")):
            with self.assertRaises(ValueError):
                lab.sample(bad, "a" * 32, "plain", "123")

    def test_rollback_after_rejected_measurement_or_lost_reply(self):
        for fault in ("indexed", "enable"):
            commands = []

            def command(mode):
                commands.append(mode)
                if mode == fault:
                    raise RuntimeError("lost")

            with self.assertRaisesRegex(RuntimeError, "lost"):
                lab.indexed_phase(command, lambda: None)
            self.assertEqual(commands[-1], "restore")

    def test_repeatable_gain_requires_both_controls_and_distinct_rounds(self):
        series = dict(before=[100, 110, 97, 104, 120], after=[34, 30, 40, 32, 31],
                      restored=[104, 109, 91, 101, 114])
        other = dict(series, after=[43, 41, 47, 42, 44])
        self.assertTrue(lab.summarize([series, other])["repeatable"])
        for bad in (series, dict(other, restored=[100, 110, 30, 111, 120]),
                    dict(other, after=[100, 40, 47, 42, 44]), dict(other, restored=[130] * 5)):
            self.assertFalse(lab.summarize([series, bad])["repeatable"])
