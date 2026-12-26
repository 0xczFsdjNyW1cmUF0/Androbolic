"""Recheck restored state even when a timed experiment was interrupted."""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from androbolic import cleanup
from test_background_cli import BackgroundAndroid
from test_cleanup import PACKAGE, cli
from test_system_tuning import TuningAndroid


class ReceiptCheckTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        self.android = TuningAndroid()
        self.select()

    def select(self):
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]

    def command(self, *args):
        return cli(self.android.adb, self.directory, *args)

    def rejected(self, receipt, *flags):
        with self.assertRaises(SystemExit) as failure, redirect_stderr(io.StringIO()):
            self.command("rollback-check", self.choice, receipt, *flags)
        self.assertEqual(failure.exception.code, 1)

    def apply(self, *, group=False, background=False, options=()):
        if group:
            target = self.directory / "changes.json"
            target.write_text(json.dumps([{"kind": "animation", "action": "window-animation"},
                                          {"kind": "package", "package": PACKAGE}]), encoding="utf-8")
            preview, change = "group-plan", "group-apply"
        else:
            target = PACKAGE
            preview, change = ("background-plan", "background") if background else ("cleanup-plan", "cleanup")
        args = (self.choice, target, "--keep-function", "notifications", *options)
        plan = self.command(preview, *args)
        return self.command(change, *args, "--confirm", plan["plan_id"])["receipt"]

    def test_receipt_only_check_never_restores_or_reuses_owner_answers(self):
        receipt = self.apply()
        self.rejected(receipt)
        self.assertEqual(self.android.writes, ["disable-user"])
        self.command("rollback", self.choice, receipt)
        writes = list(self.android.writes)
        self.android.transport = "18"
        self.select()
        args = ("rollback-check", self.choice, receipt)
        result = self.command(*args, "--check-function", "notifications=works", "--check-function", "home=works")
        self.assertEqual(result["result"], "state_and_checks_passed")
        self.assertTrue(result["state_verified"])
        self.assertEqual(result["boot_comparability"], "unknown")
        self.assertEqual(result["home_resolution"], "matches")
        self.assertFalse(result["live_writes"])
        for secret in (self.android.serial, self.android.build, PACKAGE, receipt, self.choice):
            self.assertNotIn(secret, json.dumps(result))
        self.assertEqual(self.command(*args)["functional_checks"], {"home": "unchecked", "notifications": "unchecked"})
        self.assertEqual(self.command(*args, "--check-function", "notifications=fails")["result"], "function_failed")
        self.rejected(receipt, "--group")
        self.rejected("0" * 32)
        self.rejected("invalid")
        for field, drift in [("report_enabled", False), ("home_resolves", False), ("state", 3),
                             ("updated", "2026-03-01 03:00:00"), ("build", "other/build"), ("app_uid", "12345")]:
            with self.subTest(field=field), patch.object(self.android, field, drift):
                self.rejected(receipt)
        self.assertEqual(self.android.writes, writes)

    def test_measured_operation_can_be_checked_without_timing_after_a_failure(self):
        before = self.directory / "before.trial.json"
        self.command("trial-record", self.choice, "before", "app-start", before,
                     "--scenario", "Reader", "--samples-ms", 800, 900, 850, 880, 810)
        receipt = self.apply(options=("--trial", before))
        self.command("rollback", self.choice, receipt)
        self.assertTrue(self.command("rollback-check", self.choice, receipt)["state_verified"])
        self.assertEqual(list(self.directory.glob("*.trial.json")), [before])

    def test_untimed_profile_preserves_the_original_functions_and_checks_the_workload(self):
        receipt = self.apply()
        self.command("rollback", self.choice, receipt)
        writes = list(self.android.writes)
        args = ("rollback-check", self.choice, receipt, "--device-type", "reader", "--purpose", "dashboard",
                "--check-function", "home=works", "--check-function", "notifications=works")
        result = self.command(*args)
        self.assertEqual(result["result"], "check_required_functions")
        self.assertEqual(result["functional_checks"], {"home": "works", "notifications": "works",
                                                       "remote-buttons": "unchecked", "network": "unchecked"})
        result = self.command(*args, "--check-function", "remote-buttons=works", "--check-function", "network=works")
        self.assertEqual(result["result"], "state_and_checks_passed")
        self.assertEqual(self.android.writes, writes)

    def test_background_mode_drift_never_gets_overwritten(self):
        self.android = BackgroundAndroid()
        self.select()
        receipt = self.apply(background=True)
        self.command("rollback", self.choice, receipt)
        self.assertTrue(self.command("rollback-check", self.choice, receipt)["state_verified"])
        self.android.mode = "ignore"
        self.rejected(receipt)
        self.assertEqual(self.android.mode, "ignore")

    def test_unmeasured_group_rechecks_every_step_and_protected_app_without_manifest(self):
        self.android.extra_enabled_apps = ("org.example.required",)
        first = self.apply()
        self.command("rollback", self.choice, first)
        receipt = self.apply(group=True, options=("--keep-package", "org.example.required"))
        self.rejected(first)
        self.rejected(receipt, "--group")
        self.command("group-rollback", self.choice, receipt)
        (self.directory / "changes.json").unlink()
        writes = list(self.android.writes)
        self.rejected(first)
        self.rejected(receipt)
        self.assertTrue(self.command("rollback-check", self.choice, receipt, "--group")["state_verified"])
        for field, drift in [("report_enabled", False), ("home_resolves", False), ("scale", "0.5"),
                             ("extra_enabled_apps", ())]:
            with self.subTest(field=field), patch.object(self.android, field, drift):
                self.rejected(receipt, "--group")
        self.assertEqual(self.android.writes, writes)
        self.apply()
        self.rejected(receipt, "--group")

    def test_legacy_background_group_accepts_pruned_default_only_on_verified_restoration(self):
        self.android = BackgroundAndroid()
        self.select()
        target = self.directory / "changes.json"
        target.write_text(json.dumps([{"kind": "background", "package": PACKAGE}]), encoding="utf-8")
        args = (self.choice, target, "--keep-function", "notifications")
        plan = self.command("group-plan", *args)
        receipt = self.command("group-apply", *args, "--confirm", plan["plan_id"])["receipt"]
        with cleanup.journal(self.directory) as db, db:
            db.execute("DELETE FROM group_measurements WHERE receipt=?", (receipt,))
        self.command("group-rollback", self.choice, receipt)
        adb = self.android.adb
        def pruned(*args, **kwargs):
            if args[-2:] == (PACKAGE, "RUN_ANY_IN_BACKGROUND"):
                return "No operations.\nDefault mode: allow"
            return adb(*args, **kwargs)
        with patch.object(self.android, "adb", pruned):
            checked = self.command("rollback-check", self.choice, receipt, "--group")
            self.assertTrue(checked["state_verified"])
            self.assertEqual(checked["functional_checks"]["notifications"], "unchecked")
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.command("group-plan", *args)
        self.android.mode = "ignore"
        self.rejected(receipt, "--group")
        self.assertEqual(self.android.appops_writes, ["ignore", "allow"])

    def _old_group(self):
        required = "org.example.required"
        self.android.extra_enabled_apps = (required,)
        receipt = self.apply(group=True, options=("--keep-package", required))
        with cleanup.journal(self.directory) as db, db:
            db.execute("DELETE FROM group_measurements WHERE receipt=?", (receipt,))
        self.command("group-rollback", self.choice, receipt)
        return receipt

    def test_untimed_legacy_group_can_prove_protections_from_matching_package_steps(self):
        receipt = self._old_group()
        writes = list(self.android.writes)
        report = self.command("rollback-check", self.choice, receipt, "--group")
        self.assertTrue(report["state_verified"])
        self.assertEqual(report["functional_checks"], {"home": "unchecked", "notifications": "unchecked"})
        self.assertFalse(report["live_writes"])
        for attr, value in (("app_uid", "12325"), ("home_resolves", False), ("scale", "0.5"),
                            ("extra_enabled_apps", ())):
            with self.subTest(attr=attr), patch.object(self.android, attr, value):
                self.rejected(receipt, "--group")
        with cleanup.journal(self.directory) as db, db:
            self.assertIsNone(db.execute("SELECT * FROM group_measurements").fetchone())
            db.execute("DELETE FROM latest_change")
        self.rejected(receipt, "--group")
        self.assertEqual(self.android.writes, writes)

    def test_legacy_recheck_refuses_missing_or_conflicting_protections_and_timed_steps(self):
        receipt = self._old_group()
        with cleanup.journal(self.directory) as db:
            raw = db.execute("SELECT steps FROM runs WHERE receipt=?", (receipt,)).fetchone()[0]
        for flaw in ("no_package", "missing_installation", "home", "lost_plan", "changed_checks",
                     "timed", "partial", "duplicate", "absent_step", "malformed"):
            rows = json.loads(raw)
            if flaw == "no_package":
                rows.pop()
            elif flaw == "missing_installation":
                for side in ("before", "after"):
                    del rows[1][side]["plan"]["installation"]
            elif flaw == "home":
                for side in ("before", "after"):
                    rows[0][side]["plan"]["home"] = "another/.Home"
            elif flaw == "lost_plan":
                del rows[0]["before"]["plan"]
            elif flaw == "changed_checks":
                rows[1]["after"]["plan"]["keep_packages"] = []
            elif flaw == "timed":
                for side in ("before", "after"):
                    rows[1][side]["plan"]["trial_id"] = "a"*64
            elif flaw == "partial":
                rows[1]["status"] = "skipped"
            elif flaw == "duplicate":
                rows.append(rows[1])
            elif flaw == "absent_step":
                rows = []
            elif flaw == "malformed":
                rows[1]["before"]["plan"]["keep_packages"] = "org.example.required"
            with cleanup.journal(self.directory) as db, db:
                db.execute("UPDATE runs SET steps=? WHERE receipt=?", (json.dumps(rows), receipt))
            with self.subTest(flaw=flaw):
                self.rejected(receipt, "--group")

    def test_receipt_without_installation_evidence_or_latest_marker_does_not_pass(self):
        receipt = self.apply()
        self.command("rollback", self.choice, receipt)
        with cleanup.journal(self.directory) as db, db:
            original = db.execute("SELECT plan FROM restored_cleanup").fetchone()[0]
            plan = json.loads(original)
            del plan["installation"]
            db.execute("UPDATE restored_cleanup SET plan=?", (json.dumps(plan),))
        self.rejected(receipt)
        with cleanup.journal(self.directory) as db, db:
            db.execute("UPDATE restored_cleanup SET plan=?", (original,))
            db.execute("DELETE FROM latest_change")
        self.rejected(receipt)
