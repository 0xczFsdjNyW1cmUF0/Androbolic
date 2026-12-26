"""A guided run cannot grant approval, bypass recovery or reuse an unrelated result."""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from androbolic import resource_scan, trial
from androbolic.storage_backup import source_file
from test_cleanup import cli, PACKAGE
from test_generations import OldAndroid
from test_pressure_advice import ObservedAndroid
from test_quarantine_cli import QuarantineDevice
from test_resource_scan import frame
from test_system_tuning import TuningAndroid


class GuideTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.history = self.folder / "history"
        self.history.mkdir()
        self.device = ObservedAndroid()
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]
        timer = patch.object(resource_scan.time, "sleep")
        timer.start()
        self.addCleanup(timer.stop)

    def command(self, *args):
        return cli(self.device.adb, self.folder, *args)

    def guide(self, *args):
        return self.command("guide", self.choice, *args)

    def refresh(self):
        self.device.pos = 0
        self.device.foreground = ["com.android.settings"] * 12
        self.device.status = [0, 0]
        self.device.power = [False, False]
        self.device.io = ["0.00", "0.00"]
        self.device.cpu = ["4.10", "3.20"]

    def reject(self, *args):
        with self.assertRaises(SystemExit) as exc, redirect_stderr(io.StringIO()):
            self.guide(*args)
        self.assertEqual(exc.exception.code, 1)
        self.assertFalse(self.device.writes or self.device.appops_writes or self.device.kernel.writes)

    def test_selected_transport_and_measured_app_with_all_role_checks_without_approval(self):
        old = self.command("cleanup-plan", self.choice, PACKAGE)
        answer = self.guide("--device-type", "phone", "--purpose", "music", "--symptom", "app")
        self.assertEqual(answer["next_step"], "record_baseline")
        self.assertFalse(answer["live_writes"] or answer["speedup_measured"] or answer["hardware_qualified"])
        self.assertEqual(answer["recommendation"]["next_plan"], "background-plan")
        self.assertEqual(answer["recommendation"]["package"], PACKAGE)
        self.assertEqual(answer["recommendation"]["rollback"], "rollback")
        self.assertIn("sustained_cpu", answer["recommendation"]["reasons"])
        self.assertCountEqual(answer["keep_functions"],
                              ["notifications", "bluetooth-audio", "media", "alarm", "calls", "home", "network"])
        self.assertEqual(answer["home_resolution"], "verified")
        self.assertTrue(answer["requires_owner_approval"])
        for secret in ("plan_id", self.choice, self.device.serial, self.device.boot, self.device.build, "10234"):
            self.assertNotIn(secret, json.dumps(answer))
        self.assertFalse(self.device.writes or self.device.appops_writes)
        receipt = self.command("cleanup", self.choice, PACKAGE, "--confirm", old["plan_id"])["receipt"]
        status = self.guide("--history", self.folder / "missing")
        self.assertEqual(status["next_step"], "check_active_change")
        self.assertEqual(status["recovery"], ["cleanup-plan"])
        self.assertIsNone(status["recommendation"])
        self.assertNotIn(receipt, str(status))
        self.assertEqual(self.device.writes, ["disable-user"])
        self.command("rollback", self.choice, receipt)
        self.assertEqual(self.device.state, 0)

    def test_pressure_without_an_unused_declaration_cannot_trigger_disabling(self):
        self.device.available = 160000
        answer = self.guide("--symptom", "memory")
        self.assertIsNone(answer["recommendation"])
        self.assertEqual(answer["next_step"], "review_memory")
        self.refresh()
        answer = self.guide("--symptom", "memory", "--unused-package", PACKAGE)
        self.assertEqual(answer["recommendation"]["next_plan"], "cleanup-plan")
        self.assertIn("large_pss_under_pressure", answer["recommendation"]["reasons"])
        self.assertEqual(answer["recommendation"]["pss_sources"], ["compact", "compact"])
        self.refresh()
        self.assertIsNone(self.guide("--keep-package", PACKAGE)["recommendation"])
        self.assertFalse(self.device.writes or self.device.appops_writes)

    def test_missing_pressure_evidence_stays_unknown_in_both_languages(self):
        from androbolic.readable import render

        self.device.available = 160000
        self.device.frames = [frame(i, 0) for i in range(4)]
        self.device.compact = ""
        report = self.guide("--symptom", "memory", "--unused-package", PACKAGE)
        self.assertEqual(report["scan_status"], "incomplete_memory_sample")
        self.assertEqual(report["incomplete_memory_apps"], 1)
        self.assertIsNone(report["recommendation"])
        self.assertIn("не удалось измерить PSS", render(report, "ru"))
        self.assertIn("could not measure PSS", render(report, "en"))
        self.assertNotIn(PACKAGE, render(report, "ru"))
        self.assertFalse(self.device.writes or self.device.appops_writes or self.device.kernel.writes)

    def test_no_intervention_with_failed_home_transient_load_or_heat(self):
        self.device.home_resolves = False
        self.assertEqual(self.guide()["next_step"], "verify_home")
        self.assertEqual(self.device.pos, 0)
        self.device.home_resolves = True
        self.device.status = [0, 2]
        check = self.guide()
        self.assertIsNone(check["recommendation"])
        self.assertEqual(check["next_step"], "repeat_when_stable")
        self.refresh()
        self.device.frames = [frame(i, 2) for i in range(4)]
        self.assertIsNone(self.guide()["recommendation"])
        self.assertFalse(self.device.writes or self.device.appops_writes)

    def test_reject_device_transport_or_home_drift_and_conflicting_owner_instructions(self):
        self.reject("--keep-package", PACKAGE, "--unused-package", PACKAGE)
        real = resource_scan.scan
        for field, altered in (("build", "other/build"), ("transport", "81"), ("home_resolves", False),
                               ("boot", "12345678-0000-0000-0000-000000000002")):
            old = getattr(self.device, field)
            def changed(*args, **kwargs):
                observed = real(*args, **kwargs)
                setattr(self.device, field, altered)
                return observed
            self.refresh()
            with patch.object(resource_scan, "scan", side_effect=changed):
                self.reject()
            setattr(self.device, field, old)

    def test_no_hidden_governor_proposal_on_other_symptoms_or_incompatible_baseline(self):
        self.device.frames = [frame(i, 2) for i in range(4)]
        self.device.storage = "/dev/test 5000000 3000000 2000000 60% /data"
        result = self.guide("--symptom", "heat")
        self.assertNotIn("governor-plan", json.dumps(result))
        self.refresh()
        self.device.characteristics = ""
        self.device.power = [True, False, False]
        self.device.io = ["0.00"] * 3
        self.device.status = [0] * 3
        self.device.cpu = ["4.10"] * 3
        base = self.folder / "before.trial.json"
        self.command("trial-record", self.choice, "before", "app-start", base, "--scenario", "Opening",
                     "--conditions", "quiet", "--min-gain-ms", 50, "--timing-error-ms", 5, "--system",
                     "--check-function", "home=works", "--samples-ms", 800, 801, 802, 803, 804)
        answer = self.guide("--trial", base)
        self.assertEqual(answer["next_step"], "review_conditions")
        self.assertNotIn("governor-plan", json.dumps(answer))
        self.assertFalse(self.device.kernel.writes)

    def test_suggested_policy_survives_plan_apply_and_recovery_with_all_protections(self):
        self.device.frames = [frame(i, 2) for i in range(4)]
        self.device.storage = "/dev/test 5000000 3000000 2000000 60% /data"
        self.device.characteristics = ""
        base = self.record(1, folder=self.folder)
        answer = self.guide("--trial", base)
        option = answer["recommendation"]
        args = (self.choice, option["policy"], option["value"], "--trial", base, "--keep-function", "home")
        approval = self.command(option["next_plan"], *args)["plan_id"]
        self.assertFalse(self.device.kernel.writes)
        changed = self.command("governor", *args, "--confirm", approval)
        after = self.record(2, "after", 600, base, folder=self.folder)
        self.assertEqual(self.guide()["next_step"], "check_active_change")
        self.command("rollback", self.choice, changed["receipt"])
        restored = self.record(3, "restored", 1000, base, folder=self.folder)
        self.assertTrue(self.command("trial-recheck", self.choice, base, restored)["state_verified"])
        self.assertEqual(self.device.kernel.writes,
                         [("policy0", "powersave", "schedutil"), ("policy0", "schedutil", "powersave")])
        report = self.command("trial-report", base, after, "--restored", restored)
        self.assertEqual(report["next_step"], "repeat_independently")

    def test_cannot_infer_permission_from_history_or_unavailable_counters(self):
        self.device.frames[0] = "unknown"
        self.reject()
        self.assertFalse((self.folder / "quarantine.sqlite3").exists())

    def test_legacy_and_future_guide_only_offer_owner_trials(self):
        for sdk in ("1", "10", "13", "19", "21", "23", "37"):
            source = OldAndroid(sdk)
            def fake(*args, **kwargs):
                if args == ("devices", "-l"):
                    return "List of devices attached\nfixture device usb:1-1 transport_id:5"
                if args[:2] == ("mdns", "services"):
                    return ""
                return source(*args, transport_id=kwargs.get("transport_id"))
            result = cli(fake, self.folder, "discover", "--wait", 0)
            choice = result["devices"][0]["id"]
            answer = cli(fake, self.folder, "guide", choice, "--purpose", "photo-frame")
            self.assertEqual(answer["next_step"], "workload-check")
            self.assertTrue(answer["workload"]["manual_only"])
            self.assertIsNone(answer["recommendation"])
            self.assertFalse(answer["live_writes"])
            self.assertNotIn("PRIVATE", json.dumps(answer))
            self.assertNotIn("android_id", " ".join(source.calls))
            self.assertNotIn("com.private.personal", json.dumps(answer))

    def test_group_and_quarantine_recovery_are_prior_to_observation_or_plan(self):
        self.device = TuningAndroid()
        manifest = self.folder / "batch.json"
        manifest.write_text(json.dumps([{"kind": "animation", "action": "window-animation"},
                                        {"kind": "package", "package": PACKAGE}]), encoding="utf-8")
        token = self.command("group-plan", self.choice, manifest)["plan_id"]
        change = self.command("group-apply", self.choice, manifest, "--confirm", token)
        self.assertEqual(self.guide()["recovery"], ["group-status"])
        self.command("group-rollback", self.choice, change["receipt"])
        self.device = QuarantineDevice()
        name, content = "sample.bin", b"fixture file"
        self.device.helper.fs.put(source_file(name), content)
        backup = self.folder / "backup"
        backup.write_bytes(content)
        args = (self.choice, name, "--helper-sha256", self.device.helper_hash, "--backup", backup)
        token = self.command("quarantine-plan", *args)["plan_id"]
        changed = self.command("quarantine", *args, "--confirm", token)
        calls = list(self.device.helper.calls)
        answer = self.guide()
        self.assertEqual(answer["recovery"], ["quarantine-status"])
        self.assertNotIn(name, json.dumps(answer))
        self.assertEqual(self.device.helper.calls, calls)
        self.command("quarantine-rollback", self.choice, changed["receipt_id"])

    def record(self, n, phase="before", delay=1000, base=None, scenario="Read one page", folder=None):
        output = (folder or self.history) / f"{n}-{phase}.trial.json"
        rules = ("--conditions", "quiet", "--min-gain-ms", 80, "--min-gain-percent", 15,
                 "--timing-error-ms", 5, "--scenario", scenario)
        self.command("trial-record", self.choice, phase, "app-start", output,
                     *(rules if base is None else ("--baseline", base, "--same-conditions")),
                     "--check-function", "home=works", "--samples-ms", *[delay]*4, delay+n)
        return output

    def cycle(self, n, delay=600):
        self.device.characteristics = ""
        base = self.record(n)
        args = (self.choice, PACKAGE, "--trial", base, "--keep-function", "home")
        token = self.command("background-plan", *args)["plan_id"]
        receipt = self.command("background", *args, "--confirm", token)["receipt"]
        self.record(n, "after", delay, base)
        self.command("rollback", self.choice, receipt)
        return self.record(n, "restored", 1000, base)

    def test_history_guidance_requires_latest_receipt_matching_scope_and_new_baseline(self):
        self.cycle(1)
        self.cycle(2)
        actions = list(self.device.appops_writes)
        args = ("--history", self.history)
        answer = self.guide(*args)
        self.assertEqual(answer["next_step"], "record_matching_baseline")
        self.assertIsNone(answer["recommendation"])
        self.refresh()
        fresh = self.record(3, folder=self.folder)
        answer = self.guide(*args, "--trial", fresh)
        self.assertEqual(answer["next_step"], "review_fresh_plan")
        self.assertEqual(answer["recommendation"]["next_plan"], "background-plan")
        self.assertEqual(answer["history"]["matched_variant"], 1)
        self.assertFalse(answer["speedup_measured"])
        self.assertNotIn("Read one page", str(answer))
        self.assertNotIn("plan_id", str(answer))
        self.refresh()
        other = self.record(4, folder=self.folder, scenario="Switch app")
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.guide(*args, "--trial", other)
        self.refresh()
        changed = self.guide(*args, "--trial", fresh, "--unused-package", PACKAGE)
        self.assertEqual(changed["next_step"], "no_matching_change")
        self.assertIsNone(changed["recommendation"])
        self.assertEqual(actions, self.device.appops_writes)
        self.assertEqual(self.device.mode, "allow")
        self.refresh()
        self.device.version = "15"
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.guide(*args, "--trial", fresh)

    def test_baseline_checks_are_protected_on_success_and_named_on_failure(self):
        self.device.characteristics = ""
        for value in ("works", "fails"):
            self.refresh()
            fresh = self.record(5 if value == "works" else 6, folder=self.folder)
            row = trial.load_record(fresh)
            row["checks"]["camera"] = value
            fresh.write_text(json.dumps(row), encoding="utf-8")
            answer = self.guide("--trial", fresh)
            with self.subTest(value=value):
                self.assertIn("camera", answer["keep_functions"])
                self.assertEqual(answer["next_step"], "review_fresh_plan" if value == "works" else "check_required_functions")

    def test_new_baseline_must_overlap_every_restored_range_as_well_as_every_original(self):
        self.device.characteristics = ""
        for n in (1, 2):
            base = self.record(n)
            row = trial.load_record(base)
            row["samples_ms"] = [1000, 1200, 1400, 1500, 1600+n]
            base.write_text(json.dumps(row), encoding="utf-8")
            args = (self.choice, PACKAGE, "--trial", base, "--keep-function", "home")
            token = self.command("background-plan", *args)["plan_id"]
            receipt = self.command("background", *args, "--confirm", token)["receipt"]
            self.record(n, "after", 550, base)
            self.command("rollback", self.choice, receipt)
            self.record(n, "restored", 1500, base)
        fresh = self.record(3, folder=self.folder)
        result = self.guide("--history", self.history, "--trial", fresh)
        self.assertEqual(result["next_step"], "reference_drift")
        self.assertIsNone(result["recommendation"])

    def test_regression_in_history_and_failed_initial_checks_block_advice(self):
        self.cycle(1)
        self.cycle(2, 1350)
        result = self.guide("--history", self.history)
        self.assertIsNone(result["recommendation"])
        self.assertEqual(result["next_step"], "avoid_regression")
        fresh = self.record(3, folder=self.folder)
        row = trial.load_record(fresh)
        row["checks"]["home"] = "fails"
        fresh.write_text(json.dumps(row), encoding="utf-8")
        self.refresh()
        self.assertEqual(self.guide("--trial", fresh)["next_step"], "check_required_functions")
        self.assertEqual(self.device.mode, "allow")
