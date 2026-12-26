"""A device-wide observation window and a shaped ActivityManager exit report."""
from contextlib import redirect_stderr
import io
import unittest
from unittest.mock import patch

from androbolic import observation, trial
from androbolic.adb_tools import CheckupError
import test_system_profile as system
from test_cleanup import PACKAGE


DISK = " 179 0 mmcblk0 100 0 300 800 29 0 300 80 0 9 10\n 179 1 mmcblk0p1 1 0 1 3 2 0 3 2 0 3 3"
VM = "pswpin 2\npswpout 38\npgmajfault 200\n"
HEADER = ("ACTIVITY MANAGER PROCESS EXIT INFO (dumpsys activity exit-info)\n"
          "Last Timestamp of Persistence Into Persistent Storage: 2026-03-26 10:00:00.001")
EXIT = (f"\n  package: {PACKAGE}\n    Historical Process Exit for uid=10234\n"
        "      ApplicationExitInfo #0:\n"
        "        timestamp=2026-03-26 10:01:07.230 pid=984 realUid=10234 packageUid=10234 definingUid=10234 user=0\n"
        f"        process={PACKAGE} reason=3 (LOW_MEMORY) subreason=0 (UNKNOWN) status=0\n"
        "        importance=10 pss=0.0 rss=0.0 description=private state=empty trace=null")


class WindowTests(system.SystemFixture, unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.delta = 1200
        self.overrides = {}
        self.event = EXIT
        self.on_sleep = None
        super().setUp()

    def advance(self, seconds):
        self.now += seconds
        if self.on_sleep:
            self.on_sleep()

    def run_clock(self):
        for name, effect in (("_sleep", self.advance), ("_now", lambda: self.now)):
            handle = patch("androbolic.observation." + name, side_effect=effect)
            handle.start()
            self.addCleanup(handle.stop)

    def shell(self, *cmd):
        later = self.now % 120 > 0
        if cmd in self.overrides:
            return self.overrides[cmd](later)
        tables = {("cat", "/proc/vmstat"): VM.replace("38", "58") if later else VM,
                  ("cat", "/proc/uptime"): f"{100+self.now}.00 34.00",
                  ("cat", "/proc/diskstats"): DISK.replace("100", "104").replace("800", "830") if later else DISK,
                  ("cat", "/proc/mounts"): "/dev/block/mmcblk0p1 /data ext4 rw 0 0",
                  ("pm", "list", "packages", "--user", "0", "-U"): f"package:{PACKAGE} uid:10234",
                  ("dumpsys", "activity", "exit-info", PACKAGE): HEADER + (self.event if later else ""),
                  ("dumpsys", "battery"): self.battery + "\n  status: 3\n  Charge counter: "
                  + str(2130000 - (self.delta if later else 0))}
        return tables.get(cmd, super().shell(*cmd))

    def observe(self, *args, seconds=60):
        return self.command("observe", self.choice, "--seconds", seconds, *args)

    def test_invalid_length_is_refused_before_wait(self):
        for seconds in (4, 601):
            with self.assertRaises(SystemExit) as ex, redirect_stderr(io.StringIO()):
                self.observe(seconds=seconds)
            self.assertEqual(ex.exception.code, 1)
        self.assertEqual(self.device.writes, [])

    def test_mean_io_time_swap_and_positive_exit_evidence_without_identifiers(self):
        self.run_clock()
        result = self.observe("--watch-package", PACKAGE)
        data = result["interval"]
        self.assertEqual(data["reads"], 4)
        self.assertEqual(data["mean_read_ms"], 7.5)
        self.assertIsNone(data["mean_write_ms"])
        self.assertEqual(data["swap_out_pages"], 20)
        self.assertEqual(data["major_faults"], 0)
        self.assertEqual(data["zram_change_kib"], 0)
        self.assertEqual(data["new_low_memory_reports"], 1)
        self.assertEqual(data["charge_used_uah"], 1200)
        self.assertFalse(result["energy_saving_measured"] or result["live_writes"])
        for secret in (PACKAGE, "private", "10234", self.device.serial, self.device.build, self.device.boot,
                       "mmcblk0", "watch_scope", "disk_scope", "2026-03-26"):
            self.assertNotIn(secret, str(result))
        self.assertEqual(self.device.writes, [])

    def test_mixed_exit_history_distinguishes_force_stop_crashes_and_one_new_low_memory_report(self):
        self.run_clock()
        other = EXIT.replace("3 (LOW_MEMORY)", "10 (USER REQUESTED)").replace(
            "0 (UNKNOWN)", "21 (FORCE STOP)")
        records = [other]
        for i, reason in enumerate(("4 (APP CRASH(EXCEPTION))", "5 (APP CRASH(NATIVE))",
                                    "15 (STATE CHANGE)", "16 (PACKAGE UPDATED)"), 1):
            body = EXIT[EXIT.index("      ApplicationExitInfo"):]
            records.append(body.replace("#0:", f"#{i}:").replace("pid=984", f"pid={984+i}").replace(
                "3 (LOW_MEMORY)", reason))
        history = "\n".join(records)
        self.overrides[("dumpsys", "activity", "exit-info", PACKAGE)] = lambda later: HEADER + (
            self.event if later else history)
        self.event = history
        self.assertEqual(self.observe("--watch-package", PACKAGE)["interval"]["new_low_memory_reports"], 0)
        self.now = 0
        older = history[history.index("      ApplicationExitInfo"):]
        for i in reversed(range(len(records))):
            older = older.replace(f"#{i}:", f"#{i+1}:")
        self.event = EXIT.replace("pid=984", "pid=991").replace("07.230", "08.230") + "\n" + older
        result = self.observe("--watch-package", PACKAGE)
        self.assertEqual(result["interval"]["new_low_memory_reports"], 1)
        self.assertNotIn("FORCE STOP", str(result))
        self.assertEqual(self.device.writes, [])

    def test_android_11_and_12_per_field_exit_reports_require_the_exact_app_and_user(self):
        self.run_clock()
        for api in (30, 31, 32):
            # Android 11 labels the package UID 'userId' and omits the subreason.
            field = "userId" if api == 30 else "uid"
            subreason = "" if api == 30 else "subreason=0 (UNKNOWN)\n"
            record = (f"\npackage: {PACKAGE}\nHistorical Process Exit for {field}=10234\n"
                      "ApplicationExitInfo #0:\ntimestamp=2026-03-26 10:01:07.230\npid=984\n"
                      "realUid=10234\npackageUid=10234\ndefiningUid=10234\nuser=0\n"
                      f"process={PACKAGE}:worker\nreason=3 (LOW_MEMORY)\n{subreason}status=0\n"
                      "importance=200\npss=1.0MB\nrss=2.0MB\ndescription=private\nstate=empty\ntrace=null")
            self.device.api = str(api)
            for item, expected in ((record, 1), (record.replace("3 (LOW_MEMORY)", "10 (USER REQUESTED)"), 0),
                                   (record.replace(field + "=10234", field + "=0", 1), None),
                                   (record.replace("packageUid=10234", "packageUid=10235"), None),
                                   (record.replace("user=0", "user=10"), None),
                                   (record.replace("status=0", ""), None)):
                with self.subTest(api=api, expected=expected):
                    self.now = 0
                    self.event = item
                    result = self.observe("--watch-package", PACKAGE)
                    self.assertEqual(result["interval"]["new_low_memory_reports"], expected)
                    self.assertNotIn("private", str(result))
        self.assertEqual(self.device.writes, [])

    def test_conflicting_or_unrecognised_exit_history_never_becomes_a_clear_result(self):
        self.run_clock()
        for item in (EXIT.replace("3 (LOW_MEMORY)", "10 (USER STOPPED)"),
                     EXIT.replace("3 (LOW_MEMORY)", "10 (OTHER THING)"),
                     EXIT.replace("3 (LOW_MEMORY)", "3 (USER REQUESTED)"),
                     EXIT.replace("3 (LOW_MEMORY)", "4 (APP CRASH(NATIVE))"),
                     EXIT.replace("3 (LOW_MEMORY)", "2 (UNKNOWN)"),
                     EXIT + "\nHistorical Process Exit for userId=10234",
                     EXIT + "\nreason=10 (USER REQUESTED)"):
            self.now = 0
            self.event = item
            self.assertIsNone(self.observe("--watch-package", PACKAGE)["interval"]["new_low_memory_reports"])

    def test_incomplete_dump_and_ambiguous_exit_cause_remain_unknown(self):
        requested = EXIT.replace("3 (LOW_MEMORY)", "10 (USER REQUESTED)")
        for doc in (HEADER.replace("2026-03-26 10:00:00.001", "bogus"), HEADER.split(" 10:")[0],
                    HEADER.replace("03-26", "02-31"), HEADER + requested.split("\n        importance")[0],
                    HEADER + requested.split(" trace=")[0], HEADER + requested + "\ntrace=null",
                    HEADER + EXIT.replace("0 (UNKNOWN)", "21 (FORCE STOP)"),
                    HEADER + EXIT.replace("0 (UNKNOWN)", "0 (FORCE STOP)"),
                    HEADER + EXIT.replace("0 (UNKNOWN)", "6 (UNKNOWN)")):
            with self.subTest(case=doc[-45:]):
                self.assertIsNone(observation._exits(doc, PACKAGE, "10234"))
        for sub in ("0 (UNKNOWN)", "6 (MEMORY PRESSURE)", "30 (OOM KILL)"):
            result = observation._exits(HEADER + EXIT.replace("0 (UNKNOWN)", sub), PACKAGE, "10234")
            self.assertEqual(len(result), 1)

    def test_cleared_or_reclassified_exit_history_during_a_window_is_not_a_count(self):
        self.run_clock()
        requested = EXIT.replace("3 (LOW_MEMORY)", "10 (USER REQUESTED)")
        for before, after in ((EXIT, ""), (requested, ""), (requested, EXIT), (EXIT, requested)):
            with self.subTest(previous_memory=before == EXIT, cleared=not after):
                self.now = 0
                self.overrides[("dumpsys", "activity", "exit-info", PACKAGE)] = (
                    lambda later: HEADER + (after if later else before))
                self.assertIsNone(self.observe("--watch-package", PACKAGE)["interval"]["new_low_memory_reports"])

    def test_duplicate_exit_indices_are_not_independent_events(self):
        self.run_clock()
        self.event = EXIT + "\n      ApplicationExitInfo" + EXIT.split("ApplicationExitInfo", 1)[1].replace(
            "pid=984", "pid=985")
        self.assertIsNone(self.observe("--watch-package", PACKAGE)["interval"]["new_low_memory_reports"])

    def test_missing_exit_control_and_positive_exit_reports_cannot_be_a_success(self):
        self.run_clock()
        self.overrides[("dumpsys", "activity", "exit-info", PACKAGE)] = lambda _: "DUMP TIMEOUT"
        b = self.record("before", 800, "--observe-seconds", 60, "--watch-package", PACKAGE)
        receipt = self.change(b)
        self.now = 120
        self.overrides.clear()
        a = self.record("after", 600, "--watch-package", PACKAGE)
        report = self.command("trial-report", b, a)
        self.command("rollback", self.choice, receipt)
        self.assertIn("incomplete_exit_observations", report["criterion"]["issues"])
        self.assertEqual(report["next_step"], "offer_rollback")

    def test_slow_sample_cannot_turn_thirteen_seconds_into_a_five_second_count(self):
        self.run_clock()
        def delayed_swap(later):
            self.now += 8
            return self.swap
        self.overrides[("cat", "/proc/swaps")] = delayed_swap
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.observe(seconds=5)

    def test_change_in_backing_disk_between_stable_cycles_withholds_advice(self):
        self.run_clock()
        history = self.folder / "history"
        history.mkdir()
        for cycle in (1, 2, 3):
            if cycle == 3:
                self.overrides[("cat", "/proc/diskstats")] = lambda _: DISK.replace("mmcblk0", "mmcblk1")
                self.overrides[("cat", "/proc/mounts")] = lambda _: "/dev/block/mmcblk1p1 /data ext4 rw 0 0"
            b = self.record("before", 800+cycle, "--observe-seconds", 60)
            receipt = self.change(b)
            self.now += 60
            a = self.record("after", 600+cycle)
            if cycle == 3:
                report = self.command("trial-decision", self.choice, b, a, "--history", history)
            self.command("rollback", self.choice, receipt)
            self.now += 60
            r = self.record("restored", 800+cycle)
            for path in (a, b, r):
                path.rename(history / f"{cycle}-{path.name}")
            self.now += 60
        self.assertEqual(report["next_step"], "measure_after_rollback")
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.command("trial-history", history)

    def test_interactive_repeat_window_announces_start_and_stop_on_stderr(self):
        self.run_clock()
        with redirect_stderr(io.StringIO()) as terminal, patch("sys.stderr.isatty", return_value=True):
            data = self.observe(seconds=5)
        self.assertIn("Repeat the same task", terminal.getvalue())
        self.assertIn("5 seconds", terminal.getvalue())
        self.assertIn("complete", terminal.getvalue())
        self.assertEqual(data["interval"]["seconds"], 5)

    def test_changed_adb_sampling_time_wont_support_battery_comparison(self):
        self.run_clock()
        self.on_sleep = lambda: setattr(self, "now", self.now + 12)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.observe()

    def test_phone_power_must_match_interval_and_phase(self):
        self.run_clock()
        base = self.record("before", 800, "--observe-seconds", 60)
        receipt = self.change(base)
        self.now = 120
        after = self.record("after", 600)
        b, a = map(trial.load_record, (base, after))
        # A cable state change is visible only between the window and both phase-end snapshots.
        b["system_snapshot"]["external_power"] = True
        a["system_snapshot"]["external_power"] = True
        self.command("rollback", self.choice, receipt)
        from androbolic import cleanup
        a["baseline_digest"] = cleanup.digest(b)
        report = trial.report(b, a)
        self.assertIsNone(report["intervals"]["charge_delta_uah"])
        self.assertIn("interval_power_mismatch", report["criterion"]["issues"])
        self.assertEqual(report["next_step"], "offer_rollback")

    def test_legacy_observation_needs_no_modern_package_or_user(self):
        self.run_clock()
        self.device.api = "10"
        result = self.observe(seconds=5)
        self.assertEqual(result["interval"]["mean_read_ms"], 7.5)
        self.assertIsNone(result["interval"]["charge_used_uah"])
        self.assertIsNone(result["interval"]["new_low_memory_reports"])
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.observe("--watch-package", PACKAGE)

    def test_only_new_unambiguous_reports_for_exact_user_and_package_are_counted(self):
        self.run_clock()
        for event in (EXIT.replace("3 (LOW_MEMORY)", "2 (SIGNALED)"), EXIT.replace("uid=10234", "uid=22222"),
                      EXIT.replace("user=0", "user=10"), EXIT.replace(PACKAGE, PACKAGE + "2"),
                      EXIT.replace("packageUid=10234", "packageUid=2345"), EXIT + "\nDUMP TIMEOUT",
                      EXIT.replace("reason=3", "reason=2"), EXIT.replace("03-26", "02-31")):
            self.event = event
            self.now = 0
            self.assertIn(self.observe("--watch-package", PACKAGE)["interval"]["new_low_memory_reports"], (None, 0))
        self.overrides[("dumpsys", "activity", "exit-info", PACKAGE)] = lambda _: HEADER + EXIT
        self.assertEqual(self.observe("--watch-package", PACKAGE)["interval"]["new_low_memory_reports"], 0)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.observe("--watch-package", PACKAGE + " xyz")

    def test_reboot_transport_and_ownership_changes_abort_without_a_report(self):
        self.run_clock()
        for field in ("boot", "updated", "build"):
            self.now = 0
            old = getattr(self.device, field)
            self.on_sleep = lambda: setattr(self.device, field, old.replace("01", "02") if field != "build" else "new")
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.observe("--watch-package", PACKAGE)
            setattr(self.device, field, old)
        self.assertEqual(self.device.writes, [])

    def test_unknown_counter_direction_ambiguous_device_or_power_never_estimate(self):
        self.run_clock()
        self.overrides[("cat", "/proc/vmstat")] = lambda later: VM.replace("38", "2") if later else VM
        self.overrides[("cat", "/proc/diskstats")] = lambda later: DISK + "\n" + DISK
        self.battery = system.BATTERY.replace("USB powered: false", "USB powered: true")
        data = self.observe()["interval"]
        for key in ("mean_read_ms", "swap_out_pages", "charge_used_uah"):
            self.assertIsNone(data[key])
        self.battery = system.BATTERY
        for drop in (0, -22, 4000000):
            self.delta = drop
            self.now = 0
            self.assertIsNone(self.observe()["interval"]["charge_used_uah"])

    def test_trial_repeats_interval_compares_battery_and_restores_without_scope_leak(self):
        self.run_clock()
        before = self.record("before", 800, "--observe-seconds", 60, "--watch-package", PACKAGE)
        receipt = self.change(before)
        self.now = 120
        self.delta = 800
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.record("after", 600)
        self.assertEqual(self.now, 120)
        after = self.record("after", 600, "--watch-package", PACKAGE)
        self.command("rollback", self.choice, receipt)
        self.now = 240
        self.delta = 1200
        restored = self.record("restored", 800, "--watch-package", PACKAGE)
        summary = self.command("trial-report", before, after, "--restored", restored)
        self.assertEqual(summary["intervals"]["charge_delta_uah"], -400)
        from androbolic.readable import render
        text = render(summary, "ru")
        self.assertIn("ОЗУ", text)
        self.assertIn("завершен", text.lower().replace("ё", "е"))
        self.assertIn("мкА·ч", text)
        self.assertIn("температура", text.lower())
        self.assertIn("7.5", text)
        self.assertIn("1200 → 800 → 1200", text)
        self.assertNotIn(PACKAGE, text)
        self.assertNotIn("экономия подтверждена", text.lower())
        self.assertIn("charge", render(summary, "en").lower())
        self.assertFalse(summary["intervals"]["energy_saving_measured"])
        self.assertNotIn("watch_scope", str(summary))
        self.assertNotIn("disk_scope", str(summary))
        self.assertNotIn(PACKAGE, str(summary))
        self.assertEqual(self.device.state, 0)
        history = self.command("trial-history", self.folder)
        self.assertIn("intervals", history["timeline"][0])
        b, a = map(trial.load_record, (before, after))
        for key, wrong in (("seconds", 100), ("elapsed_ms", True), ("watch_scope", "0"*64),
                           ("reads", 0), ("charge_used_uah", -1), ("extra", 1)):
            with self.assertRaises(CheckupError, msg=key):
                trial.report(b, {**a, "interval": {**a["interval"], key: wrong}})
        with self.assertRaises(CheckupError):
            trial.report(b, {k: v for k, v in a.items() if k != "interval"})

    def test_poor_cost_or_mismatched_power_blocks_positive_verdict(self):
        self.run_clock()
        base = self.record("before", 800, "--observe-seconds", 60)
        receipt = self.change(base)
        self.now = 120
        self.delta = 1800
        after = self.record("after", 600)
        report = self.command("trial-report", base, after)
        self.assertIn("higher_observed_charge_use", report["criterion"]["issues"])
        self.assertEqual(report["next_step"], "offer_rollback")
        self.command("rollback", self.choice, receipt)
        self.assertEqual(self.device.state, 0)

    def test_drift_in_temperature_or_data_path_prevents_comparable_charge(self):
        self.run_clock()
        base = self.record("before", 800, "--observe-seconds", 60)
        receipt = self.change(base)
        self.now = 120
        self.battery = system.BATTERY.replace("318", "388")
        after = self.record("after", 600)
        report = self.command("trial-report", base, after)
        self.assertIsNone(report["intervals"]["charge_delta_uah"])
        self.assertIn("interval_start_drift", report["criterion"]["issues"])
        self.command("rollback", self.choice, receipt)
