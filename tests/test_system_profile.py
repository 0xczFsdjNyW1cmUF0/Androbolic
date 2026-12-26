"""Read bounded Android signals, preserve uncertainty and separate conditions from benefit."""
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from androbolic import trial
from androbolic.adb_tools import CheckupError
from test_cleanup import Android, cli, PACKAGE


BATTERY = """Current Battery Service state:
  AC powered: false
  USB powered: false
  Wireless powered: false
  Dock powered: false
  present: true
  level: 76
  scale: 100
  temperature: 318
  technology: private"""

SWAP = """Filename Type Size Used Priority
/dev/block/zram0 partition 200000 40000 -2
/private/file file 100000 12000 -3"""


class SystemFixture:
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.device = Android()
        self.thermal = 0
        self.battery = BATTERY
        self.io = "2.40"
        self.swap = SWAP
        self.choice = self.command("discover", "--wait", "0")["devices"][0]["id"]

    def shell(self, *cmd):
        tables = {("dumpsys", "battery"): self.battery,
                  ("dumpsys", "thermalservice"): "HAL Ready: true\nIsStatusOverride: false\nThermal Status: "
                  + str(self.thermal),
                  ("cat", "/proc/swaps"): self.swap, ("cat", "/proc/pressure/io"): "some avg10=" + self.io,
                  ("cat", "/proc/meminfo"): "MemTotal: 1048576 kB\nMemAvailable: 100000 kB"}
        return tables.get(cmd)

    def adb(self, *cmd, **kwargs):
        if len(cmd) >= 3 and cmd[2] == "shell":
            result = self.shell(*cmd[3:])
            if result is not None:
                return result
            if cmd[-1].startswith("/proc/pressure/"):
                return "some avg10=0.00"
        return self.device.adb(*cmd, **kwargs)

    def command(self, *args):
        return cli(self.adb, self.folder, *args)

    def record(self, phase, speed, *flags):
        out = self.folder / (phase + ".trial.json")
        base = ("--scenario", "Page", "--conditions", "quiet", "--min-gain-ms", 100, "--timing-error-ms", 5)
        reference = base if phase == "before" else ("--baseline", self.folder / "before.trial.json", "--same-conditions")
        self.command("trial-record", self.choice, phase, "app-start", out, *reference,
                     "--check-function", "home=works", "--samples-ms", *([speed]*5), *flags)
        return out

    def change(self, before):
        args = (self.choice, PACKAGE, "--trial", before)
        plan = self.command("cleanup-plan", *args)
        return self.command("cleanup", *args, "--confirm", plan["plan_id"])["receipt"]


class SystemTests(SystemFixture, unittest.TestCase):
    def test_observations_inherit_and_feed_history_but_never_prove_efficiency(self):
        before = self.record("before", 800, "--system")
        receipt = self.change(before)
        self.battery = BATTERY.replace("76", "75").replace("318", "325")
        self.swap = SWAP.replace("40000", "10000")
        self.io = "0.00"
        after = self.record("after", 580)
        self.command("rollback", self.choice, receipt)
        restored = self.record("restored", 800)
        summary = self.command("trial-report", before, after, "--restored", restored)
        self.assertIn("resource_snapshots", summary)
        system = summary["system"]
        current = system["snapshots"]["before"]
        self.assertEqual(current["battery_temperature_deci_c"], 318)
        self.assertEqual(current["battery_percent"], 76)
        self.assertFalse(current["external_power"])
        self.assertEqual(current["zram_used_kib"], 40000)
        self.assertEqual(current["swap_used_kib"], 52000)
        self.assertEqual(current["io_some_avg10_percent"], 2.4)
        self.assertEqual(system["after_minus_reference"]["battery_temperature_deci_c"], 7)
        self.assertEqual(system["after_minus_reference"]["swap_used_kib"], -30000)
        self.assertFalse(system["energy_saving_measured"])
        self.assertFalse(summary["criterion"]["issues"])
        self.assertNotIn("private", json.dumps(summary))
        self.assertEqual(self.command("trial-history", self.folder)["timeline"][0]["system"], system)
        self.assertEqual(self.device.writes, ["disable-user", "default-state"])

    def test_power_transition_or_thermal_intervention_blocks_speed_recommendation(self):
        before = self.record("before", 800, "--system")
        receipt = self.change(before)
        self.thermal = 2
        self.battery = BATTERY.replace("USB powered: false", "USB powered: true")
        after = self.record("after", 500)
        self.assertEqual(self.command("trial-report", before, after)["next_step"], "offer_rollback")
        self.command("rollback", self.choice, receipt)
        restored = self.record("restored", 800)
        result = self.command("trial-report", before, after, "--restored", restored)
        self.assertEqual(result["timing"]["result"], "faster")
        self.assertCountEqual(result["criterion"]["issues"], ["thermal_mitigation", "power_changed"])
        self.assertFalse(result["system"]["conditions_comparable"])
        self.assertEqual(result["optimization_review"], "benefit_not_established")
        self.assertIsNone(self.command("trial-history", self.folder)["preferred_variant"])

    def test_no_injection_or_additions_after_baseline(self):
        plain = self.record("before", 800, "--resources")
        self.assertNotIn("system_snapshot", trial.load_record(plain))
        self.change(plain)
        with self.assertRaises(SystemExit) as exc, contextlib.redirect_stderr(io.StringIO()):
            self.record("after", 600, "--system")
        self.assertEqual(exc.exception.code, 1)
        self.assertFalse((self.folder / "after.trial.json").exists())

    def test_invalid_or_partial_records_stay_local(self):
        base = trial.load_record(self.record("before", 800, "--system"))
        for key, value in (("unexpected", "private"), ("thermal_status", True), ("external_power", 0),
                           ("battery_temperature_deci_c", -999), ("battery_percent", 101),
                           ("io_some_avg10_percent", float("nan")), ("zram_used_kib", 90000)):
            record = dict(base, system_snapshot={**base["system_snapshot"], key: value})
            with self.assertRaises(CheckupError, msg=key):
                trial.validate(record, "before")
        for key in ("resource_snapshot", "system_snapshot"):
            record = dict(base)
            if key == "system_snapshot":
                record[key] = None
            else:
                del record[key]
            with self.assertRaises(CheckupError):
                trial.validate(record, "before")

    def test_missing_ambiguous_simulated_and_malformed_signals_are_unknown(self):
        from androbolic import system_profile as system

        def denied(*cmd):
            raise CheckupError("not allowed")

        self.assertTrue(all(v is None for v in system.snapshot(denied, 29).values()))
        with self.assertRaises(OSError):
            system.snapshot(lambda *args: (_ for _ in ()).throw(OSError("lost")), 28)
        for battery in (BATTERY + "\n  level: 32", BATTERY.replace("true", "false"),
                        BATTERY + "\n  (UPDATES STOPPED -- use 'reset' to restart)",
                        BATTERY.replace("100", "3"), BATTERY.replace("level: 76", "level: -2")):
            self.battery = battery
            self.assertIsNone(system.snapshot(self.shell, 28)["battery_percent"])
        self.battery = BATTERY.replace("USB powered: false", "USB powered: unknown")
        self.assertIsNone(system.snapshot(self.shell, 28)["external_power"])
        self.battery = BATTERY.replace("  Dock powered: false\n", "")
        self.assertFalse(system.snapshot(self.shell, 28)["external_power"])
        self.assertIsNone(system.snapshot(self.shell, 28)["thermal_status"])
        self.assertEqual(system.snapshot(self.shell, 32)["battery_percent"], 76)
        self.swap = SWAP + "\n/dev/block/zram0 partition 200000 40000 -2"
        self.assertIsNone(system.snapshot(self.shell, 32)["swap_used_kib"])
        self.io = "105.00"
        self.assertIsNone(system.snapshot(self.shell, 32)["io_some_avg10_percent"])
