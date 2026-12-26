"""One reversible change must help all measured activities, including a hot return."""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from androbolic import readable, trial
from androbolic.adb_tools import CheckupError
from test_cleanup import Android, PACKAGE, cli
from test_system_profile import BATTERY


class JointAndroid(Android):
    def adb(self, *args, **kwargs):
        if args[3:] == ("dumpsys", "battery"):
            return BATTERY
        if args[3:] == ("dumpsys", "thermalservice"):
            return "HAL Ready: true\nIsStatusOverride: false\nThermal Status: 0"
        if args[3:] == ("cat", "/proc/meminfo"):
            return "MemTotal: 1048576 kB\nMemAvailable: %d kB" % (600000 if self.state == 3 else 126000)
        return super().adb(*args, **kwargs)


class MultitaskingTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.history = self.root / "history"
        self.history.mkdir()
        self.phone = JointAndroid()
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]

    def command(self, *args):
        return cli(self.phone.adb, self.root, *args)

    def capture(self, phase, base, times, *, answer="works", extra=()):
        path = base.with_name(base.name.replace("before", phase))
        flags = ("--scenario", "Private task", "--conditions", "Offline", "--mode", "cold",
                 "--min-gain-ms", 10, "--min-gain-percent", 20, "--timing-error-ms", 10) if phase == "before" else (
                     "--baseline", base, "--same-conditions")
        samples = []
        for option, values in zip(("--samples-ms", "--work-ms", "--switch-ms"), times):
            if values is not None:
                samples.extend((option, *values))
        self.command("trial-record", self.choice, phase, "app-start", path, *flags, *samples,
                     "--check-function", f"home={answer}", *extra)
        return path

    def cycle(self, n, *, work=320, switch=120, restored=200, complete=True, answer="works",
              work_base=500, launch=600, bundled=True, duplicate=None):
        base = (self.history if complete else self.root) / f"{n}-before.trial.json"

        def times(a, b, c):
            return [[t]*4+[t+(1 if i == duplicate else n)]
                    for i, t in enumerate((a, b, c) if bundled else (a,))]

        self.capture("before", base, times(1000, work_base, 200))
        options = (self.choice, PACKAGE, "--trial", base, "--keep-function", "home")
        token = self.command("cleanup-plan", *options)["plan_id"]
        change = self.command("cleanup", *options, "--confirm", token)
        after = self.capture("after", base, times(launch, work, switch), answer=answer)
        if not complete:
            return base, after, change["receipt"]
        self.command("rollback", self.choice, change["receipt"])
        last = self.capture("restored", base, times(1000, work_base, restored))
        self.assertEqual(self.phone.state, 0)
        return base, after, last

    def test_copying_one_complete_track_is_not_an_independent_trial(self):
        first = self.cycle(1)
        for n in (1, 2):
            second = self.cycle(10+n, duplicate=n)
            for args in (("trial-series", "--cycle", *first, "--cycle", *second), ("trial-history", self.history)):
                with self.subTest(n=n, command=args[0]), self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                    self.command(*args)
            for path in second:
                path.rename(self.root / path.name)

    def test_repeated_timing_requires_comparable_work_in_both_references(self):
        first = self.cycle(1)
        second = self.cycle(2, work_base=2000, work=1150)
        history = self.command("trial-history", self.history)
        self.assertEqual(history["decision"], "reference_drift")
        self.assertEqual(history["variants"][0]["verdict"], "inconclusive")
        self.assertIsNone(history["preferred_variant"])
        series = self.command("trial-series", "--cycle", *first, "--cycle", *second)
        self.assertEqual(series["verdict"], "inconclusive")
        self.assertIn("reference_drift", series["cycles"][0]["issues"])

    def test_restored_cannot_drop_secondary_tracks_in_full_or_partial_history(self):
        for number, partial in enumerate((True, False), 1):
            paths = self.cycle(number)
            last = trial.load_record(paths[-1])
            last["schema_version"] = 1
            del last["work_ms"], last["switch_ms"]
            paths[-1].write_text(json.dumps(last), encoding="utf-8")
            if partial:
                paths[1].rename(self.root / paths[1].name)
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.command("trial-history", self.history)
            for path in self.history.iterdir():
                path.rename(self.root / path.name)

    def test_reusing_all_launch_samples_for_another_task_blocks_keep(self):
        for n in (1, 2):
            paths = self.cycle(n, work_base=1000, work=600)
            report = self.command("trial-report", *paths[:2], "--restored", paths[2])
            self.assertIn("duplicate_activity_samples", report["criterion"]["issues"])
            self.assertNotEqual(report["optimization_review"], "benefit_observed_in_one_trial")
        self.assertIsNone(self.command("trial-history", self.history)["preferred_variant"])
        base, after, receipt = self.cycle(3, complete=False, work_base=1000, work=600)
        decision = self.command("trial-decision", self.choice, base, after, "--history", self.history)
        self.assertEqual(decision["next_step"], "offer_rollback")
        self.command("rollback", self.choice, receipt)

    def test_one_receipt_covers_three_measured_tasks_and_reports_bounds(self):
        first = self.cycle(1)
        second = self.cycle(2)
        report = self.command("trial-report", *first[:2], "--restored", first[-1])
        self.assertEqual(report["criterion"]["issues"], [])
        self.assertEqual(report["timing"]["after"]["median_ms"], 600)
        self.assertEqual(report["activities"]["work"]["lower_bound_ms"], 159)
        self.assertEqual(report["activities"]["switch"]["lower_bound_ms"], 59)
        self.assertEqual(report["activities"]["work"]["timing"]["restored"]["median_ms"], 500)
        self.assertNotIn("Private task", json.dumps(report))
        self.assertNotIn(PACKAGE, json.dumps(report))
        rows = self.command("trial-series", "--cycle", *first, "--cycle", *second)
        self.assertEqual(rows["verdict"], "repeated_in_records")
        self.assertEqual(rows["cycles"][1]["activities"]["switch"]["lower_bound_ms"], 58)
        history = self.command("trial-history", self.history)
        self.assertEqual(history["preferred_variant"], 1)
        for obj in report, rows, history:
            for lang in ("ru", "en"):
                rendered = readable.render(obj, lang)
                self.assertIn("500 → 320 → 500", rendered)
                self.assertIn("200 → 120 → 200", rendered)

    def test_switch_regression_overrides_faster_launch_including_active_review(self):
        first = self.cycle(1)
        second = self.cycle(2, switch=350)
        rows = self.command("trial-series", "--cycle", *first, "--cycle", *second)
        self.assertEqual(rows["verdict"], "regression")
        self.assertEqual(rows["cycles"][1]["timing"]["result"], "faster")
        self.assertIn("regression", rows["cycles"][1]["activities"]["switch"]["issues"])
        history = self.command("trial-history", self.history)
        self.assertIsNone(history["preferred_variant"])
        self.assertEqual(history["decision"], "avoid_regression")
        base, after, receipt = self.cycle(3, complete=False, switch=300)
        active = self.command("trial-decision", self.choice, base, after, "--history", self.history)
        self.assertEqual(active["next_step"], "offer_rollback")
        self.assertEqual(active["activities"]["switch"]["timing"]["result"], "slower")
        self.command("rollback", self.choice, receipt)

    def test_work_just_below_threshold_or_switch_drift_blocks_positive_advice(self):
        first = self.cycle(1, work=382)
        second = self.cycle(2, restored=350)
        result = self.command("trial-series", "--cycle", *first, "--cycle", *second)
        self.assertEqual(result["verdict"], "inconclusive")
        self.assertIn("below_percent_target", result["cycles"][0]["activities"]["work"]["issues"])
        self.assertIn("restored_timing_drift", result["cycles"][1]["issues"])
        self.assertIsNone(self.command("trial-history", self.history)["preferred_variant"])

    def test_mixed_protocols_and_partial_downgrade_do_not_pass(self):
        first = self.cycle(1)
        second = self.cycle(2, bundled=False)
        for args in (("trial-series", "--cycle", *first, "--cycle", *second), ("trial-history", self.history)):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.command(*args)
        before, after, restored = map(trial.load_record, first)
        self.assertIn("system_snapshot", before)
        for field in ("work_ms", "switch_ms"):
            for bad in (None, [], [True]*5, [20]*4, [42]*6, [0]*5, [1.1]*5):
                with self.assertRaises(CheckupError):
                    trial.report(before, {**after, field: bad}, restored=restored)
            partial = dict(after)
            del partial[field]
            with self.assertRaises(CheckupError):
                trial.report(before, partial, restored=restored)
        reduced = {k: v for k, v in after.items() if k not in ("work_ms", "switch_ms")}
        with self.assertRaises(CheckupError):
            trial.report(before, {**reduced, "schema_version": 1}, restored=restored)
        with self.assertRaises(CheckupError):
            trial.validate({**before, "schema_version": 1}, "before")

    def test_a_legacy_reader_must_not_silently_discard_additional_work(self):
        paths = self.cycle(1, bundled=False)
        before, after, restored = map(trial.load_record, paths)
        # A partial extended packet must not fall through to a positive launch-only verdict.
        after["switch_ms"] = [9000] * 5
        with self.assertRaises(CheckupError):
            trial.report(before, after, restored=restored)

    def test_partial_measurements_do_not_write_a_record(self):
        base = self.root / "before.trial.json"
        sample = [100]*5
        for times in ((sample, sample), (sample, None, sample), (sample, sample, [20]*6)):
            with self.assertRaises(SystemExit) as exc, redirect_stderr(io.StringIO()):
                self.capture("before", base, times)
            self.assertEqual(exc.exception.code, 1)
            self.assertFalse(base.exists())
        self.assertFalse(self.phone.writes)

    def test_advice_compares_all_reference_ranges_and_current_checks(self):
        self.cycle(1)
        self.cycle(2)
        for n, options, expected in (
                (3, {}, "consider_keeping_with_owner"),
                (4, {"work_base": 2000, "work": 1300}, "measure_after_rollback"),
                (5, {"work": 500}, "offer_rollback"),
                (6, {"answer": "unchecked"}, "offer_rollback")):
            base, after, receipt = self.cycle(n, complete=False, **options)
            review = self.command("trial-decision", self.choice, base, after, "--history", self.history)
            self.assertEqual(review["next_step"], expected)
            self.command("rollback", self.choice, receipt)
            if n < 6:
                # The next fresh baseline must follow the most recent restored change in history.
                self.cycle(n + 10)
