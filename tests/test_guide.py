"""A guided run cannot grant approval, bypass recovery or reuse an unrelated result."""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from androbolic import guide, readable, resource_scan, trial
from androbolic.storage_backup import source_file
from test_cleanup import cli, PACKAGE
from test_observation import EXIT, HEADER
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

    def test_legacy_memory_estimate_is_distinct_and_needs_two_complete_low_samples(self):
        self.device.api = "25"
        data = ("MemTotal: 1000000 kB\nMemFree: 45000 kB\nActive(file): 75000 kB\n"
                "Inactive(file): 77000 kB\nCached: 400000 kB\n")
        original = self.device.adb

        def read(*args, **kwargs):
            if args[3:] == ("cat", "/proc/meminfo"):
                return next(outputs)
            if args[3:] == ("cat", "/proc/pressure/memory"):
                return ""
            return original(*args, **kwargs)

        with patch.object(self.device, "adb", read):
            flags = ("--symptom", "multitasking", "--unused-package", PACKAGE)
            outputs = iter([data, data])
            answer = self.guide(*flags)
            self.assertEqual(answer["memory_signal"], "estimated_low")
            self.assertIsNone(answer["resource_snapshots"][0]["available_kib"])
            self.assertEqual(answer["resource_snapshots"][0]["free_plus_file_kib"], 197000)
            self.assertCountEqual(answer["recommendation"]["reasons"],
                                  ["sustained_cpu", "large_pss_low_file_headroom"])
            self.assertIn("оценк", readable.render(answer, "ru").lower())
            self.assertIn("estimate", readable.render(answer, "en").lower())
            for value in (data.replace("77000", "81000"), data.replace("Active(file)", "Active"),
                          data + "MemAvailable: broken\n", data + "MemAvailable: 600000 kB\n",
                          data + "MemFree: 900 kB\n", data.replace("45000", "-20")):
                self.refresh()
                outputs = iter([data, value])
                self.assertIsNone(self.guide(*flags)["recommendation"])
            for pss, ticks, api in ((1000, 70, "25"), (150000, 0, "25"), (150000, 70, "34")):
                self.refresh()
                self.device.api = api
                self.device.frames = [frame(i, ticks*i) for i in range(4)]
                self.device.pss = pss
                outputs = iter([data, data])
                self.assertIsNone(self.guide(*flags)["recommendation"])
        self.assertFalse(self.device.writes or self.device.appops_writes or self.device.kernel.writes)

    def reload_options(self):
        apps = self.device.extra_enabled_apps = ("com.android.documentsui", "com.android.settings")
        self.device.available = 160000
        return ("--symptom", "reload", "--keep-package", apps[0], "--keep-package", apps[1])

    def test_reload_separates_uid_turnover_from_a_confirmed_android_memory_exit(self):
        opts = self.reload_options()
        self.device.api = "34"
        # Watch the optional app here. Settings is enabled but has no unshared UID.
        flags = (*opts[:2], "--keep-package", PACKAGE, *opts[-2:])
        original = self.device.adb

        def read(*args, **kwargs):
            if args[3:6] == ("dumpsys", "activity", "exit-info"):
                self.assertEqual(args[6:], (PACKAGE,))
                return next(outputs)
            return original(*args, **kwargs)

        with patch.object(self.device, "adb", read):
            for old, new, count in (("", EXIT, 1), (EXIT, EXIT, 0), (EXIT, "", None),
                                    ("", EXIT.replace("LOW_MEMORY", "UNKNOWN"), None),
                                    ("", EXIT.replace("3 (LOW_MEMORY)", "10 (USER REQUESTED)"), 0)):
                self.refresh()
                outputs = iter((HEADER + old, HEADER + new))
                result = self.guide(*flags)
                app, system = sorted(result["target_observations"], key=lambda item: item["package"] != PACKAGE)
                self.assertEqual(app, {"package": PACKAGE, "processes": "common_process", "new_low_memory_reports": count})
                self.assertEqual(system["processes"], "unknown")
                self.assertIsNone(system["new_low_memory_reports"])
                self.assertIsNone(result["recommendation"])
                for word in ("private", "10234", "984", "2026-03-26"):
                    self.assertNotIn(word, str(result["target_observations"]))
                if count:
                    self.assertIn("нехватке ОЗУ", readable.render(result, "ru"))
                    self.assertIn("low-memory", readable.render(result, "en"))
            self.refresh()
            self.device.api = "25"
            app = next(item for item in self.guide(*flags)["target_observations"] if item["package"] == PACKAGE)
            self.assertIsNone(app["new_low_memory_reports"])
        self.assertFalse(self.device.writes or self.device.appops_writes)

    def test_process_sampling_never_infers_cause_or_identity_from_pid_alone(self):
        old = {(200, 1): 2}
        new = {(200, 3): 5}  # Android can reuse a PID.
        def observe(*rows):
            frames = [resource_scan.Frame(i, 100, {10100: row}) for i, row in enumerate(rows)]
            return resource_scan.process_continuity(frames, 10100)
        self.assertEqual(observe(old, old, old, old), "common_process")
        self.assertEqual(observe(old, old, {}, new), "different_processes")
        self.assertEqual(observe(old, {}, {}, {}), "no_longer_visible")
        self.assertEqual(observe(old, {}, old, old), "unknown")
        self.assertEqual(observe({}, {}, {}, new), "unknown")

    def test_reload_protects_both_switch_targets_and_prefers_sustained_ram_cost_to_cpu(self):
        flags = self.reload_options()
        for protections in ((), flags[2:4], flags[2:4]*2):
            answer = self.guide("--symptom", "reload", *protections, "--unused-package", PACKAGE)
            self.assertIsNone(answer["recommendation"])
            self.assertEqual(answer["next_step"], "protect_switch_apps")
            self.refresh()
        self.device.frames = [frame(i, 0) for i in range(4)]
        review = self.guide(*flags)
        self.assertIsNone(review["recommendation"])
        self.assertEqual(review["next_step"], "review_memory_app")
        self.assertEqual(review["memory_review"]["package"], PACKAGE)
        self.assertEqual(review["memory_review"]["decision"], "review_only")
        self.assertNotIn("plan_id", str(review))
        self.assertNotIn("next_plan", review["memory_review"])
        self.assertFalse(review["live_writes"])
        self.refresh()
        result = self.guide(*flags, "--unused-package", PACKAGE)
        self.assertEqual(result["measurement_tasks"], ["resident", "work", "reload", "reload_work"])
        self.assertEqual(result["recommendation"]["next_plan"], "cleanup-plan")
        self.assertEqual(result["recommendation"]["reasons"], ["large_pss_under_pressure"])
        self.assertNotIn("memory_review", result)
        self.assertEqual(result["memory_signal"], "observed")
        self.assertEqual(result["next_step"], "record_baseline")
        self.assertTrue(result["requires_owner_approval"])
        self.assertIn("--reload-work-ms", readable.render(result, "ru"))
        self.assertIn("observed-pair", readable.render(result, "en"))
        self.assertEqual(result["steps"], ["record_baseline", "guide --trial BEFORE"])
        routes = result["measurement_routes"]
        self.assertEqual(routes["retention"], [
            "retention-record before", "guide --trial BEFORE", "cleanup-plan", "owner_approval", "cleanup",
            "retention-record after", "rollback", "rollback-check", "retention-record restored", "retention-report"])
        self.assertEqual(routes["timing"][:2], ["trial-record before", "guide --trial BEFORE"])
        self.assertEqual(routes["timing"][2:], [
            "cleanup-plan", "owner_approval", "cleanup", "trial-record after", "trial-report",
            "rollback", "rollback-check", "trial-record restored", "trial-report --restored"])
        self.assertNotIn("retention-report", routes["timing"])
        for lang in ("ru", "en"):
            display = readable.render(result, lang)
            paths = [line for line in display.splitlines() if "guide --trial" in line]
            self.assertEqual(len(paths), 2)
            self.assertIn("retention-report", paths[0])
            self.assertNotIn("trial-report", paths[0])
            self.assertIn("trial-report", paths[1])
            self.assertNotIn("retention-report", paths[1])
            self.assertNotIn("Сначала измерьте задачу с помощью trial-record", display)
        self.refresh()
        self.device.api = "29"
        older = self.guide(*flags, "--unused-package", PACKAGE)
        self.assertEqual(older["measurement_routes"]["retention"], ["retention-record before"])
        for lang in ("ru", "en"):
            text = readable.render(older, lang)
            self.assertIn("retention-record before", text)
            self.assertNotIn("retention-report", text)
        self.device.api = "32"
        self.refresh()
        self.reject(*flags, "--unused-package", PACKAGE, "--keep-package", PACKAGE)
        for available, pss in ((440000, 180000), (160000, 80000)):
            self.refresh()
            self.device.frames = [frame(i, i*50) for i in range(4)]
            self.device.available, self.device.pss = available, pss
            blocked = self.guide(*flags, "--unused-package", PACKAGE)
            self.assertEqual(blocked["next_step"], "review_reload_pressure")
            self.assertNotIn("memory_review", blocked)
            self.assertIsNone(blocked["recommendation"])
        self.assertFalse(self.device.writes or self.device.appops_writes or self.device.kernel.writes)

    def test_reload_uses_lowest_repeated_pss_and_excludes_cpu_only_actions(self):
        def app(name, sizes, cpu):
            return dict(package=name, pss_kib=sizes, pss_sources=["compact"]*2, cpu_percent=[cpu]*2,
                        reasons=["large_pss_under_pressure"], next_plan="cleanup-plan", decision="confirm_unused_app")
        apps = [app("spike", [900000, 118000], 60), app("steady", [210000, 220000], 0),
                app("tie", [210000, 211000], 12)]
        data = {"system": {"defer": False, "system_trial": {"next_plan": "governor-plan"}}, "findings": apps}
        self.assertEqual([o["package"] for o in guide._options(data, "reload")], ["tie", "steady", "spike"])

    def test_only_observed_reloads_can_inform_a_new_reload_plan(self):
        flags = self.reload_options()
        self.device.characteristics = ""
        for mode in ("resident", "controlled-pair", "observed-pair", "reloaded"):
            self.refresh()
            path = self.folder / (mode + ".json")
            more = ("--reload-ms", *[300]*5, "--reload-work-ms", *[250]*5) if mode.endswith("-pair") else ()
            self.command("trial-record", self.choice, "before", "app-switch", path, "--mode", mode, *flags[2:],
                         "--samples-ms", *[200]*5, "--work-ms", *[150]*5, *more, "--scenario", "Read one page",
                         "--check-function", "home=works", "--conditions", "quiet", "--min-gain-ms", 10,
                         "--min-gain-percent", 20, "--timing-error-ms", 5)
            self.refresh()
            args = ("--unused-package", PACKAGE, "--trial", path)
            answer = self.guide(*flags, *args)
            ok = mode in ("reloaded", "observed-pair")
            self.assertEqual(answer["next_step"], "review_fresh_plan" if ok else "record_return_baseline")
            self.assertEqual(bool(answer["recommendation"]), ok)
            if ok:
                self.assertEqual(answer["steps"][3:], [
                    "trial-record after", "trial-report", "rollback", "rollback-check",
                    "trial-record restored", "trial-report --restored"])
                self.assertNotIn("measurement_routes", answer)
            self.refresh()
            self.assertEqual(self.guide("--symptom", "multitasking", *flags[2:], *args)["next_step"], "record_joint_baseline")
        self.assertFalse(self.device.writes or self.device.appops_writes)

    def test_multitasking_only_targets_a_measured_joint_competitor_with_owner_consent(self):
        self.device.available = 160000
        # A background AppOp does not guarantee that a running service releases memory.
        self.assertIsNone(self.guide("--symptom", "multitasking")["recommendation"])
        self.refresh()
        chosen = self.guide("--symptom", "multitasking", "--unused-package", PACKAGE)
        item = chosen["recommendation"]
        self.assertEqual(chosen["next_step"], "record_baseline")
        self.assertEqual(chosen["measurement_tasks"], ["cold", "work", "switch"])
        self.assertEqual(chosen["memory_signal"], "observed")
        self.assertEqual(item["next_plan"], "cleanup-plan")
        self.assertTrue(chosen["recovery_check"]["journal_roundtrip"])
        self.assertFalse(chosen["live_writes"] or chosen["speedup_measured"])
        self.refresh()
        self.assertIsNone(self.guide("--symptom", "multitasking", "--keep-package", PACKAGE)["recommendation"])
        for available, pss, ticks in ((150000, 90000, 50), (150000, 170000, 0), (600000, 180000, 70)):
            self.refresh()
            self.device.available, self.device.pss = available, pss
            self.device.frames = [frame(i, ticks*i) for i in range(4)]
            answer = self.guide("--symptom", "multitasking", "--unused-package", PACKAGE)
            self.assertIsNone(answer["recommendation"])
        self.assertFalse(self.device.writes or self.device.appops_writes or self.device.kernel.writes)

    def test_joint_guide_cannot_rely_on_a_launch_only_baseline(self):
        self.device.available = 160000
        self.device.characteristics = ""
        base = self.record(1, folder=self.folder)
        self.refresh()
        answer = self.guide("--symptom", "multitasking", "--unused-package", PACKAGE, "--trial", base)
        self.assertIsNone(answer["recommendation"])
        self.assertEqual(answer["next_step"], "record_joint_baseline")
        self.assertFalse(self.device.writes or self.device.appops_writes)

    def test_joint_guide_does_not_infer_ram_pressure_from_absent_or_malformed_counters(self):
        original = self.device.adb

        def adb(*args, **kwargs):
            if args[3:] == ("cat", "/proc/meminfo"):
                return "MemTotal: 1000000 kB\nMemFree: 90000 kB\n"
            return original(*args, **kwargs)

        self.device.adb = adb
        answer = self.guide("--symptom", "multitasking", "--unused-package", PACKAGE)
        self.assertEqual(answer["memory_signal"], "unavailable")
        self.assertIsNone(answer["recommendation"])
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
        for sdk in map(str, (*range(1, 24), 37)):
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
            reload = cli(fake, self.folder, "guide", choice, "--purpose", "reading", "--symptom", "reload")
            self.assertEqual(reload["api_level"], int(sdk))
            self.assertEqual(reload["next_step"], "workload-check")
            self.assertTrue(reload["workload"]["manual_only"])
            self.assertEqual(reload["manual_returns"]["returns_per_phase"], 20)
            self.assertFalse(reload["live_writes"] or reload["speedup_measured"])
            self.assertIsNone(reload["recommendation"])
            for lang in ("ru", "en"):
                text = readable.render(reload, lang)
                self.assertIn("--reload-counts", text)
                self.assertIn("20", text)
                self.assertNotIn("cleanup-plan", text)
                self.assertNotIn("retention-record", text)
            self.assertNotIn("android_id", " ".join(source.calls))

    def test_old_guide_uses_repeated_ram_readings_only_to_choose_a_manual_workload(self):
        low = ("MemTotal: 65536 kB\nMemFree: 2000 kB\nActive(file): 6000 kB\nInactive(file): 4000 kB")
        enough = low.replace("2000", "8000")
        for a, b, expected in (
                (low, low, "estimated_low"), (low, enough, "unavailable"),
                (low, low + "\nMemAvailable: broken", "unavailable"),
                (low, low + "\nMemFree: 40 kB", "unavailable"),
                (low, low + "\n MemTotal: 70000 kB", "unavailable"),
                (low, low.replace("65536", "50000"), "unavailable"),
                (low, "Permission denied", "unavailable"),
                (low, "MemTotal: 65536 kB\nMemFree: 100 kB", "unavailable"),
                (low + "\nMemAvailable: 6000 kB", low + "\nMemAvailable: 10000 kB", "observed"),
                (low + "\nMemAvailable: 6000 kB", low + "\nMemAvailable: 50000 kB", "transient"),
                (low + "\nMemAvailable: 50000 kB", low + "\nMemAvailable: 50000 kB", "not_observed")):
            with self.subTest(a=a, b=b):
                source = OldAndroid("10")
                first = True

                def fake(*args, **kwargs):
                    nonlocal first
                    if args == ("devices", "-l"):
                        return "List of devices attached\nfixture device usb:1-1 transport_id:5"
                    if args[:2] == ("mdns", "services"):
                        return ""
                    if args[3:] == ("cat", "/proc/meminfo"):
                        self.assertEqual(kwargs["transport_id"], "5")
                        value, first = (a if first else b), False
                        return value
                    return source(*args, transport_id=kwargs.get("transport_id"))

                choice = cli(fake, self.folder, "discover", "--wait", 0)["devices"][0]["id"]
                report = cli(fake, self.folder, "guide", choice, "--purpose", "reading", "--symptom", "reload")
                self.assertEqual(report["memory_signal"], expected)
                self.assertEqual(report["next_step"], "workload-check")
                self.assertFalse(report["live_writes"] or report["speedup_measured"])
                self.assertIsNone(report["recommendation"])
                self.assertNotIn("android_id", " ".join(source.calls))
                self.assertFalse(any(c.startswith(("cmd ", "am ", "settings ", "sh ")) for c in source.calls))
                if expected == "estimated_low":
                    self.assertTrue(all(r["available_kib"] is None and r["free_plus_file_kib"] == 12000
                                        for r in report["resource_snapshots"]))
                    self.assertEqual(len(report["resource_snapshots"]), 2)
                    self.assertIn("оценк", readable.render(report, "ru").lower())
                    self.assertIn("estimate", readable.render(report, "en").lower())
                elif expected == "observed":
                    self.assertIn("2/2", readable.render(report, "ru"))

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
