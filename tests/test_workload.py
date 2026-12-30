"""Old Android devices can use a smaller workload even without an ADB write backend."""
from contextlib import redirect_stderr, redirect_stdout
import io
from itertools import product
import json
import sys
import unittest
from unittest.mock import patch

from androbolic import batch, reuse, start
from test_generations import OldAndroid


def offline(module, *args):
    out = io.StringIO()
    with patch.object(sys, "argv", ["tool", *map(str, args)]), redirect_stdout(out), \
            patch.object(start, "ensure_adb", side_effect=AssertionError("network")), \
            patch.object(start, "cleanup_state_dir", side_effect=AssertionError("private state")):
        module.main()
    return json.loads(out.getvalue())


class WorkloadTests(unittest.TestCase):
    def test_device_memory_bands_use_total_without_inferring_available_or_load(self):
        for mib, key in ((64, "up_to_256"), (256, "up_to_256"), (257, "up_to_512"), (512, "up_to_512"),
                         (513, "up_to_1024"), (1024, "up_to_1024"), (1025, "above_1024")):
            source = OldAndroid("9")
            source.responses["cat /proc/meminfo"] = f"MemTotal: {mib*1024} kB\nMemFree: 3 kB"
            source.responses["cat /proc/cpuinfo"] = "Processor : ARMv5-compatible processor rev 0\nSerial : PRIVATE"
            result = batch.inspect(source, purpose="photo-frame")
            plan = result["reuse"]["workload"]
            self.assertEqual(plan["memory_band_mib"], key)
            self.assertEqual(plan["memory_source"], "mem_total")
            self.assertEqual(plan["cpu_hint"], "old_arm")
            self.assertIn("original", plan["restore"].lower())
            self.assertIsNone(result["snapshot"]["metrics"]["memory_available_kib"])
            self.assertFalse(plan["pressure_measured"])
            self.assertNotIn("PRIVATE", json.dumps(result["reuse"]))
            self.assertFalse(any(c.startswith(("cmd ", "am ", "settings ", "sh ")) for c in source.calls))

    def test_ambiguous_capacity_does_not_invent_a_band(self):
        for text in ("MemFree: 512 kB", "MemTotal: 0 kB", "MemTotal: 1024 kB\nMemTotal: 1024 kB",
                     "MemTotal: 1024 kB\nMemTotal: bogus", "MemTotal: 42949672960000000 kB"):
            source = OldAndroid()
            source.responses["cat /proc/meminfo"] = text
            item = batch.inspect(source)["reuse"]["workload"]
            self.assertEqual(item["memory_band_mib"], "unknown")
            self.assertIsNone(item["memory_source"])

    def test_explicit_capacity_is_offline_only_and_never_opens_writes(self):
        for mib in (256, 512, 1024):
            result = offline(batch, "plan", "--api-level", 10, "--purpose", "reading", "--ram-mib", mib)
            self.assertFalse(result["live_writes"])
            plan = result["reuse"]["workload"]
            self.assertEqual(plan["memory_source"], "owner_estimate")
            self.assertEqual(plan["memory_band_mib"], "up_to_" + str(mib))
        for value in (0, -1, 2**30):
            with self.assertRaises(SystemExit) as exc, redirect_stderr(io.StringIO()):
                offline(batch, "plan", "--api-level", 9, "--ram-mib", value)
            self.assertEqual(exc.exception.code, 1)

    def test_all_roles_retain_every_protection_and_offer_a_reversible_manual_test(self):
        for api, purpose, kind in product(range(1, 38), reuse.WORKLOADS, reuse.DEVICE_CHECKS):
            plan = reuse.plan({"api_level": api}, purpose, kind)
            item = plan["workload"]
            self.assertTrue(item["baseline"] and item["alternative"] and item["restore"])
            self.assertFalse(item["live_writes"])
            self.assertEqual(set(plan["keep_functions"]), {"home", *reuse.WORKLOADS[purpose][0],
                                                         *reuse.DEVICE_CHECKS[kind]})
            self.assertEqual(item["parked_only"], kind == "head-unit" or purpose == "navigation")
            self.assertEqual(item["manual_only"], api < 24 or api > 36)

    def compare(self, *args, after=700, restored=1000, home="works", confirm=True):
        return offline(start, "workload-check", "--device-type", "reader", "--purpose", "reading",
                       "--before-ms", *[1000]*5, "--after-ms", *[after]*5, "--restored-ms", *[restored]*5,
                       "--check-function", f"home={home}", "--min-gain-ms", 100, "--min-gain-percent", 15,
                       "--timing-error-ms", 10, *(["--same-conditions"] if confirm else []), *args)

    def test_offline_comparison_keeps_owner_observation_distinct_from_verified_rollback(self):
        extra = ("--check-function", "remote-buttons=works")
        result = self.compare(*extra)
        self.assertEqual(result["verdict"], "repeat_manual_comparison")
        self.assertEqual(result["lower_bound_ms"], 280)
        self.assertEqual(result["timing"]["after"]["median_ms"], 700)
        self.assertEqual(result["collection"], "owner_entered")
        self.assertFalse(result["hardware_qualified"] or result["rollback_verified"] or result["live_writes"])
        self.assertIn("checks_incomplete", self.compare()["issues"])
        self.assertIn("conditions_unconfirmed", self.compare(*extra, confirm=False)["issues"])
        self.assertIn("below_percent_target", self.compare(*extra, after=840)["issues"])
        self.assertIn("restored_timing_drift", self.compare(*extra, restored=700)["issues"])
        self.assertEqual(self.compare(*extra, home="fails")["verdict"], "investigate_failed_functions")
        self.assertEqual(self.compare(*extra, after=1280)["verdict"], "avoid_regression")
        self.assertEqual(self.compare(*extra, after=970)["verdict"], "inconclusive")
        self.assertIn("media", self.compare(*extra, "--keep-function", "media")["functional_checks"])

    def reloads(self, *extra, counts=(10, 7, 12), home="works", confirm=True):
        return offline(start, "workload-check", "--device-type", "reader", "--purpose", "reading",
                       "--reload-counts", *counts, "--check-function", f"home={home}",
                       *(["--same-conditions"] if confirm else []), *extra)

    def test_one_manual_reload_trial_needs_both_references_and_keeps_cause_unknown(self):
        from androbolic import readable
        keys = ("--check-function", "remote-buttons=works")
        result = self.reloads(*keys)
        self.assertEqual(result["verdict"], "repeat_manual_comparison")
        self.assertEqual(result["returns_per_phase"], 20)
        self.assertEqual(result["visible_reloads"], {"before": 10, "after": 7, "restored": 12})
        self.assertEqual(result["reduction_percent"], 30)
        self.assertEqual(result["collection"], "owner_entered")
        self.assertFalse(result["rollback_verified"] or result["hardware_qualified"] or result["live_writes"])
        self.assertFalse(result["speedup_measured"] or result["memory_cause_verified"])
        for lang in ("ru", "en"):
            text = readable.render(result, lang)
            self.assertIn("10 → 7 → 12", text)
            self.assertIn("20", text)
            self.assertIn("30", text)
            self.assertNotIn("retention-report", text)
        self.assertIn("checks_incomplete", self.reloads()["issues"])
        self.assertIn("conditions_unconfirmed", self.reloads(*keys, confirm=False)["issues"])
        self.assertIn("insufficient_reduction", self.reloads(*keys, counts=(12, 8, 10))["issues"])
        for counts in ((0, 0, 4), (7, 0, 0)):
            blocked = self.reloads(*keys, counts=counts)
            self.assertIsNone(blocked["reduction_percent"])
            self.assertEqual(blocked["verdict"], "inconclusive")
        self.assertEqual(self.reloads(*keys, counts=(4, 17, 8))["verdict"], "avoid_regression")
        self.assertEqual(self.reloads(*keys, home="fails")["verdict"], "investigate_failed_functions")

    def test_manual_reload_repeat_keeps_two_independent_reference_pairs(self):
        from androbolic import readable
        opts = ("--check-function", "remote-buttons=works")
        repeat = ("--repeat-reload-counts", 13, 3, 5)
        result = self.reloads(*opts, *repeat)
        self.assertEqual(result["verdict"], "repeated_manual_reduction")
        self.assertNotIn("reduction_percent", result)
        self.assertNotIn("visible_reloads", result)
        self.assertEqual([row["reduction_percent"] for row in result["visible_reload_cycles"]], [30, 40])
        self.assertEqual(result["visible_reload_cycles"][1]["visible_reloads"],
                         {"before": 13, "after": 3, "restored": 5})
        self.assertEqual(result["issues"], [])
        for key in ("memory_cause_verified", "speedup_measured", "hardware_qualified",
                    "rollback_verified", "live_writes"):
            self.assertFalse(result[key])
        for lang, label in (("ru", "Цикл"), ("en", "Cycle")):
            text = readable.render(result, lang)
            for value in (label + " 1", label + " 2", "10 → 7 → 12", "13 → 3 → 5", "30%", "40%"):
                self.assertIn(value, text)
            self.assertNotIn("--repeat-reload-counts", text)
            self.assertIn("--repeat-reload-counts", readable.render(self.reloads(*opts), lang))

    def test_no_cycle_can_compensate_for_a_missing_reference_or_failed_check(self):
        opts = ("--check-function", "remote-buttons=works")
        repeat = "--repeat-reload-counts"
        good = (20, 0, 20)
        for missing, issue in (((0, 0, 7), "missing_reference_reloads"), ((4, 0, 0), "missing_reference_reloads"),
                               ((3, 3, 15), "insufficient_reduction"), ((19, 8, 11), "insufficient_reduction")):
            for index, (first, second) in enumerate(((missing, good), (good, missing))):
                result = self.reloads(*opts, repeat, *second, counts=first)
                self.assertEqual(result["verdict"], "inconclusive")
                self.assertEqual(result["issues"], [issue])
                self.assertEqual(result["visible_reload_cycles"][index]["issues"], [issue])
                self.assertEqual(result["visible_reload_cycles"][1 - index]["issues"], [])
        self.assertEqual(self.reloads(repeat, *good)["verdict"], "inconclusive")
        self.assertEqual(self.reloads(*opts, repeat, *good, confirm=False)["verdict"], "inconclusive")
        self.assertEqual(self.reloads(*opts, repeat, 3, 8, 5)["verdict"], "avoid_regression")
        self.assertEqual(self.reloads(*opts, repeat, 3, 8, 5, home="fails")["verdict"], "investigate_failed_functions")

    def test_visible_zero_does_not_claim_the_process_never_restarted(self):
        from androbolic import readable
        opts = ("--check-function", "remote-buttons=works")
        for report in (self.reloads(*opts, counts=(0, 0, 7)),
                       self.reloads(*opts, "--repeat-reload-counts", 0, 0, 7)):
            rendered = readable.render(report, "ru")
            self.assertIn("не замечено перезагрузок экрана", rendered)
            self.assertNotIn("приложение не перезагружалось", rendered)
            self.assertIn("no visible reloads", readable.render(report, "en"))

    def test_repeat_requires_one_original_triple_and_no_timing_options(self):
        repeat = ("--repeat-reload-counts", 10, 5, 10)
        for extra in (("--repeat-reload-counts", -1, 0, 2), ("--repeat-reload-counts", 9, 0, 21),
                      (*repeat, *repeat), (*repeat, "--before-ms", 25), (*repeat, "--timing-error-ms", 0)):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.reloads(*extra)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.compare(*repeat)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            offline(start, "workload-check", "--device-type", "reader", "--purpose", "reading", *repeat)

    def test_manual_counts_do_not_accept_invalid_or_mixed_inputs(self):
        for counts in ((-1, 0, 20), (12, 21, 20), (10, 0, 25)):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.reloads(counts=counts)
        for option in (("--min-gain-ms", 1), ("--before-ms", 10, 10, 10, 10, 10), ("--min-gain-percent", 5),
                       ("--timing-error-ms", 1), ("--reload-counts", 1, 2, 3)):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.reloads(*option)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            offline(start, "workload-check", "--device-type", "reader", "--purpose", "reading")

    def test_invalid_manual_results_and_duplicate_checks_are_rejected(self):
        for args in [("--check-function", "home=fails"), ("--check-function", "private=works"),
                     ("--min-gain-percent", 100), ("--before-ms", 25, 30)]:
            with self.assertRaises(SystemExit) as exc, redirect_stderr(io.StringIO()):
                self.compare(*args)
            self.assertEqual(exc.exception.code, 1)
