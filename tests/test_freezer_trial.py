import unittest

from androbolic.adb_tools import CheckupError, TransportError
from androbolic.freezer_trial import PreconditionChanged, archive_reason, matches, observe_runtime, prepare, write


class FixtureDevice:
    def __init__(self):
        self.api = 32
        self.build = "fixture/build"
        self.identity = ("Serial", "private-android-id", self.build)
        self.override = "device_default"
        self.device_config = "false"
        self.runtime = "CachedAppOptimizer settings\n  use_freezer=false\n  Apps frozen: 1"
        self.writes = []
        self.guard_rejects = False
        self.ignore_write = False
        self.disconnected_after_write = False

    def require_supported(self):
        if self.api not in range(24, 37):
            raise CheckupError("Unsupported API")

    def shell(self, *args):
        if args == ("settings", "get", "global", "cached_apps_freezer"):
            return self.override
        if args == ("device_config", "get", "activity_manager_native_boot", "use_freezer"):
            return self.device_config
        if args == ("dumpsys", "activity", "settings"):
            return self.runtime
        if args[:2] == ("sh", "-c"):
            _, _, guard, _, serial, android_id, build, api, previous, flag, target = args
            assert (serial, android_id, build, api) == (*self.identity, str(self.api))
            assert "settings put global cached_apps_freezer" in guard
            assert "device_config put" not in guard
            if self.guard_rejects or (previous, flag) != (self.override, self.device_config):
                return "androbolic_precondition_failed"
            self.writes.append(target)
            if not self.ignore_write:
                self.override = target
            if self.disconnected_after_write:
                raise TransportError("Fixture connection interrupted.")
            return "androbolic_freezer_changed"
        raise AssertionError(args)


class FreezerTrialTests(unittest.TestCase):
    def setUp(self):
        self.device = FixtureDevice()

    def test_explicit_setting_round_trip_does_not_change_device_config_or_runtime(self):
        plan = prepare(self.device, "enabled")
        self.assertEqual(plan, {"setting": "cached_apps_freezer", "previous": "device_default",
                                "value": "enabled", "device_config": "false", "runtime_before": False,
                                "build": self.device.build})
        self.device.runtime = self.device.runtime.replace("frozen: 1", "frozen: 4")
        self.assertEqual(prepare(self.device, "enabled"), plan)
        self.assertEqual(observe_runtime(self.device), {"activity_manager_enabled": False, "frozen_process_count": 4})
        write(self.device, plan)
        self.assertTrue(matches(self.device, plan, applied=True))
        self.assertIs(observe_runtime(self.device)["activity_manager_enabled"], False)
        self.assertEqual(self.device.device_config, "false")
        write(self.device, plan, restore=True)
        write(self.device, plan, restore=True)
        self.assertTrue(matches(self.device, plan, applied=False))
        self.assertEqual(self.device.writes, ["enabled", "device_default"])

    def test_can_disable_when_old_observation_and_flag_possible(self):
        self.device.override = "enabled"
        self.device.device_config = "null"
        self.device.runtime = "CachedAppOptimizer settings\n use_freezer=true"
        plan = prepare(self.device, "disabled")
        self.assertIs(plan["runtime_before"], True)
        self.assertEqual(plan["device_config"], "null")
        write(self.device, plan)
        self.assertEqual(self.device.override, "disabled")
        write(self.device, plan, restore=True)
        self.assertEqual(self.device.override, "enabled")

    def test_rejects_unset_malformed_absent_capability_and_old_api(self):
        for override, flag, runtime, api in (
            ("null", "true", self.device.runtime, 32),
            ("disabled", "denied", self.device.runtime, 32),
            ("disabled", "true", "use_freezer=true", 32),
            ("disabled", "true", "CachedAppOptimizer settings\n use_freezer=true\nDUMP TIMEOUT", 32),
            ("disabled", "true", self.device.runtime, 29),
            ("disabled", "true", self.device.runtime, 37),
        ):
            self.device.override, self.device.device_config, self.device.runtime, self.device.api = (
                override, flag, runtime, api,
            )
            with self.subTest(override=override, flag=flag, runtime=runtime, api=api), self.assertRaises(CheckupError):
                prepare(self.device, "enabled")
        self.assertEqual(self.device.writes, [])

    def test_no_write_when_firmware_config_or_shell_precondition_changes(self):
        plan = prepare(self.device, "enabled")
        self.device.build = "other/build"
        with self.assertRaises(PreconditionChanged):
            write(self.device, plan)
        self.device.build = plan["build"]
        self.device.device_config = "true"
        with self.assertRaises(PreconditionChanged):
            write(self.device, plan)
        self.device.device_config = plan["device_config"]
        self.device.guard_rejects = True
        with self.assertRaises(PreconditionChanged):
            write(self.device, plan)
        self.assertEqual(self.device.writes, [])

    def test_external_setting_or_flag_prevents_rollback_and_can_be_archived(self):
        plan = prepare(self.device, "enabled")
        write(self.device, plan)
        self.device.override = "disabled"
        with self.assertRaises(PreconditionChanged):
            write(self.device, plan, restore=True)
        self.assertEqual(archive_reason(self.device, plan), "freezer_setting_changed")
        self.device.override = plan["value"]
        self.device.device_config = "true"
        with self.assertRaises(PreconditionChanged):
            write(self.device, plan, restore=True)
        self.assertEqual(archive_reason(self.device, plan), "freezer_device_config_changed")
        self.assertEqual(self.device.writes, ["enabled"])

    def test_unknown_readback_and_link_loss_not_reported_as_no_write(self):
        plan = prepare(self.device, "enabled")
        self.device.ignore_write = True
        with self.assertRaises(CheckupError) as error:
            write(self.device, plan)
        self.assertNotIsInstance(error.exception, PreconditionChanged)
        self.device.ignore_write = False
        self.device.disconnected_after_write = True
        with self.assertRaises(TransportError):
            write(self.device, plan)
        self.assertEqual(self.device.override, "enabled")
        self.device.disconnected_after_write = False
        write(self.device, plan, restore=True)
        self.assertEqual(self.device.override, "device_default")


if __name__ == "__main__":
    unittest.main()
