"""Short local summaries preserve the timing, uncertainty and recovery decision."""
from contextlib import redirect_stdout
import io
import sys
import unittest
from unittest.mock import patch

from androbolic import start, resource_scan
from test_cleanup import cli, PACKAGE
from test_pressure_advice import ObservedAndroid
import test_trial_history


class ReadableTests(unittest.TestCase):
    def setUp(self):
        fixture = test_trial_history.HistoryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.directory = fixture.directory
        self.cycle = fixture.cycle

    def text(self, *args, language="ru", device=None):
        output = io.StringIO()
        with patch.object(start, "run_adb", device.adb if device else None), \
                patch.object(start, "ensure_adb", return_value="fake", side_effect=None if device else AssertionError()), \
                patch.object(start, "cleanup_state_dir", return_value=self.directory), \
                patch.object(resource_scan.time, "sleep"), \
                patch.object(sys, "argv", ["start.py", *map(str, args), "--format", language]), redirect_stdout(output):
            start.main()
        return output.getvalue()

    def test_trial_and_history_include_uncertain_results_without_private_inputs(self):
        first = self.cycle(delay=500)
        other = self.cycle(delay=990)
        text = self.text("trial-report", *other[:2])
        self.assertIn("откат", text.lower())
        self.assertIn("1000", text)
        self.assertIn("990", text)
        text = self.text("trial-history", self.directory)
        self.assertIn("Вариант 1", text)
        self.assertIn("1000 → 500 → 1000", text)
        self.assertIn("1000 → 990 → 1000", text)
        self.assertIn("порог", text.lower())
        self.assertNotIn("My private", text)
        self.assertNotIn(str(self.directory), text)
        english = self.text("trial-series", "--cycle", *first, "--cycle", *other, language="en")
        self.assertIn("inconclusive", english.lower())
        self.assertIn("990", english)
        self.assertNotIn("My private", english)

    def test_guide_shows_the_next_step_protection_and_no_approval(self):
        device = ObservedAndroid()
        choice = cli(device.adb, self.directory, "discover", "--wait", "0")["devices"][0]["id"]
        text = self.text("guide", choice, "--device-type", "phone", "--purpose", "music", device=device)
        self.assertIn("background-plan", text)
        self.assertIn(PACKAGE, text)
        self.assertIn("уведомления", text.lower())
        self.assertIn("измер", text.lower())
        self.assertIn("подтвержден", text.lower().replace("ё","е"))
        self.assertIn("rollback", text)
        self.assertNotIn(device.serial, text)
        self.assertNotIn(choice, text)
        self.assertFalse(device.writes or device.appops_writes)

    def test_synthetic_measurements_and_protected_apps_cannot_disappear_in_text(self):
        from androbolic import trial
        from androbolic.readable import render
        for language, marker in (("ru", "синтет"), ("en", "synthetic")):
            with self.subTest(language=language):
                self.assertIn(marker, render(trial.demo()["trial"], language).lower())
        device = ObservedAndroid()
        choice = cli(device.adb, self.directory, "discover", "--wait", "0")["devices"][0]["id"]
        text = self.text("guide", choice, "--keep-package", PACKAGE, device=device)
        self.assertIn("--keep-package", text)
        self.assertNotIn(PACKAGE, text)

    def test_manual_review_includes_unchecked_function_and_no_claim_of_verified_rollback(self):
        text = self.text("workload-check", "--purpose", "reading", "--device-type", "reader",
                         "--before-ms", *[500]*5, "--after-ms", *[200]*5, "--restored-ms", *[500]*5,
                         "--min-gain-ms", 25, "--timing-error-ms", 5, "--same-conditions")
        self.assertIn("Home", text)
        self.assertIn("не проверен", text.lower())
        self.assertIn("500 → 200 → 500", text)
        self.assertNotIn("rollback ID", text)
