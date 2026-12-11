import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from androbolic.adb_tools import CheckupError, TransportError
from test_cleanup import Android, cli


class TuningAndroid(Android):
    def __init__(self):
        super().__init__()
        self.scale = "1.0"
        self.other_scales = {"transition_animation_scale": "1.25", "animator_duration_scale": "1.5"}
        self.window_scale_override = None
        self.animations_disabled = False

    def adb(self, *args, transport_id=None, executable=None):
        command = args[3:]
        if command == ("settings", "get", "global", "window_animation_scale"):
            return self.scale
        if command[:3] == ("settings", "get", "global") and command[-1] in self.other_scales:
            return self.other_scales[command[-1]]
        if command == ("dumpsys", "window", "-a", "windows"):
            scale = self.window_scale_override or self.scale
            disabled = str(self.animations_disabled).lower()
            return (f"Animation settings: disabled={disabled} window={scale} "
                    f"transition={self.other_scales['transition_animation_scale']} "
                    f"animator={self.other_scales['animator_duration_scale']}")
        if command == ("dumpsys", "thermalservice"):
            raise CheckupError("Optional thermal data unavailable.")
        if command[:2] == ("sh", "-c") and command[3] == "androbolic-animation":
            _, _, script, _, serial, _, build, setting, previous, value = command
            assert serial == self.serial and build == self.build
            assert "am get-current-user" in script
            current = self.scale if setting == "window_animation_scale" else self.other_scales[setting]
            if current != previous:
                return "androbolic_precondition_failed"
            if setting == "window_animation_scale":
                self.scale = value
            else:
                self.other_scales[setting] = value
            self.writes.append(value)
            if self.disconnect:
                raise TransportError("Connection lost after change")
            return ""
        return super().adb(*args, transport_id=transport_id, executable=executable)


class SystemTuningTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.android = TuningAndroid()
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]

    def command(self, *args):
        return cli(self.android.adb, self.folder, *args)

    def apply(self, plan):
        return self.command("tune", self.choice, "window-animation", "--confirm", plan["plan_id"])

    def plan(self):
        return self.command("tune-plan", self.choice, "window-animation")

    def test_round_trip_with_explicit_values(self):
        for original in ("1.0", "1.25"):
            with self.subTest(original=original):
                self.android.scale = original
                plan = self.plan()
                change = self.apply(plan)
                self.assertEqual(self.android.scale, "0.5")
                self.assertFalse(change["speedup_measured"])
                self.assertEqual(self.command("cleanup-plan", self.choice)["active_receipt"], change["receipt"])
                archived = self.command("rollback", self.choice, change["receipt"])
                self.assertEqual(archived["home_check"], "matches")
                self.assertEqual(self.android.scale, original)
                self.assertEqual(self.android.writes[-2:], ["0.5", original])

    def test_changed_setting_invalidates_approval(self):
        plan = self.plan()
        self.android.scale = "2.0"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.apply(plan)
        self.assertEqual(self.android.writes, [])

    def test_interrupted_write_needs_confirmation_and_survives_reconnect(self):
        plan = self.plan()
        self.android.disconnect = True
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.apply(plan)
        self.android.disconnect = False
        self.android.transport = "15"
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]
        row = self.command("cleanup-plan", self.choice)
        self.assertEqual(row["outcome"], "unverified")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.command("rollback", self.choice, row["active_receipt"])
        self.command("rollback", self.choice, row["active_receipt"], "--confirm-uncertain")
        self.assertEqual(self.android.scale, "1.0")

    def test_unset_value_is_rejected_before_tuning(self):
        self.android.scale = "null"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.plan()
        self.assertEqual(self.android.writes, [])

    def test_requires_window_manager_to_confirm_original_scale(self):
        self.android.window_scale_override = "2.0"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.plan()
        self.assertEqual(self.android.writes, [])

    def test_power_saving_does_not_prevent_verified_rollback(self):
        change = self.apply(self.plan())
        self.android.animations_disabled = True
        restored = self.command("rollback", self.choice, change["receipt"])
        self.assertEqual(restored["restored_state"], "1.0")
        self.assertNotIn("active_receipt", self.command("cleanup-plan", self.choice))

    def test_owner_can_archive_external_change_without_overwriting_it(self):
        change = self.apply(self.plan())
        self.android.scale = "2.0"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.command("rollback", self.choice, change["receipt"])
        archived = self.command("archive-receipt", self.choice, change["receipt"], "--confirm-reviewed")
        self.assertEqual(archived["reason"], "setting_changed")
        self.assertEqual(self.android.scale, "2.0")
        self.assertEqual(self.android.writes, ["0.5"])

    def test_trial_measurement_is_bound_to_the_system_setting_change(self):
        baseline = self.folder / "before.json"
        after = self.folder / "after.json"
        self.command("trial-record", self.choice, "before", "home", baseline, "--scenario", "Open Home",
                     "--samples-ms", 800, 810, 820, 830, 840)
        plan = self.command("tune-plan", self.choice, "window-animation", "--trial", baseline)
        change = self.command("tune", self.choice, "window-animation", "--trial", baseline,
                              "--confirm", plan["plan_id"])
        self.command("trial-record", self.choice, "after", "home", after, "--baseline", baseline,
                     "--samples-ms", 500, 510, 520, 530, 540)
        result = self.command("trial-report", baseline, after)
        self.assertEqual(result["timing"]["change_ms"], -300)
        self.command("rollback", self.choice, change["receipt"])

    def test_performance_cli_does_not_depend_on_cleanup_device_identity(self):
        self.android.serial = "unknown"
        result = self.command("performance", self.choice, "--symptom", "memory")
        self.assertEqual(result["api_level"], 32)
        self.assertFalse(result["live_writes"])
        self.assertEqual(self.android.writes, [])

    def test_animation_actions_change_only_the_selected_setting(self):
        for action, setting in (("transition-animation", "transition_animation_scale"),
                                ("animator-duration", "animator_duration_scale")):
            original = self.android.other_scales.copy()
            plan = self.command("tune-plan", self.choice, action)
            self.assertEqual(plan["setting"], setting)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.apply(plan)
            self.assertEqual(self.android.other_scales, original)
            change = self.command("tune", self.choice, action, "--confirm", plan["plan_id"])
            self.assertEqual(self.android.other_scales, {**original, setting: "0.5"})
            self.assertEqual(self.android.scale, "1.0")
            self.command("rollback", self.choice, change["receipt"])
            self.assertEqual(self.android.other_scales, original)
