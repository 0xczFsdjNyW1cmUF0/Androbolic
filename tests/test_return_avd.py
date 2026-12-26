"""Only virtual hosts. A restart is not a return until the original task is observed again."""
from contextlib import redirect_stdout
from copy import deepcopy
import io
import os
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / ".github"), *sys.path]):
    import pressure_trial as lab
    import return_trial as rt


FILES = "com.android.documentsui"
SETTINGS = "com.android.settings"
FILE_APP = "com.android.documentsui.files.FilesActivity"
PARTNER = (SETTINGS, ".Display", ("99", "2e", "30"))
PREVIOUS = ("88", "1f", "32")
SAVED = f"* Hist  #0: ActivityRecord{{1f u0 {FILES}/.files.FilesActivity t32}}"
ACTIVE = f"topResumedActivity=ActivityRecord{{2e u0 {SETTINGS}/.Display t30}}"


class ReturnAvdTests(unittest.TestCase):
    def setUp(self):
        time = patch.object(lab.time, "sleep")
        time.start()
        self.addCleanup(time.stop)
        self.guest = guest = object.__new__(rt.ReturnTrial)
        guest.api = 34
        guest.tasks = lab.tasks_for("package:" + FILES, 34)
        guest.guard = lambda: None
        self.commands = []
        self.before = self.after = ACTIVE + "\n" + SAVED
        self.process, self.removed = PREVIOUS[0], None

        def read(*args):
            if args == ("dumpsys", "activity", "activities"):
                return self.after if self.commands else self.before
            self.commands.append(args)
            self.process = self.removed
            return ""

        guest.read = read
        guest.pid = lambda name: self.process if name == FILES else "99"

    def test_two_apps_keep_their_own_tasks_through_both_guest_protocols(self):
        for api in (25, 34):
            guest = self.guest
            guest.api, guest.screens = api, {}
            guest.tasks = lab.tasks_for("package:" + FILES, api)
            component = ".FilesActivity" if api == 25 else ".files.FilesActivity"
            active = "home"
            ids, removed = {}, []
            guest.pid = ids.get
            guest.available = lambda: 160

            def read(*args):
                nonlocal active
                if args[:2] == ("am", "kill"):
                    self.assertEqual(active, SETTINGS + "/.Display")
                    self.assertEqual(args[2:], ("--user", "0", FILES))
                    removed.append(ids.pop(FILES))
                    return ""
                if args[:2] == ("am", "start"):
                    if api == 25 and "-S" in args:
                        self.assertEqual(args[2:5], ("--user", "0", "-S"))
                    else:
                        self.assertEqual(args[2:5], ("-W", "--user", "0"))
                    settings = "-n" in args and args[-1] == SETTINGS + "/.Settings"
                    package = SETTINGS if settings or args[-1] == SETTINGS else FILES
                    seed = "-S" in args
                    switch = "--activity-reorder-to-front" in args
                    self.assertEqual("--activity-single-top" in args, api == 25 and package == FILES and switch)
                    if seed or switch:
                        self.assertFalse(seed and switch)
                        screen = ".Settings" if settings else component
                    else:
                        self.assertIn("DISPLAY_SETTINGS" if package == SETTINGS else "OPEN_DOCUMENT", " ".join(args))
                        screen = ".Display" if package == SETTINGS else ".Picker"
                    active = package + "/" + screen
                    if seed:
                        ids[package] = str(int(ids.get(package, "100" if settings else "200"))+1)
                        if api == 25:
                            return f"Stopping: {package}\nStarting: Intent {{ cmp={active} }}"
                    state = ("WARM" if seed and settings or not (seed or switch) else
                             "COLD" if seed or package not in ids else "HOT")
                    if package not in ids:
                        self.assertTrue(switch and removed)
                        ids[package] = str(int(removed[-1])+1)
                    status = f"LaunchState: {state}\n" if api == 34 else ""
                    return f"Status: ok\n{status}Activity: {active}\nTotalTime: 123\nWaitTime: 154\nComplete"
                if args == ("dumpsys", "activity", "activities"):
                    saved = SAVED.replace(".files.FilesActivity", component)
                    if api == 25:
                        saved = saved.replace("Hist  #", "Hist #")
                    record = "1f u0 " + active + " t32" if active.startswith(FILES) else "2e u0 " + active + " t30"
                    label = "mResumedActivity: " if api == 25 else "topResumedActivity="
                    return label + "ActivityRecord{" + record + "}\n" + saved
                self.assertEqual(args[:2], ("dumpsys", "window"))
                return "mCurrentFocus=Window{f1 u0 " + active + "}"

            guest.read = read
            guest.host = SimpleNamespace(shell=lambda *args: SimpleNamespace(
                stdout=read(*args), stderr="", returncode=0))
            for forced in (False, True):
                pair = guest.visit(forced)
                self.assertEqual((pair["return_ms"], pair["work_ms"], pair["settings_ms"], pair["display_ms"]),
                                 (154, 123, 154, 123))
            self.assertEqual(len(removed), 1)
            self.assertNotEqual(ids[FILES], removed[0])

    def test_nougat_seed_waits_for_the_window_once_without_a_startup_timing(self):
        guest = self.guest
        guest.api, guest.tasks = 25, lab.tasks_for("package:" + FILES, 25)
        seed = f"Stopping: {FILES}\nStarting: Intent {{ act=android.intent.action.MAIN cmp={FILES}/.FilesActivity }}"
        commands = []
        visible = f"mResumedActivity: ActivityRecord{{1f u0 {FILES}/.FilesActivity t32}}"
        window = f"mCurrentFocus=Window{{f1 u0 {FILES}/.FilesActivity}}"

        def start(*args):
            commands.append(args)
            return SimpleNamespace(stdout=seed, stderr="", returncode=0)

        guest.host = SimpleNamespace(shell=start)
        with patch.object(guest, "pid", side_effect=["44", "88"]), patch.object(
                guest, "read", side_effect=[""]*6 + [visible, "", visible, window]):
            self.assertEqual(lab.Trial._switch(guest, "files", True, setup=True), (PREVIOUS, None))
        self.assertEqual(commands, [("am", "start", "--user", "0", "-S", *guest.tasks["files"][1])])
        for bad in (seed.replace("Stopping:", "Unknown:"), seed + "\nError: not started",
                    seed.replace(".FilesActivity", ".Other"), seed + "\n" + seed):
            with patch.object(guest.host, "shell", return_value=SimpleNamespace(
                    stdout=bad, stderr="", returncode=0)), patch.object(
                        guest, "visible", return_value=("77", "cc", "123")) as check, self.assertRaises(ValueError):
                lab.Trial._switch(guest, "files", True, setup=True)
            check.assert_not_called()
        with patch.object(guest, "visible", return_value=PREVIOUS), self.assertRaisesRegex(ValueError, "old process"):
            lab.Trial._switch(guest, "files", True, setup=True)
        with patch.object(guest, "read", return_value=""), self.assertRaises(ValueError):
            lab.Trial._switch(guest, "files", True, setup=True)
        self.assertEqual(len(commands), 3)  # Only poll the foreground. Never retry a launch.

    def test_return_errors_identify_the_changed_part_without_revealing_ids(self):
        for removed, current, expected in (
                (False, ("77", "1f", "32"), "process"),
                (True, PREVIOUS, "process"),
                (True, ("77", "09", "32"), "activity"),
                (False, ("88", "1f", "07"), "task"),
                (False, ("77", "09", "07"), "process,activity,task")):
            with self.assertRaises(ValueError) as err:
                rt.returned(PREVIOUS, current, removed)
            self.assertEqual(str(err.exception), "return mismatch: " + expected)

    def test_nougat_return_pilot_samples_after_protected_inspection(self):
        guest = self.guest
        guest.api = 25
        guest.host = SimpleNamespace(package_state=lambda: 0)
        guest.check_state, guest.pid = lambda off: None, lambda name: None
        guest.ready_tasks = lambda: ["files", "settings"]
        checks = []
        guest.scan = lambda choice, mode, *args: checks.append((mode, args))

        def calibration(target, *, mixed, check_loaded):
            self.assertIs(target, guest)
            self.assertTrue(mixed)
            check_loaded()
            raise ValueError("pilot complete")

        with patch.object(rt.rc, "calibrate", side_effect=calibration), self.assertRaisesRegex(
                ValueError, "pilot complete"):
            guest.run("choice", Path("unused"))
        self.assertEqual(checks, [("idle", ()), ("required", ("--keep-package", lab.PACKAGE))])

    def test_missing_nougat_work_time_still_stops_the_trial(self):
        guest = self.guest
        guest.api, guest.tasks = 25, lab.tasks_for("package:" + FILES, 25)
        guest.read = lambda *args: f"Status: ok\nActivity: {FILES}/.Picker\nWaitTime: 306\nComplete"
        with self.assertRaisesRegex(ValueError, "TotalTime"):
            guest.first_action("files", PREVIOUS)
        with self.assertRaisesRegex(ValueError, "TotalTime"):
            lab.Trial._switch(guest, "files", True)

    def test_nougat_waits_for_stable_home_before_preflight_and_never_relaunches_a_visit(self):
        guest = self.guest
        guest.api, guest.home = 25, "com.example.home/.Launcher"
        calls = []
        window = "mCurrentFocus=Window{f1 u0 com.example.home/.Launcher}"
        views = iter((window, "mCurrentFocus=null", window, window))

        def read(*args):
            calls.append(args)
            if args[:2] == ("dumpsys", "window"):
                self.assertEqual(args, ("dumpsys", "window", "windows"))
                return next(views)
            self.assertIn(args, [("input", "keyevent", key) for key in ("224", "3")])

        def visit(removed):
            self.assertEqual(sum(call[0] == "dumpsys" for call in calls), 4)
            calls.append(("visit", removed))
            if removed:
                raise ValueError("unverified return")

        guest.read, guest.visit = read, visit
        with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "unverified return"):
            guest.ready_tasks()
        self.assertEqual([x for x in calls if x[0] == "visit"], [("visit", False), ("visit", True)])
        guest.read = lambda *args: "mCurrentFocus=null"
        with patch.object(guest, "visit") as attempted, redirect_stdout(io.StringIO()), self.assertRaisesRegex(
                ValueError, "no stable foreground Home"):
            guest.ready_tasks()
        attempted.assert_not_called()

    def test_nougat_untimed_setup_confirms_focus_from_live_windows(self):
        guest = self.guest
        guest.api = 25
        active = f"mResumedActivity: ActivityRecord{{1f u0 {FILES}/.FilesActivity t32}}"
        window = f"mCurrentFocus=Window{{f1 u0 {FILES}/.FilesActivity}}"

        def read(*args):
            if args == ("dumpsys", "activity", "activities"):
                return active
            if args == ("dumpsys", "window", "windows"):
                return window
            return ""

        guest.read = read
        self.assertEqual(guest.visible(FILES, ".FilesActivity", preparing=True), PREVIOUS)
        for window in ("mCurrentFocus=null", "mCurrentFocus=Window{f1 u0 com.other/.Other}",
                       "mCurrentFocus=Window{f1 u0 Application Not Responding}", "DUMP TIMEOUT"):
            with self.assertRaises(ValueError):
                guest.visible(FILES, ".FilesActivity", preparing=True)

    def test_api34_preflight_never_repeats_a_failed_background_removal(self):
        guest = self.guest
        guest.host = SimpleNamespace(package_state=lambda: 0)
        guest.pid, guest.check_state = lambda name: None, lambda disabled: None
        attempts = []

        def visit(removed):
            attempts.append(removed)
            if removed:
                raise ValueError("background task lost")

        guest.visit = visit
        with patch.object(rt.rc, "ready_home"), redirect_stdout(io.StringIO()), self.assertRaisesRegex(
                ValueError, "background task lost"):
            guest.run("choice", Path("unused"))
        self.assertEqual(attempts, [False, True])

    def test_historical_only_mention_cannot_prove_files_is_in_the_background_stack(self):
        self.before = ACTIVE + "\nmLastPausedActivity: " + SAVED.partition(": ")[2]
        with self.assertRaises(ValueError):
            self.guest.prepare_return(PREVIOUS, PARTNER, removed=True)
        self.assertEqual(self.commands, [])

    def test_return_runner_must_be_explicit_and_guarded_again_before_process_removal(self):
        with patch.dict(os.environ, {"RETURN_TRIAL": "no"}), self.assertRaises(ValueError):
            rt.ReturnTrial.guard(self.guest)
        with patch.object(self.guest, "guard", side_effect=ValueError("drift")), self.assertRaises(ValueError):
            self.guest.prepare_return(PREVIOUS, PARTNER, removed=True)
        self.assertEqual(self.commands, [])

    def test_background_task_ownership_and_live_partner_checked_before_kill(self):
        for text in (SAVED, ACTIVE, self.before.replace(" u0 ", " u1 "), self.before.replace("t32", "t99"),
                     self.before.replace("1f u0", "12 u0"), self.before.replace(".Display", ".Other"),
                     self.before + "\n" + ACTIVE, "DUMP TIMEOUT\n" + self.before,
                     self.before + "\n" + SAVED.replace("1f u0", "ff u0")):
            self.before = text
            with self.assertRaises(ValueError):
                self.guest.prepare_return(PREVIOUS, PARTNER, removed=True)
        self.before = ACTIVE + "\n" + SAVED
        for pid in (None, "9"):
            self.process = pid
            with self.assertRaises(ValueError):
                self.guest.prepare_return(PREVIOUS, PARTNER, removed=True)
        self.assertEqual(self.commands, [])

    def test_only_the_fixed_background_package_can_be_removed(self):
        self.guest.prepare_return(PREVIOUS, PARTNER, removed=False)
        self.assertEqual(self.commands, [])
        self.guest.prepare_return(PREVIOUS, PARTNER, removed=True)
        self.assertEqual(self.commands, [("am", "kill", "--user", "0", FILES)])

    def test_no_retry_or_force_stop_when_kill_is_ineffective_or_task_vanishes(self):
        for self.after, self.removed in ((ACTIVE, None), (self.before, "88"), (self.before, "91")):
            self.commands.clear()
            self.process = "88"
            with self.assertRaises(ValueError):
                self.guest.prepare_return(PREVIOUS, PARTNER, removed=True)
            self.assertEqual(self.commands, [("am", "kill", "--user", "0", FILES)])

    def test_new_and_resident_returns_require_the_original_activity_record_and_task(self):
        for removed, pid in ((True, "98"), (False, "88")):
            rt.returned(PREVIOUS, (pid, *PREVIOUS[1:]), removed)
            for identity in (("98" if pid == "88" else "88", "1f", "32"),
                             (pid, "f", "32"), (pid, "1f", "99"), (None, "1f", "32")):
                with self.assertRaises(ValueError):
                    rt.returned(PREVIOUS, identity, removed)

    def test_recreated_wait_rejects_hot_or_incomplete_timing_and_never_weakens_hot_only_measurements(self):
        data = f"Status: ok\nLaunchState: COLD\nActivity: {FILES}/.files.FilesActivity\nWaitTime: 450\nComplete"
        for state in ("COLD", "UNKNOWN (0)", None):
            text = data.replace("LaunchState: COLD\n", f"LaunchState: {state}\n" if state else "")
            self.assertEqual(lab.switch_wait(text, FILES, FILE_APP, recreated=True), 450)
        with self.assertRaises(ValueError):
            lab.switch_wait(data, FILES, FILE_APP)
        for text in (data.replace("COLD", "HOT"), data.replace("ok", "timeout"),
                     data.replace("450", "0"), data.replace("450", "450\nWaitTime: 5"),
                     data.replace("Complete", ""), data.replace("FilesActivity", "Other")):
            with self.assertRaises(ValueError):
                lab.switch_wait(text, FILES, FILE_APP, recreated=True)

    def test_keep_every_sample_including_slowest_and_counterbalance_the_order(self):
        guest = self.guest
        guest.api, guest.check_state = 25, lambda off: None
        pulses = iter(((20, 7, 1, 1, 1, 1), (1020, 707, 2, 2, 2, 2)))
        guest.heartbeat = lambda: next(pulses)
        visits = []

        def observe(removed):
            visits.append(removed)
            return dict(return_ms=1200 if len(visits) == 11 else len(visits), work_ms=150,
                        settings_ms=180, display_ms=230, available_mib=165, settings_available_mib=165)

        guest.visit = observe
        with patch.object(rt.rc, "ready_home") as ready, redirect_stdout(io.StringIO()):
            groups = guest.measure(["files"], "before")
        ready.assert_called_once_with(guest)
        self.assertEqual(visits, [False, True, True, False]*3)
        self.assertEqual(groups["resident"]["return_ms"], [4, 5, 8, 9, 12])
        self.assertEqual(groups["reloaded"]["return_ms"], [3, 6, 7, 10, 1200])
        self.assertEqual(groups["resident"]["cpu_percent"], 70.0)

    def test_strict_verdict_needs_four_separate_tracks_and_both_resource_windows(self):
        def row(n, loaded):
            def values(offset):
                return [(500 if loaded else 200) + offset]*4 + [n + offset + (500 if loaded else 200)]
            return {key: dict(return_ms=values(i), work_ms=values(i+10), settings_ms=values(i+20),
                              display_ms=values(i+30), available_mib=[150 if loaded else 600]*5,
                              settings_available_mib=[151 if loaded else 610]*5, cpu_percent=80 if loaded else 0)
                    for i, key in enumerate(("resident", "reloaded"))}
        cycles = [[row(n, True), row(n, False), row(n, True)] for n in (1, 2)]
        result = rt.assess(cycles, 1000)
        self.assertTrue(result["files_target_20"] and result["settings_target_20"])
        self.assertFalse(result["hardware_qualified"] or result["natural_eviction_verified"])
        for field in ("return_ms", "work_ms", "available_mib", "settings_ms", "display_ms", "settings_available_mib"):
            for name in ("resident", "reloaded"):
                changed = deepcopy(cycles)
                changed[1][1][name][field] = [190 if "available" in field else 900]*5
                review = rt.assess(changed, 1000)
                self.assertFalse(review["settings_target_20" if field.startswith(("settings", "display"))
                                        else "files_target_20"])
        across_apps = deepcopy(cycles)
        for phase in across_apps[0]:
            phase["resident"]["settings_ms"] = phase["reloaded"]["work_ms"]
        duplicate = rt.assess(across_apps, 1000)
        self.assertFalse(duplicate["files_target_20"] or duplicate["settings_target_20"])
        for phase in cycles[1]:
            phase["resident"]["work_ms"] = phase["reloaded"]["return_ms"]
        self.assertFalse(rt.assess(cycles, 1000)["files_target_20"])
