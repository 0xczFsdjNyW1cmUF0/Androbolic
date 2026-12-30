"""Exercise the owner-guided read-only capture and the real approval and recovery journal."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from androbolic import retention, start, trial
from test_background_cli import BackgroundAndroid
from test_cleanup import cli, PACKAGE
from test_multitasking import JointAndroid
from test_observation import HEADER, EXIT


TARGET = "org.example.files"
PARTNER = "org.example.mail"
PROTECT = ("--keep-package", TARGET, "--keep-package", PARTNER)
CHECKS = ("--keep-function", "notifications", "--keep-function", "sync")


class Phone(JointAndroid, BackgroundAndroid):
    def __init__(self):
        super().__init__()
        self.extra_enabled_apps = (TARGET, PARTNER)
        self.pid = 984
        self.dump = HEADER
        self.screen = TARGET
        self.task = 2
        self.changed = False
        self.start = 5000

    def turn(self, package, number):
        self.screen = package
        if package == TARGET and number and number % 2 == 0 and self.state == 0:
            row = EXIT.split("ApplicationExitInfo #0:")[1].replace("pid=984", f"pid={self.pid}")
            row = row.replace("07.230", f"07.{self.pid-100:03d}").replace(PACKAGE, TARGET).replace("10234", "10087")
            if self.dump == HEADER:
                self.dump += f"\n  package: {TARGET}\n    Historical Process Exit for uid=10087"
            self.dump += f"\n  ApplicationExitInfo #{self.pid-984}:" + row
            self.pid += 1
            self.start += 100

    def adb(self, *args, **kwargs):
        cmd = args[3:]
        if cmd == ("dumpsys", "package", "--checkin"):
            assert int(self.api) in (24, 25)
            return (f"pkg,{PACKAGE},10234,1,1,1,?\npkg,{TARGET},10087,1,1,1,?\n"
                    f"pkg,{PARTNER},10088,1,1,1,?")
        if cmd == ("pm", "list", "packages", "--user", "0", "-U"):
            assert int(self.api) >= 26
            return f"package:{PACKAGE} uid:10234\npackage:{TARGET} uid:10087\npackage:{PARTNER} uid:10088"
        if cmd[:2] == ("dumpsys", "package") and cmd[-1] in (TARGET, PARTNER):
            if "--checkin" in cmd:
                return ""
            uid = 10087 if cmd[-1] == TARGET else 10088
            return (f"Packages:\n  Package [{cmd[-1]}] (abc):\n    userId={uid}\n"
                    f"    lastUpdateTime=2025-01-02 00:01:0{int(self.changed)}")
        if cmd == ("df", "-k", "/data"):
            return "volume 1048576 524288 524288 50% /alternate"
        if cmd == ("stat", "-f", "-c", "%S:%b:%a", "/data"):
            return "4096:262144:131072"
        if cmd == ("cat", "/proc/stat"):
            return "Permission denied"
        if cmd == ("dumpsys", "activity", "activities"):
            foreground = TARGET if self.screen == TARGET else PARTNER
            current = ("aaa", self.task) if foreground == TARGET else ("bbb", 3)
            label = "mResumedActivity" if int(self.api) < 29 else "topResumedActivity"
            row = f"{label}=ActivityRecord{{{current[0]} u0 {foreground}/.Main t{current[1]}}}"
            return row + f"\n  * Hist #0: ActivityRecord{{aaa u0 {TARGET}/.Main t{self.task}}}"
        if cmd[:2] == ("dumpsys", "window"):
            return f"mCurrentFocus=Window{{abc u0 {self.screen}/.Main}}"
        if cmd == ("dumpsys", "activity", "exit-info", TARGET):
            assert int(self.api) >= 30
            return self.dump
        if cmd[:2] == ("sh", "-c") and cmd[3:] == ("androbolic-retention", TARGET):
            return f"main {self.pid} 10087 {self.start}\n2026-03-26 10:01:07"
        return super().adb(*args, **kwargs)


class CaptureTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.phone = Phone()
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]
        self.before = self.root / "before.json"
        prompt = patch.object(retention, "_prompt", side_effect=self.phone.turn)
        self.prompt = prompt.start()
        self.addCleanup(prompt.stop)

    def command(self, *args):
        return cli(self.phone.adb, self.root, *args)

    def capture(self, phase="before", *extra, target=TARGET, partner=PARTNER, checks=None, prefix=""):
        opts = ("--conditions", "Offline document") if phase == "before" else (
            "--baseline", self.before, "--same-conditions")
        if checks is None:
            checks = ("--check-function", "notifications=works", "--check-function", "sync=works")
        return self.command("retention-record", self.choice, phase, self.root / f"{prefix}{phase}.json",
                            "--target", target, "--partner", partner, *opts, *checks, *extra)

    def change(self):
        args = (self.choice, PACKAGE, "--trial", self.before, *PROTECT, *CHECKS)
        plan = self.command("cleanup-plan", *args)
        return self.command("cleanup", *args, "--confirm", plan["plan_id"])["receipt"]

    def reject(self, call, *args, **kwargs):
        error = io.StringIO()
        with redirect_stderr(error), self.assertRaises(SystemExit) as result:
            call(*args, **kwargs)
        self.assertEqual(result.exception.code, 1, error.getvalue())
        return error.getvalue()

    def test_failed_required_function_stops_before_prompt_and_preserves_rollback(self):
        self.capture()
        receipt = self.change()
        self.prompt.reset_mock()
        message = self.reject(self.capture, "after", checks=("--check-function", "notifications=fails",
                                                          "--check-function", "sync=works"))
        self.assertIn("rollback", message)
        self.prompt.assert_not_called()
        self.assertFalse((self.root / "after.json").exists())
        self.assertEqual(self.phone.writes, ["disable-user"])
        self.assertEqual(self.command("cleanup-plan", self.choice)["active_receipt"], receipt)
        self.command("rollback", self.choice, receipt)
        result = self.command("rollback-check", self.choice, receipt)
        self.assertTrue(result["state_verified"])
        self.assertEqual(result["home_resolution"], "matches")
        self.assertEqual(self.phone.writes, ["disable-user", "default-state"])

    def test_one_cli_dispatches_all_android_levels_and_verifies_each_supported_recovery(self):
        # The transport is synthetic. Use the actual CLI, private journal and report reader.
        for api in range(1, 38):
            with self.subTest(api=api), TemporaryDirectory() as folder:
                self.root = Path(folder)
                self.phone = Phone()
                self.phone.api = str(api)
                self.prompt.reset_mock()
                self.prompt.side_effect = self.phone.turn
                self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]
                self.before = self.root / "before.json"
                if not 24 <= api <= 36:
                    self.assertIn("Cleanup requires" if api < 24 else "supports Android", self.reject(self.capture))
                    self.prompt.assert_not_called()
                    self.assertFalse(self.before.exists())
                    self.assertFalse(self.phone.writes)
                    continue
                baseline = self.capture()
                self.assertEqual(baseline["restarts"], 10)
                if api < 30:
                    self.assertEqual((baseline["unknown"], baseline["low_memory"]), (10, 0))
                    answer = self.command("guide", self.choice, "--symptom", "reload", *PROTECT, *CHECKS,
                                          "--trial", self.before)
                    self.assertEqual(answer["next_step"], "review_retention_cause")
                    self.assertIsNone(answer["recommendation"])
                    self.assertFalse(self.phone.writes)
                    continue
                cycles = []
                for number in (1, 2):
                    if number == 2:
                        self.before = self.root / "second-before.json"
                        baseline = self.capture(prefix="second-")
                    prefix = "second-" if number == 2 else ""
                    self.assertEqual((baseline["unknown"], baseline["low_memory"]), (0, 10))
                    receipt = self.change()
                    self.assertEqual(self.capture("after", prefix=prefix)["resident"], 20)
                    self.command("rollback", self.choice, receipt)
                    restored = self.command("rollback-check", self.choice, receipt)
                    self.assertTrue(restored["state_verified"])
                    self.assertEqual(restored["home_resolution"], "matches")
                    self.assertEqual(self.capture("restored", prefix=prefix)["low_memory"], 10)
                    cycles.extend(("--cycle", self.before, self.root / f"{prefix}after.json",
                                   self.root / f"{prefix}restored.json"))
                    report = self.command("retention-report", *cycles)
                    self.assertEqual(report["goal_met"], number == 2)
                    self.assertFalse(report["automatic_changes"] or report["speedup_measured"])
                    self.assertNotIn(receipt, str(report))
                self.assertEqual(self.phone.writes, ["disable-user", "default-state"] * 2)

    def test_modern_api_without_exit_history_preserves_unknown_causes(self):
        adb = self.phone.adb

        def limited(*args, **kwargs):
            if args[3:] == ("dumpsys", "activity", "exit-info", TARGET):
                return "Permission denied"
            return adb(*args, **kwargs)

        with patch.object(self.phone, "adb", limited):
            result = self.capture()
            self.assertEqual((result["restarts"], result["unknown"], result["low_memory"]), (10, 10, 0))
            guide = self.command("guide", self.choice, "--symptom", "reload", *PROTECT, *CHECKS,
                                 "--trial", self.before)
            self.assertEqual(guide["next_step"], "review_retention_cause")
            self.assertIsNone(guide["recommendation"])
        self.assertFalse(self.phone.writes)

    def test_round_trip_checks_the_journal_and_produces_a_private_report(self):
        baseline = self.capture()
        self.assertEqual(baseline["low_memory"], 10)
        self.assertIsNone(baseline["cpu_busy_percent_median"])
        self.assertIs(baseline["low_storage"], False)
        self.assertEqual(self.prompt.call_count, 41)
        self.assertFalse(self.phone.writes)
        original = self.before.read_text()
        for value in (TARGET, PARTNER, self.phone.serial, "Offline document", "private", "pid="):
            self.assertNotIn(value, original)
        self.reject(self.capture, "restored")
        receipt = self.change()
        self.reject(self.capture, "after", target=PARTNER, partner=TARGET)
        self.assertEqual(self.capture("after")["resident"], 20)
        self.command("rollback", self.choice, receipt)
        self.assertEqual(self.capture("restored")["restarts"], 10)
        self.assertEqual(self.phone.writes, ["disable-user", "default-state"])
        cycle = ["--cycle", self.before, self.root / "after.json", self.root / "restored.json"]
        result = self.command("retention-report", *cycle)
        self.assertFalse(result["goal_met"])
        self.assertTrue(result["cycles"][0]["goal_met"])
        self.assertNotIn(receipt, str(result))
        output = io.StringIO()
        with patch.object(sys, "argv", ["start.py", "retention-report", *map(str, cycle), "--format", "ru"]), \
                patch.object(start, "ensure_adb", side_effect=AssertionError), redirect_stdout(output):
            start.main()
        self.assertIn("10 → 0 → 10", output.getvalue())
        self.assertIn("20", output.getvalue())
        self.assertNotIn(TARGET, output.getvalue())

    def test_reject_stale_installation_wrong_scope_other_commands_and_intervening_cleanup(self):
        self.capture()
        args = (self.choice, PACKAGE, "--trial", self.before)
        self.reject(self.command, "cleanup-plan", *args, *CHECKS)
        self.reject(self.command, "cleanup-plan", *args, *PROTECT)
        self.reject(self.command, "tune-plan", self.choice, "window-animation", "--trial", self.before)
        self.reject(self.command, "guide", self.choice, "--symptom", "memory", "--trial", self.before, *PROTECT)
        self.reject(self.command, "guide", self.choice, "--symptom", "reload", "--trial", self.before,
                    "--history", self.root, *PROTECT)
        self.phone.changed = True
        self.reject(self.change)
        self.phone.changed = False
        receipt = self.change()
        self.reject(self.capture, "after", checks=("--check-function", "home=works"))
        self.command("rollback", self.choice, receipt)
        self.reject(self.change)
        self.assertEqual(self.phone.state, 0)

    def test_lost_task_or_unchecked_conditions_must_not_write_a_partial_file(self):
        def replace(package, number):
            self.phone.turn(package, number)
            if number == 12:
                self.phone.task = 7
        self.prompt.side_effect = replace
        self.reject(self.capture)
        self.assertFalse(self.before.exists())
        self.reject(self.capture, "before", "--same-conditions")
        self.reject(self.capture, partner=TARGET)
        self.assertFalse(self.before.exists())
        self.assertFalse(self.phone.writes)

    def test_guide_distinguishes_a_missing_memory_cause_from_a_confirmed_one(self):
        self.capture(checks=("--check-function", "home=works", "--check-function", "notifications=works",
                             "--check-function", "sync=works"))
        flags = ("guide", self.choice, "--symptom", "reload", *PROTECT, *CHECKS, "--keep-function", "home",
                 "--trial", self.before)
        row = trial.load_record(self.before)
        row["outcomes"][1] = "unknown"
        self.before.write_text(json.dumps(row))
        answer = self.command(*flags)
        self.assertEqual(answer["next_step"], "review_retention_cause")
        self.assertIsNone(answer["recommendation"])
        self.assertEqual(answer["retention_baseline"]["restarts"], 10)
        self.assertFalse(self.phone.writes)

    def test_first_reload_guide_supplies_every_check_for_the_same_baseline_and_recovery(self):
        from androbolic import resource_scan
        flags = ("guide", self.choice, "--symptom", "reload", *PROTECT, "--unused-package", PACKAGE)
        finding = dict(package=PACKAGE, reasons=["large_pss_under_pressure"], pss_kib=[215000, 210000],
                       pss_sources=["compact"]*2, cpu_percent=[20.0]*3, next_plan="cleanup-plan",
                       decision="confirm_unused_app")
        result = dict(status="review", api_level=32, resource_snapshots=[dict(total_kib=1048576)]*2,
                      target_observations=[], incomplete_memory_apps=0, findings=[finding],
                      system=dict(defer=[], system_trial=None, snapshots=[],
                                  patterns={"memory": "both", "low_storage": "neither"}))
        with patch.object(resource_scan, "scan", return_value=result):
            advice = self.command(*flags)
            functions = advice["keep_functions"]
            self.assertTrue({"home", "notifications", "sync"} <= set(functions))
            keep = [part for key in functions for part in ("--keep-function", key)]
            checks = [part for key in functions for part in ("--check-function", key + "=works")]
            self.capture(checks=checks)
            result["system"]["snapshots"] = [trial.load_record(self.before)["system_snapshot"]] * 2
            rechecked = self.command(*flags, *keep, "--trial", self.before)
        self.assertEqual(rechecked["next_step"], "review_fresh_plan")
        self.assertEqual(rechecked["keep_functions"], functions)
        self.assertEqual(rechecked["steps"], advice["measurement_routes"]["retention"][2:])
        self.assertNotIn("plan_id", str(rechecked))
        args = (self.choice, PACKAGE, "--trial", self.before, *PROTECT, *keep)
        plan = self.command("cleanup-plan", *args)
        receipt = self.command("cleanup", *args, "--confirm", plan["plan_id"])["receipt"]
        self.capture("after", checks=checks)
        self.command("rollback", self.choice, receipt)
        self.assertTrue(self.command("rollback-check", self.choice, receipt)["state_verified"])
        self.capture("restored", checks=checks)
        report = self.command("retention-report", "--cycle", self.before,
                              self.root / "after.json", self.root / "restored.json")
        self.assertTrue(report["functions_verified"])
        self.assertFalse(report["goal_met"])

    def test_reload_guide_requires_current_pressure_and_never_issues_approval(self):
        from androbolic import resource_scan
        self.capture(checks=("--check-function", "home=works", "--check-function", "notifications=works",
                             "--check-function", "sync=works"))
        flags = ("guide", self.choice, "--symptom", "reload", *PROTECT, *CHECKS, "--keep-function", "home",
                 "--unused-package", PACKAGE, "--trial", self.before)
        row = trial.load_record(self.before)
        snapshot = row["system_snapshot"]
        finding = dict(package=PACKAGE, reasons=["large_pss_under_pressure"], pss_kib=[215000, 210000],
                       pss_sources=["compact"]*2, cpu_percent=[20.0]*3, next_plan="cleanup-plan",
                       decision="confirm_unused_app")
        result = dict(status="review", api_level=32, resource_snapshots=[dict(total_kib=row["total_kib"])]*2,
                      target_observations=[], incomplete_memory_apps=0, findings=[finding],
                      system=dict(defer=[], system_trial=None, snapshots=[snapshot]*2,
                                  patterns={"memory": "both", "low_storage": "neither"}))
        with patch.object(resource_scan, "scan", return_value=result):
            answer = self.command(*flags)
            self.assertEqual(answer["next_step"], "review_fresh_plan")
            self.assertEqual(answer["recommendation"]["package"], PACKAGE)
            self.assertEqual(answer["steps"][-1], "retention-report")
            self.assertNotIn("plan_id", str(answer))
            result["system"]["snapshots"] = [{**snapshot, "external_power": not snapshot["external_power"]}]*2
            self.assertIsNone(self.command(*flags)["recommendation"])
        self.assertFalse(self.phone.writes)

    def test_lost_reply_cannot_be_measured_as_an_improvement_and_recovery_is_rechecked(self):
        self.capture()
        self.phone.disconnect = True
        self.reject(self.change)
        self.assertEqual(self.phone.state, 3)
        self.phone.disconnect = False
        self.phone.transport = "37"
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]
        pending = self.command("cleanup-plan", self.choice)
        self.assertEqual(pending["outcome"], "unverified")
        self.reject(self.capture, "after")
        self.assertFalse((self.root / "after.json").exists())
        receipt = pending["active_receipt"]
        self.reject(self.command, "rollback", self.choice, receipt)
        self.command("rollback", self.choice, receipt, "--confirm-uncertain")
        self.assertTrue(self.command("rollback-check", self.choice, receipt)["state_verified"])
        self.assertEqual(self.phone.writes, ["disable-user", "default-state"])
        self.assertEqual(self.phone.state, 0)
        self.assertNotIn("active_receipt", self.command("cleanup-plan", self.choice))

    def test_guide_stops_when_required_functions_were_not_observed(self):
        self.capture(checks=("--check-function", "home=unchecked", "--check-function", "notifications=unchecked",
                             "--check-function", "sync=unchecked"))
        with patch("androbolic.resource_scan.scan", side_effect=AssertionError):
            result = self.command("guide", self.choice, "--symptom", "reload", *PROTECT, *CHECKS, "--keep-function",
                                  "home", "--unused-package", PACKAGE, "--trial", self.before)
        self.assertEqual(result["next_step"], "check_required_functions")
        self.assertIsNone(result["recommendation"])
        self.assertFalse(self.phone.writes)

    def test_background_trial_can_be_rolled_back_even_if_it_does_not_release_ram(self):
        self.capture()
        args = (self.choice, PACKAGE, "--trial", self.before, *PROTECT, *CHECKS)
        plan = self.command("background-plan", *args)
        receipt = self.command("background", *args, "--confirm", plan["plan_id"])["receipt"]
        self.assertEqual(self.capture("after")["restarts"], 10)
        self.command("rollback", self.choice, receipt)
        self.assertTrue(self.command("rollback-check", self.choice, receipt)["state_verified"])
        self.assertEqual(self.capture("restored")["restarts"], 10)
        self.assertEqual(self.phone.appops_writes, ["ignore", "allow"])
        self.assertFalse(self.phone.writes)

    def test_unavailable_exits_still_count_restarts_without_attributing_a_cause(self):
        self.phone.api = "29"
        result = self.capture()
        self.assertEqual((result["restarts"], result["unknown"], result["low_memory"]), (10, 10, 0))

    def test_no_overwrite_on_interruption_and_no_measurement_after_boot_change(self):
        self.capture()
        self.prompt.reset_mock()
        self.reject(self.capture)
        self.prompt.assert_not_called()
        receipt = self.change()
        self.phone.boot = "12345678-1000-0000-0000-000000000001"
        self.reject(self.capture, "after")
        self.command("rollback", self.choice, receipt)
        self.assertEqual(self.phone.state, 0)
