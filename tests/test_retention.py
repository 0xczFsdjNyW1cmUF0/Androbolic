"""A matched main-process death is distinct from a slow return or a different task."""
from datetime import datetime, timedelta
import unittest

from androbolic import retention
from androbolic.adb_tools import CheckupError


class ReadingTests(unittest.TestCase):
    def test_verify_data_space_by_block_counts_on_nonstandard_mounts(self):
        self.assertIs(retention.low_data_space("4096:1500000:150000"), False)
        self.assertIs(retention.low_data_space("4096:1500000:149999"), True)
        for invalid in ("", "0:100:2", "4096:0:0", "4096:90:91", "4096:100:-1", "4096:10:2\nignored",
                        "4096:100:" + "0"*10000):
            self.assertIsNone(retention.low_data_space(invalid))

    def test_used_swap_from_the_same_meminfo_read_even_with_no_swaps_file(self):
        from androbolic import performance

        data = "MemTotal: 1024000 kB\nMemAvailable: 65000 kB\nSwapTotal: 512000 kB\nSwapFree: 300000 kB"

        def snapshot(text):
            return performance.resource_snapshot(lambda *_: text, include_swap=True)["swap_used_kib"]

        self.assertEqual(snapshot(data), 212000)
        self.assertEqual(snapshot(data.replace("512000", "0").replace("300000", "0")), 0)
        for malformed in (data.replace("300000", "512001"), data.replace("Free", "Missing"),
                          data.replace("512000", "-5"), data + "\nSwapFree: 300000 kB", ""):
            self.assertIsNone(snapshot(malformed))
        self.assertNotIn("swap_used_kib", performance.resource_snapshot(lambda *_: data))

    def test_cpu_busy_uses_only_valid_aggregate_deltas_and_excludes_wait_and_guest_duplicates(self):
        first = "cpu 100 1 4 800 2 0 0 0 10 0\ncpu0 50 0 2 400 1 0 0 0 5 0"
        last = "cpu 115 1 8 875 7 0 1 0 16 0\ncpu0 52 0 3 460 2 0 1 0 6 0"
        self.assertEqual(retention.cpu_busy(first, last), 20.0)
        for bad in (first, last.replace("115", "99"), last.replace("875", "x"), last + "\n" + last,
                    last.replace(" 7 0", " -1 0"), "Permission denied", ""):
            self.assertIsNone(retention.cpu_busy(first, bad))


class EventTests(unittest.TestCase):
    def test_only_a_new_low_memory_record_for_the_departing_pid_counts(self):
        old = (789, 921)
        when = datetime(2026, 12, 1)
        first = {(when, "789"): 3}
        event = (when + timedelta(seconds=1), "789")
        self.assertEqual(retention.classify(old, old, first, first), "resident")
        for code, expected in ((3, "low_memory"), (10, "other"), (4, "other"), (2, "other")):
            with self.subTest(reason=code):
                self.assertEqual(retention.classify(old, (789, 1220), first, {**first, event: code}), expected)
        for last in (None, {}, first, {**first, (event[0], "888"): 3},
                     {event: 3}, {**first, (when - timedelta(seconds=1), "789"): 3}):
            self.assertEqual(retention.classify(old, (999, 1120), first, last), "unknown")
        with self.assertRaises(CheckupError):
            retention.classify(old, old, first, {**first, event: 3})

    def test_bounded_history_may_rotate_only_the_oldest_entry(self):
        keys = [(datetime(2026, 12, 1, 0, 0, i), str(711+i)) for i in range(17)]
        before = dict.fromkeys(keys[:-1], 3)
        after = dict.fromkeys(keys[1:], 3)
        self.assertEqual(retention.classify((727, 1), (728, 2), before, after), "low_memory")
        broken = {**before, keys[-1]: 3}
        del broken[keys[4]]
        self.assertEqual(retention.classify((727, 1), (728, 2), before, broken), "unknown")

    def test_old_event_for_a_reused_pid_is_not_a_new_memory_exit(self):
        now = datetime(2026, 12, 1, 1, 1, 1)
        for seconds, expected in ((-1, "unknown"), (0.01, "low_memory"), (3.99, "low_memory"), (4, "unknown")):
            item = {(now + timedelta(seconds=seconds), "984"): 3}
            result = retention.classify((984, 1), (1025, 800), {}, item, window=(now, now+timedelta(seconds=3)))
            self.assertEqual(result, expected)

    def test_focus_must_use_the_exact_resumed_component(self):
        row = "mCurrentFocus=Window{fabc u0 org.example.files/org.example.files.Main}"
        retention.verify_focus(row, "org.example.files", ".Main")
        for raw in (row + "\n" + row, row.replace("Main", "Other"), "DUMP TIMEOUT\n" + row,
                    row.replace(" u0 ", " u10 "), row + "\nmCurrentFocus=null"):
            with self.assertRaises(CheckupError):
                retention.verify_focus(raw, "org.example.files", ".Main")

    def test_only_the_main_process_can_explain_a_restart(self):
        from androbolic import observation
        from test_cleanup import PACKAGE
        from test_observation import EXIT, HEADER

        dump = HEADER + EXIT.replace("process=" + PACKAGE, "process=" + PACKAGE + ":service")
        old, current = (984, 710), (1235, 720)
        whole_app = observation._exits(dump, PACKAGE, "10234")
        self.assertEqual(list(whole_app.values()), [3])
        main = observation._exits(dump, PACKAGE, "10234", main_only=True)
        self.assertEqual(retention.classify(old, current, {}, main), "unknown")
        self.assertEqual(retention.classify(current, current, {}, main), "resident")

    def test_activity_has_to_be_single_resumed_and_user_zero(self):
        row = "topResumedActivity=ActivityRecord{abc u0 org.example.files/.Main t22}"
        self.assertEqual(retention.activity(row, "org.example.files"), ("abc", ".Main", "22"))
        for raw in (row.replace("u0", "u1"), row.replace("files", "other"), row + "\nDUMP TIMEOUT",
                    row.replace(" t22", ""), row + "\n" + row.replace("t22", "t23")):
            with self.assertRaises(CheckupError):
                retention.activity(raw, "org.example.files")


class MemoryReviewTests(unittest.TestCase):
    def test_explain_a_short_scan_that_misses_pressure_seen_during_returns(self):
        from androbolic import readable

        result = dict(symptom="reload", retention_protocol={"returns": 20}, next_step="review_reload_pressure",
                      retention_baseline=dict(restarts=4, low_memory=4, pressure_samples=18, missing_pressure_samples=1))
        for signal, count in (("not_observed", "0/2"), ("transient", "1/2"), ("observed", "2/2"),
                              ("unavailable", "?/2")):
            for language in ("ru", "en"):
                result["memory_signal"] = signal
                message = readable.render(result, language)
                self.assertIn("18/20", message)
                self.assertIn(count, message)
                self.assertNotIn("retention-record", message)
                if signal in ("not_observed", "transient"):
                    self.assertIn("Повторите" if language == "ru" else "Repeat", message)
        result["next_step"] = "repeat_when_stable"
        result["memory_signal"] = "transient"
        self.assertNotIn("during a slow switch", readable.render(result, "en"))

    def test_find_the_largest_sustained_competitor_without_preselecting_an_unused_app(self):
        from androbolic import guide, readable

        def finding(name, sizes, cpu, reasons):
            return dict(package=name, pss_kib=sizes, pss_sources=["compact"] * 2, cpu_percent=[cpu] * 3,
                        reasons=reasons, next_plan="background-plan" if cpu else None,
                        decision="check_notifications_and_sync" if cpu else "review_only")

        ram = ["large_pss_under_pressure"]
        apps = [finding("org.example.spike", [401000, 151000], 41, ram),
                finding("org.example.steady", [232000, 233000], 0, ram),
                finding("org.example.busy", [None, None], 84, ["sustained_cpu"])]
        scan = dict(findings=apps, system={"defer": []})
        review = guide._memory_review(scan)
        self.assertEqual(review["package"], "org.example.steady")
        self.assertEqual(review["decision"], "review_only")
        self.assertNotIn("next_plan", review)
        for lang, label in (("ru", "Только для проверки"), ("en", "Review only")):
            message = readable.render(dict(memory_review=review, next_step="review_memory_app"), lang)
            self.assertIn(label, message)
            self.assertIn("org.example.steady", message)
            self.assertIn("226.6", message)
            self.assertNotIn("cleanup-plan", message)
        scan["system"]["defer"] = ["heat"]
        self.assertIsNone(guide._memory_review(scan))
        scan["system"]["defer"] = []
        scan["findings"] = apps[2:]
        self.assertIsNone(guide._memory_review(scan))


class ReportTests(unittest.TestCase):
    def cycle(self, n=1, counts=(10, 7, 11), **overrides):
        from androbolic.cleanup import digest
        records = []
        for i, (phase, count) in enumerate(zip(retention.PHASES, counts)):
            row = dict(kind="app-retention-v1", device_build="a"*64, boot_marker="b"*64,
                       return_scope="c"*64, pair_digest="d"*64, conditions_digest="e"*64,
                       home_digest="f"*64, screens_digest="1"*64, api_level=34, phase=phase,
                       checks={"notifications": "works", "sync": "works"},
                       started_at_ns=n*100+i*2, recorded_at_ns=n*100+i*2+1,
                       outcomes=["low_memory"]*count + ["resident"]*(20-count),
                       total_kib=1000000, available_kib=[130000 if i != 1 else 600000]*20,
                       cpu_psi=[3.5]*20, memory_psi=[0.1]*20, low_storage=False,
                       cpu_busy_percent=[15.8]*20, swap_used_kib=[130040]*20,
                       system_snapshot=dict(thermal_status=0, battery_temperature_deci_c=250,
                                            battery_percent=73, swap_used_kib=100, zram_used_kib=80,
                                            external_power=True, io_some_avg10_percent=0.1),
                       receipt=str(n)*32 if i else None, change_scope="2"*64 if i else None,
                       baseline_digest=digest(records[0]) if i else None,
                       change_marker=digest("marker", n if i else n-1))
            row.update(overrides)
            records.append(row)
        return records

    def test_compare_to_both_ends_and_require_two_independent_cycles(self):
        cycles = [self.cycle(), self.cycle(2, (11, 0, 10))]
        result = retention.compare(cycles)
        self.assertTrue(result["goal_met"])
        self.assertEqual(result["cycles"][0]["reduction_percent"], 30.0)
        self.assertEqual(result["cycles"][1]["phases"]["after"]["restarts"], 0)
        phase = result["cycles"][0]["phases"]["before"]
        self.assertEqual((phase["cpu_busy_percent_median"], phase["swap_used_kib_median"]), (15.8, 130040))
        self.assertNotIn("receipt", str(result))
        self.assertNotIn("a"*64, str(result))
        self.assertFalse(retention.compare(cycles[:1])["goal_met"])
        for counts in ((10, 8, 20), (10, 7, 9), (0, 0, 0)):
            self.assertFalse(retention.compare([cycles[0], self.cycle(2, counts)])["goal_met"])

    def test_report_distinguishes_continuous_reference_pressure_from_the_exit_count(self):
        from androbolic import readable

        pair = [self.cycle(), self.cycle(2)]
        result = retention.compare(pair)
        self.assertTrue(result["all_reference_returns_under_pressure"])
        self.assertIn("при каждом возврате", readable.render(result, "ru"))
        for available in (None, 450000):
            pair[1][-1]["available_kib"][14] = available
            pair[1][-1]["memory_psi"][14] = None
            result = retention.compare(pair)
            self.assertTrue(result["goal_met"])
            self.assertFalse(result["all_reference_returns_under_pressure"])
            self.assertIn("не во всех", readable.render(result, "ru"))
            self.assertIn("not every", readable.render(result, "en"))
        pair[1][-1]["memory_psi"][14] = 2
        self.assertTrue(retention.compare(pair)["all_reference_returns_under_pressure"])

    def test_refuse_incomplete_stale_or_mixed_evidence(self):
        for field, value in (("receipt", "f"*32), ("change_scope", None), ("low_storage", 1),
                             ("started_at_ns", 4), ("boot_marker", "1"*64), ("api_level", 25),
                             ("outcomes", ["resident"]*19), ("available_kib", [False]*20),
                             ("cpu_busy_percent", [101]*20), ("swap_used_kib", [2**64]*20),
                             ("cpu_busy_percent", [False]*20), ("swap_used_kib", [-10]*20),
                             ("baseline_digest", "1"*64), ("memory_psi", [float("inf")]*20),
                             ("conditions_digest", "1"*64), ("screens_digest", "d"*64),
                             ("change_marker", "1"*64), ("synthetic", True)):
            with self.subTest(field=field), self.assertRaises(CheckupError):
                cycle = self.cycle()
                cycle[-1][field] = value
                retention.compare([cycle])
        for bad in ([self.cycle(), self.cycle()], [self.cycle()[:2]], [],
                    [self.cycle(), self.cycle(3)], [self.cycle(), self.cycle(2, pair_digest="1"*64)]):
            with self.assertRaises(CheckupError):
                retention.compare(bad)

    def test_unknown_causes_heat_or_a_missing_function_cannot_authorize_keeping(self):
        for outcome in ("unknown", "other"):
            pair = [self.cycle(), self.cycle(2)]
            pair[0][1]["outcomes"][0] = outcome
            self.assertFalse(retention.compare(pair)["goal_met"])
        pair = [self.cycle(), self.cycle(2)]
        pair[1][-1]["system_snapshot"]["thermal_status"] = 3
        self.assertFalse(retention.compare(pair)["goal_met"])
        for answer in ("unchecked", "fails"):
            pair = [self.cycle(), self.cycle(2)]
            pair[0][1]["checks"]["notifications"] = answer
            result = retention.compare(pair)
            self.assertTrue(result["goal_met"])
            self.assertFalse(result["functions_verified"])
            self.assertFalse(result["automatic_changes"])

    def test_human_report_shows_failures_and_the_weaker_reference(self):
        from androbolic import readable

        result = retention.compare([self.cycle(), self.cycle(2, (10, 7, 9))])
        for language, reason in (("ru", "меньше 30%"), ("en", "below 30%")):
            rendered = readable.render(result, language)
            self.assertIn(reason, rendered)
            self.assertIn("22.22%", rendered)
            self.assertIn("15.8", rendered)
            self.assertIn("130040", rendered)
            self.assertIn("600000", rendered)
            self.assertNotIn("receipt", rendered)
        result = retention.compare([self.cycle(counts=(0, 0, 0))])
        self.assertIn("выгрузок не было", readable.render(result, "ru"))

    def test_function_failure_keeps_the_restored_state_even_with_a_numerical_reduction(self):
        from androbolic import readable

        pair = [self.cycle(), self.cycle(2)]
        pair[1][1]["checks"]["notifications"] = "fails"
        report = retention.compare(pair)
        self.assertTrue(report["goal_met"])
        self.assertFalse(report["functions_verified"])
        for language, caution in (("ru", "Сохраните исходное состояние"), ("en", "Keep the original state")):
            rendered = readable.render(report, language)
            self.assertIn(caution, rendered)
            self.assertIn("Дефицит ОЗУ" if language == "ru" else "Memory pressure", rendered)

    def test_home_requires_an_explicit_check_in_every_phase(self):
        result = retention.compare([self.cycle(), self.cycle(2)])
        self.assertIn("home", result["unchecked"])
        self.assertFalse(result["functions_verified"])

    def test_unknown_thermal_state_or_power_drift_across_cycles_do_not_prove_a_repeat(self):
        from androbolic.cleanup import digest

        for field, value in (("thermal_status", None), ("external_power", False)):
            pair = [self.cycle(), self.cycle(2)]
            for cycle in pair if value is None else pair[1:]:
                for item in cycle:
                    item["system_snapshot"][field] = value
                    if item["phase"] != "before":
                        item["baseline_digest"] = digest(cycle[0])
            self.assertFalse(retention.compare(pair)["goal_met"], field)
