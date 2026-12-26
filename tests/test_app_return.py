"""Resident and recreated task returns must not hide each other's regressions."""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from androbolic import cleanup, readable, trial
from androbolic.adb_tools import CheckupError
from test_cleanup import cli, PACKAGE
from test_multitasking import JointAndroid


class ReturnTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.history = self.root / "history"
        self.history.mkdir()
        self.phone = JointAndroid()
        self.phone.extra_enabled_apps = ("com.example.files", "com.example.chat", "com.example.mail")
        self.keep = ("--keep-package", "com.example.files", "--keep-package", "com.example.chat")
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]

    def command(self, *args):
        return cli(self.phone.adb, self.root, *args)

    def capture(self, n, phase, mode, times, *, answer="works", task="app-switch", folder=None):
        folder = folder or self.history
        before = folder / f"{n}-before.trial.json"
        path = folder / f"{n}-{phase}.trial.json"
        options = (*self.keep, "--scenario", "Private task return", "--conditions", "Offline", "--mode", mode,
                   "--min-gain-ms", 10, "--min-gain-percent", 20, "--timing-error-ms", 10) if phase == "before" else (
                       "--baseline", before, "--same-conditions")
        samples = []
        for field, values in zip(("--samples-ms", "--work-ms", "--reload-ms", "--reload-work-ms"), times):
            if values is not None:
                samples.extend((field, *values))
        self.command("trial-record", self.choice, phase, task, path, *options, *samples,
                     "--check-function", "home=" + answer)
        return path

    def cycle(self, n, *, mode="observed-pair", change=None, stop=False, answer="works"):
        def values(after=False):
            times = [120, 310, 650, 200] if after else [250, 500, 1400, 400]
            if change and after:
                times[change[0]] = change[1]
            return [[t]*4+[t+n] for t in (times if mode.endswith("-pair") else times[:2])]
        # A live trial is separate from the owner's history of completed cycles.
        folder = self.root if stop else self.history
        first = self.capture(n, "before", mode, values(), folder=folder)
        args = (self.choice, PACKAGE, "--trial", first, *self.keep, "--keep-function", "home")
        plan = self.command("cleanup-plan", *args)
        receipt = self.command("cleanup", *args, "--confirm", plan["plan_id"])["receipt"]
        second = self.capture(n, "after", mode, values(True), answer=answer, folder=folder)
        if stop:
            return first, second, receipt
        self.command("rollback", self.choice, receipt)
        end = self.capture(n, "restored", mode, values())
        self.assertEqual(self.phone.state, 0)
        return first, second, end

    def test_return_and_first_work_are_distinct_in_reports_history_and_active_decision(self):
        a, b = self.cycle(1), self.cycle(2)
        report = self.command("trial-report", *a[:2], "--restored", a[2])
        self.assertEqual(report["timing"]["after"]["median_ms"], 120)
        self.assertEqual(report["criterion"], {"lower_bound_ms": 109, "issues": []})
        self.assertEqual(set(report["activities"]), {"work", "reload", "reload_work"})
        self.assertEqual([report["activities"][key]["lower_bound_ms"]
                          for key in ("work", "reload", "reload_work")], [169, 729, 179])
        self.assertNotIn("Private task", json.dumps(report))
        self.assertEqual(self.command("trial-recheck", self.choice, b[0], b[2])["state_verified"], True)
        series = self.command("trial-series", "--cycle", *a, "--cycle", *b)
        self.assertEqual(series["verdict"], "repeated_in_records")
        history = self.command("trial-history", self.history)
        self.assertEqual(history["preferred_variant"], 1)
        for obj in report, series, history:
            for language, words in (("ru", ("Возврат", "После выгрузки", "Действие после выгрузки")),
                                    ("en", ("Resident return", "Reloaded return", "Work after reload"))):
                display = readable.render(obj, language)
                for phrase in (*words, "1400 → 650 → 1400", "400 → 200 → 400"):
                    self.assertIn(phrase, display)
        active = self.cycle(3, stop=True)
        decision = self.command("trial-decision", self.choice, *active[:2], "--history", self.history)
        self.assertEqual(decision["next_step"], "consider_keeping_with_owner")
        self.assertIn("Действие после выгрузки", readable.render(decision, "ru"))
        self.command("rollback", self.choice, active[2])

    def test_any_regressing_return_or_initial_operation_blocks_the_whole_optimization(self):
        for index, key in enumerate(("resident", "work", "reload", "reload_work")):
            paths = self.cycle(index+1, change=(index, 1900))
            report = self.command("trial-report", *paths[:2], "--restored", paths[2])
            self.assertEqual(report["optimization_review"], "avoid_regression")
            self.assertIn("regression", report["criterion"]["issues"])
            if index:
                self.assertIn("regression", report["activities"][key]["issues"])
        self.assertEqual(self.command("trial-history", self.history)["decision"], "avoid_regression")
        a, b, receipt = self.cycle(5, change=(3, 375), stop=True)
        self.assertEqual(self.command("trial-decision", self.choice, a, b, "--history", self.history)["next_step"],
                         "offer_rollback")
        self.command("rollback", self.choice, receipt)

    def test_process_removal_experiment_does_not_authorize_an_owner_recommendation(self):
        a, b = [self.cycle(n, mode="controlled-pair") for n in (1, 2)]
        result = self.command("trial-series", "--cycle", *a, "--cycle", *b)
        self.assertEqual(result["verdict"], "inconclusive")
        self.assertIn("controlled_reload", result["cycles"][0]["issues"])
        self.assertIsNone(self.command("trial-history", self.history)["preferred_variant"])
        tip = self.cycle(3, mode="controlled-pair", stop=True)
        decision = self.command("trial-decision", self.choice, *tip[:2], "--history", self.history)
        self.assertEqual(decision["next_step"], "offer_rollback")
        self.command("rollback", self.choice, tip[2])

    def test_a_single_observed_mode_is_supported_but_different_kinds_cannot_be_combined(self):
        a = self.cycle(1, mode="resident")
        b = self.cycle(2, mode="reloaded")
        for paths in (a, b):
            report = self.command("trial-report", *paths[:2], "--restored", paths[2])
            self.assertEqual(set(report["activities"]), {"work"})
            self.assertIn("500 → 310 → 500", readable.render(report, "ru"))
        for args in (("trial-series", "--cycle", *a, "--cycle", *b), ("trial-history", self.history)):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.command(*args)

    def test_missing_reused_or_downgraded_tracks_cannot_pass_as_verified_returns(self):
        a = self.cycle(1)
        before, after, restored = map(trial.load_record, a)
        for row in (dict(restored, schema_version=2), dict(restored, mode="resident"),
                    dict(restored, task="app-start"), dict(restored, reload_ms=[44]*4),
                    dict(restored, switch_ms=[99]*5), dict(restored, reload_work_ms=None)):
            with self.assertRaises(CheckupError):
                trial.report(before, after, restored=row)
        for record in (before, after, restored):
            record["reload_work_ms"] = record["work_ms"]
        # Detect a within-trial duplicate without relying on a stale baseline digest.
        after["baseline_digest"] = restored["baseline_digest"] = cleanup.digest(before)
        result = trial.report(before, after, restored=restored)
        self.assertIn("duplicate_activity_samples", result["criterion"]["issues"])
        self.assertNotEqual(result["optimization_review"], "benefit_observed_in_one_trial")
        a[1].rename(self.root / a[1].name)
        partial = self.command("trial-history", self.history)
        self.assertEqual(partial["decision"], "check_incomplete_trials")
        self.assertIn("reload_work", partial["timeline"][0]["activities"])

    def test_group_requires_the_same_protections_and_supports_return_recheck(self):
        normal = [[v]*5 for v in (90, 120, 400, 200)]
        base = self.capture(1, "before", "observed-pair", normal)
        manifest = self.root / "steps.json"
        manifest.write_text(json.dumps([{"kind": "package", "package": PACKAGE}]), encoding="utf-8")
        args = (self.choice, manifest, "--trial", base)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.command("group-plan", *args, *self.keep[:2])
        plan = self.command("group-plan", *args, *self.keep)
        change = self.command("group-apply", *args, *self.keep, "--confirm", plan["plan_id"])
        self.assertEqual(change["status"], "applied")
        receipt = change["receipt"]
        for phase in ("after", "restored"):
            if phase == "restored":
                self.assertEqual(self.command("group-rollback", self.choice, receipt)["status"], "restored")
            path = self.history / f"1-{phase}.trial.json"
            self.command("trial-record", self.choice, phase, "app-switch", path, "--baseline", base,
                         "--group", receipt, "--same-conditions", "--samples-ms", *normal[0],
                         "--work-ms", *normal[1], "--reload-ms", *normal[2], "--reload-work-ms", *normal[3],
                         "--check-function", "home=works")
        self.assertTrue(self.command("trial-recheck", self.choice, base, path)["state_verified"])
        self.assertEqual(self.phone.state, 0)

    def test_return_baseline_binds_both_apps_without_exposing_their_names(self):
        normal = [[v]*5 for v in (90, 120, 400, 200)]
        self.keep, expected = (), self.keep
        for self.keep in ((), expected[:2], expected[:2]*2, (*expected, "--keep-package", "com.missing")):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.capture(1, "before", "observed-pair", normal)
            self.assertEqual(list(self.history.iterdir()), [])
        self.keep = expected
        path = self.capture(1, "before", "observed-pair", normal)
        self.assertNotIn("com.example.", path.read_text(encoding="utf-8"))
        args = (self.choice, PACKAGE, "--trial", path)
        for missing in ((), expected[:2], (*expected[:2], "--keep-package", "com.example.mail")):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.command("cleanup-plan", *args, *missing)
        plan = self.command("cleanup-plan", *args, *expected[2:], *expected[:2])
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.command("cleanup", *args, *expected[:2], "--confirm", plan["plan_id"])
        self.assertFalse(self.phone.writes)

    def test_reject_ambiguous_measurements_before_writing(self):
        normal = [[v]*5 for v in (90, 120, 400, 200)]
        for times, mode, task in ((normal[:3], "observed-pair", "app-switch"),
                                  (normal, "resident", "app-switch"), (normal, "cold", "app-start"),
                                  (normal[:1], "reloaded", "app-switch"), (normal, "observed-pair", "custom"),
                                  ([*normal[:3], [200]*6], "controlled-pair", "app-switch")):
            with self.assertRaises(SystemExit) as exc, redirect_stderr(io.StringIO()):
                self.capture(1, "before", mode, times, task=task)
            self.assertEqual(exc.exception.code, 1)
            self.assertEqual(list(self.history.iterdir()), [])
        self.assertFalse(self.phone.writes)
