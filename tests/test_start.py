import importlib
import importlib.util
import contextlib
import io
import json
import os
import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from androbolic import adb_tools
from androbolic.checkup import CheckupError
from test_cleanup import cli


HEADER = "List of devices attached\n"
MDNS = "List of discovered mdns services\n"


class GuidedStartTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("androbolic.start"), "guided startup CLI is missing")
        self.start = importlib.import_module("androbolic.start")
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        local_state = patch.object(self.start, "cleanup_state_dir", return_value=self.directory)
        local_state.start()
        self.addCleanup(local_state.stop)

    def test_linux_missing_serial_reports_permissions_without_offering_a_device(self):
        def adb(*args, **kwargs):
            if args == ("mdns", "services"):
                return MDNS
            return HEADER + "(no serial number)  no permissions (are your udev rules wrong?) usb:1 transport_id:5\n"

        result = cli(adb, self.directory, "discover", "--wait", "0")
        self.assertEqual(result["devices"], [])
        self.assertIn("usb_permissions", result["notes"])

    def test_latest_explicit_scan_expires_wifi_choice_after_autoconnection(self):
        connected = False

        def adb(*args, **kwargs):
            if args == ("mdns", "services"):
                return MDNS + "adb-tv _adb-tls-connect._tcp 192.0.2.1:41234\n"
            if args == ("devices", "-l"):
                return HEADER + ("adb-tv._adb-tls-connect._tcp device model:TV transport_id:5\n" if connected else "")
            if args == ("-t", "5", "get-state"):
                return "device\n"
            return {"ro.product.model": "TV", "ro.build.version.sdk": "34"}.get(args[-1], "")

        def scan():
            return cli(adb, self.directory, "discover", "--wait", "0")["devices"][0]["id"]

        old = scan()
        connected = True
        self.assertEqual(cli(adb, self.directory, "inspect", old)["snapshot"]["device"]["model"], "TV")
        current = scan()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli(adb, self.directory, "inspect", old)
        self.assertEqual(cli(adb, self.directory, "inspect", current)["snapshot"]["device"]["model"], "TV")
        newer = scan()
        self.assertNotEqual(current, newer)

    def test_usb_transports_with_identical_serial_and_no_path_remain_distinct(self):
        def adb(*args):
            if args == ("devices", "-l"):
                return HEADER + (
                    "shared unauthorized transport_id:7\n"
                    "shared unauthorized transport_id:8\n"
                )
            self.assertEqual(args, ("mdns", "services"))
            return MDNS

        choices = self.start.discover(adb)
        self.assertEqual(len(choices), 2)
        self.assertEqual({candidate.summary()["status"] for candidate in choices.values()}, {"authorize_usb"})

    def test_discovery_keeps_listening_for_wifi_when_usb_is_ready(self):
        seconds = 0

        def adb(*args, **kwargs):
            if args == ("devices", "-l"):
                return HEADER + "usb device usb:1 model:TV transport_id:7\n"
            self.assertEqual(args, ("mdns", "services"))
            return MDNS + ("adb-phone _adb-tls-connect._tcp 192.0.2.10:12345\n" if seconds >= 3 else "")

        def sleep(interval):
            nonlocal seconds
            seconds += interval

        output = io.StringIO()
        with patch.object(self.start, "run_adb", adb), patch.object(
            self.start, "ensure_adb", return_value="fake"
        ), patch.object(self.start.time, "sleep", side_effect=sleep), patch.object(
            self.start.time, "monotonic", side_effect=lambda: seconds
        ), patch.object(sys, "argv", ["start.py", "discover", "--wait", "8"]), contextlib.redirect_stdout(output):
            self.start.main()
        rows = json.loads(output.getvalue())["devices"]
        self.assertEqual({row["connection"] for row in rows}, {"usb", "wifi"})

    def test_selected_usb_batch_ignores_other_connected_devices(self):
        def adb(*args, **kwargs):
            if args == ("devices", "-l"):
                return HEADER + (
                    "private_tv device usb:1 model:Living_Room_TV transport_id:7\n"
                    "private_phone device usb:2 model:Phone transport_id:8\n"
                )
            if args == ("mdns", "services"):
                return MDNS
            if args == ("-t", "7", "get-state"):
                return "device\n"
            self.assertEqual(args[:3], ("-s", "private_tv", "shell"))
            self.assertEqual(kwargs, {"transport_id": "7"})
            return {
                ("getprop", "ro.product.model"): "Living Room TV",
                ("getprop", "ro.build.version.sdk"): "34",
                ("am", "get-current-user"): "0",
            }.get(args[3:], "")

        candidates = self.start.discover(adb)
        public = [item.summary() for item in candidates.values()]
        self.assertEqual({row["label"] for row in public}, {"Living Room TV", "Phone"})
        self.assertNotIn("private_", str(public))
        chosen = next(row["id"] for row in public if row["label"] == "Living Room TV")
        report = self.start.inspect_choice(adb, chosen, wait=0)
        self.assertEqual(report["snapshot"]["device"]["model"], "Living Room TV")
        self.assertFalse(report["batch"]["live_writes"])

    def test_wireless_pairing_uses_stdin_and_the_matching_connection_port(self):
        pairing = "192.168.9.4:33701"
        connection = "192.168.9.4:41103"
        paired = connected = False

        def adb(*args, **kwargs):
            nonlocal paired, connected
            if args == ("devices", "-l"):
                return HEADER + (f"{connection} device transport_id:4\n" if connected else "")
            if args == ("mdns", "services"):
                return MDNS + (
                    f"adb-example _adb-tls-pairing._tcp {pairing}\n"
                    f"adb-example _adb-tls-connect._tcp {connection}\n"
                    "adb-other _adb-tls-connect._tcp 192.168.9.4:41104\n"
                )
            if args == ("pair", pairing):
                self.assertEqual(kwargs, {"input_text": "123456\n"})
                paired = True
                return f"Successfully paired to {pairing} [guid=adb-example]\n"
            if args == ("connect", connection):
                self.assertTrue(paired)
                connected = True
                return "connected\n"
            self.assertEqual(args, ("-t", "4", "get-state"))
            return "device\n"

        candidates = self.start.discover(adb)
        self.assertEqual(len(candidates), 2)
        selected = next(item for item in candidates.values() if item.summary()["status"] == "pairing_code")
        self.assertNotIn(pairing, str(selected.summary()))
        self.assertEqual(self.start.connect(adb, selected, lambda: "123456", wait=0), (connection, "4"))

    def test_new_transport_cannot_inherit_a_choice(self):
        changed = False

        def adb(*args, **kwargs):
            if args == ("mdns", "services"):
                return MDNS
            self.assertEqual(args, ("devices", "-l"))
            transport = 8 if changed else 7
            return HEADER + f"same_serial device usb:1 model:TV transport_id:{transport}\n"

        choice = next(iter(self.start.discover(adb)))
        changed = True
        with self.assertRaisesRegex(CheckupError, "no longer available"):
            self.start.inspect_choice(adb, choice, wait=0)

    def test_pairing_accepts_the_guid_transport_before_mdns_catches_up(self):
        serial = "adb-paired._adb-tls-connect._tcp"
        paired = False

        def adb(*args, **kwargs):
            nonlocal paired
            if args == ("mdns", "services"):
                return MDNS + ("adb-paired _adb-tls-pairing._tcp 192.168.9.4:33701\n" if not paired else
                               "adb-other _adb-tls-connect._tcp 192.168.9.4:41104\n")
            if args == ("devices", "-l"):
                return HEADER + (f"{serial} device transport_id:5\n" if paired else "")
            if args == ("pair", "192.168.9.4:33701"):
                paired = True
                return "Successfully paired to 192.168.9.4:33701 [guid=adb-paired]\n"
            self.assertEqual(args, ("-t", "5", "get-state"))
            return "device\n"

        item = next(iter(self.start.discover(adb).values()))
        self.assertEqual(self.start.connect(adb, item, lambda: "123456", wait=0), (serial, "5"))

    def test_usb_authorization_refreshes_only_the_selected_device(self):
        attempts = 0

        def adb(*args, **kwargs):
            nonlocal attempts
            if args == ("mdns", "services"):
                return MDNS
            if args == ("devices", "-l"):
                attempts += 1
                target = ("selected unauthorized usb:1 transport_id:7" if attempts == 1
                          else "selected device usb:1 transport_id:9")
                return HEADER + f"other device usb:2 transport_id:8\n{target}\n"
            self.assertEqual(args, ("-t", "9", "get-state"))
            return "device\n"

        item = next(item for item in self.start.discover(adb).values()
                    if item.summary()["status"] == "authorize_usb")
        self.assertEqual(self.start.connect(adb, item, wait=0), ("selected", "9"))

    def test_choice_survives_usb_approval_before_inspection_starts(self):
        state = "unauthorized"
        transport = "7"

        def adb(*args, **kwargs):
            if args == ("mdns", "services"):
                return MDNS
            if args == ("devices", "-l"):
                return HEADER + f"selected {state} usb:1 transport_id:{transport}\n"
            if args == ("-t", "9", "get-state"):
                return "device\n"
            self.assertEqual(args[:3], ("-s", "selected", "shell"))
            self.assertEqual(kwargs, {"transport_id": "9"})
            return {("getprop", "ro.product.model"): "TV",
                    ("getprop", "ro.build.version.sdk"): "34"}.get(args[3:], "")

        choice = next(iter(self.start.discover(adb)))
        state, transport = "device", "9"
        report = self.start.inspect_choice(adb, choice, wait=0)
        self.assertEqual(report["snapshot"]["device"]["model"], "TV")

    def test_choice_survives_wifi_autoconnect_before_inspection_starts(self):
        serial = "adb-tv._adb-tls-connect._tcp"
        connected = False

        def adb(*args, **kwargs):
            if args == ("mdns", "services"):
                return MDNS + "adb-tv _adb-tls-connect._tcp 192.168.9.4:41103\n"
            if args == ("devices", "-l"):
                return HEADER + (f"{serial} device transport_id:5\n" if connected else "")
            if args == ("-t", "5", "get-state"):
                return "device\n"
            self.assertEqual(args[:3], ("-s", serial, "shell"))
            self.assertEqual(kwargs, {"transport_id": "5"})
            return {("getprop", "ro.product.model"): "TV",
                    ("getprop", "ro.build.version.sdk"): "34"}.get(args[3:], "")

        choice = next(iter(self.start.discover(adb)))
        connected = True
        report = self.start.inspect_choice(adb, choice, wait=0)
        self.assertEqual(report["snapshot"]["device"]["model"], "TV")

    def test_platform_tools_install_is_cached_and_ignores_path_traversal(self):
        downloads = []

        def download(url, destination):
            downloads.append(url)
            with zipfile.ZipFile(destination, "w") as archive:
                archive.writestr("platform-tools/adb.exe", b"adb")
                archive.writestr("platform-tools/AdbWinApi.dll", b"dll")
                archive.writestr("platform-tools/../../outside", b"unexpected")

        with TemporaryDirectory() as directory:
            cache = Path(directory) / "cache"
            with patch.object(self.start.shutil, "which", return_value=None), patch.dict(
                os.environ, {"ANDROID_HOME": "", "ANDROID_SDK_ROOT": ""}
            ), patch.object(self.start.Path, "home", return_value=Path(directory)), patch.object(
                adb_tools, "run_adb", return_value="Android Debug Bridge version 1.0.41\nVersion 37.0.1-123\n"
            ):
                adb = self.start.ensure_adb(cache, system="Windows", download=download)
                self.assertEqual(adb.read_bytes(), b"adb")
                self.assertTrue(adb.with_name("AdbWinApi.dll").is_file())
                self.assertFalse((cache / "outside").exists())
                self.assertEqual(self.start.ensure_adb(cache, system="Windows", download=download), adb)
        self.assertEqual(downloads, ["https://dl.google.com/android/repository/platform-tools-latest-windows.zip"])

    def test_outdated_path_adb_does_not_hide_a_supported_sdk(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            outdated = root / "adb.exe"
            sdk = root / "sdk"
            supported = sdk / "platform-tools" / "adb.exe"
            supported.parent.mkdir(parents=True)
            supported.touch()

            def version(*args, executable):
                self.assertEqual(args, ("version",))
                return "Version 29.0.6-1\n" if executable == outdated else "Version 37.0.1-123\n"

            with patch.object(self.start.shutil, "which", return_value=str(outdated)), patch.dict(
                os.environ, {"ANDROID_HOME": str(sdk)}
            ), patch.object(adb_tools, "run_adb", side_effect=version):
                self.assertEqual(self.start.ensure_adb(root / "cache", system="Windows"), supported)

    def test_invalid_cached_adb_does_not_prevent_a_replacement(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / "cache"
            old = cache / "platform-tools" / "adb.exe"
            old.parent.mkdir(parents=True)
            old.write_bytes(b"old")

            def version(*args, executable):
                return "Version 29.0.6-1\n" if executable == old else "Version 37.0.1-123\n"

            def download(url, destination):
                with zipfile.ZipFile(destination, "w") as archive:
                    archive.writestr("platform-tools/adb.exe", b"new")

            with patch.object(self.start.shutil, "which", return_value=None), patch.dict(
                os.environ, {"ANDROID_HOME": "", "ANDROID_SDK_ROOT": "", "LOCALAPPDATA": str(root)}
            ), patch.object(self.start.Path, "home", return_value=root), patch.object(
                adb_tools, "run_adb", side_effect=version
            ):
                fresh = self.start.ensure_adb(cache, system="Windows", download=download)
                self.assertEqual(fresh.read_bytes(), b"new")
                self.assertEqual(self.start.ensure_adb(cache, system="Windows", download=download), fresh)
            self.assertEqual(old.read_bytes(), b"old")

    def test_selected_wifi_device_can_use_a_bracketed_ipv6_endpoint(self):
        endpoint = "[fd00::8]:41103"
        connected = False

        def adb(*args, **kwargs):
            nonlocal connected
            if args == ("mdns", "services"):
                return MDNS + f"adb-tv _adb-tls-connect._tcp {endpoint}\n"
            if args == ("devices", "-l"):
                return HEADER + (f"{endpoint} device transport_id:5\n" if connected else "")
            if args == ("connect", endpoint):
                connected = True
                return "connected\n"
            if args == ("-t", "5", "get-state"):
                return "device\n"
            self.assertEqual(args[:3], ("-s", endpoint, "shell"))
            self.assertEqual(kwargs, {"transport_id": "5"})
            return {("getprop", "ro.product.model"): "TV",
                    ("getprop", "ro.build.version.sdk"): "34"}.get(args[3:], "")

        choice = next(iter(self.start.discover(adb)))
        report = self.start.inspect_choice(adb, choice, wait=0)
        self.assertEqual(report["snapshot"]["device"]["model"], "TV")
