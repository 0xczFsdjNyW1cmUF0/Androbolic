"""Verify profile evidence, workload choices and offline emulator history."""
import json
import unittest

from androbolic import batch, cleanup, reuse, start
from test_generations import OldAndroid
from test_workload import offline


class LegacyProfiles(unittest.TestCase):
    def test_box_output_has_different_required_checks_to_tv_input(self):
        plan = offline(batch, "plan", "--api-level", 10, "--device-type", "box", "--purpose", "playback",
                       "--ram-mib", 256)["reuse"]
        required = set(plan["keep_functions"])
        self.assertEqual(required, {"home", "hdmi-output", "network", "media", "remote-buttons", "casting"})
        self.assertLessEqual(required, set(cleanup.OWNER_FUNCTIONS))
        self.assertNotIn("hdmi-output", reuse.review_checks(device_type="tv"))
        self.assertTrue(plan["workload"]["manual_only"])
        source = OldAndroid()
        source.responses["getprop ro.build.characteristics"] = "tv"
        extra = batch.inspect(source, device_type="box")["reuse"]
        self.assertLessEqual(required | {"hdmi-input"}, set(extra["keep_functions"]))
        self.assertFalse(extra["live_writes"])

    def test_resume_and_reference_tasks_are_reversible_without_settings(self):
        for api in (1, 10, 15, 21, 23, 24, 36, 37):
            for purpose in ("reference", "resume"):
                report = batch.inspect(OldAndroid(str(api)), purpose=purpose, device_type="reader")
                plan = report["reuse"]["workload"]
                self.assertIn("original", plan["restore"].lower())
                self.assertTrue(plan["alternative"])
                self.assertFalse(plan["live_writes"])
                self.assertIn("remote-buttons", report["reuse"]["keep_functions"])
                self.assertIn("home", report["reuse"]["keep_functions"])

    def test_cpu_and_backing_device_are_observed_independently_of_rom_hints(self):
        source = OldAndroid()
        source.responses.update({"cat /proc/cpuinfo": "Processor : ARMv6-compatible processor rev 7\nSerial : PRIVATE",
                                 "cat /sys/devices/system/cpu/online": "0-1",
                                 "cat /proc/mounts": "/dev/block/mmcblk0p3 /data ext4 rw 0 0",
                                 "cat /sys/block/mmcblk0/queue/scheduler": "noop [deadline] cfq",
                                 "cat /sys/block/mmcblk0/device/type": "MMC"})
        plan = batch.inspect(source, purpose="reference")["reuse"]
        hw = plan["workload"]["hardware"]
        self.assertEqual((hw["cpu_profile"], hw["online_cpus"]), ("armv6", 2))
        self.assertEqual(hw["storage_profile"], "mmc")
        self.assertEqual(hw["data_scheduler"], "deadline")
        self.assertIn("local", hw["storage_test"].lower())
        self.assertEqual(hw["runtime_hint"], "dalvik")
        self.assertFalse(hw["latency_measured"])
        self.assertNotIn("/dev/", str(hw))
        self.assertNotIn("PRIVATE", json.dumps(plan))

    def test_legacy_processor_suffixes_and_abi_are_kept_separate(self):
        source = OldAndroid("10")
        for label, expected in (("ARMv5TEJ-compatible processor", "armv5"),
                                ("ARMv6l processor", "armv6"), ("ARMv7 Processor rev 2", "armv7"),
                                ("ARMv70 example", None)):
            source.responses["cat /proc/cpuinfo"] = "Processor : " + label
            hw = batch.inspect(source)["reuse"]["workload"]["hardware"]
            self.assertEqual(hw["cpu_profile"], expected)
            self.assertEqual(hw["abi"], "armeabi")
        source.responses["getprop ro.product.cpu.abi"] = "mips"
        source.responses["cat /proc/cpuinfo"] = "system type : PRIVATE"
        hardware = batch.inspect(source)["reuse"]["workload"]["hardware"]
        self.assertEqual(hardware["abi"], "mips")
        self.assertIn("decode", hardware["cpu_test"])
        self.assertIsNone(hardware["cpu_profile"])

    def test_unknown_mapper_ambiguous_cpu_or_foreign_scheduler_stays_unknown(self):
        source = OldAndroid("21")
        source.responses.update({"cat /proc/cpuinfo": "Processor : ARMv6 processor\nProcessor : ARMv7 processor",
                                 "cat /sys/devices/system/cpu/online": "0-2,1-7",
                                 "cat /proc/mounts": "/dev/block/dm-1 /data f2fs rw 0 0",
                                 "cat /sys/block/mmcblk0/queue/scheduler": "noop [cfq]",
                                 "getprop persist.sys.dalvik.vm.lib.2": "libart.so"})
        plan = batch.inspect(source)["reuse"]["workload"]
        hw = plan["hardware"]
        for field in ("online_cpus", "cpu_profile", "data_scheduler", "storage_profile", "runtime_hint"):
            self.assertIsNone(hw[field], field)
        self.assertIsNone(plan["cpu_hint"])
        source.responses["cat /proc/mounts"] = "/dev/block/sda7 /data ext4 rw 0 0"
        self.assertEqual(batch.inspect(source)["reuse"]["workload"]["hardware"]["storage_profile"], "sd_block")
        self.assertIsNone(batch.inspect(source)["reuse"]["workload"]["hardware"]["data_scheduler"])

    def test_mounted_device_is_never_an_untrusted_shell_operand(self):
        source = OldAndroid("15")
        source.responses["cat /proc/mounts"] = "/dev/block/PRIVATE;false /data f2fs rw 0 0"
        hw = batch.inspect(source)["reuse"]["workload"]["hardware"]
        self.assertIsNone(hw["storage_profile"])
        self.assertFalse(any("PRIVATE" in command for command in source.calls))

    def test_verified_legacy_avd_observations_are_offline_and_do_not_match_real_firmware(self):
        library = offline(start, "firmware-catalog")
        self.assertEqual(library["physical_builds"], 0)
        self.assertFalse(library["live_writes"])
        rows = {r["api_level"]:r for r in library["observations"]}
        self.assertEqual(set(rows), {10, 19, 21, 23, 25, 34, 36})
        self.assertEqual(len(rows), len(library["observations"]))
        for api, row in rows.items():
            selected = offline(start, "firmware-catalog", "--api-level", api)
            self.assertEqual(selected["observations"], [row])
            self.assertFalse(row["firmware_match"] or row["write_authorized"])
            self.assertTrue(row["emulator_only"])
            self.assertRegex(row["source"], r"^https://github\.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/\d+/job/\d+$")
            self.assertIn(row, batch.build_batch({"api_level": api})["reuse"]["emulator_observations"])
        self.assertEqual(rows[23]["observation"], rows[21]["observation"])
        self.assertEqual(rows[10]["observation"], "settings_reopen_per_launch_flag")
        self.assertEqual(offline(start, "firmware-catalog", "--api-level", 17)["observations"], [])
        self.assertEqual(reuse.plan({})["emulator_observations"], [])
