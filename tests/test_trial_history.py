"""Local comparisons keep failed runs, do not publish identifiers and never open ADB."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from androbolic import cleanup, start, trial
from test_cleanup import cli, Android


class HistoryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.number = 0

    def cycle(self, label="A", delay=600, reference=1000, result="works", control=False,
              build="1", conditions="2", same=True, pct=15):
        self.number += 1
        n = self.number
        common = dict(schema_version=1, synthetic=False, task="app-start", mode="cold",
                      collection="owner_entered", scenario="My private reader", device_build=build*64)
        rules = dict(api_level=34, home_digest="3"*64, conditions_digest=conditions*64,
                     min_gain_ms=50, timing_error_ms=10)
        if pct is not None:
            rules["min_gain_percent"] = pct
        base = dict(common, phase="before", protocol=rules, samples_ms=[reference]*4+[reference+n],
                    checks={"home":"works"}, recorded_at_ns=100*n, boot_marker="4"*64)
        records = [base]
        phases = ["control"] if control else []
        for i, phase in enumerate(phases + ["after", "restored"], 1):
            values = [delay]*4+[delay+n] if phase == "after" else [reference]*5
            fields = (dict(control_verification="device_reported_boot_change") if phase == "control"
                      else dict(receipt=f"{n:032x}", change_scope=cleanup.digest(label)))
            records.append(dict(common, phase=phase, baseline_digest=cleanup.digest(base),
                                recorded_at_ns=100*n+i, samples_ms=values, same_conditions=same,
                                checks={"home":result if phase == "after" else "works"},
                                boot_marker=("5" if control else "4")*64, **fields))
        paths = []
        for row in records:
            path = self.directory / f"private-{100-n}-{row['phase']}.trial.json"
            path.write_text(json.dumps(row), encoding="utf-8")
            paths.append(path)
        return paths

    def command(self, *args):
        buf = io.StringIO()
        with patch.object(start, "ensure_adb", side_effect=AssertionError("network")), \
                patch.object(start, "cleanup_state_dir", side_effect=AssertionError("journal")), \
                patch.object(sys, "argv", ["start.py", *map(str, args)]), redirect_stdout(buf):
            start.main()
        return json.loads(buf.getvalue())

    def history(self, *args):
        return self.command("trial-history", self.directory, *args)

    def rejected(self):
        error = io.StringIO()
        with self.assertRaises(SystemExit) as exc, redirect_stderr(error):
            self.history()
        self.assertEqual(exc.exception.code, 1)
        self.assertNotIn("private-", error.getvalue())

    def test_histories_compare_two_changes_and_keep_every_cycle_in_time_order(self):
        for label, delay in (("slow", 740), ("fast", 500), ("fast", 508), ("slow", 762)):
            self.cycle(label, delay, control=True)
        snapshots = {p:p.read_bytes() for p in self.directory.iterdir()}
        report = self.history()
        self.assertEqual(report["preferred_variant"], 2)
        self.assertEqual(report["decision"], "review_with_owner")
        self.assertEqual([r["cycles"] for r in report["variants"]], [[1, 4], [2, 3]])
        self.assertEqual([r["variant"] for r in report["timeline"]], [1, 2, 2, 1])
        self.assertTrue(all(r["verdict"]=="repeated_in_records" for r in report["variants"]))
        self.assertFalse(report["live_writes"] or report["hardware_qualified"])
        for secret in ("private-", "My private reader", "1"*64, "4"*64, cleanup.digest("fast"),
                       f"{1:032x}", str(self.directory)):
            self.assertNotIn(secret, json.dumps(report))
        self.assertEqual(snapshots, {p:p.read_bytes() for p in self.directory.iterdir()})
        self.assertIsNone(self.history("--device-type", "tv")["preferred_variant"])

    def test_no_winner_on_overlaps_protocol_drift_or_incomplete_sessions(self):
        self.cycle()
        self.assertIsNone(self.history()["preferred_variant"])
        self.cycle()
        self.assertEqual(self.history()["preferred_variant"], 1)
        self.cycle("B", 606)
        self.cycle("B", 609)
        self.assertIsNone(self.history()["preferred_variant"])
        incomplete = self.cycle("A", 500)
        incomplete[-1].unlink()
        status = self.history()
        self.assertEqual(status["decision"], "check_incomplete_trials")
        self.assertEqual(status["timeline"][-1]["missing"], ["restored"])
        self.assertIsNone(status["preferred_variant"])
        self.cycle(conditions="6")
        self.rejected()

    def test_no_winner_when_the_reference_workloads_do_not_overlap(self):
        for i in range(2):
            self.cycle("A", 580, 930)
            self.cycle("B", 730, 1150)
        self.assertEqual(self.history()["decision"], "reference_drift")

    def test_deterioration_and_failed_checks_override_past_success(self):
        self.cycle()
        self.cycle()
        self.cycle(delay=1190)
        report = self.history()
        self.assertIsNone(report["preferred_variant"])
        self.assertEqual(report["variants"][0]["verdict"], "regression")
        self.cycle(result="fails")
        self.assertEqual(self.history()["decision"], "investigate_failed_functions")

    def test_invalid_missing_duplicate_or_mixed_data_cannot_be_ignored(self):
        self.rejected()
        paths = self.cycle()
        bad = self.directory / "another.trial.json"
        for data in ("{}", '[]', '{"phase":"before","phase":"after"}', paths[-1].read_text(encoding="utf-8"),
                     "x"*65537):
            bad.write_text(data, encoding="utf-8")
            self.rejected()
        bad.unlink()
        self.cycle(build="6")
        self.rejected()
        paths[0].unlink()
        self.rejected()

    def test_active_change_with_no_measured_benefit_suggests_rollback(self):
        b, a, r = self.cycle(delay=970)
        active = self.command("trial-report", b, a)
        self.assertEqual(active["next_step"], "offer_rollback")
        self.assertEqual(self.command("trial-report", b, a, "--restored", r)["next_step"], "do_not_repeat")
        b, a, r = self.cycle("B", delay=900, result="fails")
        self.assertEqual(self.command("trial-report", b, a)["next_step"], "offer_rollback_now")

    def test_relative_target_accounts_for_per_reading_error_and_rounding(self):
        # 1000-10 vs 831+10 gives a conservative gain of 149/990, 832+10 only 148/990.
        first, second = self.cycle(delay=830), self.cycle(delay=830)
        report = self.command("trial-series", "--cycle", *first, "--cycle", *second)
        self.assertEqual(report["threshold"]["min_gain_percent"], 15)
        self.assertEqual(report["cycles"][0]["lower_bound_ms"], 149)
        self.assertNotIn("below_percent_target", report["cycles"][0]["issues"])
        self.assertIn("below_percent_target", report["cycles"][1]["issues"])
        self.assertEqual(report["verdict"], "inconclusive")
        self.assertIsNone(self.history()["preferred_variant"])

    def test_baseline_requires_up_front_declaration_and_remains_compatible(self):
        device = Android()
        def run(*args):
            return cli(device.adb, self.directory, *args)
        choice = run("discover", "--wait", "0")["devices"][0]["id"]
        out = self.directory / "test.trial.json"
        base = ("trial-record", choice, "before", "app-start", out, "--scenario", "Book",
                "--samples-ms", 100,110,120,112,105)
        rules = ("--conditions", "Offline", "--min-gain-ms", 10, "--timing-error-ms", 1)
        for args in [("--min-gain-percent", 15), (*rules, "--min-gain-percent", 0), (*rules, "--min-gain-percent", 100)]:
            with self.assertRaises(SystemExit) as exc, redirect_stderr(io.StringIO()):
                run(*base, *args)
            self.assertEqual(exc.exception.code, 1)
            self.assertFalse(out.exists())
        run(*base, *rules, "--min-gain-percent", 20)
        self.assertEqual(trial.load_record(out)["protocol"]["min_gain_percent"], 20)
        self.assertEqual(device.writes, [])

    def test_reject_duplicate_samples_and_receipts_across_variants(self):
        first = self.cycle("A")
        second = self.cycle("B")
        old, fresh = trial.load_record(first[1]), trial.load_record(second[1])
        for path in second[1:]:
            row = trial.load_record(path)
            row["receipt"] = old["receipt"]
            path.write_text(json.dumps(row), encoding="utf-8")
        self.rejected()
        for p,q in zip(first,second):
            row = trial.load_record(q)
            row["samples_ms"] = trial.load_record(p)["samples_ms"]
            if row["phase"] != "before":
                row["receipt"] = fresh["receipt"]
                row["baseline_digest"] = cleanup.digest(trial.load_record(second[0]))
            q.write_text(json.dumps(row), encoding="utf-8")
        self.rejected()
