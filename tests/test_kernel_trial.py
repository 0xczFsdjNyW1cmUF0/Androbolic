import unittest

from androbolic.adb_tools import CheckupError, TransportError
from androbolic.kernel_trial import PreconditionChanged, archive_reason, matches, prepare, write


class FixtureDevice:
    build = "brand/product/device:10/release"
    identity = ("fixture-device", "1100ab9100bbadff", build)

    def __init__(self):
        self.settings = ["5.10.100-test", "cpufreq-dt", "performance", "performance schedutil powersave ondemand",
                         "300000", "1800000", "0 1 2 3"]
        self.boot = "12345678-0000-0000-0000-000000000001"
        self.writable = True
        self.writes = []
        self.reads = []
        self.reject = False
        self.disconnect = False
        self.apply_effect = True

    def require_supported(self):
        pass

    def shell(self, *args):
        self.reads.append(args)
        if args[:2] != ("sh", "-c"):
            raise AssertionError(args)
        _, _, script, name, *values = args
        if name == "androbolic-kernel-read":
            if not self.writable:
                raise CheckupError("permissions")
            return "\0".join([*self.settings, self.boot]) + "\0"
        if name != "androbolic-kernel-write":
            raise AssertionError(args)
        identity, (policy, release, driver, governors, lower, upper, cpus, expected, target, boot) = values[:3], values[3:]
        assert identity == list(self.identity) and policy == "policy0"
        assert "am get-current-user" in script and ' > scaling_governor' in script
        if self.reject or boot != self.boot or [release, driver, expected, governors, lower, upper, cpus] != self.settings:
            return "androbolic_kernel_precondition_failed"
        self.writes.append((policy, expected, target))
        if self.apply_effect:
            self.settings[2] = target
        if self.disconnect:
            raise TransportError("test disconnect")
        return "androbolic_kernel_write_complete"


class KernelTrialTests(unittest.TestCase):
    def setUp(self):
        self.device = FixtureDevice()

    def test_reboot_invalidates_governor_even_if_the_policy_looks_identical(self):
        plan = prepare(self.device, "policy0", "schedutil")
        write(self.device, plan)
        self.device.boot = "12345678-0000-0000-0000-000000000002"
        with self.assertRaises(PreconditionChanged):
            write(self.device, plan, restore=True)
        self.assertFalse(matches(self.device, plan, applied=True))
        self.assertEqual(archive_reason(self.device, plan), "boot_changed")
        self.assertEqual(len(self.device.writes), 1)

    def test_round_trip_restores_original_governor_for_the_exact_policy(self):
        plan = prepare(self.device, "policy0", "schedutil")
        self.assertEqual(self.device.writes, [])
        self.assertEqual((plan["policy"], plan["driver"], plan["related_cpus"]), ("policy0", "cpufreq-dt", [0, 1, 2, 3]))
        self.assertTrue(matches(self.device, plan, applied=False))
        write(self.device, plan)
        self.assertTrue(matches(self.device, plan, applied=True))
        write(self.device, plan, restore=True)
        self.assertTrue(matches(self.device, plan, applied=False))
        write(self.device, plan, restore=True)
        self.assertEqual(self.device.writes, [("policy0", "performance", "schedutil"),
                                              ("policy0", "schedutil", "performance")])

    def test_rejects_bad_policy_unsupported_target_and_read_only_kernel(self):
        for policy, mode in (("../policy0", "schedutil"), ("policy00", "schedutil"),
                             ("cpu0", "schedutil"), ("policy0", "performance"), ("policy0", "userspace")):
            with self.subTest(policy=policy, mode=mode), self.assertRaises(CheckupError):
                prepare(self.device, policy, mode)
        self.assertEqual(self.device.reads, [])
        self.device.settings[3] = "performance powersave"
        with self.assertRaises(CheckupError):
            prepare(self.device, "policy0", "schedutil")
        self.device.writable = False
        with self.assertRaises(CheckupError):
            prepare(self.device, "policy0", "powersave")
        self.assertEqual(self.device.writes, [])

    def test_unverified_cpufreq_metadata_is_rejected(self):
        for column, value in ((0, "unknown"), (1, ""), (3, "performance schedutil schedutil"),
                              (4, "0"), (5, "299999"), (6, "0 1 1"), (6, "all")):
            with self.subTest(column=column, value=value):
                device = FixtureDevice()
                device.settings[column] = value
                with self.assertRaises(CheckupError):
                    prepare(device, "policy0", "schedutil")

    def test_changes_in_policy_require_manual_review(self):
        for column, value in ((0, "5.15.0-test"), (1, "other-driver"),
                              (3, "performance schedutil powersave"), (4, "400000"),
                              (5, "1500000"), (6, "0 1 2 4"), (2, "powersave")):
            with self.subTest(column=column, value=value):
                device = FixtureDevice()
                plan = prepare(device, "policy0", "schedutil")
                device.settings[column] = value
                self.assertFalse(matches(device, plan, applied=False))
                with self.assertRaises(PreconditionChanged):
                    write(device, plan)
                self.assertEqual(device.writes, [])

    def test_incomplete_or_garbled_profile_stops_before_writing(self):
        plan = prepare(self.device, "policy0", "schedutil")
        self.device.settings.pop()
        with self.assertRaises(CheckupError):
            write(self.device, plan)
        self.assertEqual(self.device.writes, [])

    def test_journal_can_distinguish_rejected_from_uncertain_write(self):
        plan = prepare(self.device, "policy0", "schedutil")
        self.device.reject = True
        with self.assertRaises(PreconditionChanged):
            write(self.device, plan)
        self.assertEqual(self.device.writes, [])
        self.device.reject = False
        self.device.disconnect = True
        with self.assertRaises(TransportError):
            write(self.device, plan)
        self.assertTrue(matches(self.device, plan, applied=True))

    def test_failed_runtime_confirmation_is_not_a_precondition_rejection(self):
        plan = prepare(self.device, "policy0", "schedutil")
        self.device.apply_effect = False
        with self.assertRaises(CheckupError) as raised:
            write(self.device, plan)
        self.assertNotIsInstance(raised.exception, PreconditionChanged)
        self.assertEqual(len(self.device.writes), 1)

    def test_rollback_leaves_an_independent_governor_alone(self):
        plan = prepare(self.device, "policy0", "schedutil")
        write(self.device, plan)
        self.device.settings[2] = "ondemand"
        with self.assertRaises(PreconditionChanged):
            write(self.device, plan, restore=True)
        self.assertEqual(self.device.settings[2], "ondemand")
        self.assertEqual(len(self.device.writes), 1)

    def test_archive_reason_requires_observable_kernel_or_governor_change(self):
        plan = prepare(self.device, "policy0", "schedutil")
        self.assertIsNone(archive_reason(self.device, plan))
        write(self.device, plan)
        self.assertIsNone(archive_reason(self.device, plan))
        self.device.settings[2] = "ondemand"
        self.assertEqual(archive_reason(self.device, plan), "governor_changed")
        self.device.settings[4] = "200000"
        self.assertEqual(archive_reason(self.device, plan), "policy_changed")
        self.device.settings[0] = "5.15.0-test"
        self.assertEqual(archive_reason(self.device, plan), "kernel_changed")
        self.assertEqual(len(self.device.writes), 1)


if __name__ == "__main__":
    unittest.main()
