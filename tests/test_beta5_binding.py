"""Transport, per-user state and stable installation checks."""
import contextlib
import io
import unittest
from unittest.mock import patch

from androbolic import cleanup, adb_tools
from test_adb_tools import FixtureSocket
from test_cleanup import Android, PACKAGE
import test_cleanup as apps


class ProfileAndroid(Android):
    def __init__(self):
        super().__init__()
        self.user = 10
        self.requested = []
        self.owner_state = 1

    def adb(self, *args, **kwargs):
        cmd = args[3:]
        if cmd == ("am", "get-current-user"):
            return str(self.user)
        if cmd == ("dumpsys", "role"):
            return ("ROLE STATE (dumpsys role):\n{\nuser_states=[\n{\nuser_id=0\nroles={\nname=browser\n"
                    f"holders={PACKAGE}\n}}\n}}\n{{\nuser_id=10\nroles={{\nname=browser\n"
                    "holders=org.example.other\n}\n}\n]\n}")
        if cmd[:2] == ("sh", "-c"):
            script = cmd[2]
            assert '--user 10' in script and 'User 10:' in script and 'get-current-user)" = 10' in script
            assert '--user 0' not in script
        if "--user" in cmd:
            i = args.index("--user") + 1
            self.requested.append(args[i])
            args = (*args[:i], "0", *args[i + 1:])
        result = super().adb(*args, **kwargs)
        if cmd == ("dumpsys", "package", PACKAGE):
            result = result.replace("User 0:", "User 10:") + (
                f"\n    User 0: installed=true hidden=false suspended=false enabled={self.owner_state}")
        return result


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.t = apps.CleanupTests()
        self.addCleanup(self.t.doCleanups)
        self.t.setUp()

    def test_driver_explicit_opt_in_foreground_and_journal_isolation(self):
        t = self.t
        t.android = ProfileAndroid()
        args = ("--user", "10")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            t.approved()
        self.assertIn(PACKAGE, t.call("cleanup-plan", *args)["apps_to_review"])
        plan = t.call("cleanup-plan", PACKAGE, *args)
        self.assertEqual(plan["user"], "10")
        r = t.call("cleanup", PACKAGE, "--confirm", plan["plan_id"], *args)
        self.assertEqual(t.android.state, 3)
        self.assertEqual(set(t.android.requested), {"10"})
        t.android.user = 0
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            t.call("rollback", r["receipt"], *args)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            t.call("rollback", r["receipt"])
        self.assertEqual(t.android.writes, ["disable-user"])
        t.android.user = 10
        self.assertEqual(t.call("rollback", r["receipt"], *args)["status"], "restored")
        self.assertEqual(t.android.state, 0)
        checked = t.call("rollback-check", r["receipt"], *args)
        self.assertEqual(checked["user"], "10")
        self.assertTrue(checked["state_verified"])
        t.android.user = 0
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            t.call("rollback-check", r["receipt"])
        self.assertEqual(t.android.writes, ["disable-user", "default-state"])

    def test_utc_update_time_survives_timezone_but_not_new_install(self):
        t = self.t
        a = t.android
        original = a.adb
        a.api = "34"
        epoch = 1767225600000

        def checkin(*args, **kwargs):
            if args[3:] == ("dumpsys", "package", "--checkin", PACKAGE):
                return (f"pkg,{PACKAGE},{a.app_uid},{a.version},{epoch},?\n"
                        "pkg-usr,0,IbsuSlia,0,?,1767225500000\n")
            if args[3:5] == ("sh", "-c"):
                assert args[-2] == f"ms:u:{epoch},1767225500000" and "--checkin" in args[5]
                args = (*args[:-2], a.updated, args[-1])
            return original(*args, **kwargs)

        a.adb = checkin
        receipt = t.call("cleanup", PACKAGE, "--confirm", t.approved())["receipt"]
        a.updated = "2026-01-01 03:00:00"
        epoch += 1
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            t.call("rollback", receipt)
        epoch -= 1
        self.assertEqual(t.call("rollback", receipt)["status"], "restored")

    def test_legacy_android_checkin_binds_update_and_install_time(self):
        a = self.t.android
        original = a.adb
        update = 1767225600000

        def checkin(*args, **kwargs):
            if args[3:] == ("dumpsys", "package", "--checkin", PACKAGE):
                return f"pkg,{PACKAGE},{a.app_uid},{a.version},1767225500000,{update},?\n"
            return original(*args, **kwargs)

        device = cleanup.Device(checkin, (a.port, a.transport))
        device.api = 30
        plan = cleanup.prepare(device, PACKAGE)
        update += 1
        self.assertFalse(cleanup.same_installation(device, plan, cleanup.package_details(device, PACKAGE)))

    def test_missing_leading_zero_in_android_id_does_not_confuse_profiles(self):
        a = self.t.android
        original = a.adb
        value = "123456789abcdef"

        def android(*args, **kwargs):
            if args[3:] == cleanup.ANDROID_ID:
                return value
            return original(*args, **kwargs)

        device = cleanup.Device(android, (a.port, a.transport))
        self.assertEqual(device.identity[1], value)
        for value in ("0" * 16, "unknown", "abcde"):
            with self.assertRaises(cleanup.CheckupError):
                cleanup.Device(android, (a.port, a.transport))

    def test_ignore_only_volatile_role_metadata(self):
        a = self.t.android
        device = cleanup.Device(a.adb, (a.port, a.transport))
        roles = device.shell("dumpsys", "role")
        digest = cleanup.role_guard(device, PACKAGE, True)
        a.role_dump = roles.replace("user_id=0", "user_id=0\n  packages_hash=abcd123")
        self.assertEqual(cleanup.role_guard(device, PACKAGE, True), digest)
        a.role_dump = roles.replace("org.example.browser", PACKAGE)
        with self.assertRaises(cleanup.WriteRejected):
            cleanup.role_guard(device, PACKAGE, True)

    def test_duplicate_serial_selects_id_and_rechecks_serial(self):
        for observed in ("unit", "else"):
            ambiguous = FixtureSocket(b"FAIL")
            session = FixtureSocket(b"OKAYOKAYok\n__androbolic_status__0\n")
            binding = FixtureSocket(b"OKAY0004" + observed.encode())
            with patch.object(adb_tools.socket, "create_connection", side_effect=[ambiguous, session, binding]):
                if observed == "unit":
                    self.assertEqual(adb_tools.pinned_shell("unit", "3", ["id"]), "ok")
                    self.assertTrue(session.requests[1].startswith("exec:id "))
                else:
                    with self.assertRaises(adb_tools.TransportError):
                        adb_tools.pinned_shell("unit", "3", ["id"])
                    self.assertEqual(len(session.requests), 1)
                self.assertEqual(session.requests[0], "host:transport-id:3")
                self.assertEqual(binding.requests, ["host-transport-id:3:get-serialno"])
