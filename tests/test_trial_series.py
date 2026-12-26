"""Independent, comparable cleanup trials and read-only recovery checks."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from androbolic import cleanup, start, trial
from androbolic.adb_tools import CheckupError
from test_cleanup import PACKAGE, cli
from test_system_tuning import TuningAndroid


class SeriesTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        self.android = TuningAndroid()
        self.select()
        self.number = 0

    def select(self):
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]

    def command(self, *args):
        return cli(self.android.adb, self.directory, *args)

    def rejected(self, *args):
        with self.assertRaises(SystemExit) as failure, redirect_stderr(io.StringIO()):
            self.command(*args)
        self.assertEqual(failure.exception.code, 1)

    def cycle(self, *, group=False, control=False, gain=100, error=10, after=700,
              context="Local files, fixed power and temperature", unchecked=False, legacy=False):
        self.number += 1
        paths = []
        protocol = () if legacy else ("--min-gain-ms", gain, "--timing-error-ms", error, "--conditions", context)

        def record(phase, base, *flags):
            path = self.directory / f"{self.number}-{phase}.trial.json"
            if phase == "before":
                binding = ("--scenario", "Specific private task", "--mode", "cold", *protocol)
            else:
                binding = ("--baseline", paths[0])
                if not legacy:
                    binding += ("--same-conditions",)
            checks = ("--check-function", "home=works")
            if not unchecked or phase != "restored":
                checks += ("--check-function", "notifications=works")
            self.command("trial-record", self.choice, phase, "app-start", path, *binding, *flags, *checks,
                         "--samples-ms", base, base + 2, base + 4, base + 6, base + 10)
            paths.append(path)

        record("before", 1010 + self.number if control else 1000 + self.number)
        if control:
            self.android.boot = f"12345678-0000-0000-0000-{self.number + 1:012d}"
            record("control", 1000 + self.number)
        if group:
            target = self.directory / "changes.json"
            target.write_text(json.dumps([{"kind": "animation", "action": "window-animation"},
                                          {"kind": "package", "package": PACKAGE}]), encoding="utf-8")
            plan, apply, undo = "group-plan", "group-apply", "group-rollback"
        else:
            target = PACKAGE
            plan, apply, undo = "cleanup-plan", "cleanup", "rollback"
        options = (self.choice, target, "--trial", paths[0], "--keep-function", "home",
                   "--keep-function", "notifications")
        preview = self.command(plan, *options)
        receipt = self.command(apply, *options, "--confirm", preview["plan_id"])["receipt"]
        flags = ("--group", receipt) if group else ()
        record("after", after + self.number, *flags)
        self.command(undo, self.choice, receipt)
        record("restored", 1001 + self.number, *flags)
        return paths

    def series(self, *cycles, profile=()):
        args = list(profile) + [item for paths in cycles for item in ("--cycle", *paths)]
        with patch.object(start, "ensure_adb", side_effect=AssertionError("network or device")), (
            patch.object(start, "cleanup_state_dir", side_effect=AssertionError("journal"))
        ):
            output = io.StringIO()
            with patch.object(sys, "argv", ["start.py", "trial-series", *map(str, args)]), redirect_stdout(output):
                start.main()
            return json.loads(output.getvalue())

    def test_independent_cycles_and_controls_do_not_expose_private_fields(self):
        cycles = self.cycle(control=True), self.cycle(control=True)
        result = self.series(*cycles)
        self.assertEqual(result["verdict"], "repeated_in_records")
        self.assertEqual(result["threshold"], {"min_gain_ms": 100, "timing_error_ms": 10})
        self.assertEqual([r["reference"] for r in result["cycles"]], ["control", "control"])
        self.assertEqual(result["cycles"][0]["lower_bound_ms"], 270)
        self.assertFalse(result["hardware_qualified"] or result["live_writes"])
        public = json.dumps(result)
        record = trial.load_record(cycles[0][-1])
        for private in [self.android.serial, self.android.build, PACKAGE, "Specific private task",
                        "Local files", record["receipt"], record["change_scope"], record["device_build"],
                        record["boot_marker"], record["baseline_digest"]]:
            self.assertNotIn(private, public)

    def test_minimum_and_timer_error_apply_to_both_loaded_ranges(self):
        first, second = self.cycle(after=870), self.cycle(after=871)
        result = self.series(first, second)
        self.assertEqual([r["lower_bound_ms"] for r in result["cycles"]], [100, 99])
        self.assertEqual(result["verdict"], "inconclusive")
        self.assertIn("below_threshold", result["cycles"][1]["issues"])
        summary = self.command("trial-report", second[0], second[1], "--restored", second[2])
        self.assertEqual(summary["criterion"]["lower_bound_ms"], 99)

    def test_profile_requires_each_function_in_every_phase_without_replacing_owner_checks(self):
        first, second = self.cycle(control=True), self.cycle(control=True)
        originals = [p.read_bytes() for p in first + second]
        self.assertEqual(self.series(first, second)["verdict"], "repeated_in_records")
        flags = ("--device-type", "tv", "--purpose", "music")
        result = self.series(first, second, profile=flags)
        self.assertEqual(result["verdict"], "inconclusive")
        for row in result["cycles"]:
            self.assertIn("checks_incomplete", row["issues"])
            for name in ("remote-buttons", "hdmi-input", "media", "casting", "bluetooth-audio"):
                self.assertEqual(row["functional_checks"][name],
                                 dict.fromkeys(("before", "control", "after", "restored"), "unchecked"))
            self.assertEqual(row["functional_checks"]["notifications"]["before"], "works")
        report = self.command("trial-report", first[0], first[2], "--control", first[1],
                              "--restored", first[3], *flags)
        self.assertEqual(report["functional_checks"], result["cycles"][0]["functional_checks"])
        self.assertEqual(report["recommendation"], "check_required_functions")
        self.assertEqual(originals, [p.read_bytes() for p in first + second])

    def test_profile_cannot_hide_a_difference_between_recorded_checks(self):
        first, second = self.cycle(), self.cycle()
        flags = ("--device-type", "reader")
        path = second[1]
        value = trial.load_record(path)
        value["checks"]["remote-buttons"] = "fails"
        path.write_text(json.dumps(value), encoding="utf-8")
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.series(first, second, profile=flags)
        value = trial.load_record(first[1])
        value["checks"]["remote-buttons"] = "works"
        first[1].write_text(json.dumps(value), encoding="utf-8")
        self.assertEqual(self.series(first, second, profile=flags)["verdict"], "function_failed")

    def test_profile_reports_missing_or_failed_controls_even_when_later_checks_pass(self):
        before, control, after, restored = self.cycle(control=True)
        args = ("trial-report", before, after, "--control", control, "--restored", restored)
        profile = ("--device-type", "reader")
        for path in after, restored:
            data = trial.load_record(path)
            data["checks"]["remote-buttons"] = "works"
            path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.command(*args)["recommendation"], "review_result")
        self.assertEqual(self.command(*args, *profile)["recommendation"], "check_required_functions")
        data = trial.load_record(control)
        data["checks"]["remote-buttons"] = "fails"
        control.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.command(*args, *profile)["recommendation"], "review_failed_functions")

    def test_profile_on_recheck_adds_fresh_checks_only(self):
        before, _, restored = self.cycle()
        writes = list(self.android.writes)
        result = self.command("trial-recheck", self.choice, before, restored, "--device-type", "head-unit",
                              "--check-function", "home=works", "--check-function", "notifications=works")
        self.assertEqual(result["result"], "check_required_functions")
        self.assertEqual(result["functional_checks"]["steering-controls"], "unchecked")
        self.assertEqual(result["functional_checks"]["navigation"], "unchecked")
        self.assertEqual(self.android.writes, writes)

    def test_failing_or_incomplete_checks_and_uncontrolled_phases_are_visible(self):
        first, second = self.cycle(), self.cycle(unchecked=True)
        restored = trial.load_record(second[-1])
        self.assertEqual(self.series(first, second)["verdict"], "inconclusive")
        restored["checks"]["notifications"] = "fails"
        second[-1].write_text(json.dumps(restored), encoding="utf-8")
        self.assertEqual(self.series(first, second)["verdict"], "function_failed")
        restored["checks"]["notifications"] = "works"
        restored["same_conditions"] = False
        second[-1].write_text(json.dumps(restored), encoding="utf-8")
        self.assertIn("conditions_unconfirmed", self.series(first, second)["cycles"][1]["issues"])

    def test_group_scope_ignores_new_receipt_and_keeps_actions_bound(self):
        first, second = self.cycle(group=True), self.cycle(group=True)
        self.assertEqual(self.series(first, second)["verdict"], "repeated_in_records")
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.series(second, self.cycle())

    def test_one_cycle_duplicate_or_mixed_sessions_do_not_count(self):
        first, second = self.cycle(), self.cycle()
        changed = self.cycle(gain=130)
        other_conditions = self.cycle(context="On battery")
        legacy = self.cycle(legacy=True)
        self.android.updated = "2026-01-02 01:02:03"
        updated = self.cycle()
        for cycles in [(first,), (first, first), (second, first), (first, changed), (first, other_conditions),
                       (first, legacy), (first, updated), (first, [second[0], second[1], first[2]])]:
            with self.subTest(files=cycles), self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.series(*cycles)
        self.assertEqual(self.command("trial-report", *legacy[:2])["timing"]["result"], "faster")

    def test_newer_regression_is_not_discarded(self):
        first, second, third = self.cycle(), self.cycle(), self.cycle(after=1200)
        result = self.series(first, second, third)
        self.assertEqual(len(result["cycles"]), 3)
        self.assertEqual(result["verdict"], "regression")

    def test_slower_ranges_need_both_controls_and_an_error_margin(self):
        first, second = self.cycle(), self.cycle(after=1011)
        recorded = trial.load_record(second[1])
        for start, confirmed, expected in [(1011, True, "inconclusive"), (1031, True, "inconclusive"),
                                           (1032, True, "regression"), (1200, False, "inconclusive")]:
            with self.subTest(start=start, confirmed=confirmed):
                values = [start + self.number + i for i in range(5)]
                record = dict(recorded, samples_ms=values, same_conditions=confirmed)
                second[1].write_text(json.dumps(record), encoding="utf-8")
                result = self.series(first, second)
                self.assertEqual(result["verdict"], expected)
                self.assertEqual(result["cycles"][1]["timing"]["result"], "slower")
                if expected == "inconclusive":
                    self.assertIn("slower_observed", result["cycles"][1]["issues"])

    def test_uncertain_boot_and_restoration_drift_cannot_claim_repeatability(self):
        first, second = self.cycle(), self.cycle()
        row = trial.load_record(second[-1])
        for marker, values in [(None, row["samples_ms"]), ("1" * 64, row["samples_ms"]),
                               (row["boot_marker"], [2000] * 5), (row["boot_marker"], [650, 1000, 1003, 1005, 1006])]:
            second[-1].write_text(json.dumps(dict(row, boot_marker=marker, samples_ms=values)), encoding="utf-8")
            self.assertEqual(self.series(first, second)["verdict"], "inconclusive")

    def test_thresholds_are_declared_before_any_change(self):
        output = self.directory / "invalid.json"
        base = ("trial-record", self.choice, "before", "app-start", output, "--scenario", "Open app",
                "--samples-ms", 1, 2, 3, 4, 5)
        for args in [("--min-gain-ms", "1"), ("--same-conditions",),
                     ("--min-gain-ms", "0", "--timing-error-ms", "1", "--conditions", "test"),
                     ("--min-gain-ms", "5", "--timing-error-ms", "-1", "--conditions", "test")]:
            self.rejected(*base, *args)
            self.assertFalse(output.exists())
        self.assertFalse(self.android.writes)

    def test_tampered_measurement_metadata_is_rejected(self):
        paths = self.cycle()
        records = [trial.load_record(p) for p in paths]
        for field, value in [("change_scope", None), ("change_scope", "0" * 64), ("same_conditions", 1)]:
            with self.assertRaises(CheckupError):
                trial.report(records[0], dict(records[1], **{field: value}), restored=records[2])
        for key, value in [("min_gain_ms", True), ("timing_error_ms", -2), ("conditions_digest", "private")]:
            invalid = dict(records[0]["protocol"], **{key: value})
            with self.assertRaises(CheckupError):
                trial.validate(dict(records[0], protocol=invalid), "before")

    def test_read_only_recheck_detects_restart_and_stale_state(self):
        before, _, restored = self.cycle()
        writes = list(self.android.writes)
        self.android.transport = "18"
        self.select()
        args = ("trial-recheck", self.choice, before, restored)
        result = self.command(*args)
        self.assertEqual(result["boot_comparability"], "same_boot")
        self.assertTrue(result["state_verified"])
        self.assertFalse(result["live_writes"])
        self.assertEqual(result["result"], "check_required_functions")
        self.android.boot = "12345678-0000-0000-0000-000000000075"
        result = self.command(*args, "--check-function", "home=works", "--check-function", "notifications=works")
        self.assertEqual(result["boot_comparability"], "different_boot")
        self.assertEqual(result["result"], "state_and_checks_passed")
        self.assertNotIn(trial.load_record(restored)["receipt"], json.dumps(result))
        self.assertEqual(self.command(*args, "--check-function", "home=fails")["result"], "function_failed")
        self.android.state = 3
        self.rejected(*args)
        self.assertEqual(self.android.writes, writes)

    def test_recheck_rejects_mixed_baselines_and_later_operations(self):
        before, after, restored = self.cycle()
        next_before, _, next_restored = self.cycle()
        for original, result in [(before, after), (before, restored), (before, next_restored), (next_before, restored)]:
            self.rejected("trial-recheck", self.choice, original, result)

    def test_recheck_requires_package_manager_and_home_agreement_even_for_old_receipts(self):
        for legacy, group in [(False, False), (True, False), (True, True)]:
            with self.subTest(legacy=legacy, group=group):
                before, _, restored = self.cycle(legacy=legacy, group=group)
                args = ("trial-recheck", self.choice, before, restored)
                self.assertEqual(self.command(*args)["home_resolution"], "matches")
                writes = list(self.android.writes)
                with patch.object(self.android, "report_enabled", False):
                    self.rejected(*args)
                with patch.object(self.android, "home_resolves", False):
                    self.rejected(*args)
                self.assertEqual(writes, self.android.writes)

    def test_home_drift_since_baseline_prevents_plan_and_write(self):
        before = self.directory / "fresh.trial.json"
        self.command("trial-record", self.choice, "before", "app-start", before,
                     "--scenario", "Calculator", "--min-gain-ms", 1, "--timing-error-ms", 5,
                     "--conditions", "Offline", "--samples-ms", 100, 110, 100, 120, 110)
        args = (self.choice, PACKAGE, "--trial", before)
        plan = self.command("cleanup-plan", *args)
        with patch("test_cleanup.HOME", "org.example.other/.Home"):
            self.rejected("cleanup-plan", *args)
            self.rejected("cleanup", *args, "--confirm", plan["plan_id"])
        self.assertFalse(self.android.writes)

    def test_ambiguous_or_excessively_nested_records_fail_cleanly(self):
        bad = self.directory / "bad.trial.json"
        for content in ['{"checks":{"home":"fails","home":"works"}}',
                        "[" * 2000 + "]" * 2000, '{"field":NaN}']:
            bad.write_text(content, encoding="utf-8")
            with self.subTest(input=content[:12]), self.assertRaises(CheckupError):
                trial.load_record(bad)

    def test_group_recheck_confirms_all_steps(self):
        before, _, restored = self.cycle(group=True)
        args = ("trial-recheck", self.choice, before, restored)
        self.assertTrue(self.command(*args)["state_verified"])
        self.android.scale = "0.5"
        self.rejected(*args)
