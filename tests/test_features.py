import importlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from androbolic.checkup import CheckupError


class FeatureTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec("androbolic.features"), "feature CLI is missing")
        return importlib.import_module("androbolic.features")

    def test_catalogue_spans_all_policy_tiers_and_never_arms_live_writes(self):
        tool = self.module()
        rows = tool.load_catalog()
        self.assertTrue({"baseline", "automatic", "opt_in", "expert", "excluded"}
                        .issubset({row["tier"] for row in rows}))
        result = tool.build_plan(rows, {"api_level": 34, "capabilities": {}}, "startup")
        ids = {row["id"] for row in result["features"]}
        self.assertIn("art_service", ids)
        self.assertIn("app_startup", ids)
        self.assertFalse(result["live_writes"])
        self.assertTrue(all(row["status"] in {"available", "experimental", "simulated", "planned", "excluded"}
                            for row in result["features"]))
        animation = next(row for row in result["features"] if row["id"] == "window_animation")
        self.assertEqual(animation["status"], "experimental")

    def test_version_gate_distinguishes_legacy_dexopt_and_art_service(self):
        tool = self.module()
        rules = tool.load_catalog()
        def rows(api):
            plan = tool.build_plan(rules, {"api_level": api, "capabilities": {}}, "startup")
            return {row["id"]: row["availability"] for row in plan["features"]}

        self.assertEqual(rows(33)["art_service"], "unsupported")
        self.assertNotEqual(rows(33)["dexopt_legacy"], "unsupported")
        self.assertEqual(rows(34)["dexopt_legacy"], "unsupported")
        self.assertEqual(rows(None)["art_service"], "unverified")

    def test_absence_of_capability_is_not_inferred_from_new_android_or_kernel(self):
        tool = self.module()
        rules = tool.load_catalog()
        profile = {"api_level": 35, "kernel_release": "6.6.1", "capabilities": {}}
        rows = {row["id"]: row for row in tool.build_plan(rules, profile)["features"]}
        self.assertEqual(rows["cached_app_freezer"]["availability"], "unverified")
        self.assertEqual(rows["verified_package_disable"]["status"], "experimental")
        self.assertEqual(rows["rollback_batch"]["status"], "experimental")
        self.assertEqual(rows["verified_package_disable"]["availability"], "unverified")
        self.assertIn("verified_profile", rows["verified_package_disable"]["unverified_checks"])

    def test_probe_is_device_scoped_ands_marks_unreadable_data_unknown(self):
        tool = self.module()

        def adb(*args):
            if args == ("devices",):
                return "List of devices attached\ndemo-device\tdevice\n"
            self.assertEqual(args[:3], ("-s", "demo-device", "shell"))
            cmd = args[3:]
            known = {
                ("getprop", "ro.build.version.sdk"): "34\n",
                ("getprop", "ro.build.fingerprint"): "demo/device/build:14/TEST/1:user/release-keys",
                ("uname", "-r"): "5.15.150-demo\n",
                ("cat", "/proc/pressure/memory"): "some avg10=0.00 total=0\nfull avg10=0.00 total=0\n",
                ("cat", "/sys/block/zram0/disksize"): "0\n",
            }
            if cmd not in known:
                raise CheckupError("not readable")
            return known[cmd]

        profile = tool.probe(adb)
        self.assertEqual(profile["api_level"], 34)
        self.assertEqual(profile["kernel_release"], "5.15.150-demo")
        self.assertTrue(profile["capabilities"]["psi_visible"])
        self.assertFalse(profile["capabilities"]["zram0_configured"])
        self.assertIsNone(profile["capabilities"]["zram_active"])
        self.assertIsNone(profile["capabilities"]["cpu_policies_visible"])
        self.assertNotIn("demo-device", repr(profile))

    def test_rejects_nonboolean_capability_flags(self):
        tool = self.module()
        with self.assertRaises(CheckupError):
            tool.build_plan(tool.load_catalog(), {"capabilities": {"verified_profile": "yes"}})


    def test_storage_and_zram_support_are_distinct_from_observed_state(self):
        tool = self.module()

        def run_with_swaps(swaps):
            def adb(*args):
                if args == ("devices",):
                    return "List of devices attached\nfixture\tdevice\n"
                outputs = {
                    ("getprop", "ro.build.version.sdk"): "34",
                    ("cat", "/sys/block/zram0/disksize"): "1048576",
                    ("cat", "/proc/swaps"): swaps,
                    ("df", "-k", "/data"): "/dev/data 1000 910 90 91% /data",
                    ("cat", "/sys/devices/system/cpu/cpufreq/policy0/scaling_available_governors"): "Permission denied",
                }
                command = args[3:]
                if command not in outputs:
                    raise CheckupError("not readable")
                return outputs[command]
            return tool.probe(adb)

        observed = run_with_swaps("Filename Type Size Used Priority\n/dev/block/zram0 partition 1024 0 100")
        self.assertEqual(observed["storage"]["free_percent"], 9.0)
        self.assertTrue(observed["storage"]["below_phone_guidance_percent"])
        self.assertTrue(observed["capabilities"]["zram_active"])
        self.assertIsNone(observed["capabilities"]["cpu_policies_visible"])
        configured = run_with_swaps("Filename Type Size Used Priority")
        self.assertFalse(configured["capabilities"]["zram_active"])
        self.assertIsNone(run_with_swaps("")["capabilities"]["zram_active"])

    def test_probe_rejects_lost_connection_before_reporting_an_empty_device(self):
        tool = self.module()

        def adb(*args):
            if args == ("devices",):
                return "List of devices attached\nfixture\tdevice\n"
            raise CheckupError("connection lost")

        with self.assertRaisesRegex(CheckupError, "No usable"):
            tool.probe(adb)

    def test_saved_profile_must_have_expected_kind_and_schema(self):
        tool = self.module()
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "report.json"
            for bad in ({}, {"schema_version": 1, "device": {"api_level": 34}},
                        {"kind": "android_checkup_capabilities", "schema_version": True,
                         "api_level": 34, "capabilities": {}}):
                path.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaisesRegex(CheckupError, "capability profile"):
                    tool.load_profile(path)
            profile = {"kind": "android_checkup_capabilities", "schema_version": 1,
                       "api_level": 34, "capabilities": {}}
            path.write_text(json.dumps(profile), encoding="utf-8")
            self.assertEqual(tool.load_profile(path), profile)
