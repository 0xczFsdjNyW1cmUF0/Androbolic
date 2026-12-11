import copy
import io
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from androbolic.adb_tools import CheckupError, TransportError
from androbolic import art_trial


PACKAGE = "org.example.reader"
AVD = "androbolic-art-fixture"
ART = ("pm", "art", "dump", PACKAGE)
BASE = "package:/data/app/fixture/base.apk"


class Fixture:
    serial, transport, key, build, api = "emulator-5554", "1", "fixture-key", "fixture/build", 35
    identity = ("EMULATOR", "1234567890abcdef", build)

    def __init__(self):
        self.compiler_filter = "verify"
        self.artifacts = b"original compiled bytes"
        self.markers = set()
        self.snapshots = {}
        self.calls = []
        self.fail_save = self.drop_compile = self.drop_load = self.ignore_load = False

    def shell(self, *command):
        self.calls.append(command)
        if command == ("getprop", "ro.kernel.qemu"):
            return "1"
        if command == ("getprop", "ro.boot.qemu.avd_name"):
            return AVD
        if command == ("getprop", "sys.boot_completed"):
            return "1"
        if command == ("pm", "list", "packages", "--user", "0", "-3"):
            return f"package:{PACKAGE}"
        if command == ("pm", "path", "--user", "0", PACKAGE):
            return BASE
        if command == ART:
            return f"[{PACKAGE}]\n  path: {BASE[8:]}\n    x86_64: [status={self.compiler_filter}] [reason=install]"
        if command[:2] == ("sh", "-c") and command[2] == art_trial._COMPILE:
            assert command[4:8] == (*self.identity, AVD)
            package, path, compiler_filter = command[8:]
            assert package == PACKAGE and path == BASE
            self.compiler_filter = compiler_filter
            self.artifacts = b"replacement bytes"
            if self.drop_compile:
                raise TransportError("synthetic transport loss")
            return "Success"
        if command[:2] == ("sh", "-c"):
            operation, marker = command[-2:]
            self.assert_path(marker)
            if operation == "present":
                return "present" if marker in self.markers else "absent"
            if operation == "create":
                self.markers.add(marker)
                return "created"
            raise AssertionError(command)
        raise AssertionError(command)

    @staticmethod
    def assert_path(marker):
        assert marker.startswith("/data/local/tmp/.androbolic-art-")

    @contextmanager
    def console(self, port, name):
        assert port == 5554 and name == AVD

        def execute(action, snapshot):
            self.calls.append(("console", action, snapshot))
            if action == "save":
                if self.fail_save:
                    raise CheckupError("synthetic snapshot is unavailable")
                self.snapshots[snapshot] = copy.deepcopy((self.compiler_filter, self.artifacts, self.markers))
            elif action == "load":
                if not self.ignore_load:
                    self.compiler_filter, self.artifacts, self.markers = copy.deepcopy(self.snapshots[snapshot])
                if self.drop_load:
                    raise TransportError("synthetic late disconnect")
            else:
                raise AssertionError(action)

        yield execute


class ArtTrialTests(unittest.TestCase):
    def trial(self, device, directory):
        return art_trial.EmulatorTrial(device, AVD, Path(directory) / "art.sqlite3", console=device.console)

    def test_authenticates_and_rechecks_snapshot_console_avd_on_the_same_socket(self):
        greeting = b"Android Console: Authentication required\r\nOK\r\n"
        for avd in (AVD, "another-avd"):
            with self.subTest(avd=avd), TemporaryDirectory() as work:
                home = Path(work)
                (home / ".emulator_console_auth_token").write_bytes(b"synthetic-token\n")
                transcript = greeting + f"OK\r\n{avd}\r\nOK\r\nOK\r\n".encode()
                sent = []

                @contextmanager
                def connect(endpoint, timeout):
                    self.assertEqual(endpoint, ("127.0.0.1", 5554))
                    with io.BytesIO(transcript) as stream:
                        class Connection:
                            def makefile(self, mode):
                                return stream

                            def sendall(self, command):
                                sent.append(command)

                        yield Connection()

                with patch("androbolic.art_trial.Path.home", return_value=home), \
                        patch("androbolic.art_trial.socket.create_connection", side_effect=connect):
                    if avd == AVD:
                        with art_trial.emulator_console(5554, AVD) as snapshot:
                            snapshot("save", "androbolic_art_" + "a" * 32)
                        self.assertEqual(len(sent), 3)
                    else:
                        with self.assertRaises(CheckupError), art_trial.emulator_console(5554, AVD):
                            self.fail("A mismatched AVD should not yield a working snapshot console.")
                        self.assertEqual(len(sent), 2)
                    self.assertEqual(sent[:2], [b"auth synthetic-token\n", b"avd name\n"])

    def test_assess_reads_only_one_package_and_reports_stock_recovery_limit(self):
        device = Fixture()
        result = art_trial.assess(device.shell, device.api, PACKAGE)
        self.assertEqual(device.calls, [ART])
        self.assertEqual(result["art"]["entries"][0]["compiler_filter"], "verify")
        self.assertFalse(result["live_writes"])
        self.assertEqual(result["rollback"], "unavailable_on_stock_adb")

    def test_approval_and_snapshot_restore_original_artifacts_on_synthetic_avd(self):
        fixture = Fixture()
        with TemporaryDirectory() as work:
            plan = self.trial(fixture, work).plan(PACKAGE, "speed")
            with self.assertRaises(CheckupError):
                self.trial(fixture, work).apply(PACKAGE, "speed", "0" * 32)
            receipt = self.trial(fixture, work).apply(PACKAGE, "speed", plan["plan_id"])
            self.assertEqual(receipt["status"], "applied")
            self.assertNotEqual(fixture.artifacts, b"original compiled bytes")
            with self.assertRaises(CheckupError):
                self.trial(fixture, work).rollback(receipt["receipt_id"], "0" * 32)
            restored = self.trial(fixture, work).rollback(receipt["receipt_id"], receipt["receipt_id"])
            self.assertEqual(restored["status"], "restored")
            self.assertEqual(fixture.artifacts, b"original compiled bytes")
            self.assertIsNone(self.trial(fixture, work).active())

    def test_interrupted_compile_and_snapshot_restore_can_be_resumed(self):
        fixture = Fixture()
        fixture.drop_compile = fixture.drop_load = True
        with TemporaryDirectory() as work:
            plan = self.trial(fixture, work).plan(PACKAGE, "speed")
            with self.assertRaises(TransportError):
                self.trial(fixture, work).apply(PACKAGE, "speed", plan["plan_id"])
            receipt = self.trial(fixture, work).active()["receipt_id"]
            with self.assertRaises(TransportError):
                self.trial(fixture, work).rollback(receipt, receipt)
            result = self.trial(fixture, work).rollback(receipt, receipt)
            self.assertEqual(result["status"], "restored")
            self.assertEqual(sum(call[:2] == ("console", "load") for call in fixture.calls), 1)

    def test_requires_an_acknowledged_snapshot_before_any_guest_write(self):
        fixture = Fixture()
        fixture.fail_save = True
        with TemporaryDirectory() as work:
            plan = self.trial(fixture, work).plan(PACKAGE, "speed")
            with self.assertRaises(CheckupError):
                self.trial(fixture, work).apply(PACKAGE, "speed", plan["plan_id"])
            self.assertEqual(fixture.artifacts, b"original compiled bytes")
            self.assertEqual(fixture.markers, set())
            self.assertIsNone(self.trial(fixture, work).active())

    def test_refuses_real_device_and_does_not_close_a_failed_snapshot_restore(self):
        fixture = Fixture()
        with TemporaryDirectory() as work:
            fixture.serial = "physical-phone"
            with self.assertRaises(CheckupError):
                self.trial(fixture, work)
            fixture.serial = "emulator-5554"
            plan = self.trial(fixture, work).plan(PACKAGE, "speed")
            receipt = self.trial(fixture, work).apply(PACKAGE, "speed", plan["plan_id"])["receipt_id"]
            fixture.ignore_load = True
            with self.assertRaises(CheckupError):
                self.trial(fixture, work).rollback(receipt, receipt)
            self.assertEqual(self.trial(fixture, work).active()["receipt_id"], receipt)


if __name__ == "__main__":
    unittest.main()
