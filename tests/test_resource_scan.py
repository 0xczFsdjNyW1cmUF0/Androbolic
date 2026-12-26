import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from androbolic import resource_scan as scan
from androbolic.adb_tools import CheckupError, TransportError
from test_background_cli import BackgroundAndroid
from test_cleanup import PACKAGE, cli


def frame(index, ticks, *, start=700, uid=10234, pid=8473):
    return (f"clock {10 + index * 2}.00 100\ncores 1\n"
            f"proc {uid} {pid} {start} {ticks} 0\nend")


class ScanAndroid(BackgroundAndroid):
    def __init__(self):
        super().__init__()
        self.frames = [frame(i, 50 * i) for i in range(4)]
        self.pos = 0
        self.pss = 155000
        self.available = 350000
        self.foreground = ["com.android.settings"] * 12
        self.shared = False
        self.bad_mode = False

    def adb(self, *args, transport_id=None, executable=None):
        cmd = args[3:]
        if cmd[:2] == ("sh", "-c") and cmd[3] == "androbolic-resources":
            item = self.frames[self.pos]
            self.pos += 1
            if isinstance(item, Exception):
                raise item
            return item
        if cmd == ("dumpsys", "window"):
            package = self.foreground.pop(0)
            return "mCurrentFocus=Window{f01 u0 " + package + "/.Main}" + getattr(self, "extra_window", "")
        if cmd == ("dumpsys", "activity", "activities"):
            return "mResumedActivity: ActivityRecord{f02 u0 " + getattr(self, "resumed", "com.android.settings") + "/.Main t9}"
        if cmd == ("dumpsys", "meminfo", "-c"):
            rows = f"proc,vis,{PACKAGE},8473,{self.pss},N/A,e\n" * (2 if int(self.api) >= 34 else 1)
            return "version,1\n" + rows + "ram,1000000,500000,500000"
        if cmd == ("cat", "/proc/meminfo"):
            return f"MemTotal: 1000000 kB\nMemAvailable: {self.available} kB\n"
        if cmd == ("dumpsys", "package", "--checkin"):
            return f"pkg,android,1000,1,1,1,?\npkg,{PACKAGE},10234,1,1,1,?"
        if cmd == ("pm", "list", "packages", "--user", "0", "-U") and self.shared:
            return f"package:android uid:1000\npackage:{PACKAGE} uid:10234\npackage:org.shared uid:10234"
        if cmd[:3] == ("cmd", "appops", "get") and self.bad_mode:
            return "No operations.\nDefault mode: allow"
        return super().adb(*args, transport_id=transport_id, executable=executable)


class ScanTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.device = ScanAndroid()
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]
        timer = patch.object(scan.time, "sleep")
        timer.start()
        self.addCleanup(timer.stop)

    def command(self, *args):
        return cli(self.device.adb, self.folder, *args)

    def run_scan(self, *args):
        return self.command("resource-scan", self.choice, *args)

    def test_sustained_cpu_prefers_verified_background_option_without_issuing_approval(self):
        old = self.command("cleanup-plan", self.choice, PACKAGE)
        result = self.run_scan("--keep-function", "notifications")
        self.assertFalse(result["live_writes"])
        self.assertEqual(len(result["findings"]), 1)
        row = result["findings"][0]
        self.assertEqual(row["package"], PACKAGE)
        self.assertEqual(row["cpu_percent"], [25, 25, 25])
        self.assertEqual(row["pss_kib"], [155000, 155000])
        self.assertEqual(row["reasons"], ["sustained_cpu"])
        self.assertEqual(row["next_plan"], "background-plan")
        self.assertEqual(row["owner_checks"], ["notifications"])
        self.assertFalse(self.device.writes or self.device.appops_writes)
        for private in ("plan_id", "10234", "8473", self.device.serial, self.device.boot, "com.android.settings"):
            self.assertNotIn(private, json.dumps(result))
        self.command("cleanup", self.choice, PACKAGE, "--confirm", old["plan_id"])

    def test_legacy_uid_source_and_unused_app_need_a_fresh_plan_and_rollback(self):
        self.device.api = "25"
        row = self.run_scan("--unused-package", PACKAGE)["findings"][0]
        self.assertEqual(row["next_plan"], "cleanup-plan")
        self.assertEqual(self.device.writes, [])
        plan = self.command(row["next_plan"], self.choice, PACKAGE)
        receipt = self.command("cleanup", self.choice, PACKAGE, "--confirm", plan["plan_id"])["receipt"]
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.run_scan()
        result = self.command("rollback", self.choice, receipt)
        self.assertEqual(result["restored_state"], "default")
        self.assertEqual(self.device.state, 0)

    def test_spike_and_ram_alone_do_not_suggest_a_change(self):
        self.device.frames = [frame(i, tick) for i, tick in enumerate([0, 100, 101, 102])]
        self.assertEqual(self.run_scan()["findings"], [])

    def test_ineligible_consumers_are_distinct_from_absent_load(self):
        self.device.role_holder = True
        self.assertEqual(self.run_scan()["status"], "no_eligible_findings")
        self.device = ScanAndroid()
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.run_scan("--keep-package", "com.absent.ownerkept")

    def test_memory_requires_repeated_pressure_and_never_promises_a_speedup(self):
        self.device.frames = [frame(i, i) for i in range(4)]
        self.device.available = 100000
        row = self.run_scan()["findings"][0]
        self.assertEqual(row["reasons"], ["large_pss_under_pressure"])
        self.assertEqual(row["next_plan"], None)
        self.assertEqual(row["decision"], "review_only")
        self.device.pos = 0
        self.assertEqual(self.run_scan("--unused-package", PACKAGE)["findings"][0]["next_plan"], "cleanup-plan")

    def test_unknown_appops_never_escalates_to_disable(self):
        self.device.bad_mode = True
        self.assertIsNone(self.run_scan()["findings"][0]["next_plan"])
        self.assertEqual(self.device.writes, [])

    def test_suggested_background_restriction_requires_an_independent_approval_and_rolls_back(self):
        flags = ("--keep-function", "notifications")
        row = self.run_scan(*flags)["findings"][0]
        plan = self.command(row["next_plan"], self.choice, PACKAGE, *flags)
        change = self.command("background", self.choice, PACKAGE, *flags, "--confirm", plan["plan_id"])
        self.assertEqual(self.device.mode, "ignore")
        self.assertEqual(self.command("rollback", self.choice, change["receipt"])["restored_state"], "allow")
        self.assertEqual(self.device.appops_writes, ["ignore", "allow"])
        self.assertEqual(self.device.writes, [])

    def test_missing_pressure_signal_and_partial_pss_are_insufficient(self):
        self.device.frames = [frame(i, i) for i in range(4)]
        self.device.available = 100000
        read = self.device.adb
        def partial(*args, **kwargs):
            if args[3:] == ("dumpsys", "meminfo", "-c") and self.device.pos == 3:
                return f"version,1\nproc,vis,{PACKAGE},8473,300000,N/A,e"
            return read(*args, **kwargs)
        with patch.object(self.device, "adb", partial):
            self.assertEqual(self.run_scan("--unused-package", PACKAGE)["findings"], [])
        self.device.pos = 0
        def missing(*args, **kwargs):
            if args[3:] == ("cat", "/proc/meminfo"):
                return "MemTotal: 1000000 kB\nMemFree: 64 kB"
            return read(*args, **kwargs)
        with patch.object(self.device, "adb", missing):
            self.assertEqual(self.run_scan("--unused-package", PACKAGE)["findings"], [])

    def test_restarts_resets_and_spikes_cannot_be_credited(self):
        for changed in (frame(2, 100, start=998), frame(2, 100, pid=8474), frame(2, 100, uid=10002),
                        frame(2, 1), frame(2, 55)):
            with self.subTest(changed=changed):
                self.device = ScanAndroid()
                self.device.frames[2] = changed
                self.assertEqual(self.run_scan("--unused-package", PACKAGE)["findings"], [])

    def test_required_active_role_and_shared_identity_are_protected(self):
        for attr in ("shared", "role_holder", "system", "camera_action", "foreground", "kept"):
            with self.subTest(attr=attr):
                self.device = ScanAndroid()
                if attr == "foreground":
                    self.device.foreground[1] = PACKAGE
                elif attr == "camera_action":
                    self.device.camera_action = "android.media.action.IMAGE_CAPTURE"
                elif attr != "kept":
                    setattr(self.device, attr, True)
                extra = ["--keep-package", PACKAGE] if attr == "kept" else []
                self.assertEqual(self.run_scan(*extra)["findings"], [])
                self.assertEqual(self.device.writes, [])

    def test_invalid_or_disconnected_measurement_fails_closed(self):
        for bad in [frame(1, 50) + "\nend", "clock 12.00 100\nproc 10234 8473 700 50 0",
                    frame(1, 50).replace("700", "700;echo"), TransportError("lost")]:
            self.device = ScanAndroid()
            self.device.frames[1] = bad
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.run_scan()
            self.assertEqual(self.device.writes, [])

    def test_exact_pss_uses_the_second_oom_section_and_sum_of_distinct_pids(self):
        text = ("version,1\nproc,vis,org.example.game,100,800,N/A,a\nproc,vis,org.example.game:sync,101,300,N/A,e\n"
                "proc,vis,org.example.game,100,600,N/A,a\nproc,vis,org.example.game:sync,101,220,N/A,e\n"
                "ram,1000000,200000,100000")
        self.assertEqual(scan.pss(text, PACKAGE, {100, 101}), 820)
        self.assertIsNone(scan.pss(text, PACKAGE, {100, 999}))
        self.assertIsNone(scan.pss(text.replace(":sync", ".foreign"), PACKAGE, {100, 101}))
        self.assertIsNone(scan.pss(text + "\n" + text.splitlines()[1], PACKAGE, {100, 101}))

    def test_dedicated_uid_multiple_processes_are_summed_by_tick_delta(self):
        self.device.frames = [frame(i, 10 * i).replace("\nend", f"\nproc 10234 8474 318 {40*i} 0\nend")
                              for i in range(4)]
        row = self.run_scan()["findings"][0]
        self.assertEqual(row["cpu_percent"], [25, 25, 25])
        self.assertEqual(row["pss_kib"], [None, None])

    def test_clock_fallback_and_duplicate_pid_are_checked(self):
        def counters(index):
            return scan.parse_frame(frame(index, 50 * index).replace(
                ".00 100\ncores 1\n", f".00 0\nticks 1000 0 0 {1000 + 400 * index} 0 0 0 0\ncores 2\n"))
        self.assertEqual(scan.ticks_per_core(counters(0), counters(1)), 200)
        with self.assertRaises(CheckupError):
            scan.ticks_per_core(counters(1), counters(1))
        with self.assertRaises(CheckupError):
            scan.parse_frame(frame(1, 50).replace("\nend", "\nproc 10002 8473 503 94 0\nend"))

    def test_each_foreground_source_must_supply_verified_evidence(self):
        for field, value in [
            ("window", "Permission Denial: dumpsys window"),
            ("window", "mCurrentFocus=ActivityRecord{f02 u0 com.android.settings/.Main t9}"),
            ("activity", "ACTIVITY MANAGER ACTIVITIES"),
            ("activity", "mResumedActivity: null"),
            ("activity", "Permission Denial: dumpsys activity"),
            ("activity", "topResumedActivity=Window{f01 u0 com.android.settings/.Main}"),
            ("activity", "mResumedActivity: ActivityRecord{f02 u0 com.android.settings/.Main t9}\n"
                         "topResumedActivity : invalid"),
        ]:
            with self.subTest(field=field, value=value):
                self.device = ScanAndroid()
                original = self.device.adb

                def missing(*args, **kwargs):
                    if args[3:5] == ("dumpsys", field) and self.device.pos == 4:
                        return value
                    return original(*args, **kwargs)

                with patch.object(self.device, "adb", missing), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit):
                        self.run_scan("--unused-package", PACKAGE)
                self.assertFalse(self.device.writes or self.device.appops_writes)

    def anr_dump(self, historical, current, displays):
        windows = ("WINDOW MANAGER LAST ANR (dumpsys window lastanr)\n  ANR time: example\n" + historical +
                   "\nWINDOW MANAGER POLICY STATE (dumpsys window policy)\n" + current)
        def shell(*args):
            return {("dumpsys", "window"): windows,
                    ("dumpsys", "window", "displays"): displays,
                    ("dumpsys", "activity", "activities"):
                        "topResumedActivity=ActivityRecord{abc u0 org.example.resumed/.Main t9}"}[args]
        return scan.foreground(SimpleNamespace(shell=shell))

    def test_anr_history_cannot_replace_live_window_focus(self):
        valid = "mCurrentFocus=Window{f01 u0 org.example.home/.Launcher}"
        for current, displays in [("", valid), ("mCurrentFocus=null", valid), (valid, ""),
                                  (valid, "Permission Denial"), (valid, "mCurrentFocus=null"),
                                  (valid + "\nDUMP TIMEOUT", valid), (valid, valid + "\nDUMP TIMEOUT")]:
            with self.subTest(current=current, displays=displays), self.assertRaises(CheckupError):
                self.anr_dump(valid, current, displays)

    def test_current_displays_and_all_visible_windows_are_protected_after_anr(self):
        current = ("mCurrentFocus=Window{aaa u0 org.example.launcher/.Home}\r\n"
                   "  Window #8 Window{abc u0 org.example.video/.PiP}")
        displays = ("mCurrentFocus=Window{aaa u0 org.example.launcher/.Home}\n"
                    "mCurrentFocus=Window{bbb u0 org.example.other/.Main}")
        history = "  mCurrentFocus=null\n  Window #2 Window{def u0 org.example.stale/.Old}"
        protected = self.anr_dump(history, current, displays)
        self.assertNotIn("org.example.stale", protected)
        self.assertTrue({"org.example.launcher", "org.example.video", "org.example.other",
                         "org.example.resumed"} <= protected)

    def test_only_a_well_formed_history_can_be_separated_from_live_windows(self):
        prefix = "WINDOW MANAGER LAST ANR (dumpsys window lastanr)\n"
        policy = "WINDOW MANAGER POLICY STATE (dumpsys window policy)\n"
        live = "mCurrentFocus=Window{f01 u0 org.example.home/.Launcher}"
        old = prefix + "  ANR time: example\n" + live + "\n"
        device = SimpleNamespace(shell=lambda *args: live)
        for data in (old, old + policy + live + "\n" + policy + live, old + old + policy + live,
                     old + "DUMP TIMEOUT\n" + policy + live, old + "Permission Denial\n" + policy + live):
            with self.subTest(data=data), self.assertRaises(CheckupError):
                scan._window_focus(device, data)
        device.shell = lambda *args: self.fail("no saved window focus on this build")
        for label in (policy, "WINDOW MANAGER POLICY STATE\n"):
            data = prefix + "  <no ANR has occurred since boot>\n" + label + live
            self.assertEqual(scan._window_focus(device, data), {"org.example.home"})

    def test_visible_in_another_activity_is_not_a_background_candidate(self):
        original = self.device.adb

        def split_screen(*args, **kwargs):
            output = original(*args, **kwargs)
            if args[3:] == ("dumpsys", "activity", "activities"):
                return output + "\n  topResumedActivity : ActivityRecord{f01 u0 " + PACKAGE + "/.Main t9}"
            return output

        with patch.object(self.device, "adb", split_screen):
            self.assertEqual(self.run_scan("--unused-package", PACKAGE)["findings"], [])
        self.assertFalse(self.device.writes or self.device.appops_writes)

    def test_inactive_stack_with_verified_resumed_activity_and_focus(self):
        original = self.device.adb

        def inactive(*args, **kwargs):
            if args[3:] == ("dumpsys", "activity", "activities"):
                return ("  mResumedActivity: null\r\n"
                        "  topResumedActivity=ActivityRecord{abc u0 com.android.settings/.Settings t9}")
            return original(*args, **kwargs)

        with patch.object(self.device, "adb", inactive):
            row, = self.run_scan("--unused-package", PACKAGE)["findings"]
        self.assertEqual(row["next_plan"], "cleanup-plan")
        self.assertFalse(self.device.writes or self.device.appops_writes)

    def test_identity_change_or_missing_focus_cannot_produce_a_recommendation(self):
        for changed in ("boot", "owner", "focus"):
            self.device = ScanAndroid()
            real = self.device.adb
            def modified(*args, **kwargs):
                cmd = args[3:]
                if self.device.pos >= 3:
                    if cmd == ("cat", "/proc/sys/kernel/random/boot_id") and changed == "boot":
                        return "00000000-0000-0000-0000-000000000003"
                    if cmd == ("dumpsys", "window") and changed == "focus":
                        return "mCurrentFocus=null"
                    if cmd[-1] == "-U" and changed == "owner":
                        return "package:android uid:1000\npackage:org.example.game uid:10099"
                return real(*args, **kwargs)
            with patch.object(self.device, "adb", modified), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    self.run_scan()
            self.assertEqual(self.device.writes, [])

    def test_shell_counter_reader_handles_comm_parentheses_and_ignores_system_uid(self):
        import shutil
        import subprocess
        shell = shutil.which("sh")
        if not shell:
            self.skipTest("POSIX shell unavailable")
        proc = self.folder / "proc"
        proc.mkdir()
        (proc / "uptime").write_bytes(b"42.00 80.00\n")
        for pid, uid in [(7, 1000), (59, 10234)]:
            entry = proc / str(pid)
            entry.mkdir()
            (entry / "status").write_bytes(f"Name: x\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n".encode())
            fields = ["S", *(str(i) for i in range(4, 25))]
            (entry / "stat").write_bytes(f"{pid} (a ) b (c)) {' '.join(fields)}\n".encode())
        script = "getconf() { echo 100; }\n" + scan.COUNTERS.replace("/proc/", "./proc/")
        result = subprocess.run([shell, "-c", script], cwd=self.folder, capture_output=True, text=True, check=True)
        self.assertEqual(scan.parse_frame(result.stdout.strip()).processes, {10234: {(59, 22): 29}})

    def test_partial_memory_section_does_not_substitute_rss(self):
        text = ("version,1\nproc,vis,org.example.game,100,990000,N/A,a\n"
                "proc,vis,other.app,101,300,N/A,e\nproc,vis,other.app,101,240,N/A,e\nram,1000000,1,1")
        self.assertIsNone(scan.pss(text, PACKAGE, {100}))

    def test_an_impossible_cpu_budget_does_not_produce_a_finding(self):
        self.device.frames = [frame(i, 2000 * i) for i in range(4)]
        self.assertEqual(self.run_scan()["findings"], [])

    def test_visible_secondary_app_is_excluded(self):
        self.device.resumed = PACKAGE
        self.assertEqual(self.run_scan()["findings"], [])

    def test_pinned_secondary_window_is_excluded(self):
        self.device.extra_window = "\n  Window #4 Window{ac34 u0 " + PACKAGE + "/.Video}:"
        self.assertEqual(self.run_scan()["findings"], [])
