"""The emulator-only switching metric requires the same processes and foreground tasks."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / ".github"), *sys.path]):
    import pressure_trial as lab


class SwitchTests(unittest.TestCase):
    def test_wait_not_total_time_and_reject_cold_or_ambiguous_outputs(self):
        target = "com.android.settings"
        name = ".Settings"
        valid = ("Status: ok\nLaunchState: HOT\nActivity: com.android.settings/.homepage.SettingsHomepageActivity"
                 "\nTotalTime: 71\nWaitTime: 96\nComplete")
        self.assertEqual(lab.switch_wait(valid, target, name), 96)
        old = ("Warning: Activity not started, its current task has been brought to the front\n"
               "Status: ok\nWaitTime: 16\nComplete")
        self.assertEqual(lab.switch_wait(old, target, name), 16)
        for output in (valid.replace("HOT", "COLD"), valid.replace("HOT", "WARM"),
                       valid.replace("Status: ok", "Status: timeout"), valid.replace("96", "600001"),
                       valid.replace("96", "0"), valid.replace("homepage.", "other."), "Error: \n"+valid,
                       valid + "\nActivity: other/pkg", valid + "\nWaitTime: 95", valid.replace("Complete", ""),
                       "Warning: Activity not started, intent has been delivered to currently running top-most instance.\n" + valid):
            with self.subTest(output=output), self.assertRaises(ValueError):
                lab.switch_wait(output, target, name)

    def test_resumed_task_number_is_checked_even_if_window_looks_correct(self):
        activity = "ActivityRecord{ace123 u0 com.android.settings/.Settings t13}"
        for tag in ("topResumedActivity=", "mResumedActivity: ", "mFocusedActivity: "):
            self.assertEqual(lab.resumed(tag + activity, "com.android.settings", ".Settings"), "13")
        for extra in ("", "mResumedActivity: " + activity, "mResumedActivity: " + activity.replace("u0", "u1")):
            prefix = "mResumedActivity: " + activity + "\n" if extra else ""
            with self.assertRaises(ValueError):
                lab.resumed(prefix + extra, "com.android.settings", ".Settings")

    def test_explicit_null_or_duplicate_resumed_record_cannot_use_another_focus_hint(self):
        activity = "ActivityRecord{ace123 u0 com.android.settings/.Settings t13}"
        for dump in ("mResumedActivity: null\nmFocusedActivity: " + activity,
                     "mResumedActivity: \nmFocusedActivity: " + activity,
                     "topResumedActivity=null\ntopResumedActivity=" + activity,
                     "topResumedActivity=null\nmResumedActivity: " + activity):
            with self.subTest(dump=dump), self.assertRaises(ValueError):
                lab.resumed(dump, "com.android.settings", ".Settings", identity=True)

    def simulated(self, api=34, fault=""):
        guest = object.__new__(lab.Trial)
        guest.api = api
        guest.tasks = lab.tasks_for("package:com.android.documentsui", api)
        guest.screens = {}
        guest.switches = []
        guest.guard = lambda: None
        guest.check_state = lambda disabled: self.assertTrue(disabled)
        guest.available = lambda: 1060
        guest.calls = []
        guest.ids = {"com.android.settings": "45", "com.android.documentsui": "68"}
        guest.pid = lambda name: None if name == lab.PACKAGE else guest.ids[name]
        guest.current = None

        def read(*cmd):
            if cmd[:2] == ("am", "start"):
                self.assertEqual(cmd[2:5], ("-W", "--user", "0"))
                component = cmd[cmd.index("-n")+1]
                package = component.split("/")[0]
                self.assertNotEqual(guest.current, component)
                guest.current = component
                seed = "-S" in cmd
                self.assertEqual(seed, len(guest.calls) < 2)
                if seed:
                    guest.ids[package] += "2"
                else:
                    self.assertIn("--activity-reorder-to-front", cmd)
                guest.calls.append(cmd)
                if len(guest.calls) == 8 and fault == "pid":
                    guest.ids[package] += "8"
                state = "COLD" if seed else "HOT"
                return (f"Status: ok\nLaunchState: {state}\nActivity: {component}\n"
                        f"TotalTime: 138\nWaitTime: {len(guest.calls)+30}\nComplete")
            if cmd == ("dumpsys", "activity", "activities"):
                number = 4 if "settings" in guest.current else 5
                if len(guest.calls) == 8 and fault == "task":
                    number += 1
                token = "fd" if "settings" in guest.current else "ae"
                return "mResumedActivity: ActivityRecord{" + token + " u0 " + guest.current + " t" + str(number) + "}"
            if cmd[:2] == ("dumpsys", "window"):
                self.assertEqual(cmd[2:], ("displays",) if api == 34 else ())
                if fault == "window" and len(guest.calls) == 8:
                    return "mCurrentFocus=Window{f2 u0 another.app/.Activity}"
                return "mCurrentFocus=Window{ae u0 " + guest.current + "}"
            self.fail(cmd)

        guest.read = read
        return guest

    @patch.object(lab.time, "sleep", return_value=None)
    def test_two_seeds_one_warmup_and_five_returns_to_each_existing_task(self, wait):
        for api in (25, 34):
            guest = self.simulated(api)
            with redirect_stdout(io.StringIO()):
                guest.switch_phase("disabled", False)
            self.assertEqual(len(guest.calls), 14)
            name, rows = guest.switches[0]
            self.assertEqual(name, "disabled")
            self.assertEqual(rows["settings"]["switch_ms"], [35, 37, 39, 41, 43])
            self.assertEqual(rows["files"]["switch_ms"], [36, 38, 40, 42, 44])

    @patch.object(lab.time, "sleep", return_value=None)
    def test_incomplete_measurement_cannot_be_retried_or_silently_removed(self, wait):
        for fault in ("task", "pid", "window"):
            guest = self.simulated(fault=fault)
            with redirect_stdout(io.StringIO()):
                guest.switch_phase("disabled", False)
            self.assertEqual(len(guest.calls), 8)
            self.assertEqual(guest.switches, [("disabled", None)])
            with self.assertRaises(ValueError):
                guest.switch_results()

    def test_targets_use_both_cycles_worst_sample_and_uncertainty(self):
        cycle = [[1000]*5, [730]*5, [1000]*5]
        for late, expect15, expect20 in ((730, True, True), (810, True, False), (840, False, False)):
            changed = [cycle[0], [730]*4 + [late], cycle[2]]
            result = lab.timing_targets([cycle, changed])
            self.assertEqual(result["target_15_percent"], expect15)
            self.assertEqual(result["target_20_percent"], expect20)
        result = lab.timing_targets([cycle, [cycle[0], cycle[1], [1900]*5]])
        self.assertFalse(result["target_15_percent"])
        self.assertFalse(result["target_20_percent"])
        with self.assertRaises(ValueError):
            lab.timing_targets([cycle])
