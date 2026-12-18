import importlib
import importlib.util
import os
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


class FixtureSocket:
    def __init__(self, response):
        self.response = response
        self.requests = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def settimeout(self, seconds):
        pass

    def sendall(self, request):
        assert int(request[:4], 16) == len(request[4:])
        self.requests.append(request[4:].decode())

    def recv(self, size):
        size = min(size, 3)
        data, self.response = self.response[:size], self.response[size:]
        return data


class AdbToolsTests(unittest.TestCase):
    def test_pinned_command_uses_one_extended_deadline_without_replay(self):
        for pty in (False, True):
            with patch.object(self.adb.time, "monotonic", return_value=400), patch.object(
                    self.adb, "_pinned_request", side_effect=self.adb.TransportError("lost")) as request:
                with self.assertRaises(self.adb.TransportError):
                    self.adb.run_adb("-s", "selected", "shell", "sh", "-c", "example", transport_id="7",
                                     transport_timeout=60, legacy_pty=pty)
                request.assert_called_once_with("selected", "7", ("sh", "-c", "example"), 460, legacy=pty)

    def test_api21_raw_read_does_not_require_printf_or_retry_partial_output(self):
        prefix = b"OKAY" + struct.pack("<Q", 7) + b"OKAY"

        class Lollipop(FixtureSocket):
            def sendall(self, request):
                super().sendall(request)
                if self.requests[-1].startswith("exec:getprop "):
                    self.response += b"21\n"
                    if "printf" in self.requests[-1]:
                        self.response += b"printf: not found\n"
                    elif "rc=$?; echo; echo __androbolic_status__$rc" in self.requests[-1]:
                        self.response += b"\n__androbolic_status__0\n"

        server = Lollipop(prefix)
        with patch.object(self.adb.socket, "create_connection",
                          side_effect=[server, FixtureSocket(b"OKAY0008selected")]):
            self.assertEqual(self.adb.pinned_shell("selected", "7", ("getprop", "ro.build.version.sdk")), "21\n")

    def test_missing_exec_marker_retries_only_empty_fixed_reads_on_verified_transport(self):
        prefix = b"OKAY" + struct.pack("<Q", 7) + b"OKAY"
        for data, cmd in ((b"", ("getprop", "ro.build.version.sdk")),
                          (b"partial", ("getprop", "ro.build.version.sdk")),
                          (b"", ("settings", "put", "global", "x", "1"))):
            first = FixtureSocket(prefix + data)
            legacy = FixtureSocket(prefix + b"21\r\n\r\n__androbolic_status__0\r\n")
            replies = [first, FixtureSocket(b"OKAY0008selected"), legacy, FixtureSocket(b"OKAY0008selected")]
            with patch.object(self.adb.socket, "create_connection", side_effect=replies):
                if data or cmd[0] == "settings":
                    with self.assertRaises(self.adb.TransportError):
                        self.adb.pinned_shell("selected", "7", cmd)
                    self.assertFalse(legacy.requests)
                else:
                    self.assertEqual(self.adb.pinned_shell("selected", "7", cmd).strip(), "21")

    def test_pre_exec_shell_fallback_repins_only_after_service_rejection_for_read(self):
        prefix = b"OKAY" + struct.pack("<Q", 7)
        identity = b"OKAY0008selected"
        for command in (("getprop", "ro.build.version.sdk"), ("settings", "put", "global", "x", "1")):
            first = FixtureSocket(prefix + b"FAIL")
            legacy = FixtureSocket(prefix + b"OKAY10\r\n\r\n__androbolic_status__0\r\n")
            replies = [first, FixtureSocket(identity), legacy, FixtureSocket(identity)]
            with patch.object(self.adb.socket, "create_connection", side_effect=replies):
                if command[0] == "settings":
                    with self.assertRaises(self.adb.CheckupError):
                        self.adb.pinned_shell("selected", "7", command)
                    self.assertFalse(legacy.requests)
                else:
                    self.assertEqual(self.adb.pinned_shell("selected", "7", command).strip(), "10")
                    self.assertTrue(legacy.requests[-1].startswith("shell:getprop "))

    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("androbolic.adb_tools"), "shared ADB tools are missing")
        self.adb = importlib.import_module("androbolic.adb_tools")
        # Windows can run a subprocess during platform.system() on its first call.
        self.adb.platform.system()

    def test_batch_does_not_send_shell_on_recycled_transport(self):
        server = FixtureSocket(b"OKAY" + struct.pack("<Q", 9))
        with patch.object(self.adb.socket, "create_connection", return_value=server):
            with self.assertRaisesRegex(self.adb.TransportError, "changed"):
                self.adb.run_adb("-s", "selected", "shell", "getprop", "ro.product.model", transport_id="7")
        self.assertEqual(server.requests, ["host:tport:serial:selected"])

    def test_pinned_shell_uses_the_same_socket_and_reads_only_success(self):
        for status in (0, 1):
            with self.subTest(status=status):
                reply = b"OKAY" + struct.pack("<Q", 7) + b"OKAY" + f"TV\n\n__androbolic_status__{status}\n".encode()
                server = FixtureSocket(reply)
                identity = FixtureSocket(b"OKAY0008selected")
                with patch.object(self.adb.socket, "create_connection", side_effect=[server, identity]) as connection:
                    command = ("-s", "selected", "shell", "getprop", "ro.product.model")
                    if status == 0:
                        self.assertEqual(self.adb.run_adb(*command, transport_id="7"), "TV\n")
                    else:
                        with self.assertRaises(self.adb.CheckupError):
                            self.adb.run_adb(*command, transport_id="7")
                self.assertEqual([call.args[0] for call in connection.call_args_list],
                                 [("127.0.0.1", 5037), ("127.0.0.1", 5037)])
                self.assertEqual(server.requests[0], "host:tport:serial:selected")
                self.assertTrue(server.requests[1].startswith("exec:getprop ro.product.model "))
                self.assertEqual(identity.requests, ["host-transport-id:7:get-serialno"])

    def test_numeric_id_and_serial_alias_do_not_select_another_transport(self):
        bound = FixtureSocket(b"OKAY" + struct.pack("<Q", 7))
        identity = FixtureSocket(b"OKAY0007another")
        with patch.object(self.adb.socket, "create_connection", side_effect=[bound, identity]):
            with self.assertRaisesRegex(self.adb.TransportError, "changed"):
                self.adb.run_adb("-s", "selected", "shell", "getprop", "ro.product.model", transport_id="7")
        self.assertEqual(bound.requests, ["host:tport:serial:selected"])

    def test_standalone_checkup_reuses_the_launcher_cache_without_path(self):
        from androbolic.checkup import run_adb

        with TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(self.adb.shutil, "which", return_value=None), patch.object(
                self.adb.Path, "home", return_value=root
            ), patch.dict(os.environ, {"ANDROID_HOME": "", "ANDROID_SDK_ROOT": "",
                                       "LOCALAPPDATA": str(root), "XDG_CACHE_HOME": str(root)}), patch.object(
                self.adb.subprocess, "run"
            ) as process:
                executable = self.adb.cache_dir() / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb")
                executable.parent.mkdir(parents=True)
                executable.touch()
                process.return_value.stdout = "local adb"
                self.assertEqual(run_adb("version"), "local adb")
                self.assertEqual(Path(process.call_args.args[0][0]), executable)

    def test_outdated_path_does_not_hide_cached_adb_from_standalone_commands(self):
        from androbolic.checkup import run_adb

        with TemporaryDirectory() as directory:
            root = Path(directory)
            outdated = root / "legacy-adb"
            with patch.object(self.adb.shutil, "which", return_value=str(outdated)), patch.object(
                self.adb.Path, "home", return_value=root
            ), patch.dict(os.environ, {"ANDROID_HOME": "", "ANDROID_SDK_ROOT": "",
                                       "LOCALAPPDATA": str(root), "XDG_CACHE_HOME": str(root)}), patch.object(
                self.adb.subprocess, "run"
            ) as process:
                cached = self.adb.cache_dir() / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb")
                cached.parent.mkdir(parents=True)
                cached.touch()

                def adb_process(args, **kwargs):
                    if args[1] == "version":
                        version = "29.0.6" if Path(args[0]) == outdated else "37.0.3"
                        return self.adb.subprocess.CompletedProcess(args, 0, stdout=f"Version {version}\n")
                    return self.adb.subprocess.CompletedProcess(args, 0, stdout=str(args[0]))

                process.side_effect = adb_process
                self.assertEqual(run_adb("devices"), str(cached))
