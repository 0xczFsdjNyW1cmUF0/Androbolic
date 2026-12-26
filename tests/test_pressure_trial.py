import sys
import unittest
from pathlib import Path
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / ".github"), *sys.path]):
    import pressure_trial as lab


class PressureTests(unittest.TestCase):
    def test_strict_separation_and_recovery_in_both_rounds(self):
        slow = [180, 190, 200, 210, 220]
        fast = [70, 90, 100, 110, 125]
        series = [[slow, fast, slow], [slow, fast, slow]]
        result = lab.evaluate(series)
        self.assertTrue(result["repeatable"])
        self.assertEqual(result["gain_percent"], [50, 50])
        # Each of these failures belongs to the second cycle alone.
        for change, restored in (([70, 90, 100, 110, 180], slow),
                                 (fast, [230] * 5), (fast, [140] * 5)):
            self.assertFalse(lab.evaluate([series[0], [slow, change, restored]])["repeatable"])
        for bad in (series[:1], [series[0], [slow, fast[:-1], slow]],
                    [series[0], [slow, [0] + fast[1:], slow]]):
            with self.assertRaises(ValueError):
                lab.evaluate(bad)

    def test_require_complete_launch_in_the_right_app(self):
        good = "Status: ok\nLaunchState: COLD\nActivity: com.android.contacts/.People\nTotalTime: 501\n"
        self.assertEqual(lab.measurement(good, "com.android.contacts"), (501, ".People"))
        for bad in [good + "TotalTime: 500", good + "Warning: already running",
                    good.replace("contacts", "contacts.other"), good.replace("ok", "timeout"),
                    good.replace("501", "0"), good.replace("COLD", "HOT"), good + good]:
            with self.assertRaises(ValueError):
                lab.measurement(bad, "com.android.contacts")
        with self.assertRaises(ValueError):
            lab.measurement(good, "com.android.contacts", inside=True)

    def test_memory_requires_unique_consistent_readings(self):
        text = "MemTotal:  1024000 kB\nMemFree: 500 kB\nMemAvailable:  204800 kB\n"
        self.assertEqual(lab.memory(text), (1000, 200))
        for bad in (text * 2, text.replace("204800", "2048000"), text.replace("kB", "B"), ""):
            with self.assertRaises(ValueError):
                lab.memory(bad)

    def test_rollback_even_on_failed_measurement_and_no_replay_after_guest_change(self):
        for changed in (True, False):
            events = []
            def guard():
                if changed and events:
                    raise RuntimeError("guest changed")
            def cli(*args):
                events.append(args[0])
                return {"cleanup-plan": {"action": "disable-user", "plan_id": "p", "previous_state": "default"},
                        "cleanup": {"status": "disabled", "receipt": "r"},
                        "rollback": {"status": "restored", "restored_state": "default"}}[args[0]]
            with self.assertRaisesRegex(RuntimeError, "guest changed" if changed else "sample"):
                with lab.disabled(cli, "choice", guard):
                    raise RuntimeError("sample")
            self.assertEqual(events, ["cleanup-plan"] if changed else ["cleanup-plan", "cleanup", "rollback"])

    def test_wrong_rollback_never_passes(self):
        results = iter([{"action": "disable-user", "plan_id": "p", "previous_state": "default"},
                        {"status": "disabled", "receipt": "r"},
                        {"status": "restored", "restored_state": "enabled"}])
        with self.assertRaisesRegex(ValueError, "restor"):
            with lab.disabled(lambda *a: next(results), "choice", lambda: None):
                pass

    def test_require_the_same_live_competitor(self):
        token = "b" * 32
        a = lab.pulse("noise\n" + token + " 42 300 5000 2000", token, "42", 300)
        b = lab.pulse(token + " 42 300 8000 3500", token, "42", 300)
        self.assertEqual(lab.cpu_percent(a, b), 50)
        for pid, mb in [("43", 300), ("42", 256)]:
            with self.assertRaises(ValueError):
                lab.pulse(token + " 42 300 5000 2000", token, pid, mb)
        with self.assertRaises(ValueError):
            lab.cpu_percent(b, b)

    def test_no_low_memory_conclusion_from_allocations_alone(self):
        def row(mb, cpu):
            return {"available_mib": [mb] * 5, "cpu_percent": cpu}
        cycle = [row(210, 54), row(570, 0), row(214, 64)]
        self.assertTrue(lab.pressure_verified([cycle, cycle], 1000))
        for bad in (row(301, 60), row(215, 0)):
            self.assertFalse(lab.pressure_verified([cycle, [*cycle[:2], bad]], 1000))
        self.assertFalse(lab.pressure_verified([cycle, [cycle[0], row(239, 0), cycle[2]]], 1000))

    def test_unchanged_target_or_restarted_process_is_invalid(self):
        for ids, activities in [(("12", "13"), (".A", ".B")), (("12", "12"), (".A", ".A")),
                                (("12", "12"), (".A", ".C"))]:
            with self.assertRaises(ValueError):
                lab.verify_screens(ids, activities, (".A", ".B"))
        lab.verify_screens(("12", "12"), (".A", ".B"), (".A", ".B"))

    def test_exact_focused_screen(self):
        text = "mCurrentFocus=Window{f01 u0 com.android.settings/com.android.settings.Settings}"
        lab.focus(text, "com.android.settings", ".Settings")
        for bad in (text.replace(".Settings}", ".Other}"), text + "\n" + text,
                    text.replace("u0", "u1"), text.replace("settings/", "settings.other/")):
            with self.assertRaises(ValueError):
                lab.focus(bad, "com.android.settings", ".Settings")

    def test_lost_reply_only_recovers_verified_fixture(self):
        for package, status in [(lab.PACKAGE, "verified"), (lab.PACKAGE, "unverified"), ("other", "verified")]:
            calls = []
            def cli(*args):
                calls.append(args[0])
                if args[0] == "cleanup":
                    raise RuntimeError("lost")
                if args[0] == "rollback":
                    return {"status": "restored", "restored_state": "default"}
                if len(args) == 2:
                    return {"active_receipt": "r", "outcome": status, "package": package}
                return {"action": "disable-user", "plan_id": "p", "previous_state": "default"}
            with self.assertRaises(RuntimeError):
                with lab.disabled(cli, "choice", lambda: None):
                    self.fail()
            self.assertEqual("rollback" in calls, status == "verified" and package == lab.PACKAGE)

    def test_interrupted_worker_start_stops_the_fixture(self):
        trial = object.__new__(lab.Trial)
        events = []
        trial.guard = lambda: None
        trial.check_state = lambda disabled: None
        trial.read = lambda *a: events.append(a)
        trial.pid = lambda package: None
        def fail():
            raise ValueError("load not ready")
        trial.start_worker = fail
        with self.assertRaisesRegex(ValueError, "load not ready"):
            trial.cycle("choice", [])
        self.assertIn(("am", "force-stop", "--user", "0", lab.PACKAGE), events)

    def test_old_kernel_file_page_estimate_is_explicit_and_never_switches(self):
        text = ("MemTotal: 1024000 kB\nMemFree: 102400 kB\nActive(file): 61440 kB\n"
                "Inactive(file): 40960 kB\nCached: 409600 kB\nShmem: 307200 kB")
        self.assertEqual(lab.memory_source(text, 25), "free_plus_file_pages")
        self.assertEqual(lab.memory(text, "free_plus_file_pages"), (1000, 200))
        with self.assertRaises(ValueError):
            lab.memory(text)
        for t in (text + "\nMemAvailable: bad", text + "\nMemAvailable: 10000 kB",
                  text.replace("Active(file)", "Active"), text + "\nMemFree: 2 kB"):
            with self.assertRaises(ValueError):
                lab.memory(t, "free_plus_file_pages")
        with self.assertRaises(ValueError):
            lab.memory_source(text, 34)

    def test_resumed_screen_must_match_component_user_and_package(self):
        record = "topResumedActivity=ActivityRecord{abc u0 com.android.settings/.Settings t9}"
        lab.resumed(record, "com.android.settings", ".Settings")
        lab.resumed(record.replace("topResumedActivity=", "mResumedActivity: "), "com.android.settings", ".Settings")
        for text in (record + "\n" + record, record.replace("u0", "u1"), record.replace(".Settings ", ".Other "),
                     record[:-1], record + "\nDUMP TIMEOUT", "Permission Denial\n" + record, record + " corrupt"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                lab.resumed(text, "com.android.settings", ".Settings")

    def test_file_task_chooses_only_a_known_installed_handler(self):
        for pkg in ("com.google.android.documentsui", "com.android.documentsui"):
            tasks = lab.tasks_for("package:com.android.settings\npackage:" + pkg, 34)
            self.assertEqual(tasks["files"][0], pkg)
            self.assertIn(pkg + "/com.android.documentsui.files.FilesActivity", tasks["files"][1])
        self.assertNotIn("files", lab.tasks_for("package:com.android.documentsui.fake", 25))

    def test_trial_rejects_non_emulator_and_boot_change_before_a_write(self):
        from types import SimpleNamespace
        def read(*args):
            return SimpleNamespace(stdout=values[args])
        values = {("getprop", "ro.kernel.qemu"): "0", ("getprop", "ro.build.version.sdk"): "34",
                  ("am", "get-current-user"): "0", ("cat", "/proc/sys/kernel/random/boot_id"): "0" * 36}
        name = lab.AVD
        host = SimpleNamespace(PACKAGE=lab.PACKAGE, SERIAL="test", shell=read,
                               invoke=lambda *a: SimpleNamespace(stdout=name))
        with self.assertRaisesRegex(ValueError, "guest changed"):
            lab.Trial(host, 34, name)
        values[("getprop", "ro.kernel.qemu")] = "1"
        probe = object.__new__(lab.Trial)
        probe.host, probe.api, probe.boot = host, 34, "1" * 36
        with self.assertRaisesRegex(ValueError, "guest changed"):
            probe.guard()
        probe.boot = "0" * 36
        probe.guard()
        name = "other"
        with self.assertRaisesRegex(ValueError, "guest changed"):
            probe.guard()

    def test_cycle_replays_load_only_after_verified_recovery(self):
        probe = object.__new__(lab.Trial)
        events = []
        probe.pid = lambda package: None
        probe.read = lambda *a: events.append(a[1])
        probe.guard = lambda: None
        probe.check_state = lambda disabled: events.append("check")
        probe.start_worker = lambda: events.append("load")
        def cli(*args):
            events.append(args[0])
            return {"cleanup-plan": {"action": "disable-user", "plan_id": "p", "previous_state": "default"},
                    "cleanup": {"status": "disabled", "receipt": "r"},
                    "rollback": {"status": "restored", "restored_state": "default"}}[args[0]]
        probe.host = type("Host", (), {"cli": staticmethod(cli)})()
        def measure(tasks, phase, loaded):
            events.append((phase, loaded))
            return phase
        probe.phase = measure
        self.assertEqual(probe.cycle("test", ["files"]), ("before", "disabled", "restored"))
        self.assertEqual(events, ["load", ("before", True), "cleanup-plan", "cleanup", ("disabled", False),
                                  "rollback", "check", "load", ("restored", True), "force-stop", "check"])

    def test_wait_for_asynchronous_exit_without_relaunching_or_discarding_samples(self):
        trial = object.__new__(lab.Trial)
        with patch.object(lab.time, "sleep"):
            from unittest.mock import Mock
            trial.pid = Mock(side_effect=["84", "84", None])
            trial.await_exit("com.android.settings")
            self.assertEqual(trial.pid.call_count, 3)
            trial.pid = Mock(return_value="84")
            with self.assertRaisesRegex(ValueError, "still running"):
                trial.await_exit("com.android.settings")
            self.assertGreater(trial.pid.call_count, 1)

    def test_nougat_requires_forced_start_and_a_new_process(self):
        def read(*args):
            if args[:2] == ("am", "start"):
                launches.append(args)
                return ("Status: ok\nActivity: com.android.settings/" +
                        (".Settings" if len(launches) == 1 else ".Display") + "\nTotalTime: 250")
            if args[:2] == ("dumpsys", "window"):
                return "mCurrentFocus=Window{f01 u0 com.android.settings/" + (
                    ".Settings}" if len(launches) == 1 else ".Display}")
            self.fail("unexpected call")
        probe = object.__new__(lab.Trial)
        probe.api, probe.screens = 25, {}
        probe.tasks = lab.tasks_for("package:com.android.settings", 25)
        probe.read = read
        with patch.object(lab.time, "sleep"):
            for pid in ("42", "43"):
                launches = []
                values = iter(("42", pid, pid))
                probe.pid = lambda pkg: next(values)
                if pid == "42":
                    with self.assertRaisesRegex(ValueError, "old process"):
                        probe.sample("settings")
                else:
                    self.assertEqual(probe.sample("settings"), [250, 250])
                    self.assertIn("-S", launches[0])
                    self.assertIn("com.android.settings/.Settings", launches[0])
                    self.assertNotIn("-S", launches[1])

    def test_accepted_trial_has_actual_resource_snapshots_for_every_phase(self):
        readings = {phase: dict(total_kib=1024000, available_kib=301234)
                    for phase in ("before", "after", "restored")}
        lab.verify_snapshots(readings, 1000, "mem_available")
        readings["restored"]["available_kib"] = None
        with self.assertRaises(ValueError):
            lab.verify_snapshots(readings, 1000, "mem_available")
        lab.verify_snapshots(readings, 1000, "free_plus_file_pages")
        readings["restored"]["total_kib"] = None
        with self.assertRaises(ValueError):
            lab.verify_snapshots(readings, 1000, "free_plus_file_pages")

    def test_suggestion_cannot_authorize_changes_outside_the_fixture(self):
        for result in ({"findings": []}, {"live_writes": True, "findings": []},
                       {"live_writes": False, "findings": [{"package": "other", "next_plan": "cleanup-plan"}]},
                       {"live_writes": False, "findings": [{"package": lab.PACKAGE, "next_plan": None}]}):
            with self.assertRaises(ValueError):
                lab.verify_suggestion(result)
        row = dict(package=lab.PACKAGE, next_plan="cleanup-plan", reasons=["sustained_cpu"],
                   cpu_percent=[35, 40, 43])
        self.assertEqual(lab.verify_suggestion({"live_writes": False, "findings": [row]}), row)
        row["cpu_percent"][1] = 2
        with self.assertRaises(ValueError):
            lab.verify_suggestion({"live_writes": False, "findings": [row]})

    def test_preflight_excludes_a_task_that_fails_on_consecutive_launch(self):
        probe = object.__new__(lab.Trial)
        probe.guard = lambda: None
        probe.tasks = dict.fromkeys(["settings", "files"])
        events = []
        def sample(task):
            if task == "settings" and task in events:
                raise ValueError("old process")
            events.append(task)
        probe.sample = sample
        with patch("builtins.print"):
            self.assertEqual(probe.preflight(), ["files"])
        self.assertEqual(events, ["settings", "files", "files"])

    def test_worker_readiness_uses_heartbeat_not_a_finished_activity_draw(self):
        probe = object.__new__(lab.Trial)
        probe.guard = lambda: None
        probe.mb = 500
        calls = []
        def read(*args):
            calls.append(args)
            if args[0] == "am":
                return "Starting"
            return probe.token + " 42 500 1000 500"
        probe.read = read
        pids = iter([None, "42"])
        probe.pid = lambda pkg: next(pids)
        with patch.object(lab.time, "sleep"):
            probe.start_worker()
        self.assertNotIn("-W", calls[0])
        self.assertIn(lab.PACKAGE + "/.Pressure", calls[0])
        self.assertEqual(probe.worker, "42")
        self.assertEqual(calls[-1][0], "logcat")
