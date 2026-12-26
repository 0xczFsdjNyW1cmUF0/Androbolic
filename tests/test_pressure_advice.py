"""Independent app attribution and system-wide pressure indicators."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from androbolic import resource_scan
from test_cleanup import cli, PACKAGE
from test_kernel_trial import FixtureDevice
from test_resource_scan import ScanAndroid, frame
from test_system_profile import SWAP, BATTERY


class ObservedAndroid(ScanAndroid):
    def __init__(self):
        super().__init__()
        self.cpu = ["4.10", "3.20"]
        self.io = ["0.00", "0.00"]
        self.status = [0, 0]
        self.power = [False, False]
        self.kernel = FixtureDevice()
        self.kernel.settings[2] = "powersave"
        self.kernel.identity = self.serial, "0123456789abcdef", self.build
        self.storage = "/dev/test 5000000 4800000 200000 96% /data"
        self.characteristics = "tablet"

    def adb(self, *args, **kwargs):
        cmd = args[3:]
        if cmd == ("cat", "/proc/pressure/cpu"):
            return "some avg10=" + self.cpu.pop(0)
        if cmd == ("cat", "/proc/pressure/io"):
            return "some avg10=" + self.io.pop(0)
        if cmd == ("cat", "/proc/swaps"):
            return SWAP
        if cmd == ("dumpsys", "battery"):
            return BATTERY.replace("USB powered: false", "USB powered: " + str(self.power.pop(0)).lower())
        if cmd == ("dumpsys", "thermalservice"):
            return "HAL Ready: true\nIsStatusOverride: false\nThermal Status: " + str(self.status.pop(0))
        if cmd == ("df", "-k", "/data"):
            return self.storage
        if cmd == ("getprop", "ro.build.characteristics"):
            return self.characteristics
        if cmd[:2] == ("sh", "-c"):
            if len(cmd) == 3 and "ANDROBOLIC-KERNEL-1" in cmd[2]:
                return "\0".join(["ANDROBOLIC-KERNEL-1", "policy0", *self.kernel.settings[1:6],
                                  "END", "observed", "unavailable", ""])
            if cmd[3] in ("androbolic-kernel-read", "androbolic-kernel-write"):
                return self.kernel.shell(*cmd)
        if cmd in (("ps",), ("settings", "get", "global", "window_animation_scale")):
            return ""
        return super().adb(*args, **kwargs)


class AdviceTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.device = ObservedAndroid()
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]
        timer = patch.object(resource_scan.time, "sleep")
        timer.start()
        self.addCleanup(timer.stop)

    def command(self, *args):
        return cli(self.device.adb, self.folder, *args)

    def inspect(self):
        result = self.command("resource-scan", self.choice, "--system")
        self.assertFalse(self.device.writes or self.device.kernel.writes or self.device.appops_writes)
        return result

    def test_cpu_and_memory_are_correlated_with_app_only_when_independently_attributed(self):
        self.device.available = 180000
        self.device.io = ["2.20", "0.00"]
        result = self.inspect()
        observed = result["system"]
        self.assertEqual(observed["patterns"], {"cpu": "both", "memory": "both", "io": "one",
                                                "low_storage": "both"})
        self.assertIn("storage-scan", observed["next_checks"])
        self.assertIsNone(observed["system_trial"])
        self.assertEqual(result["findings"][0]["package"], PACKAGE)
        self.assertEqual(result["findings"][0]["next_plan"], "background-plan")
        self.assertFalse(result["speedup_measured"])

    def test_temperature_or_power_change_defers_every_recommendation(self):
        self.device.status = [0, 1]
        self.device.power = [True, False]
        result = self.inspect()
        self.assertCountEqual(result["system"]["defer"], ["thermal_mitigation", "power_changed"])
        self.assertIsNone(result["findings"][0]["next_plan"])
        self.assertEqual(result["findings"][0]["decision"], "repeat_when_stable")
        self.assertIsNone(result["system"]["system_trial"])

    def test_idle_process_and_swap_usage_alone_do_not_create_memory_evidence(self):
        self.device.frames = [frame(i, 1) for i in range(4)]
        self.device.cpu = ["0.00", "invalid"]
        self.device.io = ["4.00", "3.00"]
        self.device.storage = "unknown"
        result = self.inspect()
        self.assertFalse(result["findings"])
        self.assertIsNone(result["system"]["system_trial"])
        self.assertEqual(result["system"]["patterns"], {"cpu": "unknown", "memory": "neither",
                                                         "io": "both", "low_storage": "unknown"})
        self.assertIn("compare_local_io", result["system"]["next_checks"])

    def test_only_a_verified_writable_policy_can_be_selected_for_isolated_cpu_wait(self):
        self.device.frames = [frame(i, 1) for i in range(4)]
        self.device.storage = "/dev/test 5000000 3000000 2000000 60% /data"
        result = self.inspect()
        self.assertEqual(result["system"]["system_trial"],
                         {"next_plan": "governor-plan", "policy": "policy0", "previous": "powersave",
                          "value": "schedutil", "requires_baseline": True, "rollback": "rollback"})
        self.assertFalse(result["findings"])
        self.assertNotIn("plan_id", str(result))

    def test_interrupted_battery_or_thermal_response_cannot_qualify_a_policy(self):
        from androbolic import system_profile
        self.device.storage = "/dev/test 5000000 3000000 2000000 60% /data"
        def partial(*command):
            output = self.device.adb("-s", self.device.port, "shell", *command, transport_id=self.device.transport)
            if command == ("dumpsys", service):
                return output + "\nDUMP TIMEOUT (10000ms) of " + service
            return output
        for service, key in (("battery", "external_power"), ("thermalservice", "thermal_status")):
            with self.subTest(service=service):
                self.assertIsNone(system_profile.snapshot(partial, 32)[key])

    def test_governor_is_not_proposed_on_denial_missing_thermal_or_competing_bottleneck(self):
        from androbolic import system_profile
        device = self.device.kernel
        policy = {"id": "policy0", "governor": "powersave", "available_governors": ["powersave", "schedutil"]}
        device.writable = False
        self.assertIsNone(system_profile.governor(device, [policy]))
        device.writable = True
        device.settings[2] = "ondemand"
        self.assertIsNone(system_profile.governor(device, [policy]))
        self.device.status = [0, None]
        self.device.frames = [frame(i, 1) for i in range(4)]
        self.assertIsNone(self.inspect()["system"]["system_trial"])

    def test_missing_readings_are_unknown_and_cannot_create_a_system_trial(self):
        self.device.cpu = ["", ""]
        self.device.io = ["", ""]
        self.device.status = [None, None]
        self.device.frames = [frame(i, 1) for i in range(4)]
        report = self.inspect()["system"]
        self.assertEqual(report["patterns"]["io"], "unknown")
        self.assertIsNone(report["system_trial"])
