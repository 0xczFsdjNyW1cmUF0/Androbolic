import importlib
import importlib.util
import os
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


class CheckupTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec("androbolic.checkup"), "checkup CLI is missing")
        return importlib.import_module("androbolic.checkup")

    def snapshot(self):
        checkup = self.module()
        serial = "unit-private-serial"
        replies = {
            ("devices",): f"List of devices attached\n{serial}\tdevice\n",
            ("getprop", "ro.product.manufacturer"): "Demo",
            ("getprop", "ro.product.model"): "Demo TV",
            ("getprop", "ro.build.version.release"): "12",
            ("getprop", "ro.build.version.sdk"): "31",
            ("df", "-k", "/data"): "Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/data 8192 4096 4096 50% /data\n",
            ("cat", "/proc/meminfo"): "MemTotal: 2048 kB\nMemFree: 64 kB\nMemAvailable: 512 kB\n",
        }

        def adb(*args):
            if args == ("devices",):
                return replies[args]
            self.assertEqual(args[:3], ("-s", serial, "shell"))
            return replies[args[3:]]

        return checkup.snapshot(adb)

    def test_snapshot_is_device_scoped_and_omits_serial(self):
        report = self.snapshot()
        self.assertEqual(report["device"]["model"], "Demo TV")
        self.assertEqual(report["device"]["api_level"], 31)
        self.assertEqual(report["metrics"]["storage_available_kib"], 4096)
        self.assertEqual(report["metrics"]["memory_available_kib"], 512)
        self.assertNotIn("unit-private-serial", repr(report))

    def test_no_unscoped_shell_when_devices_are_ambiguous(self):
        checkup = self.module()

        def adb(*args):
            self.assertEqual(args, ("devices",))
            return "List of devices attached\nfirst\tdevice\nsecond\tdevice\n"

        with self.assertRaisesRegex(checkup.CheckupError, "exactly one"):
            checkup.snapshot(adb)

    def test_offline_target_and_unrelated_online_device_are_ambiguous(self):
        checkup = self.module()

        def adb(*args):
            self.assertEqual(args, ("devices",))
            return "List of devices attached\nother\tdevice\nintended\tunauthorized\n"

        with self.assertRaisesRegex(checkup.CheckupError, "exactly one"):
            checkup.snapshot(adb)

    def test_command_does_not_inherit_remote_adb_server_settings(self):
        checkup = self.module()
        remote_overrides = {
            "ADB_SERVER_SOCKET": "tcp:example.invalid:5037",
            "ANDROID_ADB_SERVER_ADDRESS": "example.invalid",
            "ANDROID_ADB_SERVER_PORT": "5037",
        }
        with TemporaryDirectory() as folder, patch.dict(os.environ, remote_overrides), \
             patch("androbolic.adb_tools.cache_dir", return_value=Path(folder)), \
             patch("shutil.which", return_value=str(Path(folder) / "adb")), \
             patch("androbolic.adb_tools.subprocess") as commands:
            process = commands.run
            process.side_effect = [
                CompletedProcess([], 0, stdout="Version 36.0.1-android-tools-static\n"),
                CompletedProcess([], 0, stdout="List of devices attached\n"),
            ]
            checkup.run_adb("devices")
        self.assertEqual([call.args[0][1:] for call in process.call_args_list], [["version"], ["devices"]])
        for call in process.call_args_list:
            self.assertTrue(remote_overrides.keys().isdisjoint(call.kwargs["env"]))

    def test_missing_memory_reading_is_unknown(self):
        checkup = self.module()

        def adb(*args):
            if args == ("devices",):
                return "List of devices attached\nfirst\tdevice\n"
            return "unknown"

        report = checkup.snapshot(adb)
        self.assertIsNone(report["metrics"]["memory_available_kib"])
        self.assertIn("memory_available_kib", report["missing_metrics"])

    def test_compare_reports_space_without_inventing_speed(self):
        checkup = self.module()
        before = self.snapshot()
        after = self.snapshot()
        after["metrics"]["storage_available_kib"] += 1024
        result = checkup.compare(before, after)
        self.assertEqual(result["delta_kib"]["storage_available_kib"], 1024)
        self.assertEqual(result["responsiveness"], "not_measured")
        after["device"]["model"] = "Different TV"
        with self.assertRaisesRegex(checkup.CheckupError, "same device profile"):
            checkup.compare(before, after)
