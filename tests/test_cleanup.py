import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from androbolic import start
from androbolic.adb_tools import TransportError


PACKAGE = "org.example.game"
HOME = "org.example.home/.Home"
# Package names observed in HiOS pm output; the device, target app and mutations below are synthetic.
# https://www.hovatek.com/blog/my-experience-debloating-a-transsion-tecno-infinix-itel-hios-device/
SYSTEM_INVENTORY = "package:android\npackage:com.android.egg\npackage:android.auto_generated_rro_product__"


class Android:
    def __init__(self):
        self.state = 0
        self.serial = "Physical123"
        self.port = "wire123"
        self.transport = "7"
        self.version = "11"
        self.app_uid = "10234"
        self.updated = "2026-01-01 01:02:03"
        self.boot = "12345678-0000-0000-0000-000000000001"
        self.build = "vendor/model/build:release"
        self.model = "Test TV"
        self.system = False
        self.installed = True
        self.hidden = False
        self.retained = False
        self.extra = "Domain verification status:\n  User 0:\n    Verification link handling allowed: true\n"
        self.fail_home = False
        self.disconnect = False
        self.role_holder = False
        self.role_dump = None
        self.camera_action = None
        self.camera_button_receiver = False
        self.api = "32"
        self.multiple_role_holders = False
        self.tv_only = False
        self.remove_during_prepare = False
        self.replace_at_write = False
        self.writes = []
        self.extra_enabled_apps = ()
        self.extra_launchers = ()
        self.extra_homes = ()
        self.navigation_apps = ()
        self.home_resolves = True
        self.interrupt_home = False
        self.report_enabled = True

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
            if guard[:-1] != [self.version, "/data/app/org.example.game-1", str(self.state),
                              self.app_uid, self.updated]:
                return "androbolic_precondition_failed"
            self.writes.append(action)
            self.state = {"disable-user": 3, "default-state": 0, "enable": 1}[action]
            if self.disconnect and action == "disable-user":
                raise TransportError("Connection lost after the device changed state.")
            return ""
        if command[0] == "dumpsys":
            if command == ("dumpsys", "role"):
                if self.role_dump is not None:
                    return self.role_dump
                holders = PACKAGE if self.role_holder else "org.example.browser"
                if self.multiple_role_holders:
                    holders = f"[\n      org.example.other\n      {holders}\n    ]"
                return ("ROLE STATE (dumpsys role):\n{\nuser_states={\n  user_id=0\n"
                        f"  roles={{\n    name=android.app.role.BROWSER\n"
                        f"    holders={holders}\n  }}\n}}\n}}")
            if command == ("dumpsys", "package", "--checkin", PACKAGE):
                return ""  # OEM without machine-readable package metadata
            assert command == ("dumpsys", "package", PACKAGE)
            if self.remove_during_prepare:
                self.remove_during_prepare -= 1
                if not self.remove_during_prepare:
                    return "Unable to find package"
            return (
                f"Packages:\n  Package [{PACKAGE}] (abcd):\n"
                "    codePath=/data/app/org.example.game-1\n"
                f"    versionCode={self.version} minSdk=24 targetSdk=32\n"
                f"    userId={self.app_uid}\n"
                f"    lastUpdateTime={self.updated}\n"
                f"    User 0: installed={str(self.installed).lower()} hidden={str(self.hidden).lower()} "
                f"suspended=false enabled={self.state}\n"
                + self.extra
            )
        if command[:2] == ("pm", "list"):
            if "-s" in command:
                return SYSTEM_INVENTORY + f"\npackage:{PACKAGE if self.system else 'com.android.settings'}"
            if "-3" in command:
                apps = () if self.system else (PACKAGE,)
                return "\n".join(f"package:{app}" for app in apps + self.extra_enabled_apps)
            if "-e" in command:
                enabled = PACKAGE if self.state in (0, 1) and self.report_enabled else "com.android.settings"
                return SYSTEM_INVENTORY + "\n" + "\n".join(f"package:{app}" for app in (enabled,) + self.extra_enabled_apps)
            visible = self.installed and not self.hidden
            known = self.installed or self.retained
            listed = known if "-u" in command else visible
            return SYSTEM_INVENTORY + "\npackage:com.android.settings" + (f"\npackage:{PACKAGE}" if listed else "")
        if command[:2] == ("cmd", "package"):
            if command[2] == "query-receivers" and "android.intent.action.CAMERA_BUTTON" in command:
                return f"{PACKAGE}/.ButtonReceiver" if self.camera_button_receiver else "No receivers found"
            if "android.intent.category.LAUNCHER" in command:
                launchers = self.extra_launchers if "-p" not in command else ()
                game = () if self.tv_only else (f"{PACKAGE}/.Game",)
                return "\n".join(game + launchers) or "No activities found"
            if "android.intent.category.LEANBACK_LAUNCHER" in command:
                return f"{PACKAGE}/.Game" if self.tv_only else "No activities found"
            if "android.intent.category.HOME" in command:
                if self.fail_home and self.state == 3:
                    return ""
                if command[2] == "resolve-activity" and self.interrupt_home:
                    raise KeyboardInterrupt
                if command[2] == "resolve-activity" and not self.home_resolves:
                    return "No activity found"
                providers = self.extra_homes if command[2] == "query-activities" else ()
                return "\n".join((HOME,) + providers)
            if "-d" in command:
                return "\n".join(f"{app}/.View" for app in self.navigation_apps) or "No activities found"
            if command[command.index("-a") + 1].startswith(("android.media.action.", "android.provider.action.")):
                return f"{PACKAGE}/.Camera" if self.camera_action in command else "No activities found"
        if command[0] in ("cat", "getprop", "uname") and command not in (
            ("cat", "/proc/sys/kernel/random/boot_id"), ("getprop", "ro.serialno"),
            ("getprop", "ro.build.fingerprint"), ("getprop", "ro.product.model"),
            ("getprop", "ro.build.version.sdk"),
        ):
            return ""
        return {
            ("cat", "/proc/sys/kernel/random/boot_id"): self.boot,
            ("df", "-k", "/data"): "/dev/test 5000000 3000000 2000000 60% /data",
            ("am", "get-current-user"): "0",
            ("getprop", "ro.serialno"): self.serial,
            ("getprop", "ro.build.fingerprint"): self.build,
            ("getprop", "ro.product.model"): self.model,
            ("getprop", "ro.build.version.sdk"): self.api,
            ("settings", "--user", "0", "get", "secure", "android_id"): "0123456789abcdef",
        }[command]


def cli(adb, directory, *arguments):
    output = io.StringIO()
    with patch.object(start, "run_adb", adb), patch.object(start, "ensure_adb", return_value="fake-adb"), \
            patch.object(start, "cleanup_state_dir", return_value=directory), \
            patch.object(sys, "argv", ["start.py", *map(str, arguments)]), contextlib.redirect_stdout(output):
        start.main()
    return json.loads(output.getvalue())


class CleanupTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state_dir = Path(folder.name)
        self.android = Android()

    def call(self, operation, *args):
        device, = cli(self.android.adb, self.state_dir, "discover", "--wait", "0")["devices"]
        return cli(self.android.adb, self.state_dir, operation, device["id"], *args)

    def approved(self):
        return self.call("cleanup-plan", PACKAGE)["plan_id"]

    def test_selected_package_changes_and_exact_state_restores_after_reconnect(self):
        self.android.state = 1
        def run(*args):
            return cli(self.android.adb, self.state_dir, *args)

        choice = run("discover", "--wait", "0")["devices"][0]["id"]
        self.assertEqual(run("inspect", choice)["snapshot"]["device"]["api_level"], 32)
        self.assertEqual(run("cleanup-plan", choice)["apps_to_review"], [PACKAGE])
        approval = run("cleanup-plan", choice, PACKAGE)["plan_id"]
        self.assertEqual(self.android.writes, [])
        result = run("cleanup", choice, PACKAGE, "--confirm", approval)
        self.assertEqual(self.android.state, 3)
        self.android.port, self.android.transport = "reconnected", "12"
        reconnected = run("discover", "--wait", "0")["devices"][0]["id"]
        self.assertEqual(run("cleanup-plan", reconnected)["active_receipt"], result["receipt"])
        self.assertEqual(run("rollback", reconnected, result["receipt"])["status"], "restored")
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

    def test_rollback_keeps_receipt_if_original_state_is_read_but_app_is_not_enabled(self):
        approval = self.approved()
        change = self.call("cleanup", PACKAGE, "--confirm", approval)
        self.android.state = 0
        self.android.report_enabled = False

        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.call("rollback", change["receipt"])
        self.assertEqual(self.call("cleanup-plan")["active_receipt"], change["receipt"])
        self.assertEqual(self.android.writes, ["disable-user"])

    def test_rollback_reports_exact_state_home_and_pending_owner_checks(self):
        self.android.state = 1
        approval = self.call("cleanup-plan", PACKAGE, "--keep-function", "media")["plan_id"]
        change = self.call("cleanup", PACKAGE, "--confirm", approval, "--keep-function", "media")
        self.android.home_resolves = False

        result = self.call("rollback", change["receipt"])
        self.assertEqual(result["status"], "restored")
        self.assertEqual(result["restored_state"], "enabled")
        self.assertEqual(result["home_check"], "unverified")
        self.assertEqual(result["owner_checks"], {"media": "unchecked"})

    def test_interrupted_rollback_home_check_leaves_receipt_for_readback_retry(self):
        approval = self.approved()
        change = self.call("cleanup", PACKAGE, "--confirm", approval)
        self.android.interrupt_home = True

        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as interrupted:
            self.call("rollback", change["receipt"])
        self.assertEqual(interrupted.exception.code, 130)
        self.android.interrupt_home = False
        self.assertTrue(self.call("cleanup-plan").get("active_receipt") == change["receipt"])
        self.assertEqual(self.call("rollback", change["receipt"])["home_check"], "matches")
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

    def test_only_latest_approval_works_once_even_after_rollback(self):
        first, latest = self.approved(), self.approved()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.call("cleanup", PACKAGE, "--confirm", first)
        result = self.call("cleanup", PACKAGE, "--confirm", latest)
        self.call("rollback", result["receipt"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.call("cleanup", PACKAGE, "--confirm", latest)
        self.assertEqual(self.android.writes, ["disable-user", "default-state"])

    def test_reinstalled_app_same_path_and_version_needs_new_approval(self):
        for attr, value in (("app_uid", "10235"), ("updated", "2026-02-01 01:02:03")):
            with self.subTest(attr=attr):
                old = self.approved()
                setattr(self.android, attr, value)
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    self.call("cleanup", PACKAGE, "--confirm", old)
                self.assertEqual(self.android.writes, [])

    def test_reinstalled_app_is_not_rewritten_during_rollback(self):
        result = self.call("cleanup", PACKAGE, "--confirm", self.approved())
        self.android.updated = "2026-02-01 01:02:03"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.call("rollback", result["receipt"])
        archived = self.call("archive-receipt", result["receipt"], "--confirm-reviewed")
        self.assertEqual(archived["reason"], "app_changed")
        self.assertEqual(self.android.writes, ["disable-user"])

    def test_manual_enable_after_cleanup_can_be_archived_without_a_write(self):
        result = self.call("cleanup", PACKAGE, "--confirm", self.approved())
        self.android.state = 1
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.call("rollback", result["receipt"])
        archived = self.call("archive-receipt", result["receipt"], "--confirm-reviewed")
        self.assertEqual(archived["reason"], "app_enabled_state_changed")
        self.assertEqual(self.android.writes, ["disable-user"])
        self.assertTrue(self.approved())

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

    def test_incomplete_or_unscoped_roles_stop_shortlist_plan_and_apply(self):
        valid = self.android.adb("-s", self.android.port, "shell", "dumpsys", "role", transport_id=self.android.transport)
        approval = self.approved()
        for invalid in (valid + "\n*** SERVICE 'role' DUMP TIMEOUT (10000ms) EXPIRED ***",
                        valid[:-1], valid.replace("user_id=0", "user_id=10"),
                        valid.replace("holders=", "holder="), "ROLE STATE (dumpsys role):\n{}"):
            self.android.role_dump = invalid
            for operation, args in (("cleanup-plan", ()), ("cleanup-plan", (PACKAGE,)),
                                    ("cleanup", (PACKAGE, "--confirm", approval))):
                with self.subTest(dump=invalid, operation=operation), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    self.call(operation, *args)
        self.assertEqual(self.android.writes, [])

    def test_role_held_only_in_work_profile_is_not_a_personal_role(self):
        self.android.role_dump = (
            "ROLE MANAGER STATE (dumpsys role):\n{\nuser_states=[\n"
            "{\nuser_id=10\nroles={\nname=android.app.role.BROWSER\nholders=" + PACKAGE + "\n}\n}\n"
            "{\nuser_id=0\nversion=1\npackages_hash=abc\nroles=[\n"
            "{\nname=android.app.role.BROWSER\nfallback_enabled=true\nholders=org.example.other\n}\n"
            "{\nname=android.app.role.DIALER\n}\n]\n}\n]\n}")
        self.assertEqual(self.call("cleanup-plan")["apps_to_review"], [PACKAGE])
        self.assertEqual(self.call("cleanup-plan", PACKAGE)["action"], "disable-user")

    def test_android_16_cross_profile_role_protects_holders_even_when_another_user_is_active(self):
        from androbolic.android_roles import role_holders
        from androbolic.adb_tools import CheckupError
        dump = ("ROLE MANAGER STATE (dumpsys role):\n{\nuser_states={\n"
                "user_id=0\nroles={\nname=android.app.role.BROWSER\nactive_user_id=10\n"
                "fallback_enabled=true\nholders=" + PACKAGE + "\n}\n}\n}")
        self.assertEqual(role_holders(dump), {PACKAGE})
        for value in ("unknown", "10\nactive_user_id=0", "0\nunknown_field=1", "-2", "99999999999"):
            with self.subTest(value=value), self.assertRaises(CheckupError):
                role_holders(dump.replace("active_user_id=10", "active_user_id=" + value))

    def test_camera_handler_is_excluded_and_change_rechecked(self):
        self.android.extra = ('requested permissions:\n  android.permission.CAMERA\n'
                              'queriesIntents=[Intent { act=android.media.action.IMAGE_CAPTURE }]')
        approval = self.approved()
        self.android.api = "36"
        for action in ("android.media.action.STILL_IMAGE_CAMERA", "android.media.action.IMAGE_CAPTURE",
                       "android.media.action.VIDEO_CAPTURE", "android.provider.action.MOTION_PHOTO_CAPTURE",
                       "android.provider.action.MOTION_PHOTO_CAPTURE_SECURE"):
            self.android.camera_action = action
            self.assertEqual(self.call("cleanup-plan")["apps_to_review"], [])
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.call("cleanup-plan", PACKAGE)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.call("cleanup", PACKAGE, "--confirm", approval)
        self.android.camera_action = None
        self.android.extra += "\n  android.media.action.IMAGE_CAPTURE:"
        self.assertEqual(self.call("cleanup-plan")["apps_to_review"], [])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.call("cleanup-plan", PACKAGE)
        self.assertEqual(self.android.writes, [])

    def test_timed_out_package_dump_does_not_authorise_an_app(self):
        self.android.extra += "\n*** SERVICE 'package' DUMP TIMEOUT (10000ms) EXPIRED ***"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.call("cleanup-plan", PACKAGE)

    def test_hardware_camera_button_receiver_is_protected(self):
        approval = self.approved()
        self.android.camera_button_receiver = True
        self.assertEqual(self.call("cleanup-plan")["apps_to_review"], [])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.call("cleanup", PACKAGE, "--confirm", approval)
        self.assertEqual(self.android.writes, [])

    def test_archive_stale_receipt_after_ota_requires_owner_review_and_keeps_history(self):
        change = self.call("cleanup", PACKAGE, "--confirm", self.approved())
        receipt = change["receipt"]
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.call("archive-receipt", receipt, "--confirm-reviewed")
        self.android.build += "/update"
        self.android.api = "37"
        self.assertEqual(self.call("cleanup-plan")["active_receipt"], receipt)
        for args in ((receipt,), ("wrong", "--confirm-reviewed")):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.call("archive-receipt", *args)
        self.assertEqual(self.call("archive-receipt", receipt, "--confirm-reviewed")["status"], "archived")
        self.assertEqual(self.android.writes, ["disable-user"])
        self.android.api = "36"
        self.assertNotIn("active_receipt", self.call("cleanup-plan"))
        with start.cleanup.journal(self.state_dir) as db:
            row = db.execute("SELECT plan FROM archived_cleanup WHERE receipt=?", (receipt,)).fetchone()
            self.assertEqual(json.loads(row[0])["package"], PACKAGE)
            self.assertIsNone(db.execute("SELECT receipt FROM restored_cleanup").fetchone())

    def test_archive_stale_app_requires_matching_hardware_and_confirmed_update(self):
        receipt = self.call("cleanup", PACKAGE, "--confirm", self.approved())["receipt"]
        self.android.version = "12"
        self.android.serial = "Different123"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.call("archive-receipt", receipt, "--confirm-reviewed")
        self.android.serial = "Physical123"
        result = self.call("archive-receipt", receipt, "--confirm-reviewed")
        self.assertEqual(result["reason"], "app_changed")
        self.assertEqual(self.android.writes, ["disable-user"])

    def test_hidden_app_keeps_receipt_until_its_removal_is_verified(self):
        receipt = self.call("cleanup", PACKAGE, "--confirm", self.approved())["receipt"]
        self.android.hidden = True
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.call("archive-receipt", receipt, "--confirm-reviewed")
        self.assertEqual(self.call("cleanup-plan")["active_receipt"], receipt)
        self.android.installed, self.android.retained = False, True
        result = self.call("archive-receipt", receipt, "--confirm-reviewed")
        self.assertEqual(result["reason"], "app_removed")
        self.assertEqual(self.android.writes, ["disable-user"])

    def test_android_role_with_multiple_holders_is_protected(self):
        self.android.role_holder = True
        self.android.multiple_role_holders = True
        with self.assertRaises(SystemExit) as result:
            self.call("cleanup-plan", PACKAGE)
        self.assertEqual(result.exception.code, 1)

    def test_tv_only_app_can_be_planned(self):
        self.android.tv_only = True
        self.assertEqual(self.call("cleanup-plan", PACKAGE)["action"], "disable-user")

    def test_shortlist_omits_background_apps_home_role_holders_and_navigation(self):
        self.android.tv_only = True
        self.android.extra_enabled_apps = (
            "org.example.worker", "org.example.nova", "org.example.browser", "org.example.map",
        )
        self.android.extra_launchers = (
            "org.example.nova/.Main", "org.example.browser/.Main", "org.example.map/.Main",
        )
        self.android.extra_homes = ("org.example.nova/.Main",)
        self.android.navigation_apps = ("org.example.map",)

        self.assertEqual(self.call("cleanup-plan")["apps_to_review"], [PACKAGE])
        self.assertEqual(self.android.writes, [])

    def test_shortlist_refuses_to_offer_apps_when_home_cannot_be_resolved(self):
        self.android.home_resolves = False

        with contextlib.redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
            self.call("cleanup-plan")
        self.assertIn("Could not verify the current launcher.", error.getvalue())
        self.assertEqual(self.android.writes, [])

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
