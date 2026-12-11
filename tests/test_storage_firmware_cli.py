import contextlib
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from androbolic.adb_tools import CheckupError
from androbolic.storage_inventory import _SCAN
from test_cleanup import Android, cli
from test_firmware_profiles import IDENTITY, PACKAGE, reviewed_profile
from test_storage_backup import Fixture, CONTENTS
from test_storage_inventory import inventory_output


class StorageFirmwareCLITests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.android = Android()
        self.file = Fixture()
        self.file.filename = "-Résumé 1.bin"
        self.file.payload = CONTENTS * 70000
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]

    def adb(self, *args, transport_id=None, executable=None):
        command = args[3:]
        facts = {
            ("getprop", "ro.product.manufacturer"): IDENTITY["manufacturer"],
            ("getprop", "ro.product.device"): IDENTITY["device"],
            ("getprop", "ro.build.fingerprint"): IDENTITY["fingerprint"],
            ("getprop", "ro.build.version.sdk"): str(IDENTITY["sdk"]),
            ("uname", "-r"): IDENTITY["kernel"],
            ("settings", "get", "global", "cached_apps_freezer"): "enabled",
            ("device_config", "get", "activity_manager_native_boot", "use_freezer"): "true",
            ("dumpsys", "activity", "settings"): "",
        }
        if command in facts or command[:2] == ("sh", "-c"):
            self.assertEqual(args[:3], ("-s", self.android.port, "shell"))
            self.assertEqual(transport_id, self.android.transport)
            if command in facts:
                return facts[command]
            if len(command) == 3:
                if command[2] == _SCAN:
                    return inventory_output((f"{len(self.file.payload)} 81a4", self.file.filename))
                raise CheckupError("Optional kernel data unavailable.")
            return self.file.shell(*command)
        return self.android.adb(*args, transport_id=transport_id, executable=executable)

    def command(self, *args):
        return cli(self.adb, self.folder, *args)

    def test_device_selection_inventory_and_verified_local_copy(self):
        listing = self.command("storage-scan", self.choice)
        self.assertEqual(listing["status"], "ok")
        filename = listing["files"][0]["name"]
        output = self.folder / "local-copy"
        result = self.command("storage-backup", self.choice, "--output", output, "--", filename)
        self.assertEqual(result["status"], "verified_copy")
        self.assertEqual(output.read_bytes(), self.file.payload)
        self.assertEqual(result["reclaimed_bytes"], 0)
        self.assertEqual(self.android.writes, [])

    def test_exact_firmware_profile_remains_read_only_after_matching(self):
        profile = self.folder / "reviewed.json"
        profile.write_text(json.dumps(reviewed_profile()), encoding="utf-8")
        unverified = self.command("firmware-review", self.choice, PACKAGE)
        self.assertEqual(unverified["status"], "review_only")
        result = self.command("firmware-review", self.choice, PACKAGE, "--profile", profile, "--keep-function", "media")
        self.assertEqual(result["status"], "evidence_matched")
        self.assertFalse(result["write_authorized"])
        self.assertEqual(self.android.writes, [])

    def test_invalid_scan_bounds_fail_as_cli_usage(self):
        for option, value in (("--limit", "101"), ("--minimum-mib", "0")):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
                self.command("storage-scan", self.choice, option, value)
            self.assertEqual(exc.exception.code, 2)

    def test_kernel_profile_is_read_only_on_the_selected_transport(self):
        result = self.command("kernel-profile", self.choice)
        self.assertFalse(result["live_writes"])
        self.assertEqual(result["kernel_release"], IDENTITY["kernel"])
        self.assertEqual(self.android.writes, [])

    def test_runtime_profile_is_read_only_on_the_selected_transport(self):
        result = self.command("runtime-profile", self.choice)
        self.assertFalse(result["live_writes"])
        self.assertEqual(result["freezer"]["directive"], "enable")
        self.assertEqual(result["art"]["status"], "not_requested")
        self.assertEqual(self.android.writes, [])
