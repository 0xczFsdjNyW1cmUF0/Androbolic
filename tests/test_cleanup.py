import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import start
from adb_tools import TransportError


PACKAGE = "org.example.game"
HOME = "org.example.home/.Home"


class Android:
    def __init__(self):
        self.state = 0
        self.serial = "Physical123"
        self.port = "wire123"
        self.transport = "7"
        self.version = "11"
        self.boot = "12345678-0000-0000-0000-000000000001"
        self.build = "vendor/model/build:release"
        self.model = "Test TV"
        self.system = False
        self.extra = "Domain verification status:\n  User 0:\n    Verification link handling allowed: true\n"
        self.fail_home = False
        self.disconnect = False
        self.role_holder = False
        self.multiple_role_holders = False
        self.tv_only = False
        self.remove_during_prepare = False
        self.replace_at_write = False
        self.writes = []

    def adb(self, *args, transport_id=None, executable=None):
        if args == ("devices", "-l"):
            return f"List of devices attached\n{self.port} device usb:1 model:Test transport_id:{self.transport}\n"
        if args == ("mdns", "services"):
            return "List of discovered mdns services\n"
        if args == ("-t", self.transport, "get-state"):
            return "device\n"
        if args[:3] != ("-s", self.port, "shell") or transport_id != self.transport:
            raise AssertionError((args, transport_id))
        command = args[3:]
        if command[0] == "sh":
            _, _, script, _, serial, android_id, build, action, package, *guard = command
            assert (serial, android_id, build) == (self.serial, "0123456789abcdef", self.build)
            assert "get-current-user" in script and package == PACKAGE
            if self.replace_at_write:
                self.version = "12"
            if "versionCode=" in script and guard != [self.version, "/data/app/org.example.game-1", str(self.state)]:
                return "androbolic_precondition_failed"
            self.writes.append(action)
            self.state = {"disable-user": 3, "default-state": 0, "enable": 1}[action]
            if self.disconnect and action == "disable-user":
                raise TransportError("Connection lost after the device changed state.")
            return ""
        if command[0] == "dumpsys":
            if command == ("dumpsys", "role"):
                holders = PACKAGE if self.role_holder else "org.example.browser"
                if self.multiple_role_holders:
                    holders = f"[\n      org.example.other\n      {holders}\n    ]"
                return ("ROLE STATE (dumpsys role):\nuser_states={\n  user_id=0\n"
                        f"  roles={{\n    name=android.app.role.BROWSER\n"
                        f"    holders={holders}\n  }}\n}}")
            assert command == ("dumpsys", "package", PACKAGE)
            if self.remove_during_prepare:
                self.remove_during_prepare -= 1
                if not self.remove_during_prepare:
                    return "Unable to find package"
            return (
                f"Packages:\n  Package [{PACKAGE}] (abcd):\n"
                "    codePath=/data/app/org.example.game-1\n"
                f"    versionCode={self.version} minSdk=24 targetSdk=32\n"
                f"    lastUpdateTime=2026-01-01 01:02:03\n"
                f"    User 0: installed=true hidden=false suspended=false enabled={self.state}\n"
                + self.extra
            )
        if command[:2] == ("pm", "list"):
            if "-s" in command:
                return f"package:{PACKAGE if self.system else 'com.android.settings'}"
            if "-3" in command:
                return "" if self.system else f"package:{PACKAGE}"
            if "-e" in command:
                return f"package:{PACKAGE if self.state in (0, 1) else 'com.android.settings'}"
        if command[:2] == ("cmd", "package"):
            if "android.intent.category.LAUNCHER" in command:
                return "No activities found" if self.tv_only else f"{PACKAGE}/.Game"
            if "android.intent.category.LEANBACK_LAUNCHER" in command:
                return f"{PACKAGE}/.Game" if self.tv_only else "No activities found"
            if "android.intent.category.HOME" in command:
                return "" if self.fail_home and self.state == 3 else HOME
            if "-d" in command:
                return "No activities found"
        return {
            ("cat", "/proc/sys/kernel/random/boot_id"): self.boot,
            ("df", "-k", "/data"): "/dev/test 5000000 3000000 2000000 60% /data",
            ("am", "get-current-user"): "0",
            ("getprop", "ro.serialno"): self.serial,
            ("getprop", "ro.build.fingerprint"): self.build,
            ("getprop", "ro.product.model"): self.model,
            ("getprop", "ro.build.version.sdk"): "32",
            ("settings", "--user", "0", "get", "secure", "android_id"): "0123456789abcdef",
        }[command]


class CleanupTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state_dir = Path(folder.name)
        self.android = Android()

    def call(self, operation, *args):
        choice, = start.discover(self.android.adb)
        output = io.StringIO()
        with patch.object(start, "run_adb", self.android.adb), patch.object(
            start, "ensure_adb", return_value="fake-adb"
        ), patch.object(start, "cleanup_state_dir", return_value=self.state_dir, create=True), patch.object(
            sys, "argv", ["start.py", operation, choice, *args]
        ), contextlib.redirect_stdout(output):
            start.main()
        return json.loads(output.getvalue())

    def approved(self):
        return self.call("cleanup-plan", PACKAGE)["plan_id"]

    def test_selected_package_changes_and_exact_state_restores_after_reconnect(self):
        self.android.state = 1
        approval = self.approved()
        self.assertEqual(self.android.writes, [])
        result = self.call("cleanup", PACKAGE, "--confirm", approval)
        self.assertEqual(self.android.state, 3)
        self.android.port, self.android.transport = "reconnected", "12"
        self.assertEqual(self.call("rollback", result["receipt"])["status"], "restored")
        self.assertEqual(self.android.state, 1)
        self.assertEqual(self.call("cleanup-plan")["last_restore"], {"package": PACKAGE, "previous_state": 1})
        with self.assertRaises(SystemExit) as repeated:
            self.call("rollback", result["receipt"])
        self.assertEqual(repeated.exception.code, 1)
        self.assertEqual(self.android.writes, ["disable-user", "enable"])

    def test_failed_home_check_rolls_back_to_default(self):
        self.android.fail_home = True
        approval = self.approved()
        with self.assertRaises(SystemExit):
            self.call("cleanup", PACKAGE, "--confirm", approval)
        self.assertEqual(self.android.state, 0)
        self.assertEqual(self.android.writes, ["disable-user", "default-state"])

    def test_lost_transport_retains_receipt_and_refuses_other_device_and_updated_app(self):
        approval = self.approved()
        self.android.disconnect = True
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit):
            self.call("cleanup", PACKAGE, "--confirm", approval)
        self.assertEqual(self.android.state, 3)
        self.android.transport = "18"
        receipt = self.call("cleanup-plan")["active_receipt"]
        self.assertIn(receipt, errors.getvalue())
        self.android.serial = "Different123"
        with self.assertRaises(SystemExit):
            self.call("rollback", receipt)
        self.android.serial = "Physical123"
        self.android.version = "12"
        with self.assertRaises(SystemExit):
            self.call("rollback", receipt)
        self.assertEqual(self.android.writes, ["disable-user"])
        self.android.version = "11"
        with self.assertRaises(SystemExit):
            self.call("rollback", receipt)
        self.assertEqual(self.android.writes, ["disable-user"])
        self.call("rollback", receipt, "--confirm-uncertain")
        self.assertEqual(self.android.state, 0)

    def test_system_and_protected_app_are_not_eligible(self):
        self.android.system = True
        with self.assertRaises(SystemExit):
            self.call("cleanup-plan", PACKAGE)
        self.android.system = False
        self.android.extra = "      android.permission.BIND_ACCESSIBILITY_SERVICE\n"
        with self.assertRaises(SystemExit):
            self.call("cleanup-plan", PACKAGE)
        self.assertEqual(self.android.writes, [])

    def test_app_change_invalidates_plan(self):
        approval = self.approved()
        self.android.version = "12"
        with self.assertRaises(SystemExit):
            self.call("cleanup", PACKAGE, "--confirm", approval)
        self.assertEqual(self.android.writes, [])

    def test_android_role_holder_is_protected(self):
        self.android.role_holder = True
        with self.assertRaises(SystemExit) as result:
            self.call("cleanup-plan", PACKAGE)
        self.assertEqual(result.exception.code, 1)

    def test_android_role_with_multiple_holders_is_protected(self):
        self.android.role_holder = True
        self.android.multiple_role_holders = True
        with self.assertRaises(SystemExit) as result:
            self.call("cleanup-plan", PACKAGE)
        self.assertEqual(result.exception.code, 1)

    def test_tv_only_app_can_be_planned(self):
        self.android.tv_only = True
        self.assertEqual(self.call("cleanup-plan", PACKAGE)["action"], "disable-user")

    def test_failed_preflight_leaves_no_receipt(self):
        approval = self.approved()
        self.android.remove_during_prepare = 2
        with self.assertRaises(SystemExit):
            self.call("cleanup", PACKAGE, "--confirm", approval)
        self.assertNotIn("active_receipt", self.call("cleanup-plan"))
        self.assertEqual(self.android.writes, [])

    def test_device_guard_refuses_a_replacement_at_dispatch(self):
        approval = self.approved()
        self.android.replace_at_write = True
        with self.assertRaises(SystemExit):
            self.call("cleanup", PACKAGE, "--confirm", approval)
        self.assertEqual(self.android.writes, [])


if __name__ == "__main__":
    unittest.main()
