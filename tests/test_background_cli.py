import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from test_cleanup import Android, PACKAGE, cli


class BackgroundAndroid(Android):
    def __init__(self):
        super().__init__()
        self.mode = "allow"
        self.appops_writes = []

    def adb(self, *args, transport_id=None, executable=None):
        command = args[3:]
        if command == ("pm", "list", "packages", "--user", "0", "-U"):
            return f"package:android uid:1000\npackage:{PACKAGE} uid:10234"
        if command[:5] == ("cmd", "appops", "get", "--user", "0"):
            if command[-2] == "10234":
                return "No operations.\nDefault mode: allow"
            return f"RUN_ANY_IN_BACKGROUND: {self.mode}; time=+2s ago"
        if command[:2] == ("sh", "-c") and command[3] == "androbolic-background":
            _, _, script, _, serial, _, build, action, package, version, path, enabled, uid, previous, value, *pins = command
            assert (serial, build, action, package, version, enabled, uid) == (
                self.serial, self.build, "background", PACKAGE, self.version, "0", "10234",
            )
            assert 'RUN_ANY_IN_BACKGROUND' in script and path == "/data/app/org.example.game-1"
            if pins[:2] != [self.app_uid, self.updated] or len(pins) != 3:
                return "androbolic_precondition_failed"
            if self.mode != previous:
                return "androbolic_precondition_failed"
            self.mode = value
            self.appops_writes.append(value)
            return ""
        return super().adb(*args, transport_id=transport_id, executable=executable)


class BackgroundCliTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.android = BackgroundAndroid()
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]

    def command(self, *args):
        return cli(self.android.adb, self.folder, *args)

    def test_background_trial_keeps_app_enabled_and_uses_shared_receipt(self):
        plan = self.command("background-plan", self.choice, PACKAGE, "--keep-function", "notifications")
        self.assertEqual(self.android.appops_writes, [])
        change = self.command("background", self.choice, PACKAGE, "--keep-function", "notifications",
                              "--confirm", plan["plan_id"])
        self.assertEqual(self.android.mode, "ignore")
        self.assertEqual(self.android.state, 0)
        self.assertEqual(self.command("cleanup-plan", self.choice)["active_receipt"], change["receipt"])
        rollback = self.command("rollback", self.choice, change["receipt"])
        self.assertEqual(rollback["restored_state"], "allow")
        self.assertEqual(rollback["owner_checks"]["notifications"], "unchecked")
        self.assertEqual(self.android.mode, "allow")
        self.assertEqual(self.android.appops_writes, ["ignore", "allow"])
        self.assertEqual(self.android.writes, [])

    def test_role_acquired_during_final_preflight_stops_each_write(self):
        for operation in ("cleanup", "background"):
            with self.subTest(operation=operation):
                self.android = BackgroundAndroid()
                plan = self.command(operation + "-plan", self.choice, PACKAGE)
                adb = self.android.adb
                role_reads = 0

                def changing(*args, **kwargs):
                    nonlocal role_reads
                    reply = adb(*args, **kwargs)
                    if args[3:] == ("dumpsys", "role"):
                        role_reads += 1
                        if role_reads == 2:
                            self.android.role_holder = True
                    return reply

                self.android.adb = changing
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    self.command(operation, self.choice, PACKAGE, "--confirm", plan["plan_id"])
                self.assertTrue(self.android.role_holder)
                self.assertEqual(self.android.writes + self.android.appops_writes, [])
                self.assertNotIn("active_receipt", self.command("cleanup-plan", self.choice))

    def test_protected_package_does_not_get_background_trial(self):
        self.android.system = True
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.command("background-plan", self.choice, PACKAGE)
        self.assertEqual(self.android.appops_writes, [])

    def test_explicit_archive_preserves_an_external_appops_mode(self):
        plan = self.command("background-plan", self.choice, PACKAGE)
        change = self.command("background", self.choice, PACKAGE, "--confirm", plan["plan_id"])
        self.android.mode = "deny"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.command("rollback", self.choice, change["receipt"])
        self.assertEqual(self.command("archive-receipt", self.choice, change["receipt"], "--confirm-reviewed")["reason"],
                         "background_mode_changed")
        self.assertEqual(self.android.appops_writes, ["ignore"])
        self.assertNotIn("active_receipt", self.command("cleanup-plan", self.choice))

    def test_explicit_archive_handles_package_hidden_after_the_trial(self):
        plan = self.command("background-plan", self.choice, PACKAGE)
        change = self.command("background", self.choice, PACKAGE, "--confirm", plan["plan_id"])
        self.android.hidden = True
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.command("rollback", self.choice, change["receipt"])
        archived = self.command("archive-receipt", self.choice, change["receipt"], "--confirm-reviewed")
        self.assertEqual(archived["reason"], "app_policy_changed")
        self.assertTrue(self.android.hidden)
        self.assertEqual(self.android.appops_writes, ["ignore"])
