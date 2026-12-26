"""Failure injection against the recovery journal and the real CLI with fake Android I/O."""
from contextlib import redirect_stderr
import io
from pathlib import Path
import subprocess
import sys
import unittest

from androbolic import cleanup
from androbolic.readable import render
from test_cleanup import PACKAGE, cli, Android
import test_device_batch
import test_guide


class RecoveryReadiness(unittest.TestCase):
    def setUp(self):
        self.tool = test_guide.GuideTests()
        self.addCleanup(self.tool.doCleanups)
        self.tool.setUp()

    def rejected(self, command, *args):
        with self.assertRaises(SystemExit) as exc, redirect_stderr(io.StringIO()):
            command(*args)
        self.assertEqual(exc.exception.code, 1)

    def test_one_preview_explains_cost_and_rehearses_recovery_without_granting_approval(self):
        t = self.tool
        t.device.characteristics = ""
        original = t.command("cleanup-plan", t.choice, PACKAGE)
        with cleanup.journal(t.folder) as db:
            approvals = db.execute("SELECT * FROM single_approval").fetchall()
        advice = t.guide()
        check = advice["recovery_check"]
        self.assertTrue(check["original_readable"] and check["journal_roundtrip"] and check["home_resolved"])
        self.assertFalse(check["rollback_verified"] or check["device_writes"])
        self.assertEqual(advice["recommendation"]["expected_effect"], "reduce_background_cpu")
        self.assertIn("delayed_notifications", advice["recommendation"]["risks"])
        self.assertEqual(advice["steps"], ["record_baseline", "background-plan", "owner_approval",
                                          "background", "trial-report", "rollback", "rollback-check"])
        for lang, effect, risk in (("ru", "процессор", "уведомлен"), ("en", "background", "notifications")):
            text = render(advice, lang).lower()
            self.assertIn(effect, text)
            self.assertIn(risk, text)
            self.assertIn("rollback-check", text)
            self.assertNotIn(original["plan_id"], text)
        with cleanup.journal(t.folder) as db:
            self.assertEqual(db.execute("SELECT * FROM single_approval").fetchall(), approvals)
            for table in ("active_cleanup", "restored_cleanup", "latest_change"):
                self.assertEqual(db.execute("SELECT * FROM " + table).fetchall(), [])
        self.assertFalse(t.device.writes or t.device.appops_writes)
        self.assertFalse(original["recovery_check"]["rollback_verified"])

    def test_pressure_suggestions_do_not_hide_the_cost_of_an_app_or_governor_change(self):
        t = self.tool
        t.device.available = 160000
        advice = t.guide("--symptom", "memory", "--unused-package", PACKAGE)
        self.assertIn("app_unavailable", advice["recommendation"]["risks"])
        self.assertIn("cleanup", advice["steps"])
        self.assertNotIn("background", advice["steps"])
        t.refresh()
        t.device.frames = [test_guide.frame(i, 2) for i in range(4)]
        t.device.available = 750000
        t.device.storage = "/dev/test 5000000 3000000 2000000 60% /data"
        t.device.characteristics = ""
        base = t.record(1, folder=t.folder)
        answer = t.guide("--trial", base)
        self.assertEqual(answer["next_step"], "review_fresh_plan")
        self.assertIn("power_and_heat", answer["recommendation"]["risks"])
        self.assertTrue(answer["recovery_check"]["journal_roundtrip"])
        self.assertNotIn("record_baseline", answer["steps"])
        self.assertFalse(t.device.kernel.writes)

    def test_failed_probe_cannot_create_single_approval_or_expose_suggestion(self):
        t = self.tool
        with cleanup.journal(t.folder) as db:
            db.execute("CREATE TRIGGER reject_restore BEFORE INSERT ON restored_cleanup "
                       "BEGIN SELECT RAISE(IGNORE); END")
        self.rejected(t.command, "cleanup-plan", t.choice, PACKAGE)
        self.rejected(t.guide)
        self.assertFalse(t.device.writes or t.device.appops_writes)
        with cleanup.journal(t.folder) as db:
            for table in ("active_cleanup", "restored_cleanup", "latest_change", "single_approval"):
                self.assertEqual(db.execute("SELECT * FROM " + table).fetchall(), [])

    def test_failure_after_plan_and_before_apply_never_changes_android(self):
        t = self.tool
        plan = t.command("cleanup-plan", t.choice, PACKAGE)
        with cleanup.journal(t.folder) as db:
            db.execute("CREATE TRIGGER stopped BEFORE INSERT ON restored_cleanup BEGIN SELECT RAISE(IGNORE); END")
        self.rejected(t.command, "cleanup", t.choice, PACKAGE, "--confirm", plan["plan_id"])
        self.assertFalse(t.device.writes)
        self.assertNotIn("active_receipt", t.command("cleanup-plan", t.choice))

    def test_plan_and_apply_probe_verified_update_and_latest_marker_before_android(self):
        t = self.tool
        for operation in ("UPDATE OF plan ON active_cleanup", "INSERT ON latest_change"):
            with self.subTest(operation=operation):
                plan = t.command("cleanup-plan", t.choice, PACKAGE)
                with cleanup.journal(t.folder) as db:
                    db.execute(f"CREATE TRIGGER blocked BEFORE {operation} BEGIN SELECT RAISE(IGNORE); END")
                try:
                    self.rejected(t.command, "cleanup-plan", t.choice, PACKAGE)
                    self.rejected(t.command, "cleanup", t.choice, PACKAGE, "--confirm", plan["plan_id"])
                    self.assertFalse(t.device.writes)
                finally:
                    with cleanup.journal(t.folder) as db:
                        db.execute("DROP TRIGGER blocked")
                        self.assertFalse(db.execute("SELECT * FROM latest_change").fetchall())

    def test_group_rehearses_pending_owner_and_measurement_writes_before_applying(self):
        for hook in ("UPDATE OF owner ON runs WHEN NEW.status='pending'",
                     "UPDATE OF status ON runs WHEN NEW.status='pending'",
                     "INSERT ON latest_change", "INSERT ON group_measurements",
                     "UPDATE OF verified ON group_measurements"):
            with self.subTest(hook=hook):
                t = test_device_batch.DeviceBatchTests()
                self.addCleanup(t.doCleanups)
                t.setUp()
                plan = t.plan()
                with cleanup.journal(t.folder) as db:
                    db.execute(f"CREATE TRIGGER blocked BEFORE {hook} BEGIN SELECT RAISE(IGNORE); END")
                self.rejected(t.plan)
                self.rejected(t.apply, plan)
                self.assertFalse(t.android.writes)
                with cleanup.journal(t.folder) as db:
                    for table in ("runs", "latest_change", "group_measurements"):
                        self.assertFalse(db.execute("SELECT * FROM " + table).fetchall())

    def test_probe_preserves_latest_confirmed_record_and_previous_approval(self):
        t = self.tool
        preview = t.command("cleanup-plan", t.choice, PACKAGE)
        receipt = t.command("cleanup", t.choice, PACKAGE, "--confirm", preview["plan_id"])["receipt"]
        t.command("rollback", t.choice, receipt)
        new = t.command("cleanup-plan", t.choice, PACKAGE)
        t.guide()
        self.assertTrue(t.command("rollback-check", t.choice, receipt)["state_verified"])
        change = t.command("cleanup", t.choice, PACKAGE, "--confirm", new["plan_id"])
        t.command("rollback", t.choice, change["receipt"])
        self.assertEqual(t.device.state, 0)

    def test_failed_closure_keeps_the_receipt_even_if_android_was_restored(self):
        t = self.tool
        plan = t.command("cleanup-plan", t.choice, PACKAGE)
        receipt = t.command("cleanup", t.choice, PACKAGE, "--confirm", plan["plan_id"])["receipt"]
        with cleanup.journal(t.folder) as db:
            db.execute("CREATE TRIGGER stopped BEFORE INSERT ON restored_cleanup BEGIN SELECT RAISE(IGNORE); END")
        self.rejected(t.command, "rollback", t.choice, receipt)
        self.assertEqual(t.device.state, 0)
        self.assertEqual(t.command("cleanup-plan", t.choice)["active_receipt"], receipt)
        with cleanup.journal(t.folder) as db:
            db.execute("DROP TRIGGER stopped")
        self.assertEqual(t.command("rollback", t.choice, receipt)["status"], "restored")
        self.assertEqual(t.device.writes, ["disable-user", "default-state"])

    def test_batch_probe_is_rolled_back_and_cannot_issue_a_plan_with_an_unwritable_journal(self):
        t = test_device_batch.DeviceBatchTests()
        self.addCleanup(t.doCleanups)
        t.setUp()
        approval = t.plan()
        self.assertTrue(approval["recovery_check"]["journal_roundtrip"])
        self.assertFalse(approval["recovery_check"]["rollback_verified"])
        with cleanup.journal(t.folder) as db:
            self.assertEqual(db.execute("SELECT * FROM runs").fetchall(), [])
            db.execute("CREATE TRIGGER wounded BEFORE UPDATE OF status ON runs BEGIN SELECT RAISE(IGNORE); END")
        self.rejected(t.plan)
        self.rejected(t.apply, approval)
        self.assertFalse(t.android.writes)
        with cleanup.journal(t.folder) as db:
            self.assertEqual(db.execute("SELECT * FROM runs").fetchall(), [])

    def test_abrupt_exit_after_device_write_reconnects_with_no_implicit_consent(self):
        t = self.tool
        root = str(Path(__file__).resolve().parents[1])
        child = """
import os, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], str(Path(sys.argv[1]) / 'tests')]
from test_cleanup import Android, cli, PACKAGE
android = Android()
where = Path(sys.argv[2])
def stop(*args, **kwargs):
    answer = android.adb(*args, **kwargs)
    if android.state == 3:
        (where / 'synthetic-state').write_text('3', encoding='ascii')
        os._exit(37)
    return answer
choice = cli(stop, where, 'discover', '--wait', '0')['devices'][0]['id']
plan = cli(stop, where, 'cleanup-plan', choice, PACKAGE)
cli(stop, where, 'cleanup', choice, PACKAGE, '--confirm', plan['plan_id'])
"""
        run = subprocess.run([sys.executable, "-I", "-B", "-c", child, root, str(t.folder)],
                             capture_output=True, timeout=90)
        self.assertEqual(run.returncode, 37, run.stderr[-512:])
        phone = Android()
        phone.state = int((t.folder / "synthetic-state").read_text(encoding="ascii"))
        phone.port, phone.transport = "192.0.2.1:5555", "19"

        def run_cli(*args):
            return cli(phone.adb, t.folder, *args)

        choice = run_cli("discover", "--wait", "0")["devices"][0]["id"]
        guide = run_cli("guide", choice)
        self.assertEqual(guide["next_step"], "check_active_change")
        self.assertIsNone(guide["recommendation"])
        self.assertEqual(guide["steps"], ["cleanup-plan"])
        current = run_cli("cleanup-plan", choice)
        receipt = current["active_receipt"]
        self.assertEqual(current["outcome"], "unverified")
        self.assertNotIn(receipt, str(guide))
        self.rejected(run_cli, "rollback", choice, receipt)
        self.assertFalse(phone.writes)
        self.assertEqual(run_cli("rollback", choice, receipt, "--confirm-uncertain")["status"], "restored")
        self.assertTrue(run_cli("rollback-check", choice, receipt)["state_verified"])
        self.assertEqual(phone.writes, ["default-state"])
