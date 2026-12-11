import importlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from androbolic.checkup import CheckupError


EGG = "com.android.egg"
ADS = "com.miui.msa.global"


class FakeAdb:
    def __init__(self):
        self.serial = "test-serial"
        self.state = 0
        self.user = "0"
        self.home = "com.example.launcher/.Home"
        self.present = {EGG, ADS, "com.oem.promo", "com.oem.radio.ads"}
        self.system = {EGG}
        self.calls = []
        self.after_disable = None
        self.animation = "null"

    def __call__(self, *args):
        if args == ("devices",):
            return f"List of devices attached\n{self.serial}\tdevice\n"
        if args[:3] != ("-s", self.serial, "shell"):
            raise AssertionError(args)
        command = args[3:]
        if command == ("am", "get-current-user"):
            return self.user
        if command == ("getprop", "ro.build.fingerprint"):
            return "demo/android/release"
        if command[:3] == ("pm", "list", "packages"):
            return "\n".join(f"package:{name}" for name in sorted(
                self.system if "-s" in command else self.present
            ))
        if command[:3] == ("cmd", "package", "resolve-activity"):
            return self.home
        if command[:3] == ("cmd", "package", "query-activities"):
            return "\n".join(("com.example.launcher/.Home", "com.example.launcher/.AlternateHome",
                              "com.example.other/.Home", EGG + "/.Home"))
        if command == ("dumpsys", "package", EGG):
            return f"  User 0: installed=true hidden=false enabled={self.state}\n"
        if command == ("settings", "get", "global", "window_animation_scale"):
            return self.animation
        if command[:4] in (
            ("settings", "put", "global", "window_animation_scale"),
            ("settings", "delete", "global", "window_animation_scale"),
        ):
            self.calls.append(command)
            self.animation = command[4] if command[1] == "put" else "null"
            return ""
        if len(command) == 5 and command[0] == "pm":
            self.calls.append(command)
            if command[-1] != EGG:
                raise AssertionError(command)
            self.state = {"disable-user": 3, "default-state": 0, "enable": 1}[command[1]]
            if command[1] == "disable-user" and self.after_disable is not None:
                self.after_disable()
            return "Success"
        raise AssertionError(command)


class DebloatTests(unittest.TestCase):
    def test_system_home_resolver_is_not_reported_as_verified_launcher(self):
        adb = FakeAdb()
        adb.home = "android/com.android.internal.app.ResolverActivity"
        self.assertFalse(self.module().plan(adb)["launcher_verified"])

    def test_oem_resolver_outside_home_candidates_is_not_verified(self):
        adb = FakeAdb()
        adb.home = "com.android.car.activityresolver/.CarResolverActivity"
        self.assertFalse(self.module().plan(adb)["launcher_verified"])

    def test_component_change_inside_the_same_launcher_package_triggers_rollback(self):
        tool, adb = self.module(), FakeAdb()
        adb.after_disable = lambda: setattr(adb, "home", "com.example.launcher/.AlternateHome")
        with tempfile.TemporaryDirectory() as work:
            receipt = Path(work) / "record.json"
            with self.assertRaisesRegex(CheckupError, "restored"):
                tool.disable(adb, EGG, EGG, receipt)
            self.assertEqual(adb.state, 0)

    def module(self):
        self.assertIsNotNone(importlib.util.find_spec("androbolic.debloat"), "debloat CLI is missing")
        return importlib.import_module("androbolic.debloat")

    def test_inventory_leaves_vendor_ads_for_review_and_does_not_target_radio(self):
        adb = FakeAdb()
        candidates = {row["package"]: row["action"] for row in self.module().plan(adb)["candidates"]}
        self.assertEqual(candidates[EGG], "review_only")
        self.assertEqual(candidates[ADS], "review_only")
        self.assertEqual(candidates["com.oem.promo"], "review_only")
        self.assertNotIn("com.oem.radio.ads", candidates)
        self.assertEqual(adb.calls, [])

    def test_refuses_unconfirmed_vendor_package_and_nonowner_user(self):
        tool, adb = self.module(), FakeAdb()
        with tempfile.TemporaryDirectory() as work:
            receipt = Path(work) / "record.json"
            for package, consent in ((ADS, ADS), (EGG, "")):
                with self.assertRaises(CheckupError):
                    tool.disable(adb, package, consent, receipt)
            adb.user = "10"
            with self.assertRaises(CheckupError):
                tool.disable(adb, EGG, EGG, receipt)
            self.assertFalse(receipt.exists())
            self.assertEqual(adb.calls, [])

    def test_journal_exists_before_change_and_restore_preserves_default(self):
        tool, adb = self.module(), FakeAdb()
        with tempfile.TemporaryDirectory() as work:
            receipt = Path(work) / "record.json"
            def journal_already_written():
                record = json.loads(receipt.read_text(encoding="utf-8"))
                self.assertEqual(record["previous_state"], 0)
                self.assertNotIn(adb.serial, json.dumps(record))
            adb.after_disable = journal_already_written
            tool.disable(adb, EGG, EGG, receipt)
            self.assertEqual(adb.state, 3)
            tool.restore(adb, receipt)
            self.assertEqual(adb.state, 0)
            adb.state = 3
            with self.assertRaisesRegex(CheckupError, "already been used"):
                tool.restore(adb, receipt)
            self.assertEqual(adb.state, 3)
            self.assertEqual(len(adb.calls), 2)
            self.assertEqual(adb.calls[-1][1], "default-state")

    def test_failed_health_check_rolls_back_explicit_enabled_state(self):
        tool, adb = self.module(), FakeAdb()
        adb.state = 1
        adb.after_disable = lambda: setattr(adb, "home", "com.example.other/.Home")
        with tempfile.TemporaryDirectory() as work:
            receipt = Path(work) / "record.json"
            with self.assertRaisesRegex(CheckupError, "restored"):
                tool.disable(adb, EGG, EGG, receipt)
            self.assertEqual(adb.state, 1)
            self.assertEqual(adb.calls[-1][1], "enable")
            self.assertTrue(receipt.is_file())

    def test_blocks_current_launcher_and_wrong_device_restore(self):
        tool, adb = self.module(), FakeAdb()
        with tempfile.TemporaryDirectory() as work:
            receipt = Path(work) / "record.json"
            adb.home = EGG + "/.Home"
            with self.assertRaisesRegex(CheckupError, "launcher"):
                tool.disable(adb, EGG, EGG, receipt)
            self.assertEqual(adb.calls, [])
            adb.home = "com.example.launcher/.Home"
            tool.disable(adb, EGG, EGG, receipt)
            adb.serial = "another-device"
            with self.assertRaisesRegex(CheckupError, "different device"):
                tool.restore(adb, receipt)
            self.assertEqual(len(adb.calls), 1)

    def test_animation_tweak_restores_absent_setting_without_touching_other_keys(self):
        tool, adb = self.module(), FakeAdb()
        with tempfile.TemporaryDirectory() as work:
            receipt = Path(work) / "animation.json"
            tool.tune_animations(adb, "animations", receipt)
            self.assertEqual(adb.animation, "0.5")
            self.assertIsNone(json.loads(receipt.read_text(encoding="utf-8"))["previous_value"])
            tool.restore(adb, receipt)
            self.assertEqual(adb.animation, "null")
            self.assertEqual(adb.calls, [
                ("settings", "put", "global", "window_animation_scale", "0.5"),
                ("settings", "delete", "global", "window_animation_scale"),
            ])

    def test_animation_tweak_refuses_to_guess_or_restore_over_later_changes(self):
        tool, adb = self.module(), FakeAdb()
        with tempfile.TemporaryDirectory() as work:
            receipt = Path(work) / "animation.json"
            adb.animation = "unrecognised"
            with self.assertRaises(CheckupError):
                tool.tune_animations(adb, "animations", receipt)
            self.assertFalse(receipt.exists())
            adb.animation = "1.0"
            tool.tune_animations(adb, "animations", receipt)
            adb.animation = "1.5"
            with self.assertRaisesRegex(CheckupError, "changed outside"):
                tool.restore(adb, receipt)
            self.assertEqual(adb.animation, "1.5")
