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


@contextlib.contextmanager
def terminal(answers, *, interactive_input=True, interactive_output=True):
    source, messages = io.StringIO(answers), io.StringIO()
    with patch.object(sys, "stdin", source), contextlib.redirect_stderr(messages), patch.object(
        source, "isatty", return_value=interactive_input
    ), patch.object(messages, "isatty", return_value=interactive_output):
        yield source, messages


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

    def test_google_download_requires_an_explicit_interactive_decision_before_network_or_cache(self):
        cache = self.directory / "cache"
        for answer, stdin_tty, stderr_tty in [
            ("", True, True), ("\n", True, True), ("yes\n", True, True), ("NO\n", True, True),
            ("I ACCEPT later\n", True, True), ("I ACCEPT\nUSE ADB\n", False, True),
            ("I ACCEPT\nUSE ADB\n", True, False),
        ]:
            with self.subTest(answer=answer, stdin=stdin_tty, stderr=stderr_tty), patch.object(
                self.start, "find_adb", return_value=None
            ), terminal(answer, interactive_input=stdin_tty, interactive_output=stderr_tty) as (source, messages):
                def forbidden(*args):
                    self.fail("attempted download without agreement")
                with self.assertRaises(CheckupError) as failure:
                    self.start.ensure_adb(cache, system="Darwin", download=forbidden, source="google")
                self.assertFalse(cache.exists())
                self.assertIn("https://developer.android.com/studio/terms", messages.getvalue() + str(failure.exception))
                if not stdin_tty or not stderr_tty:
                    self.assertEqual(source.tell(), 0)
                    self.assertIn("setup-adb", str(failure.exception))

    def test_review_actual_notices_before_running_the_downloaded_executable(self):
        cache = self.directory / "cache"
        for answer in ("", "NO\n", "I ACCEPT\n", "yes\n"):
            with self.subTest(answer=answer), patch.object(self.start, "find_adb", return_value=None), terminal(
                "I ACCEPT\n" + answer
            ) as (source, messages), patch.object(self.start, "adb_supported") as run:
                def download(url, destination):
                    self.assertIn("https://developer.android.com/studio/terms", messages.getvalue())
                    self.assertIn(url, messages.getvalue())
                    self.assertEqual(source.tell(), len("I ACCEPT\n"))
                    with zipfile.ZipFile(destination, "w") as archive:
                        archive.writestr("platform-tools/adb", b"adb")
                        archive.writestr("platform-tools/NOTICE.txt", b"test license")

                with self.assertRaises(CheckupError):
                    self.start.ensure_adb(cache, system="Darwin", download=download, source="google")
                self.assertIn("NOTICE.txt", messages.getvalue())
                run.assert_not_called()
                self.assertEqual(list(cache.iterdir()), [])

    def test_incomplete_or_ambiguous_platform_tools_notices_prevent_first_run(self):
        cache = self.directory / "cache"
        for notices in ([], [b""], [b" \n"], [b"first", b"second"]):
            with self.subTest(notices=notices), patch.object(self.start, "find_adb", return_value=None), terminal(
                "I ACCEPT\nUSE ADB\n"
            ), patch.object(self.start, "adb_supported") as run:
                def download(url, destination):
                    with zipfile.ZipFile(destination, "w") as archive:
                        archive.writestr("platform-tools/adb", b"adb")
                        for index, notice in enumerate(notices):
                            with self.assertWarns(UserWarning) if index else contextlib.nullcontext():
                                archive.writestr("platform-tools/NOTICE.txt", notice)
                with self.assertRaisesRegex(CheckupError, "NOTICE"):
                    self.start.ensure_adb(cache, system="Darwin", download=download, source="google")
                run.assert_not_called()
                self.assertEqual(list(cache.iterdir()), [])

    def test_unreadable_notice_is_a_clean_refusal_before_running_adb(self):
        cache = self.directory / "cache"
        def download(url, destination):
            with zipfile.ZipFile(destination, "w") as archive:
                archive.writestr("platform-tools/NOTICE.txt", b"test license")
                archive.writestr("platform-tools/adb", b"test")
            # Set the encryption flag on the notice in both ZIP headers.
            raw = bytearray(destination.read_bytes())
            raw[6] |= 1
            raw[raw.index(b"PK\x01\x02") + 8] |= 1
            destination.write_bytes(raw)

        with patch.object(self.start, "find_adb", return_value=None), terminal(
            "I ACCEPT\nUSE ADB\n"
        ), patch.object(self.start, "adb_supported") as run:
            with self.assertRaises(CheckupError):
                self.start.ensure_adb(cache, system="Darwin", download=download, source="google")
        run.assert_not_called()
        self.assertEqual(list(cache.iterdir()), [])

    def test_google_setup_cannot_accept_sdk_terms_from_a_pipe(self):
        output = io.StringIO()
        with patch.object(sys, "argv", ["start.py", "setup-adb", "--source", "google"]), patch.object(
            self.start, "find_adb", return_value=None
        ), patch.object(self.start, "cache_dir", return_value=self.directory), patch.object(
            self.start.platform, "system", return_value="Windows"
        ), patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("network")), patch.object(
            self.start, "run_adb", side_effect=AssertionError("device command")
        ), terminal("I ACCEPT\nUSE ADB\n", interactive_input=False) as (source, messages), (
            contextlib.redirect_stdout(output)
        ):
            with self.assertRaises(SystemExit) as failure:
                self.start.main()
        self.assertEqual(failure.exception.code, 1)
        self.assertIn("setup-adb", messages.getvalue())
        self.assertEqual((output.getvalue(), source.tell()), ("", 0))

    def test_setup_adb_checks_the_new_binary_only_after_notice_review_and_never_scans(self):
        output = io.StringIO()
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("platform-tools/adb", b"fixture")
            archive.writestr("platform-tools/NOTICE.txt", b"fixture notices")
        data.seek(0)
        with patch.object(sys, "argv", ["start.py", "setup-adb", "--source", "google"]), patch.object(
            self.start, "cache_dir", return_value=self.directory
        ), patch.object(self.start, "find_adb", return_value=None), patch.object(
            self.start.platform, "system", return_value="Linux"
        ), patch.object(self.start.platform, "machine", return_value="x86_64"), patch(
            "urllib.request.OpenerDirector.open", return_value=data
        ) as fetch, patch.object(self.start, "run_adb", side_effect=AssertionError("device command")), terminal(
            "I ACCEPT\nUSE ADB\n"
        ) as (source, messages), contextlib.redirect_stdout(output):
            def version(*args, executable):
                self.assertEqual(args, ("version",))
                self.assertEqual(source.read(), "")
                notice = executable.with_name("NOTICE.txt")
                self.assertIn(str(notice), messages.getvalue())
                self.assertEqual(notice.read_bytes(), b"fixture notices")
                return "Version 37.0.1-123\n"
            with patch.object(adb_tools, "run_adb", side_effect=version) as check:
                self.start.main()
            check.assert_called_once()
            fetch.assert_called_once_with("https://dl.google.com/android/repository/platform-tools-latest-linux.zip",
                                          timeout=30)
        self.assertEqual(json.loads(output.getvalue()), {"adb": "ready"})
        self.assertEqual((self.directory / "platform-tools" / "NOTICE.txt").read_bytes(), b"fixture notices")

    def test_platform_tools_install_is_cached_and_ignores_path_traversal(self):
        downloads = []

        def download(url, destination):
            downloads.append(url)
            with zipfile.ZipFile(destination, "w") as archive:
                archive.writestr("platform-tools/adb.exe", b"adb")
                archive.writestr("platform-tools/AdbWinApi.dll", b"dll")
                archive.writestr("platform-tools/AdbWinUsbApi.dll", b"usb")
                archive.writestr("platform-tools/NOTICE.txt", b"notices\r\n")
                archive.writestr("platform-tools/../../outside", b"unexpected")

        with TemporaryDirectory() as directory:
            cache = Path(directory) / "cache"
            with patch.object(self.start.shutil, "which", return_value=None), patch.dict(
                os.environ, {"ANDROID_HOME": "", "ANDROID_SDK_ROOT": "", "LOCALAPPDATA": directory}
            ), patch.object(self.start.Path, "home", return_value=Path(directory)), patch.object(
                adb_tools, "run_adb", return_value="Android Debug Bridge version 1.0.41\nVersion 37.0.1-123\n"
            ), terminal("I ACCEPT\nUSE ADB\n") as (_, messages):
                adb = self.start.ensure_adb(cache, system="Windows", download=download, source="google")
                self.assertEqual(adb.read_bytes(), b"adb")
                self.assertTrue(adb.with_name("AdbWinApi.dll").is_file())
                self.assertEqual(adb.with_name("AdbWinUsbApi.dll").read_bytes(), b"usb")
                self.assertEqual(adb.with_name("NOTICE.txt").read_bytes(), b"notices\r\n")
                self.assertFalse((cache / "outside").exists())
                self.assertIn("USE ADB", messages.getvalue())
                previous = messages.getvalue()
                self.assertEqual(self.start.ensure_adb(cache, system="Windows", download=download, source="google"), adb)
                self.assertEqual(previous, messages.getvalue())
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
            ), patch.object(adb_tools, "run_adb", side_effect=version), terminal(
                "", interactive_input=False, interactive_output=False
            ) as (_, messages):
                self.assertEqual(self.start.ensure_adb(root / "cache", system="Windows"), supported)
                self.assertEqual(messages.getvalue(), "")

    def test_google_setup_requires_both_windows_libraries_before_execution(self):
        def download(url, destination):
            with zipfile.ZipFile(destination, "w") as archive:
                archive.writestr("platform-tools/adb.exe", b"fixture")
                archive.writestr("platform-tools/AdbWinApi.dll", b"api")
                archive.writestr("platform-tools/NOTICE.txt", b"fixture notices")

        with patch.object(self.start, "find_adb", return_value=None), terminal("I ACCEPT\nUSE ADB\n"), (
            patch.object(adb_tools, "run_adb", side_effect=AssertionError("incomplete Windows package"))
        ), self.assertRaisesRegex(adb_tools.CheckupError, "AdbWinUsbApi.dll"):
            self.start.ensure_adb(self.directory, system="Windows", download=download, source="google")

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
                    archive.writestr("platform-tools/AdbWinApi.dll", b"api")
                    archive.writestr("platform-tools/AdbWinUsbApi.dll", b"usb")
                    archive.writestr("platform-tools/NOTICE.txt", b"replacement notices")

            with patch.object(self.start.shutil, "which", return_value=None), patch.dict(
                os.environ, {"ANDROID_HOME": "", "ANDROID_SDK_ROOT": "", "LOCALAPPDATA": str(root)}
            ), patch.object(self.start.Path, "home", return_value=root), patch.object(
                adb_tools, "run_adb", side_effect=version
            ), terminal("I ACCEPT\nUSE ADB\n"):
                fresh = self.start.ensure_adb(cache, system="Windows", download=download, source="google")
                self.assertEqual(fresh.read_bytes(), b"new")
                self.assertEqual(self.start.ensure_adb(cache, system="Windows", download=download, source="google"), fresh)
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
