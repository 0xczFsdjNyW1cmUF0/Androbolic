import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_android_quarantine import HelperFixture
from test_cleanup import Android, cli
from androbolic.storage_backup import source_file


class QuarantineDevice(Android):
    helper_hash = "1" * 64

    def __init__(self):
        super().__init__()
        self.helper = HelperFixture()

    def adb(self, *args, transport_id=None, executable=None):
        command = args[3:]
        if command[:2] == ("sh", "-c") and command[3] == "androbolic-quarantine":
            assert args[:3] == ("-s", self.port, "shell") and transport_id == self.transport
            assert "sha256sum" in command[2] and "/proc/self/fd/3" in command[2]
            assert command[4:7] == (self.serial, "0123456789abcdef", self.build)
            if command[7] != self.helper_hash:
                return "AQ1 ERROR UNVERIFIED_HELPER"
            return self.helper.invoke(*command[8:])
        return super().adb(*args, transport_id=transport_id, executable=executable)


class QuarantineCliTests(unittest.TestCase):
    def test_ota_requires_confirmed_archive_with_a_verified_backup(self):
        device = QuarantineDevice()
        name, content = "sample.bin", b"fixture file"
        device.helper.fs.put(source_file(name), content)
        with TemporaryDirectory() as work:
            folder = Path(work)
            backup = folder / "local-copy"
            backup.write_bytes(content)
            command = lambda *args: cli(device.adb, folder, *args)
            choice = command("discover", "--wait", "0")["devices"][0]["id"]
            options = ("--helper-sha256", device.helper_hash, "--backup", backup)
            plan = command("quarantine-plan", choice, name, *options)
            receipt = command("quarantine", choice, name, *options, "--confirm", plan["plan_id"])["receipt_id"]
            archive = ("quarantine-archive", choice, receipt, "--backup", backup, "--confirm")
            calls = list(device.helper.calls)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                command(*archive, receipt)
            device.build = "updated/device/build"
            self.assertEqual(command("quarantine-status", choice)["recovery_blocked"], "build_changed")
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                command(*archive, "0" * 32)
            backup.write_bytes(b"wrong")
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                command(*archive, receipt)
            backup.write_bytes(content)
            archived = command(*archive, receipt)
            self.assertEqual(archived["status"], "archived")
            self.assertFalse(archived["device_writes"])
            self.assertEqual(command("quarantine-status", choice)["status"], "idle")
            self.assertEqual(calls, device.helper.calls)
            self.assertEqual(len(device.helper.fs.paths()), 1)

    def test_auto_setup_and_recovery_use_receipt_checksum_without_ndk(self):
        device = QuarantineDevice()
        name, content = "sample.bin", b"fixture file"
        device.helper.fs.put(source_file(name), content)
        with TemporaryDirectory() as work:
            folder = Path(work)
            backup = folder / "local-copy"
            backup.write_bytes(content)
            command = lambda *args: cli(device.adb, folder, *args)
            choice = command("discover", "--wait", "0")["devices"][0]["id"]

            def invoke(bound, checksum, *args, provisioned):
                self.assertEqual(bound.transport, device.transport)
                self.assertEqual(checksum, device.helper_hash)
                self.assertTrue(provisioned)
                return device.helper.invoke(*args)

            with patch("androbolic.quarantine_provision.ensure_helper", return_value=device.helper_hash) as setup, patch(
                "androbolic.quarantine_cli.run_helper", side_effect=invoke,
            ):
                plan = command("quarantine-plan", choice, name, "--backup", backup)
                change = command("quarantine", choice, name, "--backup", backup, "--confirm", plan["plan_id"])
                self.assertEqual(command("quarantine-status", choice), change)
                self.assertEqual([call.kwargs["install"] for call in setup.call_args_list], [True, False])
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    command("quarantine-rollback", choice, change["receipt_id"], "--helper-sha256", "2" * 64)
                restored = command("quarantine-rollback", choice, change["receipt_id"])
                self.assertEqual(restored["status"], "restored")
                self.assertEqual(setup.call_count, 2)
                plan = command("quarantine-plan", choice, name, "--backup", backup)
                change = command("quarantine", choice, name, "--backup", backup, "--confirm", plan["plan_id"])
                recovered = command("quarantine-rollback", choice, change["receipt_id"], "--ndk", folder)
                self.assertEqual(recovered["status"], "restored")
                self.assertEqual(setup.call_args.kwargs["expected_checksum"], device.helper_hash)

    def test_pinned_helper_and_receipt_across_invocations(self):
        device = QuarantineDevice()
        name, content = "sample.bin", b"fixture file"
        device.helper.fs.put(source_file(name), content)
        with TemporaryDirectory() as work:
            folder = Path(work)
            backup = folder / "local-copy"
            backup.write_bytes(content)

            def command(*args):
                return cli(device.adb, folder, *args)

            choice = command("discover", "--wait", "0")["devices"][0]["id"]
            options = ("--helper-sha256", device.helper_hash, "--backup", backup)
            plan = command("quarantine-plan", choice, name, *options)
            self.assertTrue(all(call[0] == "stamp" for call in device.helper.calls))
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                command("quarantine", choice, name, "--helper-sha256", "2" * 64, "--backup", backup,
                        "--confirm", plan["plan_id"])
            latest = command("quarantine-plan", choice, name, *options)
            self.assertNotEqual(latest["plan_id"], plan["plan_id"])
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                command("quarantine", choice, name, *options, "--confirm", plan["plan_id"])
            plan = latest
            change = command("quarantine", choice, name, *options, "--confirm", plan["plan_id"])
            self.assertEqual(change["status"], "quarantined")
            calls_before = list(device.helper.calls)
            # Recover the receipt in another invocation if the move's output was lost.
            active = command("quarantine-plan", choice, name, *options)
            self.assertEqual(active, change)
            self.assertEqual(device.helper.calls, calls_before)
            restored = command("quarantine-rollback", choice, active["receipt_id"], "--helper-sha256", device.helper_hash)
            self.assertEqual(restored["status"], "restored")
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                command("quarantine", choice, name, *options, "--confirm", plan["plan_id"])
            self.assertEqual(device.helper.fs.read(source_file(name)), content)
            self.assertEqual(backup.read_bytes(), content)
