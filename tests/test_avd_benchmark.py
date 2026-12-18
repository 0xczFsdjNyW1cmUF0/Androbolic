import contextlib
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from androbolic.adb_tools import CheckupError, TransportError


class Guest:
    def __init__(self):
        self.sdk = 23
        self.qemu = True
        self.avd = "androbolic-legacy-ci"
        self.scale = "1.0"
        self.boot = "12345678-0000-0000-0000-000000000001"
        self.changes = []
        self.events = []
        self.disconnect = False
        self.launch_error = ""
        self.focus = "com.android.settings/com.android.settings.Settings"
        self.back_stuck = False
        self.settings_only = False
        self.serial = "emulator-5554"

    def adb(self, *args, transport_id=None, **options):
        if args == ("devices", "-l"):
            return f"List of devices attached\n{self.serial} device transport_id:5"
        assert transport_id == "5" and args[:3] == ("-s", self.serial, "shell")
        command = args[3:]
        self.events.append(command)
        if command[0] == "getprop":
            return {"ro.kernel.qemu": str(int(self.qemu)), "ro.build.version.sdk": str(self.sdk),
                    "ro.build.fingerprint": "test/avd/example", "ro.boot.qemu.avd_name": self.avd
                    }.get(command[1], "")
        if command == ("cat", "/proc/sys/kernel/random/boot_id"):
            return self.boot
        if command == ("settings", "get", "global", "window_animation_scale"):
            return self.scale
        if command[:2] == ("dumpsys", "window"):
            if command == ("dumpsys", "window"):
                return "mCurrentFocus=Window{f01 " + self.focus + " paused=false}"
            if self.settings_only:
                return "  Animation settings: disabled=false window=1.0 transition=1.0 animator=1.0"
            if self.sdk < 21:
                return f"  mWindowAnimationScale={self.scale} mTransitionWindowAnimationScale=1.0 mAnimatorDurationScale=1.0"
            return f"  Animation settings: disabled=false window={self.scale} transition=1.0 animator=1.0"
        if command[0] == "sh" and command[3] == "androbolic-launch":
            assert self.boot in command and self.avd in command and "test/avd/example" in command
            self.focus = "com.android.settings/com.android.settings.Settings"
            return self.launch_error + "Status: ok\nActivity: com.android.settings/.Settings\nTotalTime: 123\nWaitTime: 126"
        if command[0] == "sh" and command[3] == "androbolic-back":
            self.assert_guard_identity(command)
            if not self.back_stuck:
                self.focus = "com.android.launcher/com.android.launcher2.Launcher"
            return ""
        if command[0] == "sh":
            self.assert_guard(command)
            self.scale = command[-1]
            self.changes.append(self.scale)
            if self.disconnect:
                self.disconnect = False
                raise TransportError("lost")
            return "applied"
        if command[:2] == ("am", "force-stop"):
            return self.launch_error
        if command[:2] == ("am", "start"):
            return "Status: ok\nActivity: com.android.settings/.Settings\nTotalTime: 123\nWaitTime: 126"
        raise AssertionError(command)

    def assert_guard_identity(self, command):
        assert self.boot in command and self.avd in command and "test/avd/example" in command

    def assert_guard(self, command):
        assert command[-2] == self.scale
        assert self.boot in command and "test/avd/example" in command


class AvdTests(unittest.TestCase):
    def setUp(self):
        from androbolic import avd_benchmark
        from unittest.mock import patch
        self.module = avd_benchmark
        clock = patch.object(avd_benchmark.time, "sleep")
        clock.start()
        self.addCleanup(clock.stop)
        self.guest = Guest()
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.dir = Path(work.name)

    def run_lab(self, action, confirm=None, avd="androbolic-legacy-ci", uncertain=False):
        return self.module.run(self.guest.adb, (self.guest.serial, "5"), avd, self.dir, action, confirm,
                               confirm_uncertain=uncertain, console=lambda port, name: contextlib.nullcontext())

    def test_gingerbread_rejects_stuck_back_and_foreign_foreground(self):
        self.guest.sdk = 10
        self.guest.back_stuck = True
        with self.assertRaisesRegex(CheckupError, "Home"):
            self.run_lab("run", self.run_lab("plan")["plan_id"])
        self.assertFalse(any("androbolic-launch" in cmd for cmd in self.guest.events))
        self.guest.events.clear()
        self.guest.focus = "other.com.android.settings/.Settings"
        with self.assertRaisesRegex(CheckupError, "foreground"):
            self.run_lab("run", self.run_lab("plan")["plan_id"])
        self.assertFalse(any(cmd[0] == "sh" for cmd in self.guest.events))

    def test_gingerbread_waits_for_an_unpaused_unique_focus(self):
        prefix = "  mCurrentFocus=Window{f01 com.android.launcher/com.android.launcher2.Launcher "
        home = prefix + "paused=false}"
        for bad in (prefix + "paused=true}", home + "\n" + home, home + "\nDUMP TIMEOUT",
                    home[:-1], prefix, home.replace("f01 ", "f01 other.app/.Title "),
                    "mCurrentFocus=Window{f01 com.android.settings/.Settings",
                    home.replace("com.android.launcher/", "other.com.android.launcher/")):
            self.assertIsNone(self.module._gingerbread_focus(lambda *args: bad))
        observations = iter([prefix + "paused=true}", home, "mCurrentFocus=null", home, home])
        self.module._wait_for_focus(lambda *args: next(observations), "Home")
        self.assertEqual(list(observations), [])

    def test_gingerbread_checks_each_return_to_home_and_never_replays_a_timeout(self):
        self.guest.sdk = 10
        self.guest.launch_error = "Status: timeout\nActivity: com.android.launcher/.Launcher\n"
        with self.assertRaises(CheckupError):
            self.run_lab("run", self.run_lab("plan")["plan_id"])
        self.assertEqual(sum("androbolic-launch" in cmd for cmd in self.guest.events), 1)
        self.assertEqual(sum("androbolic-back" in cmd for cmd in self.guest.events), 1)

    def test_api15_toolbox_has_no_test_or_bracket_command(self):
        for script in (self.module.REOPEN, self.module.LAUNCH, self.module.CHANGE, self.module.BACK, self.module.OPEN):
            self.assertNotRegex(script, r"(?:^|\s)(?:\[|test)\s")

    def test_slow_avd_launch_budget_does_not_extend_identity_or_write_deadlines(self):
        from androbolic import adb_tools
        base = self.guest.adb
        launches = []

        def verify(*args, **opts):
            timeout = opts.get("transport_timeout", adb_tools.ADB_TIMEOUT)
            if "androbolic-launch" in args:
                launches.append(timeout)
            else:
                self.assertEqual(timeout, adb_tools.ADB_TIMEOUT)
            return base(*args, **opts)

        self.guest.adb = verify
        for self.guest.sdk in (10, 21, 23):
            self.run_lab("run", self.run_lab("plan")["plan_id"])
        self.assertEqual(launches, [60] * 54)

    @unittest.skipUnless(shutil.which("sh"), "Requires POSIX shell")
    def test_guard_rejects_each_mismatch_including_shell_patterns(self):
        setup = """
fail=$7
getprop() {
    case "$1" in
        ro.kernel.qemu) echo 1 ;;
        ro.build.version.sdk) echo 15 ;;
        ro.build.fingerprint) echo test/build ;;
        ro.boot.qemu.avd_name) echo "" ;;
        ro.kernel.qemu.avd_name) echo legacy ;;
        *) exit 1 ;;
    esac
    case "$fail" in "$1") return 1 ;; esac
}
cat() { echo boot; case "$fail" in boot) return 1 ;; esac; }
settings() {
    case "$1" in
        get) echo 1.0; case "$fail" in scale) return 1 ;; esac ;;
        put) echo wrote ;;
    esac
}
"""
        script = setup + self.module.GUARD + "\necho matched"
        identity = ["15", "test/build", "boot", "legacy"]
        for index in (None, 0, 1, 2, 3):
            args = identity.copy()
            if index is not None:
                args[index] = "*"
            proof = subprocess.run(["sh", "-c", script, "guest", *args], capture_output=True, text=True)
            self.assertEqual(proof.returncode, 0 if index is None else 1)
            self.assertEqual(proof.stdout.strip(), "matched" if index is None else "")

        # A partial read can look complete while the command reports an error.
        for field in ("ro.kernel.qemu", "ro.build.version.sdk", "ro.build.fingerprint", "boot", "scale"):
            proof = subprocess.run(["sh", "-c", setup + self.module.CHANGE, "guest", *identity, "1.0", "0.5", field],
                                   capture_output=True, text=True)
            self.assertEqual(proof.returncode, 1, field)
            self.assertEqual(proof.stdout, "", field)

    def test_old_and_new_scale_formats_round_trip_and_bind_one_approval(self):
        for self.guest.sdk in (17, 19, 21, 22, 23):
            with self.subTest(api=self.guest.sdk):
                plan = self.run_lab("plan")
                result = self.run_lab("run", plan["plan_id"])
                self.assertEqual(result["rollback"], "restored")
                self.assertEqual(result["timing"]["result"], "unclear")
                self.assertEqual(result["timing"]["restored"]["sample_count"], 5)
                self.assertEqual(self.guest.changes[-2:], ["0.5", "1.0"])
                self.assertNotIn(self.guest.boot, json.dumps(result))
                with self.assertRaises(CheckupError):
                    self.run_lab("run", plan["plan_id"])
                self.assertEqual(self.run_lab("status")["status"], "idle")

    def test_api23_settings_without_window_manager_sync_restores_before_flag_trial(self):
        from unittest.mock import patch
        self.guest.settings_only = True
        with patch.object(self.module.time, "sleep"):
            result = self.run_lab("run", self.run_lab("plan")["plan_id"])
        self.assertEqual(self.guest.changes, ["0.5", "1.0"])
        self.assertEqual(self.guest.scale, "1.0")
        self.assertEqual(result["action"], "single_launch_no_animation")
        self.assertEqual(result["scale_trial"], "inactive_restored")
        self.assertEqual(result["rollback"], "restored")
        self.assertEqual(self.run_lab("status")["status"], "idle")

    def test_pending_settings_without_runtime_update_still_recover(self):
        self.guest.disconnect = self.guest.settings_only = True
        with self.assertRaises(TransportError):
            self.run_lab("run", self.run_lab("plan")["plan_id"])
        receipt = self.run_lab("status")["receipt"]
        self.assertEqual(self.run_lab("rollback", receipt, uncertain=True)["status"], "restored")
        self.assertEqual(self.guest.scale, "1.0")

    def test_no_persistent_write_when_global_scale_is_unavailable(self):
        for self.guest.sdk in (10, 15, 16, 19, 23):
            self.guest.scale = "null"
            result = self.run_lab("run", self.run_lab("plan")["plan_id"])
            self.assertEqual(result["rollback"], "no_persistent_change")
            self.assertFalse(self.guest.changes)
            launches = [cmd for cmd in self.guest.events if cmd[:2] == ("am", "start")
                        or "androbolic-launch" in cmd]
            # One warm-up followed by five measurements in each phase.
            self.assertEqual(len(launches), 18)
            mode = "reopen" if self.guest.sdk <= 15 else "force_stop"
            self.assertEqual(result["launch_mode"], mode)
            if self.guest.sdk == 10:
                back = [cmd for cmd in self.guest.events if "androbolic-back" in cmd]
                self.assertEqual(len(back), 18)
                self.assertTrue(all("input keyevent 4" in cmd[2] for cmd in back))
                self.assertTrue(all("input keyevent" not in cmd[2] for cmd in launches))
            else:
                self.assertTrue(all(("input keyevent 4" in cmd[2]) == (mode == "reopen") for cmd in launches))
            self.assertEqual([i for i, cmd in enumerate(launches) if "--activity-no-animation" in cmd],
                             list(range(6, 12)))
            self.assertEqual(result["timing"]["after"]["sample_count"], 5)
            self.assertNotIn("--activity-no-animation", launches[-1])
            self.guest.events.clear()

    def test_reject_physical_wrong_avd_and_out_of_scope_api(self):
        for serial, qemu, api, avd in (("usb1", True, 23, "androbolic-legacy-ci"),
                                       ("emulator-5554", False, 23, "androbolic-legacy-ci"),
                                       ("emulator-5554", True, 23, "personal"),
                                       ("emulator-5554", True, 24, "androbolic-legacy-ci"),
                                       ("emulator-5554", True, 37, "androbolic-legacy-ci")):
            self.guest.serial, self.guest.qemu, self.guest.sdk = serial, qemu, api
            with self.assertRaises(CheckupError):
                self.run_lab("plan", avd=avd)
        self.assertFalse(self.guest.changes)

    def test_lost_response_requires_confirmation_and_preserves_conflicts(self):
        plan = self.run_lab("plan")
        self.guest.disconnect = True
        with self.assertRaises(TransportError):
            self.run_lab("run", plan["plan_id"])
        receipt = self.run_lab("status")["receipt"]
        with self.assertRaises(CheckupError):
            self.run_lab("plan")
        with self.assertRaises(CheckupError):
            self.run_lab("rollback", receipt)
        self.guest.scale = "2.0"
        with self.assertRaises(CheckupError):
            self.run_lab("rollback", receipt, uncertain=True)
        self.assertEqual(self.guest.scale, "2.0")
        self.guest.scale = "0.5"
        self.assertEqual(self.run_lab("rollback", receipt, uncertain=True)["status"], "restored")
        self.assertEqual(self.guest.scale, "1.0")

    def test_stale_plan_and_reboot_block_comparison(self):
        plan = self.run_lab("plan")
        self.guest.boot = "12345678-0000-0000-0000-000000000002"
        with self.assertRaises(CheckupError):
            self.run_lab("run", plan["plan_id"])
        self.assertFalse(self.guest.changes)

    def test_preview_must_cover_the_actual_launch_mode(self):
        from unittest.mock import patch
        self.guest.sdk = 15
        preview = self.run_lab("plan")
        self.assertEqual(preview["launch_mode"], "reopen")
        with patch.object(self.module, "_launch_mode", return_value="force_stop"):
            with self.assertRaisesRegex(CheckupError, "Confirm the latest"):
                self.run_lab("run", preview["plan_id"])
        self.assertFalse(any("androbolic-launch" in cmd for cmd in self.guest.events))

    def test_guest_name_must_not_contradict_console(self):
        self.guest.avd = "personal"
        with self.assertRaises(CheckupError):
            self.run_lab("plan")
        self.assertFalse(self.guest.changes)

    def test_failed_force_stop_is_not_a_cold_launch(self):
        self.guest.launch_error = "Error: unable to force-stop\n"
        token = self.run_lab("plan")["plan_id"]
        with self.assertRaises(CheckupError):
            self.run_lab("run", token)
        self.guest.launch_error = ""
        with self.assertRaises(CheckupError):
            self.run_lab("run", token)
        self.assertFalse(self.guest.changes)

    def test_another_benchmark_cannot_overlap_after_or_restored_samples(self):
        for starting in ("1.0", "null"):
            self.guest.scale = starting
            base = self.guest.adb
            def contender(*args, **kwargs):
                if "androbolic-launch" in args:
                    db = sqlite3.connect(self.dir / "legacy-avd.sqlite3", timeout=0)
                    try:
                        with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                            db.execute("BEGIN IMMEDIATE")
                    finally:
                        db.close()
                return base(*args, **kwargs)
            self.guest.adb = contender
            self.run_lab("run", self.run_lab("plan")["plan_id"])
            self.guest.adb = base

    def test_corrupt_pending_record_cannot_choose_the_rollback_value(self):
        self.guest.disconnect = True
        with self.assertRaises(TransportError):
            self.run_lab("run", self.run_lab("plan")["plan_id"])
        receipt = self.run_lab("status")["receipt"]
        connection = sqlite3.connect(self.dir / "legacy-avd.sqlite3")
        try:
            with connection:
                connection.execute("UPDATE experiments SET plan=replace(plan, '1.0', '8.0')")
        finally:
            connection.close()
        with self.assertRaises(CheckupError):
            self.run_lab("rollback", receipt, uncertain=True)
        self.assertEqual(self.guest.changes, ["0.5"])
