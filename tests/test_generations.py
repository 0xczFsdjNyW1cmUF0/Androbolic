import json
import unittest

from androbolic import batch, features, performance
from androbolic.adb_tools import CheckupError, TransportError


class OldAndroid:
    def __init__(self, sdk="10"):
        self.calls = []
        self.responses = {
            "getprop ro.build.version.sdk": sdk,
            "getprop ro.product.model": "Example",
            "getprop ro.product.cpu.abi": "armeabi",
            "getprop ro.build.characteristics": "tablet",
            "getprop persist.sys.dalvik.vm.lib": "libdvm.so",
            "cat /proc/meminfo": "MemTotal: 65536 kB\nMemFree: 512 kB\nCached: 1800 kB",
            "df /data": "/data: 100000K total, 95000K used, 5000K available (block size 4096)",
            "pm list packages": "package:android\npackage:com.private.personal",
            "cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_available_governors": "ondemand performance",
            "cat /sys/class/kgsl/kgsl-3d0/gpubusy": "420 1000",
            "dumpsys battery": "  level: 47\n  scale: 100\n  temperature: 347\n  serial: PRIVATE",
        }

    def __call__(self, *args, transport_id=None):
        if args == ("devices", "-l"):
            return "List of devices attached\nfixture device transport_id:5"
        assert args[:3] == ("-s", "fixture", "shell") and transport_id == "5"
        command = " ".join(args[3:])
        self.calls.append(command)
        if command not in self.responses:
            raise CheckupError("not implemented")
        return self.responses[command]


class GenerationsTests(unittest.TestCase):
    def test_reject_legacy_cleanup_before_querying_modern_user_or_app_commands(self):
        from androbolic.cleanup import Device
        for api in ("1", "10", "15", "21", "23"):
            source = OldAndroid(api)
            with self.assertRaisesRegex(CheckupError, "Cleanup requires supported Android"):
                Device(source, ("fixture", "5"))
            self.assertEqual(source.calls, ["getprop ro.build.version.sdk"])

    def test_emulator_series_requires_two_separated_ranges_and_restored_control(self):
        from androbolic import trial
        series = {"before": [100, 103, 106, 109, 112], "after": [60, 55, 60, 65, 60],
                  "restored": [102, 105, 106, 107, 111]}
        self.assertEqual(trial.emulator_series([series])["result"], "unclear")
        repeated = dict(series, after=[58, 52, 63, 54, 59])
        self.assertEqual(trial.emulator_series([series, repeated])["result"], "repeatable_in_emulator")
        self.assertEqual(trial.emulator_series([series, series])["result"], "unclear")
        for bad in (dict(series, after=[99, 100, 99, 99, 99]), dict(series, restored=[60] * 5)):
            self.assertEqual(trial.emulator_series([series, bad])["result"], "unclear")

    def test_missing_sdk_only_uses_an_unambiguous_early_release_for_read_only(self):
        source = OldAndroid("")
        source.responses["getprop ro.build.version.release"] = "1.1"
        result = batch.inspect(source)
        self.assertEqual(result["batch"]["api_level"], 2)
        self.assertEqual(result["batch"]["mode"], "read_only_only")
        self.assertEqual(result["profile"]["api_source"], "release_hint")
        source.responses["getprop ro.build.version.release"] = "14"
        source.responses["uname -r"] = "3.0.1"
        self.assertIsNone(batch.inspect(source)["batch"]["api_level"])

    def test_offline_plan_rejects_malformed_storage(self):
        with self.assertRaises(CheckupError):
            batch.build_batch({"api_level": 24, "storage": "full"})

    def test_anonymous_observations_on_older_systems_do_not_leak_names(self):
        source = OldAndroid("15")
        source.responses.update({"ps": "USER PID PPID VSIZE RSS WCHAN PC NAME\n"
                                       "app_12 51 1 124 48 ffffffff 0000 S com.private.personal",
                                 "cat /sys/block/mmcblk0/queue/scheduler": "noop [deadline] cfq",
                                 "cat /proc/cpuinfo": "Processor : ARMv6-compatible processor rev 7\nSerial : PRIVATE",
                                 "getprop ro.product.cpu.abi": ""})
        report = batch.inspect(source)["reuse"]
        self.assertEqual(report["observations"]["cpu_arch"], "armv6")
        self.assertEqual(report["observations"]["process_count"], 1)
        self.assertEqual(report["observations"]["io_scheduler"], "deadline")
        self.assertNotIn("PRIVATE", json.dumps(report))
        self.assertNotIn("com.private", json.dumps(report))

    def test_each_generation_has_a_real_release_and_limit(self):
        releases = ("1.0", "1.1", "1.5", "1.6", "2.0", "2.0.1", "2.1", "2.2", "2.3",
                    "2.3.3", "3.0", "3.1", "3.2", "4.0", "4.0.3", "4.1", "4.2",
                    "4.3", "4.4", "4.4W", "5.0", "5.1", "6.0")
        for api, release in enumerate(releases, 1):
            plan = batch.build_batch({"api_level": api})
            self.assertEqual(plan["android"], release)
            self.assertIn("legacy_package_inventory", plan["checks"])
            self.assertEqual(plan["mode"], "read_only_only")
            self.assertNotIn("verified_package_disable", plan["feature_ids"])
            self.assertIn("dalvik_or_art" if api in (19, 20) else
                          "dalvik" if api < 19 else "art", plan["checks"])
        self.assertIsNone(batch.build_batch({"api_level": 999})["android"])

    def test_legacy_observations_do_not_claim_available_ram_or_a_safe_package(self):
        source = OldAndroid()
        result = batch.inspect(source)
        self.assertEqual(result["snapshot"]["metrics"]["storage_available_kib"], 5000)
        self.assertIsNone(result["snapshot"]["metrics"]["memory_available_kib"])
        self.assertTrue(result["profile"]["capabilities"]["cpu_policies_visible"])
        self.assertIsNone(result["package_plan"])
        self.assertIn("Home", result["package_scan_error"])
        self.assertEqual(result["reuse"]["observations"]["package_count"], 2)
        self.assertNotIn("com.private", json.dumps(result))
        self.assertFalse(any(c.startswith(("cmd ", "am ", "settings ", "sh ")) for c in source.calls))

    def test_profile_and_purpose_combine_required_checks_with_measured_evidence(self):
        result = batch.inspect(OldAndroid(), purpose="music", device_type="head-unit")
        plan = result["reuse"]
        self.assertEqual(plan["device_type"], "head-unit")
        self.assertIn("steering-controls", plan["keep_functions"])
        self.assertIn("media", plan["keep_functions"])
        self.assertIn("navigation", plan["keep_functions"])
        self.assertEqual(plan["observations"]["gpu_busy_percent"], 42)
        self.assertEqual(plan["observations"]["battery_temperature_c"], 34.7)
        self.assertEqual(plan["observations"]["free_ram_kib"], 512)
        self.assertEqual(plan["observations"]["runtime"], "dalvik")
        self.assertEqual(plan["observations"]["abi"], "armeabi")
        self.assertIn("review_storage", [row["action"] for row in plan["recommendations"]])
        self.assertFalse(plan["live_writes"])
        self.assertNotIn("PRIVATE", json.dumps(plan))
        self.assertFalse(plan["speedup_measured"])

    def test_unknown_and_new_android_stay_read_only_even_with_forged_prerequisites(self):
        rules = features.load_catalog()
        flags = {key: True for rule in rules for key in rule["requires"]}
        for api in (23, 37, 38, None):
            full = features.build_plan(rules, {"api_level": api, "capabilities": flags})
            self.assertEqual([row["id"] for row in full["features"] if row["status"] == "experimental"
                              and row["availability"] == "prerequisites_met"], [])
        for api in (1, 23, 37, 38, None):
            profile = {"api_level": api, "capabilities": {
                "verified_profile": True, "known_roles": True, "transactional_rollback": True}}
            rows = features.build_plan(features.load_catalog(), profile)["features"]
            disable = next(row for row in rows if row["id"] == "verified_package_disable")
            self.assertNotEqual(disable["availability"], "prerequisites_met")
        for api in ("1", "23", "37", "38"):
            reuse = batch.inspect(OldAndroid(api), purpose="reading")["reuse"]
            self.assertNotIn("cleanup-plan", [r["action"] for r in reuse["recommendations"]])
            self.assertIn("reading", reuse["purpose"])

    def test_unknown_tools_and_ambiguous_values_remain_unknown(self):
        source = OldAndroid("19")
        source.responses.update({"pm list packages": "package:org.a\nError: not allowed",
                                 "cat /sys/class/kgsl/kgsl-3d0/gpubusy": "120 30",
                                 "getprop ro.product.cpu.abi": "../../fake",
                                 "dumpsys battery": "temperature: 123\ntemperature: 45",
                                 "getprop persist.sys.dalvik.vm.lib": "injected"})
        result = batch.inspect(source)["reuse"]
        for key in ("package_count", "gpu_busy_percent", "battery_temperature_c", "abi", "runtime"):
            self.assertIsNone(result["observations"][key])
        self.assertEqual(result["device_type"], "tablet")
        with self.assertRaises(CheckupError):
            batch.build_batch({"api_level": 23}, purpose="../../bad")

    def test_legacy_df_units_are_explicit_and_untrusted_output_is_bounded(self):
        source = OldAndroid()
        source.responses["df -k /data"] = "/dev/block 9999 1 " + "1" * 4301 + " 99% /data"
        self.assertEqual(batch.inspect(source)["snapshot"]["metrics"]["storage_available_kib"], 5000)
        for output in ("/data: 200K total, 150K used, 50K available (block size 4096)",
                       "Filesystem Size Used Free Blksize\n/data 200K 150K 50K 4096"):
            self.assertEqual(features.storage_details(output)["available_kib"], 50)
        for value in ("/data 50M 12M 123M 4096", "/sdcard 10K 8K 2K 4096",
                      "/data 200 150 50 4096", "/data 200G 150G bad 4096"):
            self.assertIsNone(features.storage_details(value))
        def shell(*args):
            if args == ("df", "/data"):
                return "/data 512M 500M 12M 4096"
            raise CheckupError("missing")
        self.assertEqual(performance.diagnose(shell, 16)["evidence"]["storage"]["available_kib"], 12288)

    def test_purpose_plan_never_swallows_transport_loss(self):
        original = OldAndroid()
        def lost(*args, **kwargs):
            if args[-2:] == ("dumpsys", "battery"):
                raise TransportError("lost")
            return original(*args, **kwargs)
        with self.assertRaises(TransportError):
            batch.inspect(lost, purpose="reading")
