"""Cross-adapter regressions for interrupted recovery on changing devices."""
import contextlib
import hashlib
import io
import json
import os
import unittest
from unittest.mock import patch

from androbolic import cleanup
from androbolic.adb_tools import CheckupError
from androbolic.quarantine import Quarantine

import test_device_batch as batches
import test_kernel_resources as disks
import test_kernel_trial as governors
import test_system_tuning as tuning
import test_cleanup as apps
import test_storage_backup as backups
import test_quarantine as quarantine
import test_trial as trials


ANIMATION = {"kind": "animation", "action": "window-animation"}
CPU = {"kind": "governor", "policy": "policy0", "value": "schedutil"}
DISK = {"kind": "kernel_resource", "action": "io-scheduler", "selector": "mmcblk1", "value": "mq-deadline"}


class FactoryWithAnimation(batches.FactoryAndroid, tuning.TuningAndroid):
    def adb(self, *args, **kwargs):
        if args[3:5] == ("sh", "-c") and args[6] == "androbolic-animation":
            return tuning.TuningAndroid.adb(self, *args, **kwargs)
        return super().adb(*args, **kwargs)


class RecoveryTests(unittest.TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def rejected(self, command, *args):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as failure:
            command(*args)
        self.assertEqual(failure.exception.code, 1)

    def test_single_operation_invalidates_group_even_after_undo(self):
        t = self.fixture(batches.DeviceBatchTests)
        group = t.plan()
        single = t.command("tune-plan", t.choice, "window-animation")
        receipt = t.command("tune", t.choice, "window-animation", "--confirm", single["plan_id"])["receipt"]
        t.command("rollback", t.choice, receipt)
        self.rejected(t.apply, group)

    def test_group_accepts_equivalent_original_scale_but_does_not_rewrite_it(self):
        t = self.fixture(batches.DeviceBatchTests)
        receipt = t.apply(t.plan())["receipt"]
        t.android.scale = "1"
        self.assertEqual(t.command("group-rollback", t.choice, receipt)["status"], "restored")
        self.assertEqual(t.android.scale, "1")

    def test_reformatted_trial_scale_requires_review_before_group_archive(self):
        t = self.fixture(batches.DeviceBatchTests)
        receipt = t.apply(t.plan())["receipt"]
        t.android.scale = "0.50"
        status = t.command("group-rollback", t.choice, receipt)
        self.assertEqual(status["status"], "pending")
        self.assertEqual(t.android.scale, "0.50")
        self.assertEqual(t.command("group-archive", t.choice, receipt, "--confirm", receipt)["status"], "archived")

    def test_external_change_does_not_restore_write_permission(self):
        t = self.fixture(batches.DeviceBatchTests)
        receipt = t.apply(t.plan())["receipt"]
        t.android.state = 1
        args = ("group-rollback", t.choice, receipt)
        self.assertEqual(t.command(*args)["steps"][-1]["status"], "stale")
        t.android.state = 3
        self.assertEqual(t.command(*args)["status"], "pending")
        self.assertEqual(t.android.state, 3)
        self.assertEqual(t.command(*args, "--confirm-uncertain")["status"], "restored")

    def resources(self, steps, *, reject=False, power=False):
        t = self.fixture(batches.DeviceBatchTests)
        t.manifest.write_text(json.dumps(steps), encoding="utf-8")
        t.cpu = governors.FixtureDevice()
        t.disk = disks.Shell()
        t.disk.identity = t.cpu.identity = (t.android.serial, "0123456789abcdef", t.android.build)
        t.disk.boot = t.android.boot = t.cpu.boot
        t.missing = False
        old = t.android.adb

        def combined(*args, **kwargs):
            if args[3:5] == ("sh", "-c"):
                if args[6].startswith("androbolic-kernel-"):
                    if args[6] == "androbolic-kernel-write":
                        if reject:
                            t.missing = t.cpu.reject = True
                        if power:
                            t.android.animations_disabled = True
                    return t.cpu.shell(*args[3:])
                if args[6].startswith("androbolic-resource-"):
                    if t.missing:
                        raise CheckupError("no target")
                    return t.disk.shell(*args[3:])
            return old(*args, **kwargs)

        t.android.adb = combined
        return t, t.begin_measured_group()[1]

    def test_unwritten_missing_disk_does_not_strand_earlier_setting(self):
        t, result = self.resources([ANIMATION, CPU, DISK], reject=True)
        self.assertEqual(result["status"], "pending")
        self.assertEqual(t.android.scale, "1.0")
        self.assertFalse(t.cpu.writes)
        t.missing = False
        self.assertEqual(t.command("group-rollback", t.choice, result["receipt"])["status"], "restored")

    def test_boot_is_checked_independently_of_disappearing_disk(self):
        t, result = self.resources([ANIMATION, DISK])
        receipt = result["receipt"]
        t.missing = True
        self.assertEqual(t.command("group-rollback", t.choice, receipt)["status"], "pending")
        self.assertEqual(t.android.scale, "0.5")
        t.android.boot = "b" + t.disk.boot[1:]
        status = t.command("group-rollback", t.choice, receipt)
        self.assertEqual(t.android.scale, "1.0")
        self.assertEqual(status["steps"][-1]["reason"], "boot_changed")
        self.assertEqual(t.command("group-archive", t.choice, receipt, "--confirm", receipt)["status"], "archived")

    def test_disappearing_policy_after_reboot(self):
        t, result = self.resources([ANIMATION, CPU])
        t.cpu.writable = False
        t.android.boot = "b" + t.cpu.boot[1:]
        status = t.command("group-rollback", t.choice, result["receipt"])
        self.assertEqual(t.android.scale, "1.0")
        self.assertEqual(status["steps"][-1]["reason"], "boot_changed")
        self.assertEqual(len(t.cpu.writes), 1)

    def test_power_saving_between_steps_rejects_animation_before_write(self):
        t, result = self.resources([CPU, ANIMATION], power=True)
        self.assertEqual(t.android.writes, [])
        self.assertEqual(t.cpu.settings[2], "performance")
        self.assertEqual(result["status"], "restored")

    def factory(self):
        t = self.fixture(batches.DeviceBatchTests)
        t.android = FactoryWithAnimation()
        t.choice = t.command("discover", "--wait", "0")["devices"][0]["id"]
        t.profile = t.folder / "factory.json"
        t.profile.write_text(json.dumps(batches.reviewed_profile()), encoding="utf-8")
        step = {"kind": "preinstalled", "package": batches.OEM_PACKAGE, "profile": t.profile.name}
        t.manifest.write_text(json.dumps([ANIMATION, step]), encoding="utf-8")
        return t

    def test_factory_update_releases_independent_steps_and_allows_archival(self):
        for attr, changed in (("code_path", "/data/app/updated"), ("version", "12"), ("state", 1)):
            with self.subTest(attr=attr):
                t = self.factory()
                receipt = t.apply(t.plan())["receipt"]
                setattr(t.android, attr, changed)
                status = t.command("group-rollback", t.choice, receipt)
                self.assertEqual(t.android.scale, "1.0")
                self.assertEqual(status["steps"][-1]["status"], "stale")
                self.assertEqual(t.command("group-archive", t.choice, receipt, "--confirm", receipt)["status"],
                                 "archived")

    def test_updated_factory_with_hidden_original_releases_animation(self):
        t = self.factory()
        receipt = t.apply(t.plan())["receipt"]
        original = t.android.adb

        def updated(*args, **kwargs):
            result = original(*args, **kwargs)
            if args[3:] == ("dumpsys", "package", batches.OEM_PACKAGE):
                return (result.replace(t.android.code_path, "/data/app/updated")
                        + "\nHidden system packages:\n" + result.split("Packages:")[-1])
            return result

        t.android.adb = updated
        status = t.command("group-rollback", t.choice, receipt)
        self.assertEqual(t.android.scale, "1.0")
        self.assertEqual(status["steps"][-1]["reason"], "app_changed")
        self.assertEqual(t.command("group-archive", t.choice, receipt, "--confirm", receipt)["status"], "archived")

    def test_replacing_reviewed_evidence_requires_a_new_plan(self):
        t = self.factory()
        plan = t.plan()
        profile = batches.reviewed_profile()
        profile["review_ref"] = "different-review-002"
        t.profile.write_text(json.dumps(profile), encoding="utf-8")
        self.rejected(t.apply, plan)
        self.assertFalse(t.android.writes)

    def test_legacy_receipt_needs_consent_for_unbound_installation(self):
        t = self.fixture(apps.CleanupTests)
        receipt = t.call("cleanup", apps.PACKAGE, "--confirm", t.approved())["receipt"]
        with cleanup.journal(t.state_dir) as db, db:
            raw = json.loads(db.execute("SELECT plan FROM active_cleanup").fetchone()[0])
            del raw["installation"]
            db.execute("UPDATE active_cleanup SET plan=?", (json.dumps(raw),))
        t.android.app_uid = "10777"
        self.rejected(t.call, "rollback", receipt)
        self.assertEqual(t.android.state, 3)
        self.assertEqual(t.call("rollback", receipt, "--confirm-uncertain")["status"], "restored")

    def test_equivalent_scale_spellings_do_not_block_recovery(self):
        for value in ("1", "0.50"):
            with self.subTest(value=value):
                t = self.fixture(tuning.SystemTuningTests)
                receipt = t.apply(t.plan())["receipt"]
                t.android.scale = value
                if value == "1":
                    self.assertEqual(t.command("rollback", t.choice, receipt)["status"], "restored")
                else:
                    self.rejected(t.command, "rollback", t.choice, receipt)
                    self.assertEqual(t.command("archive-receipt", t.choice, receipt, "--confirm-reviewed")["status"],
                                     "archived")
                self.assertEqual(t.android.writes, ["0.5"])

    def test_rollback_intent_is_durable_before_reverse_rename(self):
        t = self.fixture(quarantine.QuarantineTests)
        receipt = t.apply()["receipt_id"]

        def interrupted(*args):
            raise KeyboardInterrupt

        t.backend.after_rename = interrupted
        with self.assertRaises(KeyboardInterrupt):
            t.workflow.rollback(receipt)
        t.backend.after_rename = None
        retry = Quarantine(t.backend, t.journal)
        self.assertEqual(retry.active()["status"], "uncertain")
        self.assertEqual(t.backend.read(t.source), b"original sample")
        self.assertEqual(retry.rollback(receipt)["status"], "restored")

    def test_same_size_rewrite_during_sync_is_not_verified(self):
        t = self.fixture(backups.BackupTests)
        sync = os.fsync

        def race(fd):
            stage = next(t.directory.glob(".androbolic-*/data"))
            with stage.open("r+b") as handle:
                handle.write(b"x" * len(backups.CONTENTS))
            sync(fd)

        with patch("os.fsync", race), self.assertRaises(CheckupError):
            t.copy()

    def test_intervening_archived_setting_invalidates_baseline_before_apply(self):
        t = self.fixture(trials.TrialTests)
        t.device = tuning.TuningAndroid()
        before = t.record("before", [1100] * 5)
        p = t.run_cli("tune-plan", "window-animation")
        change = t.run_cli("tune", "window-animation", "--confirm", p["plan_id"])
        t.device.scale = "2.0"
        t.run_cli("archive-receipt", change["receipt"], "--confirm-reviewed")
        self.rejected(t.run_cli, "cleanup-plan", apps.PACKAGE, "--trial", before)

    def test_incomplete_reservation_has_actionable_diagnosis_without_deleting_it(self):
        t = self.fixture(quarantine.QuarantineTests)
        t._resumable_backend([])

        def stop(source, destination, expected):
            t.backend.put(destination, b"")
            raise CheckupError("marker write failed")

        def probe(*args):
            raise CheckupError("no marker")

        t.backend.reserve_copy = stop
        t.backend.probe_reservation = probe
        receipt = t.apply()["receipt_id"]
        for _ in range(2):
            result = Quarantine(t.backend, t.journal).rollback(receipt)
            self.assertEqual(result["status"], "uncertain")
            self.assertEqual(result["recovery_blocked"], "reservation_unverified")
            self.assertEqual(t.backend.read(t.source), b"original sample")
