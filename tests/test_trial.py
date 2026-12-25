import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from androbolic import start
from test_cleanup import Android, PACKAGE, cli


class TrialTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.device = Android()

    def run_cli(self, command, *args, offline=False):
        selectors = [] if offline else [cli(self.device.adb, self.folder, "discover", "--wait", "0")["devices"][0]["id"]]
        argv = ["start.py", command, *selectors, *map(str, args)]
        output = io.StringIO()
        adb = AssertionError("Offline commands must not start ADB.") if offline else None
        with patch.object(start, "run_adb", self.device.adb), patch.object(
            start, "ensure_adb", return_value="fake-adb", side_effect=adb
        ), patch.object(start, "cleanup_state_dir", return_value=self.folder), patch.object(
            sys, "argv", argv
        ), contextlib.redirect_stdout(output):
            start.main()
        return json.loads(output.getvalue())

    def record(self, phase, seconds, *checks, task="app-start", baseline=None):
        path = self.folder / f"{phase}.json"
        binding = ("--baseline", baseline) if baseline else ("--scenario", "Open the agreed app")
        self.run_cli("trial-record", phase, task, path, *binding, *checks, "--samples-ms", *seconds)
        return path

    def apply(self, baseline):
        plan = self.run_cli("cleanup-plan", PACKAGE, "--trial", baseline)
        return self.run_cli("cleanup", PACKAGE, "--confirm", plan["plan_id"], "--trial", baseline)["receipt"]

    def test_trial_associates_timings_with_exact_cleanup_and_restoration(self):
        before = self.record("before", [1000, 1000, 1010, 1010, 1020], "--check-function", "home=works")
        self.device.boot = "12345678-0000-0000-0000-000000000002"
        control = self.record("control", [900, 905, 910, 915, 920], "--check-function", "home=works", baseline=before)
        receipt = self.apply(before)
        after = self.record("after", [600, 610, 610, 620, 620], "--check-function", "home=fails", baseline=before)
        self.run_cli("rollback", receipt)
        restored = self.record("restored", [900, 900, 910, 910, 920], "--check-function", "home=works", baseline=before)
        summary = self.run_cli("trial-report", before, after, "--control", control,
                               "--restored", restored, offline=True)
        self.assertEqual(summary["timing"]["reference"], "control")
        self.assertEqual(summary["timing"]["control_verification"], "device_reported_boot_change")
        self.assertEqual(summary["timing"]["change_ms"], -300)
        self.assertEqual(summary["timing"]["result"], "faster")
        self.assertEqual(summary["timing"]["restored"]["median_ms"], 910)
        self.assertEqual(summary["functional_checks"]["home"]["after"], "fails")
        self.assertEqual(summary["recommendation"], "review_failed_functions")
        self.assertNotIn(receipt, json.dumps(summary))
        self.assertNotIn(self.device.serial, json.dumps(summary))
        self.assertNotIn("device_profile", summary)
        card = self.run_cli("trial-report", before, after, "--include-device-profile", offline=True)
        self.assertEqual(card["device_profile"], {"model": "Test TV", "api_level": 32,
                                                  "build": "vendor/model/build:release"})
        self.assertNotIn(self.device.serial, json.dumps(card))

    def test_control_rejects_an_unchanged_boot_and_can_label_an_unreadable_marker(self):
        baseline = self.record("before", [100, 105, 110, 115, 120])
        with self.assertRaises(SystemExit) as error:
            self.record("control", [100, 105, 110, 115, 120], baseline=baseline)
        self.assertEqual(error.exception.code, 1)
        self.device.boot = ""
        path = self.record("control", [100, 105, 110, 115, 120], "--confirm-reboot", baseline=baseline)
        self.assertEqual(json.loads(path.read_text())["control_verification"], "owner_confirmed")

    def test_a_reboot_after_reference_prevents_a_speedup_conclusion(self):
        baseline = self.record("before", [1000, 1000, 1010, 1010, 1020])
        self.device.boot = "12345678-0000-0000-0000-000000000002"
        control = self.record("control", [900, 905, 910, 915, 920], baseline=baseline)
        self.apply(baseline)
        self.device.boot = "12345678-0000-0000-0000-000000000003"
        after = self.record("after", [600, 610, 610, 620, 620], baseline=baseline)
        for options in ((), ("--control", control)):
            with self.subTest(control=bool(options)):
                summary = self.run_cli("trial-report", baseline, after, *options, offline=True)
                self.assertEqual(summary["timing"]["boot_comparability"], "different_boot")
                self.assertEqual(summary["timing"]["result"], "unclear")

    def test_unknown_boot_cannot_support_a_speedup_conclusion(self):
        self.device.boot = ""
        before = self.record("before", [1000, 1000, 1010, 1010, 1020])
        self.apply(before)
        after = self.record("after", [600, 610, 610, 620, 620], baseline=before)
        timing = self.run_cli("trial-report", before, after, offline=True)["timing"]
        self.assertEqual(timing["boot_comparability"], "unknown")
        self.assertEqual(timing["result"], "unclear")
        self.assertEqual(timing["change_ms"], -400)
        legacy_after = json.loads(after.read_text(encoding="utf-8"))
        legacy_after.pop("boot_marker")
        after.write_text(json.dumps(legacy_after), encoding="utf-8")
        timing = self.run_cli("trial-report", before, after, offline=True)["timing"]
        self.assertEqual(timing["result"], "unclear")

    def test_report_compares_restored_timing_with_the_control_on_the_same_boot(self):
        before = self.record("before", [1100, 1110, 1120, 1130, 1140])
        self.device.boot = "12345678-0000-0000-0000-000000000002"
        control = self.record("control", [900, 905, 910, 915, 920], baseline=before)
        receipt = self.apply(before)
        after = self.record("after", [600, 610, 610, 620, 620], baseline=before)
        self.run_cli("rollback", receipt)
        restored = self.record("restored", [850, 880, 910, 940, 950], baseline=before)
        timing = self.run_cli("trial-report", before, after, "--control", control,
                              "--restored", restored, offline=True)["timing"]
        self.assertEqual(timing["rollback_comparison"], {
            "boot_comparability": "same_boot", "median_change_ms": 0,
            "result": "median_in_reference_range",
        })

    def test_restored_median_outside_the_baseline_range(self):
        before = self.record("before", [1100, 1110, 1120, 1130, 1140])
        receipt = self.apply(before)
        after = self.record("after", [600, 610, 610, 620, 620], baseline=before)
        self.run_cli("rollback", receipt)
        restored = self.record("restored", [850, 880, 910, 940, 950], baseline=before)
        timing = self.run_cli("trial-report", before, after, "--restored", restored, offline=True)["timing"]
        self.assertEqual(timing["rollback_comparison"], {
            "boot_comparability": "same_boot", "median_change_ms": -210,
            "result": "median_outside_reference_range",
        })

    def test_restored_timing_after_a_reboot_is_inconclusive(self):
        before = self.record("before", [1000, 1000, 1010, 1010, 1020])
        receipt = self.apply(before)
        after = self.record("after", [600, 610, 610, 620, 620], baseline=before)
        self.run_cli("rollback", receipt)
        self.device.boot = "12345678-0000-0000-0000-000000000002"
        restored = self.record("restored", [1000, 1000, 1010, 1010, 1020], baseline=before)
        timing = self.run_cli("trial-report", before, after, "--restored", restored, offline=True)["timing"]
        self.assertEqual(timing["rollback_comparison"]["boot_comparability"], "different_boot")
        self.assertEqual(timing["rollback_comparison"]["result"], "unclear")

    def test_device_profile_omits_properties_containing_device_identifiers(self):
        self.device.model = f"Test TV {self.device.serial.lower()}"
        self.device.build = "vendor/model/build:0123456789abcdef"
        baseline = self.record("before", [100, 105, 110, 115, 120])
        self.apply(baseline)
        after = self.record("after", [100, 105, 110, 115, 120], baseline=baseline)
        summary = self.run_cli("trial-report", baseline, after, "--include-device-profile", offline=True)
        self.assertEqual(summary["device_profile"], {"api_level": 32})

    def test_trial_report_exits_cleanly_on_an_invalid_encoding(self):
        broken = self.folder / "before.json"
        broken.write_bytes(b"\xff")
        with self.assertRaises(SystemExit) as result:
            self.run_cli("trial-report", broken, self.folder / "after.json", offline=True)
        self.assertEqual(result.exception.code, 1)

    def test_report_flags_a_function_that_fails_after_rollback(self):
        before = self.record("before", [100, 105, 110, 115, 120])
        receipt = self.apply(before)
        after = self.record("after", [100, 105, 110, 115, 120], "--check-function", "home=works", baseline=before)
        self.run_cli("rollback", receipt)
        restored = self.record("restored", [100, 105, 110, 115, 120], "--check-function", "home=fails", baseline=before)
        report = self.run_cli("trial-report", before, after, "--restored", restored, offline=True)
        self.assertEqual(report["recommendation"], "review_failed_functions_after_restore")

    def test_after_requires_a_verified_live_cleanup(self):
        before = self.record("before", [1, 2, 3, 4, 5])
        with self.assertRaises(SystemExit) as error:
            self.record("after", [1, 2, 3, 4, 5], baseline=before)
        self.assertEqual(error.exception.code, 1)
        self.assertFalse((self.folder / "after.json").exists())

    def test_trial_record_refuses_a_pairing_only_device_without_pairing_it(self):
        calls = []

        def pairing_adb(*args, **kwargs):
            calls.append(args)
            if args == ("devices", "-l"):
                return "List of devices attached\n"
            if args == ("mdns", "services"):
                return "List of discovered mdns services\nadb-tv _adb-tls-pairing._tcp 192.0.2.10:33701\n"
            self.fail(f"Unexpected ADB command during measurement: {args!r}")

        choice = cli(pairing_adb, self.folder, "discover", "--wait", "0")["devices"][0]["id"]
        calls.clear()
        argv = ["start.py", "trial-record", choice, "before", "app-start", str(self.folder / "before.json")]
        with patch.object(start, "run_adb", pairing_adb), patch.object(
            start, "ensure_adb", return_value="fake-adb"
        ), patch.object(start, "cleanup_state_dir", return_value=self.folder), patch.object(sys, "argv", argv), self.assertRaises(SystemExit) as result:
            start.main()
        self.assertEqual(result.exception.code, 1)
        self.assertEqual(calls, [("devices", "-l"), ("mdns", "services")])
        self.assertFalse((self.folder / "before.json").exists())

    def test_report_rejects_another_baseline_for_the_same_task(self):
        before = self.record("before", [1, 2, 3, 4, 5])
        other = self.folder / "other.json"
        self.run_cli("trial-record", "before", "app-start", other, "--scenario", "Open a different app",
                     "--samples-ms", 1, 2, 3, 4, 5)
        self.apply(before)
        with self.assertRaises(SystemExit) as error:
            self.record("after", [1, 2, 3, 4, 5], baseline=other)
        self.assertEqual(error.exception.code, 1)
        after = self.record("after", [1, 2, 3, 4, 5], baseline=before)
        with self.assertRaises(SystemExit) as error:
            self.run_cli("trial-report", other, after, offline=True)
        self.assertEqual(error.exception.code, 1)

    def test_plan_protects_owner_packages_and_binds_checks_to_confirmation(self):
        with self.assertRaises(SystemExit) as error:
            self.run_cli("cleanup-plan", PACKAGE, "--keep-package", PACKAGE)
        self.assertEqual(error.exception.code, 1)
        before = self.record("before", [1, 2, 3, 4, 5])
        plan = self.run_cli("cleanup-plan", PACKAGE, "--keep-function", "bluetooth-audio", "--trial", before)
        self.assertEqual(plan["owner_checks"]["bluetooth-audio"], "unchecked")
        with self.assertRaises(SystemExit) as error:
            self.run_cli("cleanup", PACKAGE, "--confirm", plan["plan_id"], "--trial", before)
        self.assertEqual(error.exception.code, 1)
        self.assertEqual(self.device.writes, [])
        self.run_cli("cleanup", PACKAGE, "--confirm", plan["plan_id"], "--keep-function", "bluetooth-audio",
                     "--trial", before)
        after = self.record("after", [1, 2, 3, 4, 5], baseline=before)
        self.assertEqual(json.loads(after.read_text())["checks"]["bluetooth-audio"], "unchecked")

    def test_resource_snapshot_inherited_across_cleanup_and_rollback(self):
        real = self.device.adb
        def read(*args, **kwargs):
            if args[-2:] == ("cat", "/proc/meminfo"):
                return "MemTotal: 1048576 kB\nMemAvailable: %d kB" % (500000 if self.device.state == 3 else 90000)
            if args[-2:] == ("cat", "/proc/pressure/cpu"):
                return "some avg10=15.12 avg60=4.00 avg300=0.00 total=500"
            if args[-2:] == ("cat", "/proc/pressure/memory"):
                raise start.CheckupError("not supported")
            return real(*args, **kwargs)
        with patch.object(self.device, "adb", read):
            before = self.record("before", [200] * 5, "--resources")
            receipt = self.apply(before)
            after = self.record("after", [200] * 5, baseline=before)
            self.run_cli("rollback", receipt)
            restored = self.record("restored", [200] * 5, baseline=before)
        report = self.run_cli("trial-report", before, after, "--restored", restored, offline=True)
        snapshots = report["resource_snapshots"]
        self.assertEqual(report["optimization_review"], "benefit_not_established")
        self.assertEqual(snapshots["before"], snapshots["restored"])
        self.assertEqual(snapshots["before"]["available_kib"], 90000)
        self.assertEqual(snapshots["after"]["available_kib"], 500000)
        self.assertEqual(snapshots["after"]["cpu_some_avg10_percent"], 15.12)
        self.assertIsNone(snapshots["after"]["memory_some_avg10_percent"])
        self.assertEqual(report["timing"]["result"], "unclear")
        self.assertNotIn(receipt, json.dumps(report))
        saved = json.loads(after.read_text())
        for field, value in [("available_kib", 1048577), ("total_kib", True), ("cpu_some_avg10_percent", -1),
                             ("memory_some_avg10_percent", float("nan")), ("extra", "secret")]:
            modified = {**saved, "resource_snapshot": {**saved["resource_snapshot"], field: value}}
            after.write_text(json.dumps(modified))
            with self.assertRaises(SystemExit):
                self.run_cli("trial-report", before, after, offline=True)
        del saved["resource_snapshot"]
        after.write_text(json.dumps(saved))
        with self.assertRaises(SystemExit):
            self.run_cli("trial-report", before, after, offline=True)

    def test_resource_collection_cannot_start_after_the_baseline(self):
        before = self.record("before", [200] * 5)
        self.assertNotIn("resource_snapshot", json.loads(before.read_text()))
        self.apply(before)
        with self.assertRaises(SystemExit):
            self.record("after", [201] * 5, "--resources", baseline=before)

    def test_duplicate_memory_fields_cannot_produce_a_snapshot_value(self):
        from androbolic import performance
        def shell(*args):
            if args[-1] == "/proc/meminfo":
                return "MemTotal: 64000 kB\nMemAvailable: 60000 kB\nMemAvailable: 600 kB"
            return "some avg10=0.10\nsome avg10=90.20"
        values = performance.resource_snapshot(shell)
        self.assertIsNone(values["available_kib"])
        self.assertIsNone(values["cpu_some_avg10_percent"])

    def test_trial_interpretation_separates_recovery_and_latency(self):
        slow = {"min_ms": 900, "median_ms": 1000, "max_ms": 1300}
        fast = {"min_ms": 400, "median_ms": 480, "max_ms": 510}
        timing = {"before": slow, "after": fast, "restored": slow, "result": "faster",
                  "rollback_comparison": {"result": "median_in_reference_range"}}
        checks = {"media": {"before": "works", "after": "works", "restored": "works"}}
        review = start.trial.optimization_review
        self.assertEqual(review(timing, checks), "benefit_observed_in_one_trial")
        self.assertEqual(review(dict(timing, result="unclear"), checks), "benefit_not_established")
        self.assertEqual(review(dict(timing, restored=dict(slow, min_ms=400)), checks),
                         "benefit_not_established")
        self.assertEqual(review(dict(timing, result="slower"), checks), "avoid_regression")
        self.assertEqual(review(dict(timing, rollback_comparison={"result": "unclear"}), checks),
                         "benefit_not_established")
        self.assertEqual(review(timing, {}), "verify_required_functions")
        self.assertEqual(review(timing, {"media": {"after": "fails"}}), "investigate_failed_functions")
        self.assertEqual(review({"result": "faster"}, checks), "measure_after_rollback")

    def test_demo_runs_without_adb_and_labels_results(self):
        with patch.object(start.cleanup, "rollback", wraps=start.cleanup.rollback) as rollback:
            result = self.run_cli("demo", offline=True)
        self.assertEqual(rollback.call_count, 2)
        app = result["app_cleanup"]
        self.assertIn(app["package"], app["apps_to_review"])
        self.assertEqual(app["after_cleanup"], "disabled")
        self.assertEqual(app["rollback"]["restored_state"], "default")
        self.assertEqual(app["rollback"]["home_check"], "matches")
        self.assertNotIn("receipt", json.dumps(app))
        system = result["system_trial"]
        self.assertEqual((system["before"], system["applied"], system["restored"]), ("1.0", "0.5", "1.0"))
        self.assertFalse(system["speedup_measured"])
        self.assertEqual(result["file_quarantine"]["rollback_status"], "restored")
        self.assertEqual(result["file_quarantine"]["reclaimed_bytes"], 0)
        self.assertNotIn("receipt", json.dumps(system))
        self.assertTrue(result["synthetic"])
        self.assertEqual(result["cleanup"]["final_state"]["package_state"], 0)
        self.assertEqual(result["trial"]["recommendation"], "review_failed_functions")


if __name__ == "__main__":
    unittest.main()
