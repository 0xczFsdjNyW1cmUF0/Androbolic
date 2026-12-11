import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_cleanup import Android, cli


class KernelCliTests(unittest.TestCase):
    def test_trial_and_recovery_use_same_journal(self):
        android = Android()
        state = "schedutil"

        def prepare(device, policy, governor):
            return {"policy": policy, "previous": state, "value": governor, "build": device.build,
                    "kernel_release": "4.14-test"}

        def write(device, plan, *, restore=False):
            nonlocal state
            state = plan["previous" if restore else "value"]

        def matches(device, plan, *, applied):
            return state == plan["value" if applied else "previous"]

        with TemporaryDirectory() as temp:
            directory = Path(temp)

            def command(*args):
                return cli(android.adb, directory, *args)

            choice = command("discover", "--wait", "0")["devices"][0]["id"]
            baseline = directory / "before.json"
            command("trial-record", choice, "before", "app-start", baseline, "--scenario", "Open example app",
                    "--samples-ms", 800, 810, 820, 830, 840)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                command("governor-plan", choice, "policy0", "ondemand")
            with patch("androbolic.kernel_trial.prepare", prepare), patch("androbolic.kernel_trial.write", write), patch(
                "androbolic.kernel_trial.matches", matches,
            ):
                plan = command("governor-plan", choice, "policy0", "ondemand", "--trial", baseline)
                self.assertEqual(state, "schedutil")
                change = command("governor", choice, "policy0", "ondemand", "--trial", baseline,
                                 "--confirm", plan["plan_id"])
                self.assertEqual(state, "ondemand")
                self.assertEqual(command("cleanup-plan", choice)["active_receipt"], change["receipt"])
                after = directory / "after.json"
                command("trial-record", choice, "after", "app-start", after, "--baseline", baseline,
                        "--samples-ms", 800, 810, 820, 830, 840)
                restored = command("rollback", choice, change["receipt"])
                self.assertEqual(restored["restored_state"], "schedutil")
                self.assertEqual(state, "schedutil")
