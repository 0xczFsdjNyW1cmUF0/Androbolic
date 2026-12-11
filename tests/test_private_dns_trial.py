import unittest

from androbolic.adb_tools import CheckupError, TransportError
from androbolic.private_dns_trial import PreconditionChanged, archive_reason, matches, prepare, write


OLD = "Original.example.test"
NEW = "alternate.example.test"


class FixtureDevice:
    def __init__(self):
        self.api = 32
        self.build = "fixture/build"
        self.identity = ("Serial", "private-android-id", self.build)
        self.settings = {"private_dns_mode": "hostname", "private_dns_specifier": OLD}
        self.writes = []
        self.remote_guard_rejects = False
        self.disconnected_after_write = False
        self.ignore_write = False

    def require_supported(self):
        if self.api not in range(24, 37):
            raise CheckupError("Unsupported API")

    def shell(self, *args):
        if args[:3] == ("settings", "get", "global"):
            return self.settings[args[3]]
        if args[:2] == ("sh", "-c"):
            _, _, guard, _, serial, android_id, build, api, previous, target = args
            assert (serial, android_id, build, api) == (*self.identity, str(self.api))
            assert 'settings put global private_dns_specifier' in guard
            if self.remote_guard_rejects or self.settings != {
                "private_dns_mode": "hostname", "private_dns_specifier": previous,
            }:
                return "androbolic_precondition_failed"
            self.writes.append(target)
            if not self.ignore_write:
                self.settings["private_dns_specifier"] = target
            if self.disconnected_after_write:
                raise TransportError("Fixture connection interrupted.")
            return "androbolic_private_dns_changed"
        raise AssertionError(args)


class PrivateDnsTrialTests(unittest.TestCase):
    def setUp(self):
        self.device = FixtureDevice()

    def test_exact_provider_and_strict_mode_after_apply_and_rollback(self):
        plan = prepare(self.device, "Alternate.example.TEST")
        self.assertEqual(plan, {"setting": "private_dns_specifier", "previous": OLD, "value": NEW,
                                "build": self.device.build})
        self.assertEqual(self.device.writes, [])
        self.assertTrue(matches(self.device, plan, applied=False))
        write(self.device, plan)
        self.assertTrue(matches(self.device, plan, applied=True))
        self.assertEqual(self.device.settings, {"private_dns_mode": "hostname", "private_dns_specifier": NEW})
        write(self.device, plan, restore=True)
        write(self.device, plan, restore=True)
        self.assertTrue(matches(self.device, plan, applied=False))
        self.assertEqual(self.device.writes, [NEW, OLD])

    def test_requires_existing_explicit_provider_and_supported_api(self):
        for mode, hostname, api in (("opportunistic", OLD, 32), ("off", OLD, 32), ("hostname", "null", 32),
                                    ("hostname", OLD, 27), ("hostname", OLD, 37)):
            self.device.settings.update(private_dns_mode=mode, private_dns_specifier=hostname)
            self.device.api = api
            with self.subTest(mode=mode, hostname=hostname, api=api), self.assertRaises(CheckupError):
                prepare(self.device, NEW)
        self.assertEqual(self.device.writes, [])

    def test_rejects_invalid_and_unchanged_new_endpoint(self):
        for hostname in ("https://resolver.example", "1.1.1.1", "localhost", "a.example:853",
                         "foo.example\n", OLD.lower(), None):
            with self.subTest(hostname=hostname), self.assertRaises(CheckupError):
                prepare(self.device, hostname)

    def test_guard_rejects_binding_or_state_change_with_no_write(self):
        plan = prepare(self.device, NEW)
        self.device.build = "different/build"
        with self.assertRaises(PreconditionChanged):
            write(self.device, plan)
        self.device.build = plan["build"]
        self.device.remote_guard_rejects = True
        with self.assertRaises(PreconditionChanged):
            write(self.device, plan)
        self.assertEqual(self.device.writes, [])

    def test_does_not_replace_an_external_setting_even_on_rollback(self):
        plan = prepare(self.device, NEW)
        write(self.device, plan)
        self.device.settings["private_dns_specifier"] = "elsewhere.example.test"
        with self.assertRaises(PreconditionChanged):
            write(self.device, plan, restore=True)
        self.assertFalse(matches(self.device, plan, applied=True))
        self.assertEqual(archive_reason(self.device, plan), "private_dns_changed")
        self.device.settings.update(private_dns_mode="off", private_dns_specifier=NEW)
        with self.assertRaises(PreconditionChanged):
            write(self.device, plan, restore=True)
        self.assertEqual(archive_reason(self.device, plan), "private_dns_changed")
        self.device.settings.update(private_dns_mode="null")
        self.assertIsNone(archive_reason(self.device, plan))
        self.assertEqual(self.device.writes, [NEW])

    def test_lost_transport_and_failed_readback_are_not_no_write_rejections(self):
        plan = prepare(self.device, NEW)
        self.device.ignore_write = True
        with self.assertRaises(CheckupError) as error:
            write(self.device, plan)
        self.assertNotIsInstance(error.exception, PreconditionChanged)
        self.device.ignore_write = False
        self.device.disconnected_after_write = True
        with self.assertRaises(TransportError):
            write(self.device, plan)
        self.assertEqual(self.device.settings["private_dns_specifier"], NEW)
        self.device.disconnected_after_write = False
        self.assertIsNone(archive_reason(self.device, plan))
        write(self.device, plan, restore=True)
        self.assertEqual(self.device.settings["private_dns_specifier"], OLD)


if __name__ == "__main__":
    unittest.main()
