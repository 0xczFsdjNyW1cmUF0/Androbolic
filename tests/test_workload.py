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

    def test_invalid_manual_results_and_duplicate_checks_are_rejected(self):
        for args in [("--check-function", "home=fails"), ("--check-function", "private=works"),
                     ("--min-gain-percent", 100), ("--before-ms", 25, 30)]:
            with self.assertRaises(SystemExit) as exc, redirect_stderr(io.StringIO()):
                self.compare(*args)
            self.assertEqual(exc.exception.code, 1)
