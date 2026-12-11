import contextlib
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from test_cleanup import PACKAGE, cli
from test_firmware_cleanup import FactoryAndroid
from test_firmware_profiles import PACKAGE as OEM_PACKAGE, reviewed_profile
from test_system_tuning import TuningAndroid


class DeviceBatchTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.android = TuningAndroid()
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]
        self.manifest = self.folder / "actions.json"
        self.manifest.write_text(json.dumps([
            {"kind": "animation", "action": "window-animation"},
            {"kind": "package", "package": PACKAGE},
        ]), encoding="utf-8")

    def command(self, *args):
        return cli(self.android.adb, self.folder, *args)

    def plan(self):
        return self.command("group-plan", self.choice, self.manifest)

    def apply(self, plan):
        return self.command("group-apply", self.choice, self.manifest, "--confirm", plan["plan_id"])

    def test_group_reverses_real_cli_adapters_and_consumes_latest_approval(self):
        old = self.plan()
        plan = self.plan()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.apply(old)
        result = self.apply(plan)
        self.assertEqual(result["status"], "applied")
        self.assertEqual((self.android.scale, self.android.state), ("0.5", 3))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.command("tune-plan", self.choice, "transition-animation")
        self.manifest.unlink()
        restored = self.command("group-rollback", self.choice, result["receipt"])
        self.assertEqual(restored["status"], "restored")
        self.assertEqual((self.android.scale, self.android.state), ("1.0", 0))

    def test_disconnect_pending_requires_confirmation_and_fresh_transport(self):
        plan = self.plan()
        self.android.disconnect = True
        applied = self.apply(plan)
        self.assertEqual(applied["status"], "pending")
        self.android.disconnect = False
        self.android.transport = "15"
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]
        active = self.command("group-status", self.choice)
        self.assertEqual(active["receipt"], applied["receipt"])
        pending = self.command("group-rollback", self.choice, active["receipt"])
        self.assertEqual(pending["status"], "pending")
        recovered = self.command("group-rollback", self.choice, active["receipt"], "--confirm-uncertain")
        self.assertEqual(recovered["status"], "restored")
        self.assertEqual((self.android.scale, self.android.state), ("1.0", 0))

    def test_single_receipt_blocks_group_before_any_write(self):
        plan = self.plan()
        single = self.command("tune-plan", self.choice, "animator-duration")
        self.command("tune", self.choice, "animator-duration", "--confirm", single["plan_id"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.apply(plan)
        self.assertEqual((self.android.scale, self.android.state), ("1.0", 0))

    def test_oem_and_ad_plans_pin_distinct_consent_and_restore_without_profile(self):
        self.android = FactoryAndroid()
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]
        record = reviewed_profile()
        record["benefit"].update(kind="ads", metric="ad_impressions", baseline=[5, 6, 8],
                                 after=[0, 0, 0], recovered=[5, 6, 8])
        profile = self.folder / "factory.json"
        profile.write_text(json.dumps(record), encoding="utf-8")
        action = {"kind": "preinstalled", "package": OEM_PACKAGE, "profile": profile.name}
        self.manifest.write_text(json.dumps([action]), encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.command("group-plan", self.choice, self.manifest, "--keep-package", "org.example.required")
        plan = self.plan()
        self.assertEqual(plan["actions"][0]["before"], 0)
        action["kind"] = "ads"
        self.manifest.write_text(json.dumps([action]), encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.apply(plan)
        self.assertFalse(self.android.writes)
        applied = self.apply(self.plan())
        self.assertEqual((applied["status"], self.android.state), ("applied", 3))
        profile.unlink()
        self.assertEqual(self.command("group-rollback", self.choice, applied["receipt"])["status"], "restored")
        self.assertEqual(self.android.writes, ["disable-user", "default-state"])

    def test_explicit_archive_after_firmware_change_keeps_recovery_history(self):
        applied = self.apply(self.plan())
        receipt = applied["receipt"]
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.command("group-archive", self.choice, receipt, "--confirm", receipt)
        writes = list(self.android.writes)
        self.android.build += ":new"
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]
        self.assertEqual(self.command("group-rollback", self.choice, receipt)["status"], "pending")
        archived = self.command("group-archive", self.choice, receipt, "--confirm", receipt)
        self.assertEqual(archived["status"], "archived")
        self.assertEqual(self.command("group-status", self.choice)["status"], "idle")
        self.assertEqual(self.android.writes, writes)
