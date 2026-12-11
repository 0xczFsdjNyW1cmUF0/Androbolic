import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_cleanup import Android, cli


class SpecializedCliTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.device = Android()
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]

    def command(self, *args):
        return cli(self.device.adb, self.folder, *args)

    def test_strict_dns_trial_uses_shared_receipt_and_reports_connectivity_unchecked(self):
        self.device.api = "34"
        state = "old.example.test"

        def prepare(device, hostname):
            return {"setting": "private_dns_specifier", "previous": state, "value": hostname, "build": device.build}

        def write(device, plan, *, restore=False):
            nonlocal state
            state = plan["previous"] if restore else plan["value"]

        def matches(device, plan, *, applied):
            return state == plan["value" if applied else "previous"]

        with patch("androbolic.private_dns_trial.prepare", prepare), patch("androbolic.private_dns_trial.write", write), patch(
            "androbolic.private_dns_trial.matches", matches,
        ):
            plan = self.command("dns-plan", self.choice, "new.example.test")
            self.assertEqual(plan["owner_checks"]["network"], "unchecked")
            change = self.command("dns", self.choice, "new.example.test", "--confirm", plan["plan_id"])
            self.assertEqual(state, "new.example.test")
            self.assertEqual(self.command("cleanup-plan", self.choice)["active_receipt"], change["receipt"])
            self.assertEqual(self.command("rollback", self.choice, change["receipt"])["restored_state"],
                             "old.example.test")
            self.assertEqual(state, "old.example.test")

    def test_memory_requires_baseline_and_restores_exact_original(self):
        state = 60

        def prepare(device, action, selector, target):
            return {"action": action, "selector": selector, "previous": state, "value": target,
                    "build": device.build, "kernel_release": "4.14-test"}

        def write(device, plan, *, restore=False):
            nonlocal state
            state = plan["previous"] if restore else plan["value"]

        def matches(device, plan, *, applied):
            return state == plan["value" if applied else "previous"]

        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.command("resource-plan", self.choice, "swappiness", "vm", "20")
        baseline = self.folder / "before.json"
        self.command("trial-record", self.choice, "before", "app-switch", baseline, "--scenario", "Switch twice",
                     "--samples-ms", 800, 810, 820, 830, 840)
        with patch("androbolic.kernel_resources.prepare", prepare), patch("androbolic.kernel_resources.write", write), patch(
            "androbolic.kernel_resources.matches", matches,
        ):
            plan = self.command("resource-plan", self.choice, "swappiness", "vm", "20", "--trial", baseline)
            self.assertEqual(plan["previous_state"], 60)
            change = self.command("resource", self.choice, "swappiness", "vm", "20", "--trial", baseline,
                                  "--confirm", plan["plan_id"])
            self.assertEqual(state, 20)
            self.assertEqual(self.command("rollback", self.choice, change["receipt"])["restored_state"], 60)

    def test_freezer_trial_reports_runtime_unchecked_and_restores_configuration(self):
        state = "device_default"

        def prepare(device, value):
            return {"setting": "cached_apps_freezer", "previous": state, "value": value,
                    "build": device.build, "device_config": "true", "runtime_before": True}

        def write(device, plan, *, restore=False):
            nonlocal state
            state = plan["previous"] if restore else plan["value"]

        def matches(device, plan, *, applied):
            return state == plan["value" if applied else "previous"]

        with patch("androbolic.freezer_trial.prepare", prepare), patch("androbolic.freezer_trial.write", write), patch(
            "androbolic.freezer_trial.matches", matches,
        ):
            planned = self.command("freezer-plan", self.choice, "disabled")
            self.assertEqual(state, "device_default")
            change = self.command("freezer", self.choice, "disabled", "--confirm", planned["plan_id"])
            self.assertEqual(state, "disabled")
            self.assertEqual(change["runtime_effect"], "unchecked")
            self.assertEqual(self.command("rollback", self.choice, change["receipt"])["restored_state"],
                             "device_default")
            self.assertEqual(state, "device_default")
