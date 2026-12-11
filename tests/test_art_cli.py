import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from androbolic import art_trial
from test_art_trial import AVD, PACKAGE, Fixture
from test_cleanup import Android, cli


class ArtAndroid(Android):
    def __init__(self):
        super().__init__()
        self.port = "emulator-5554"
        self.api = "35"
        self.art = Fixture()
        self.art.identity = (self.serial, "0123456789abcdef", self.build)

    def adb(self, *args, transport_id=None, executable=None):
        if args[:3] == ("-s", self.port, "shell"):
            assert transport_id == self.transport
            command = args[3:]
            if command[:2] == ("sh", "-c") or command[0] == "pm" or command[-1] in (
                "ro.kernel.qemu", "ro.boot.qemu.avd_name", "sys.boot_completed",
            ):
                return self.art.shell(*command)
        return super().adb(*args, transport_id=transport_id, executable=executable)


class ArtCliTests(unittest.TestCase):
    def test_disposable_route_uses_the_real_workflow_and_reserves_the_device(self):
        device = ArtAndroid()
        real_trial = art_trial.EmulatorTrial
        with TemporaryDirectory() as work, patch(
            "androbolic.art_trial.EmulatorTrial", side_effect=lambda *args: real_trial(*args, console=device.art.console),
        ):
            def command(*args):
                return cli(device.adb, Path(work), *args)

            choice = command("discover", "--wait", "0")["devices"][0]["id"]
            self.assertFalse(command("art-assess", choice, PACKAGE)["live_writes"])
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                command("cleanup-plan", choice)
            plan = command("art-plan", choice, AVD, PACKAGE, "speed")
            result = command("art-apply", choice, AVD, PACKAGE, "speed", "--confirm", plan["plan_id"])
            receipt = result["receipt_id"]
            self.assertEqual(command("art-status", choice, AVD)["receipt_id"], receipt)
            self.assertEqual(device.art.artifacts, b"replacement bytes")
            result = command("art-rollback", choice, AVD, receipt, "--confirm", receipt)
            self.assertEqual((result["status"], device.art.artifacts), ("restored", b"original compiled bytes"))
            device.port = "127.0.0.1:5555"
            tcp_choice = command("discover", "--wait", "0")["devices"][0]["id"]
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                command("cleanup-plan", tcp_choice)
