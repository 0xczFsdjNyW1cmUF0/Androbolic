import json
import unittest

from androbolic.adb_tools import CheckupError, TransportError
from androbolic.runtime_profile import profile


PACKAGE = "org.example.reader"
GLOBAL = ("settings", "get", "global", "cached_apps_freezer")
FLAG = ("device_config", "get", "activity_manager_native_boot", "use_freezer")
ACTIVITY = ("dumpsys", "activity", "settings")
LEGACY = ("dumpsys", "package", PACKAGE)
MODERN = ("pm", "art", "dump", PACKAGE)


class Reads:
    def __init__(self, values=None):
        self.values = values or {}
        self.calls = []

    def __call__(self, *command):
        self.calls.append(command)
        reply = self.values.get(command, CheckupError("not available"))
        if isinstance(reply, Exception):
            raise reply
        return reply


class RuntimeProfileTests(unittest.TestCase):
    def test_startup_plan_limits_each_backend_to_its_actual_generation(self):
        for api in range(1, 39):
            with self.subTest(api=api):
                shell = Reads()
                advice = profile(shell, api, PACKAGE)["launch_plan"]
                self.assertEqual(advice["runtime_generation"], "dalvik" if api < 19 else
                                 "kitkat_choice" if api <= 20 else "art" if api <= 37 else "unknown")
                self.assertFalse(advice["runtime_verified"] or advice["changes_authorised"])
                self.assertEqual(advice["measure_separately"], ["cold", "resume", "ready_for_input"])
                if api <= 23:
                    self.assertFalse(shell.calls)
                self.assertEqual(advice["disposable_trial"], "avd-plan" if 9 <= api <= 23 else None)
                self.assertIsNone(advice["compiler_filter"])
                self.assertEqual(advice["pressure_check"], "resource-scan" if 24 <= api <= 36 else "observe")

    def test_only_observed_uncompiled_app_can_lead_to_emulator_compilation_preview(self):
        for api in (34, 36, 37):
            for mode in ("verify", "speed", "speed-profile", "unknown"):
                dump = f"[{PACKAGE}]\n  path: /private/base.apk\n    arm64: [status={mode}] [reason=install]"
                advice = profile(Reads({MODERN: dump}), api, PACKAGE)["launch_plan"]
                can_compare = mode == "verify" and api <= 36
                self.assertEqual(advice["compiler_filter"], "speed-profile" if can_compare else None)
                self.assertEqual(advice["disposable_trial"], "art-plan" if can_compare else None)
                self.assertNotIn(PACKAGE, str(advice))
                self.assertNotIn("/private/", str(advice))

    def test_art_service_summarises_primary_rows_and_keeps_paths_private(self):
        shell = Reads({MODERN: f"""[{PACKAGE}]
  path: /data/app/private-token/base.apk
    arm64: [status=speed-profile] [reason=bg-dexopt] [primary-abi]
      [location is /data/app/private-token/base.odex]
    arm: [status=verify] [reason=vdex]
  known secondary dex files:
    /data/user/10/private-path.jar
      x86: [status=speed] [reason=cmdline]
"""})
        report = profile(shell, 34, PACKAGE)
        self.assertIn(MODERN, shell.calls)
        self.assertNotIn(LEGACY, shell.calls)
        self.assertFalse(report["live_writes"])
        self.assertEqual(report["art"], {
            "status": "observed", "backend": "art_service", "package": PACKAGE,
            "entries": [
                {"isa": "arm64", "compiler_filter": "speed-profile", "reason": "bg-dexopt",
                 "primary_abi": True, "artifact_up_to_date": None},
                {"isa": "arm", "compiler_filter": "verify", "reason": "vdex",
                 "primary_abi": None, "artifact_up_to_date": None},
            ],
        })
        self.assertNotIn("/data/", json.dumps(report))
        self.assertNotIn("private", json.dumps(report))

    def test_legacy_dump_uses_exact_package_and_ignores_other_sections(self):
        shell = Reads({LEGACY: f"""Packages:
  Package [{PACKAGE}] (abcd):
    userId=10062
Dexopt state:
  [{PACKAGE}]
    path: /data/app/private-token/base.apk
      arm64: [status=verify] [reason=install]
Compiler stats:
  [another.package]
    707
"""})
        report = profile(shell, 33, PACKAGE)
        self.assertEqual(report["art"]["backend"], "package_manager")
        self.assertEqual(report["art"]["entries"][0]["compiler_filter"], "verify")
        self.assertEqual(shell.calls[-1], LEGACY)
        self.assertNotIn(MODERN, shell.calls)
        self.assertNotIn("another.package", json.dumps(report))

    def test_nougat_and_oreo_compiler_filter_and_freshness(self):
        for api, lines in ((24, "    Instruction Set: x86\n      path: /data/app/private/base.apk\n"
                                "      status: /data/app/private/base.odex "
                                "[compilation_filter=interpret-only, status=kOatUpToDate]"),
                           (26, "    path: /data/app/private/base.apk\n"
                                "      x86: /data/app/private/base.odex"
                                "[status=kOatDexOutOfDate, compilation_filter=interpret-only]")):
            with self.subTest(api=api):
                shell = Reads({LEGACY: f"Dexopt state:\n  [{PACKAGE}]\n{lines}\n"})
                entry, = profile(shell, api, PACKAGE)["art"]["entries"]
                self.assertEqual(entry["isa"], "x86")
                self.assertEqual(entry["compiler_filter"], "interpret-only")
                self.assertEqual(entry["artifact_up_to_date"], api == 24)

    def test_refuses_missing_wrong_multiple_or_malformed_art_scopes(self):
        for output in (
            "[org.example.reader_other]\n  path: /other.apk\n    arm64: [status=speed] [reason=install]",
            f"[{PACKAGE}]\n  path: /sample.apk\n    arm64: [status=speed] [reason=install]\n[other.package]",
            f"[{PACKAGE}]\n  [other.package]\n    path: /other.apk\n      arm64: [status=speed] [reason=install]",
            f"[{PACKAGE}]\n  path: /sample.apk\n    arm64: [status=/private.exe] [reason=install]",
            f"[{PACKAGE}]\n    arm64: [status=speed] [reason=install]",
            f"[{PACKAGE}]\n  path: /sample.apk\n    arm64: [status=speed] [reason=install]\n"
            "    arm: [status=verify]",
        ):
            with self.subTest(output=output):
                report = profile(Reads({MODERN: output}), 35, PACKAGE)
                self.assertEqual(report["art"]["status"], "unavailable")
                self.assertEqual(report["art"]["entries"], [])

    def test_rejects_bad_query_input_before_any_read(self):
        for package in ("", "dexopt", "-a", "../example.reader", "org.example.reader; id", "org.𝖔ther"):
            with self.subTest(package=package):
                shell = Reads()
                with self.assertRaises(CheckupError):
                    profile(shell, 34, package)
                self.assertEqual(shell.calls, [])
        with self.assertRaises(CheckupError):
            profile(Reads(), True)

    def test_freezer_reports_intent_separately_from_observed_runtime(self):
        shell = Reads({GLOBAL: "enabled", FLAG: "false",
                       ACTIVITY: """ACTIVITY MANAGER SETTINGS
  use_freezer=true
CachedAppOptimizer settings
  use_freezer=false
  Apps frozen: 0
""".strip()})
        report = profile(shell, 34)
        self.assertEqual(report["freezer"], {
            "status": "observed", "global_setting": "enabled", "device_config": "false", "directive": "enable",
            "activity_manager_enabled": False, "frozen_process_count": 0,
        })
        self.assertEqual(report["art"]["status"], "not_requested")
        self.assertEqual(shell.calls, [GLOBAL, FLAG, ACTIVITY])

    def test_freezer_distinguishes_explicit_disable_missing_default_and_unknown(self):
        for setting, config, expected in (("disabled", "true", "disable"), ("device_default", "true", "enable"),
                                          ("null", "false", "disable"), ("null", "null", "unknown"),
                                          ("unexpected", "true", "unknown")):
            with self.subTest(setting=setting, config=config):
                freezer = profile(Reads({GLOBAL: setting, FLAG: config}), 30)["freezer"]
                self.assertEqual(freezer["directive"], expected)
                self.assertIsNone(freezer["activity_manager_enabled"])
                self.assertEqual(freezer["global_setting"], "unset" if setting == "null" else
                                 None if setting == "unexpected" else setting)
                self.assertEqual(freezer["device_config"], "unset" if config == "null" else config)

    def test_observed_freezer_excludes_private_process_names_and_invalid_counts(self):
        state = "CachedAppOptimizer settings\n  use_freezer=true\n  Apps frozen: 1\n" \
                "    3211: org.private.app"
        report = profile(Reads({ACTIVITY: state}), 36)
        self.assertTrue(report["freezer"]["activity_manager_enabled"])
        self.assertEqual(report["freezer"]["frozen_process_count"], 1)
        self.assertNotIn("org.private.app", json.dumps(report))
        duplicate = profile(Reads({ACTIVITY: state + "\n  Apps frozen: 2"}), 36)["freezer"]
        self.assertIsNone(duplicate["frozen_process_count"])

    def test_old_versions_avoid_freezer_commands_and_transport_errors_propagate(self):
        shell = Reads()
        report = profile(shell, 23, PACKAGE)
        self.assertEqual((report["freezer"]["status"], report["art"]["status"]), ("unsupported", "unsupported"))
        self.assertEqual(shell.calls, [])
        with self.assertRaises(TransportError):
            profile(Reads({FLAG: TransportError("test disconnect")}), 34)


if __name__ == "__main__":
    unittest.main()
