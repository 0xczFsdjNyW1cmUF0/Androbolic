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

    def test_update_before_second_write_is_archivable_after_recovering_first(self):
        plan = self.plan()
        adb = self.android.adb

        def updating(*args, **kwargs):
            result = adb(*args, **kwargs)
            if self.android.scale == "0.5":
                self.android.version = "12"
            return result

        self.android.adb = updating
        result = self.apply(plan)
        self.assertEqual(result["status"], "pending")
        self.assertEqual(self.android.writes, ["0.5", "1.0"])
        self.assertEqual(result["steps"][-1]["status"], "stale")
        receipt = result["receipt"]
        self.assertEqual(self.command("group-archive", self.choice, receipt, "--confirm", receipt)["status"],
                         "archived")
        self.assertEqual(self.android.state, 0)

    def test_archive_of_newer_group_does_not_restore_an_older_measurement(self):
        before, first = self.begin_measured_group()
        self.command("group-rollback", self.choice, first["receipt"])
        second = self.apply(self.plan())["receipt"]
        self.android.version = "12"
        self.command("group-rollback", self.choice, second)
        self.command("group-archive", self.choice, second, "--confirm", second)
        self.android.state = 0
        self.android.version = "11"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.record_group_trial("restored", [920] * 5, "--baseline", before, "--group", first["receipt"])

    def test_reboot_invalidates_kernel_step_but_recovers_animation(self):
        from test_kernel_resources import Shell

        resource = Shell()
        resource.identity = (self.android.serial, "0123456789abcdef", self.android.build)
        adb = self.android.adb

        def combined(*args, **kwargs):
            if args[3:5] == ("sh", "-c") and args[6].startswith("androbolic-resource-"):
                return resource.shell(*args[3:])
            return adb(*args, **kwargs)

        self.android.adb = combined
        self.manifest.write_text(json.dumps([
            {"kind": "animation", "action": "window-animation"},
            {"kind": "kernel_resource", "action": "swappiness", "selector": "vm", "value": "29"},
        ]), encoding="utf-8")
        _, group = self.begin_measured_group()
        self.assertEqual((self.android.scale, resource.memory), ("0.5", "29"))
        resource.boot = self.android.boot = "b" + resource.boot[1:]
        resource.memory = "60"
        result = self.command("group-rollback", self.choice, group["receipt"])
        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["steps"][1]["reason"], "boot_changed")
        self.assertEqual((self.android.scale, resource.memory), ("1.0", "60"))
        self.assertEqual(sum(cmd[3] == "androbolic-resource-write" for cmd in resource.calls), 1)

    def test_new_role_between_steps_prevents_disable_and_recovers_animation(self):
        plan = self.plan()
        adb = self.android.adb

        def changing(*args, **kwargs):
            result = adb(*args, **kwargs)
            if self.android.scale == "0.5":
                self.android.role_holder = True
            return result

        self.android.adb = changing
        self.assertEqual(self.apply(plan)["status"], "restored")
        self.assertEqual(self.android.writes, ["0.5", "1.0"])
        self.assertEqual(self.android.state, 0)

    def test_stale_app_does_not_strand_earlier_settings_or_fake_a_restore(self):
        receipt = self.apply(self.plan())["receipt"]
        self.android.version = "12"
        result = self.command("group-rollback", self.choice, receipt)
        self.assertEqual(result["status"], "pending")
        self.assertEqual(self.android.writes, ["0.5", "disable-user", "1.0"])
        self.assertEqual(result["steps"][-1]["status"], "stale")
        self.android.version = "11"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.command("group-archive", self.choice, receipt, "--confirm", receipt)
        self.android.version = "12"
        archived = self.command("group-archive", self.choice, receipt, "--confirm", receipt)
        self.assertEqual(archived["status"], "archived")
        self.assertFalse(archived["device_writes"])
        self.assertEqual(self.command("group-status", self.choice)["status"], "idle")

    def test_power_saving_allows_group_restore_only_at_the_recorded_scale(self):
        receipt = self.apply(self.plan())["receipt"]
        self.android.animations_disabled = True
        self.android.scale = "0.75"
        self.assertEqual(self.command("group-rollback", self.choice, receipt)["status"], "pending")
        self.assertEqual(self.android.scale, "0.75")
        self.android.scale = "0.5"
        self.assertEqual(self.command("group-rollback", self.choice, receipt)["status"], "restored")
        self.assertEqual(self.android.scale, "1.0")

    def test_group_preserves_previous_single_recovery_evidence_but_blocks_old_sample(self):
        before = self.record_group_trial("before", [900] * 5, "--scenario", "Start app")
        plan = self.command("cleanup-plan", self.choice, PACKAGE, "--trial", before)
        change = self.command("cleanup", self.choice, PACKAGE, "--trial", before, "--confirm", plan["plan_id"])
        self.command("rollback", self.choice, change["receipt"])
        group = self.apply(self.plan())
        self.command("group-rollback", self.choice, group["receipt"])
        self.assertIn("last_restore", self.command("cleanup-plan", self.choice))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.record_group_trial("restored", [920] * 5, "--baseline", before)

    def test_intervening_single_trial_invalidates_group_restored_measurement(self):
        before, group = self.begin_measured_group()
        self.command("group-rollback", self.choice, group["receipt"])
        plan = self.command("tune-plan", self.choice, "window-animation")
        single = self.command("tune", self.choice, "window-animation", "--confirm", plan["plan_id"])
        self.command("rollback", self.choice, single["receipt"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.record_group_trial("restored", [920] * 5, "--baseline", before, "--group", group["receipt"])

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

    def record_group_trial(self, phase, values, *options):
        record = self.folder / (phase + ".trial.json")
        self.command("trial-record", self.choice, phase, "app-start", record, *options, "--samples-ms", *values)
        return record

    def begin_measured_group(self):
        before = self.record_group_trial("before", [900, 920, 930, 940, 950],
                                         "--scenario", "Open the agreed app", "--check-function", "home=works")
        options = ("--trial", before, "--keep-function", "home", "--keep-function", "notifications")
        plan = self.command("group-plan", self.choice, self.manifest, *options)
        group = self.command("group-apply", self.choice, self.manifest, *options, "--confirm", plan["plan_id"])
        return before, group

    def test_measured_group_records_before_after_and_restored_through_cli(self):
        before, group = self.begin_measured_group()
        self.assertEqual(group["status"], "applied")
        self.assertEqual((self.android.scale, self.android.state), ("0.5", 3))
        options = ("--baseline", before, "--group", group["receipt"], "--check-function", "home=works")
        after = self.record_group_trial("after", [600, 610, 620, 630, 640], *options)
        self.assertEqual(json.loads(after.read_text(encoding="utf-8"))["checks"]["notifications"], "unchecked")
        self.android.transport = "15"
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]
        self.assertEqual(self.command("group-rollback", self.choice, group["receipt"])["status"], "restored")
        self.assertEqual((self.android.scale, self.android.state), ("1.0", 0))
        restored = self.record_group_trial("restored", [900, 920, 930, 940, 950], *options,
                                           "--check-function", "notifications=works")
        summary = self.command("trial-report", before, after, "--restored", restored)
        self.assertEqual(summary["operation"], "group")
        self.assertEqual(summary["timing"]["result"], "faster")
        self.assertEqual(summary["timing"]["rollback_comparison"]["result"], "median_in_reference_range")
        self.assertEqual(summary["functional_checks"]["notifications"]["restored"], "works")
        self.assertNotIn(group["receipt"], json.dumps(summary))

    def test_measured_group_rejects_drift_wrong_baseline_and_wrong_phase(self):
        other = self.folder / "other.json"
        self.command("trial-record", self.choice, "before", "app-start", other, "--scenario", "Other task",
                     "--samples-ms", 1, 2, 3, 4, 5)
        before, group = self.begin_measured_group()
        receipt = group["receipt"]
        for phase, baseline, chosen_receipt in (("after", other, receipt), ("restored", before, receipt),
                                                ("after", before, "0" * 32)):
            with self.subTest(phase=phase, baseline=baseline.name, receipt=chosen_receipt), \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.record_group_trial(phase, [1, 2, 3, 4, 5], "--baseline", baseline, "--group", chosen_receipt)
        self.android.scale = "0.75"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.record_group_trial("after", [1, 2, 3, 4, 5], "--baseline", before, "--group", receipt)
        self.android.scale = "0.5"
        self.assertEqual(self.command("group-rollback", self.choice, receipt)["status"], "restored")
        self.android.scale = "0.75"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.record_group_trial("restored", [1, 2, 3, 4, 5], "--baseline", before, "--group", receipt)

    def test_pending_group_does_not_accept_a_measurement(self):
        self.android.disconnect = True
        before, group = self.begin_measured_group()
        self.assertEqual(group["status"], "pending")
        self.android.disconnect = False
        options = ("--baseline", before, "--group", group["receipt"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.record_group_trial("after", [1, 2, 3, 4, 5], *options)
        restored = self.command("group-rollback", self.choice, group["receipt"], "--confirm-uncertain")
        self.assertEqual(restored["status"], "restored")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.record_group_trial("restored", [1, 2, 3, 4, 5], *options)

    def test_active_group_blocks_baseline_and_restored_single_trial(self):
        values = [900, 920, 930, 940, 950]
        before = self.record_group_trial("before", values, "--scenario", "Open the agreed app")
        plan = self.command("cleanup-plan", self.choice, PACKAGE, "--trial", before)
        single = self.command("cleanup", self.choice, PACKAGE, "--trial", before, "--confirm", plan["plan_id"])
        self.assertEqual(self.command("rollback", self.choice, single["receipt"])["status"], "restored")
        self.manifest.write_text(json.dumps([{"kind": "animation", "action": "window-animation"}]),
                                 encoding="utf-8")
        group = self.apply(self.plan())
        self.assertEqual(group["status"], "applied")
        for phase, options, expected in (
            ("before", ("--scenario", "New task"), "Record the baseline before"),
            ("restored", ("--baseline", before), "Finish rollback before measuring"),
        ):
            output = self.folder / (phase + "-during-group.json")
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as failure:
                self.command("trial-record", self.choice, phase, "app-start", output, *options,
                             "--samples-ms", *values)
            self.assertEqual(failure.exception.code, 1)
            self.assertIn(expected, errors.getvalue())
            self.assertFalse(output.exists())
        self.assertEqual(self.command("group-rollback", self.choice, group["receipt"])["status"], "restored")

    def test_only_latest_group_can_supply_a_restored_measurement(self):
        before, first = self.begin_measured_group()
        self.assertEqual(self.command("group-rollback", self.choice, first["receipt"])["status"], "restored")
        second = self.apply(self.plan())
        self.assertEqual(second["status"], "applied")
        self.assertEqual(self.command("group-rollback", self.choice, second["receipt"])["status"], "restored")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as failure:
            self.record_group_trial("restored", [1, 2, 3, 4, 5], "--baseline", before, "--group", first["receipt"])
        self.assertEqual(failure.exception.code, 1)
        self.assertFalse((self.folder / "restored.trial.json").exists())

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
        status = self.command("rollback-check", self.choice, applied["receipt"], "--group")
        self.assertTrue(status["state_verified"])
        self.assertEqual(status["functional_checks"]["home"], "unchecked")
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
