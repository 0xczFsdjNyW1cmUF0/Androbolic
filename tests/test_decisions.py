"""A decision needs evidence from the running trial and independently restored trials."""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from androbolic import performance, trial
from test_cleanup import Android, PACKAGE, cli
from test_performance import FixtureDevice


class Decisions(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.history = self.directory / "cycles"
        self.history.mkdir()
        self.device = Android()
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]

    def command(self, *args):
        return cli(self.device.adb, self.directory, *args)

    def cycle(self, n, *, delay=600, complete=True, result="works", scenario="Read book", base=1000, system=False):
        folder = self.history if complete else self.directory
        path = folder / f"{n}-before.trial.json"
        def record(phase, elapsed, check):
            options = ("--scenario", scenario, "--conditions", "quiet", "--min-gain-ms", 100,
                       "--timing-error-ms", 10, "--min-gain-percent", 15) if phase == "before" else (
                           "--baseline", path, "--same-conditions")
            if phase == "before" and system:
                options += ("--system",)
            where = folder / f"{n}-{phase}.trial.json"
            self.command("trial-record", self.choice, phase, "app-start", where, *options,
                         "--samples-ms", *[elapsed]*4, elapsed+n, "--check-function", f"home={check}")
            return where
        record("before", base, "works")
        args = (self.choice, PACKAGE, "--trial", path, "--keep-function", "home")
        token = self.command("cleanup-plan", *args)["plan_id"]
        change = self.command("cleanup", *args, "--confirm", token)
        after = record("after", delay, result)
        if complete:
            self.command("rollback", self.choice, change["receipt"])
            record("restored", base, "works")
        return path, after, change["receipt"]

    def decide(self, base, after, *flags):
        before = list(self.device.writes)
        report = self.command("trial-decision", self.choice, base, after, "--history", self.history, *flags)
        self.assertEqual(self.device.writes, before)
        self.assertNotIn(self.device.serial, str(report))
        self.assertNotIn(PACKAGE, str(report))
        self.assertFalse(report["live_writes"] or report["hardware_qualified"])
        return report

    def test_exact_active_change_may_be_kept_only_after_two_complete_successes(self):
        self.cycle(1)
        self.cycle(2)
        b, a, receipt = self.cycle(3, complete=False)
        report = self.decide(b, a)
        self.assertEqual(report["next_step"], "consider_keeping_with_owner")
        self.assertEqual(report["supporting_cycles"], 2)
        from contextlib import redirect_stdout
        from unittest.mock import patch
        import sys
        from androbolic import start

        with patch.object(start, "run_adb", self.device.adb), patch.object(start, "ensure_adb", return_value="fake"), \
                patch.object(start, "cleanup_state_dir", return_value=self.directory), \
                patch.object(sys, "argv", ["start.py", "trial-decision", self.choice, str(b), str(a),
                                           "--history", str(self.history), "--format", "ru"]), \
                redirect_stdout(io.StringIO()) as terminal:
            start.main()
        self.assertIn("владельц", terminal.getvalue())
        self.assertIn("2", terminal.getvalue())
        self.assertNotIn(receipt, terminal.getvalue())
        self.assertNotIn(receipt, str(report))
        self.assertNotIn("Read book", str(report))
        self.assertEqual(self.decide(b, a, "--device-type", "phone")["next_step"], "offer_rollback")
        self.command("rollback", self.choice, receipt)
        with self.assertRaises(SystemExit) as exc, redirect_stderr(io.StringIO()):
            self.decide(b, a)
        self.assertEqual(exc.exception.code, 1)
        self.assertEqual(self.device.state, 0)

    def test_new_context_drift_within_steady_sessions_invalidates_previous_advice(self):
        from test_system_profile import BATTERY

        power, ram = "false", 1048576
        original = self.device.adb

        def adb(*args, **kwargs):
            if args[2:4] == ("shell", "dumpsys"):
                if args[-1] == "battery":
                    return BATTERY.replace("USB powered: false", "USB powered: " + power)
                if args[-1] == "thermalservice":
                    return "HAL Ready: true\nIsStatusOverride: false\nThermal Status: 0"
            if args[-1] == "/proc/meminfo":
                return f"MemTotal: {ram} kB\nMemAvailable: 60000 kB"
            return original(*args, **kwargs)

        self.device.adb = adb
        self.cycle(1, system=True)
        self.cycle(2, system=True)
        power = "true"
        b, a, receipt = self.cycle(3, system=True, complete=False)
        self.assertEqual(self.decide(b, a)["next_step"], "measure_after_rollback")
        self.command("rollback", self.choice, receipt)
        self.cycle(4, system=True)
        # Replacing a completed cycle with a different context must stay inconclusive.
        history = self.command("trial-history", self.history)
        self.assertIsNone(history["preferred_variant"])

    def test_one_success_never_resolves_a_missing_rollback(self):
        self.cycle(1)
        b, a, receipt = self.cycle(2, complete=False)
        self.assertEqual(self.decide(b, a)["next_step"], "measure_after_rollback")
        self.command("rollback", self.choice, receipt)

    def test_current_failures_threshold_or_workload_drift_override_historic_speed(self):
        self.cycle(1)
        self.cycle(2)
        for n, (kwargs, expected) in enumerate((({"result":"fails"}, "offer_rollback_now"),
                                              ({"delay":940}, "offer_rollback"),
                                              ({"base":2000}, "measure_after_rollback"),
                                              ({"scenario":"Separate task"}, "measure_after_rollback")), 3):
            b, a, receipt = self.cycle(n, complete=False, **kwargs)
            with self.subTest(n=n):
                self.assertEqual(self.decide(b, a)["next_step"], expected)
            self.command("rollback", self.choice, receipt)

    def test_invalid_change_receipt_stale_installation_or_restart_cannot_support_keeping(self):
        self.cycle(1)
        self.cycle(2)
        b, a, receipt = self.cycle(3, complete=False)
        original = trial.load_record(a)
        for field in ("version", "boot"):
            old = getattr(self.device, field)
            setattr(self.device, field, "12" if field=="version" else "12345678-0000-0000-0000-000000000022")
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.decide(b, a)
            setattr(self.device, field, old)
        for key, value in (("receipt", "a"*32), ("change_scope", "0"*64)):
            a.write_text(json.dumps({**original, key:value}), encoding="utf-8")
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.decide(b, a)
        self.command("rollback", self.choice, receipt)

    def test_missing_scope_is_invalid_even_when_receipt_is_active(self):
        b, a, receipt = self.cycle(1, complete=False)
        incomplete = trial.load_record(a)
        del incomplete["change_scope"]
        a.write_text(json.dumps(incomplete), encoding="utf-8")
        with self.assertRaises(SystemExit) as exc, redirect_stderr(io.StringIO()):
            self.decide(b, a)
        self.assertEqual(exc.exception.code, 1)
        self.command("rollback", self.choice, receipt)

    def test_conflicting_memory_values_cannot_trigger_pressure_advice(self):
        for line in ("MemAvailable: 1 kB", "MemTotal: 5000000 kB", "MemAvailable: ?"):
            values = {("cat", "/proc/meminfo"): "MemTotal: 900000 kB\nMemAvailable: 400000 kB\n" + line}
            result = performance.diagnose(FixtureDevice(values).shell, 34, "memory")
            self.assertIsNone(result["assessment"]["priority"])
            self.assertIsNone(result["evidence"]["memory"]["available_kib"])

    def test_single_sample_prioritises_verification_and_never_blames_an_app(self):
        values = {("cat", "/proc/meminfo"): "MemTotal: 1024000 kB\nMemAvailable: 60000 kB",
                  ("cat", "/proc/pressure/cpu"): "some avg10=8.20",
                  ("cat", "/proc/pressure/io"): "some avg10=3.10",
                  ("df", "-k", "/data"): "/dev/x 100000 95000 5000 95% /data",
                  ("dumpsys", "thermalservice"): "HAL Ready: true\nIsStatusOverride: false\nThermal Status: 3"}
        result = performance.diagnose(FixtureDevice(values).shell, 34, "app")["assessment"]
        self.assertEqual(result["priority"], "thermal")
        self.assertCountEqual(result["observed"], ["thermal","cpu","memory","io","low_storage"])
        self.assertEqual(result["next_check"], "repeat_when_stable")
        self.assertFalse(result["app_attributed"] or result["speedup_measured"])
        del values["dumpsys","thermalservice"]
        modern = performance.diagnose(FixtureDevice(values).shell, 34, "memory")["assessment"]
        self.assertEqual(modern["next_check"], "resource-scan")
        self.assertEqual(modern["priority"], "memory")
        legacy = performance.diagnose(FixtureDevice(values).shell, 10, "memory")["assessment"]
        self.assertEqual(legacy["next_check"], "compare_app_switch")
        unknown = performance.diagnose(FixtureDevice().shell, 25)["assessment"]
        self.assertIsNone(unknown["priority"])
        self.assertEqual(unknown["observed"], [])
