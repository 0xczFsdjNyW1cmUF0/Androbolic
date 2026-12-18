import unittest

from androbolic.adb_tools import CheckupError
from androbolic import kernel_resources as kernel


DISK = "/sys/devices/platform/controller/block/mmcblk1"
BOOT = "a43221ab-62e8-496a-9821-0c5deff343d8"


class Shell:
    build = "brand/stock/model:15/build/debug"
    identity = ("device1", "abcdeffedcba0123", build)

    def __init__(self):
        self.memory = "60"
        self.scheduler = "none [bfq] mq-deadline kyber"
        self.boot = BOOT
        self.release = "6.1.15-android15"
        self.resource = DISK
        self.number = "179:32"
        self.calls = []
        self.writable = True
        self.reject_write = False
        self.change = True

    def require_supported(self):
        pass

    def shell(self, *args):
        self.calls.append(args)
        name, fields = args[3], args[4:]
        if name == "androbolic-resource-read":
            action, _, mode = fields
            if mode == "writable" and not self.writable:
                raise CheckupError("not writable")
            state = ("/proc/sys/vm/swappiness", "", self.memory) if action == "swappiness" else (
                self.resource, self.number, self.scheduler)
            return "\0".join((self.release, self.boot, *state, ""))
        if name != "androbolic-resource-write":
            raise AssertionError(args)
        identity = fields[:3]
        action, _, release, boot, resource, number, before, target = fields[3:]
        assert identity == self.identity and release == self.release and boot == self.boot
        assert (resource, number, before) == (("/proc/sys/vm/swappiness", "", self.memory)
                                             if action == "swappiness" else
                                             (self.resource, self.number, self.scheduler))
        if self.reject_write or not self.writable:
            return "androbolic_resource_precondition_failed"
        if self.change:
            if action == "swappiness":
                self.memory = target
            else:
                choices = [item.strip("[]") for item in self.scheduler.split()]
                choices.remove(target)
                self.scheduler = " ".join((f"[{target}]", *choices))
        return "androbolic_resource_write_complete"


class KernelResourceTests(unittest.TestCase):
    def test_long_disk_path_cannot_leave_an_oversized_rollback(self):
        device = Shell()
        device.identity = ("s" * 24, "0" * 16, "device/" + "f" * 160)
        device.resource = "/sys/devices/platform/" + ("a" * 42 + "/") * 9 + "b" * 22 + "/block/mmcblk1"
        device.scheduler = "none bfq [mq-deadline] kyber"
        with self.assertRaises(CheckupError):
            kernel.prepare(device, "io-scheduler", "mmcblk1", "bfq")
        self.assertEqual(device.scheduler, "none bfq [mq-deadline] kyber")

    def test_resource_commands_fit_the_transport_in_both_directions(self):
        from unittest.mock import patch, MagicMock
        from androbolic import adb_tools

        for action, selector, target in (("swappiness", "vm", 29), ("io-scheduler", "mmcblk1", "mq-deadline")):
            with self.subTest(action=action):
                device = Shell()
                device.identity = ("s" * 24, "0" * 16, "device/" + "f" * 160)
                plan = kernel.prepare(device, action, selector, target)
                kernel.write(device, plan)
                kernel.write(device, plan, restore=True)
                for command in device.calls:
                    socket = MagicMock()
                    socket.recv.side_effect = [b"OKAY", (1).to_bytes(8, "little"), b"OKAY",
                                               b"ok\n__androbolic_status__0\n", b""]
                    with patch.object(adb_tools, "connect_local", return_value=(socket, None)), \
                            patch.object(adb_tools, "check_serial"):
                        self.assertEqual(adb_tools.pinned_shell("fixture", "1", command), "ok")

    def test_swappiness_captures_type_guard_readback_and_exact_rollback(self):
        device = Shell()
        plan = kernel.prepare(device, "swappiness", "vm", 29)
        self.assertEqual((plan["previous"], plan["value"], plan["boot_id"]), (60, 29, BOOT))
        self.assertTrue(kernel.matches(device, plan, applied=False))
        kernel.write(device, plan)
        self.assertEqual(device.memory, "29")
        self.assertTrue(kernel.matches(device, plan, applied=True))
        kernel.write(device, plan, restore=True)
        self.assertEqual(device.memory, "60")
        self.assertTrue(kernel.matches(device, plan, applied=False))

    def test_scheduler_reordering_and_original_outside_target_allowlist(self):
        device = Shell()
        device.scheduler = "none bfq mq-deadline [kyber]"
        plan = kernel.prepare(device, "io-scheduler", "mmcblk1", "mq-deadline")
        self.assertEqual(plan["previous"], "kyber")
        self.assertEqual(plan["available"], ["bfq", "kyber", "mq-deadline", "none"])
        self.assertEqual((plan["resource"], plan["device_number"]), (DISK, "179:32"))
        kernel.write(device, plan)
        self.assertTrue(kernel.matches(device, plan, applied=True))
        kernel.write(device, plan, restore=True)
        self.assertTrue(kernel.matches(device, plan, applied=False))

    def test_rejects_bad_request_before_any_shell_command(self):
        invalid = (
            ("swappiness", "/proc/sys/vm/swappiness", 29), ("swappiness", "vm", True),
            ("swappiness", "vm", "29"), ("swappiness", "vm", 101),
            ("io-scheduler", "../mmcblk1", "none"), ("io-scheduler", "dm-0", "none"),
            ("io-scheduler", "mmcblk1p1", "none"), ("io-scheduler", "loop1", "none"),
            ("io-scheduler", "mmcblk1", "kyber"), ("io-scheduler", "mmcblk1", "none\n"),
            ("arbitrary", "vm", 29),
        )
        for action, selector, target in invalid:
            with self.subTest(action=action, selector=selector, target=target):
                device = Shell()
                with self.assertRaises(CheckupError):
                    kernel.prepare(device, action, selector, target)
                self.assertEqual(device.calls, [])

    def test_fails_closed_for_invalid_state_unwritable_and_noop(self):
        cases = (
            ("memory", "200", "swappiness", "vm", 99),
            ("memory", "059", "swappiness", "vm", 99),
            ("writable", False, "swappiness", "vm", 99),
            ("memory", "60", "swappiness", "vm", 60),
            ("scheduler", "[none] [bfq] mq-deadline", "io-scheduler", "mmcblk1", "mq-deadline"),
            ("scheduler", "none [bfq] bfq mq-deadline", "io-scheduler", "mmcblk1", "mq-deadline"),
            ("scheduler", "none [bfq]", "io-scheduler", "mmcblk1", "mq-deadline"),
            ("number", "179:32\n177:12", "io-scheduler", "mmcblk1", "mq-deadline"),
            ("resource", "/sys/devices/virtual/block/mmcblk1", "io-scheduler", "mmcblk1", "mq-deadline"),
            ("resource", "/sys/devices/fake/../block/mmcblk1", "io-scheduler", "mmcblk1", "mq-deadline"),
            ("resource", "/sys/devices/controller/block/mmcblk2", "io-scheduler", "mmcblk1", "mq-deadline"),
        )
        for field, value, action, selector, target in cases:
            with self.subTest(field=field, value=value):
                device = Shell()
                setattr(device, field, value)
                with self.assertRaises(CheckupError):
                    kernel.prepare(device, action, selector, target)

    def test_refuses_any_drift_and_classifies_external_state_without_write(self):
        cases = (
            ("number", "179:33", "resource_changed"), ("boot", "b" + BOOT[1:], "boot_changed"),
            ("resource", "/sys/devices/platform/other/block/mmcblk1", "resource_changed"),
            ("release", "6.1.16-android15", "kernel_changed"),
            ("scheduler", "none bfq mq-deadline [kyber]", "value_changed"),
        )
        for field, value, reason in cases:
            with self.subTest(field=field, value=value):
                device = Shell()
                plan = kernel.prepare(device, "io-scheduler", "mmcblk1", "mq-deadline")
                setattr(device, field, value)
                self.assertFalse(kernel.matches(device, plan, applied=False))
                self.assertEqual(kernel.archive_reason(device, plan), reason)
                with self.assertRaises(kernel.PreconditionChanged):
                    kernel.write(device, plan)
                self.assertTrue(all(call[3] == "androbolic-resource-read" for call in device.calls))

    def test_rejection_inside_shell_and_uncertain_readback_differ(self):
        device = Shell()
        plan = kernel.prepare(device, "swappiness", "vm", 29)
        device.reject_write = True
        with self.assertRaises(kernel.PreconditionChanged):
            kernel.write(device, plan)
        self.assertEqual(device.memory, "60")
        device.reject_write = False
        device.change = False
        with self.assertRaises(CheckupError) as caught:
            kernel.write(device, plan)
        self.assertNotIsInstance(caught.exception, kernel.PreconditionChanged)

    def test_already_restored_is_idempotent(self):
        device = Shell()
        plan = kernel.prepare(device, "swappiness", "vm", 29)
        kernel.write(device, plan, restore=True)
        self.assertTrue(all(call[3] == "androbolic-resource-read" for call in device.calls))


if __name__ == "__main__":
    unittest.main()
