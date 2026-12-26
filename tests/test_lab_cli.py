import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]


class LabCliTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.check_output([sys.executable, "-B", "start.py", *args], cwd=ROOT, text=True)

    def test_version_uses_the_canonical_version_file(self):
        version = (ROOT / "VERSION").read_text(encoding="ascii").strip()
        # A candidate follows the same positive ordinal convention as the earlier prereleases.
        pattern = r"^[0-9]+\.[0-9]+\.[0-9]+(?:-(?:alpha|beta|rc)\.[1-9][0-9]*)?$"
        self.assertRegex(version, pattern)
        for invalid in ("0.1.0-rc", "0.1.0-rc.0", "0.1.0-rc.01", "0.1.0-preview.1"):
            self.assertNotRegex(invalid, pattern)
        self.assertEqual(self.run_cli("--version").strip(), f"Androbolic {version}")

    def test_resource_paths_survive_the_package_layout(self):
        from androbolic import batch, features, quarantine_provision

        self.assertEqual(batch.MATRIX, ROOT / "androbolic" / "android-batches.json")
        self.assertEqual(features.CATALOG, ROOT / "androbolic" / "features.json")
        self.assertEqual(quarantine_provision._SOURCE, ROOT / "native" / "android_quarantine.c")
        self.assertTrue(quarantine_provision._SOURCE.is_file())

    def test_root_entry_points_work_from_another_directory(self):
        probes = (
            ("start.py", "--version"),
            ("batch.py", "plan", "--api-level", "37"),
            ("checkup.py", "--help"),
            ("debloat.py", "simulate", "--launcher-failure"),
            ("features.py", "catalog"),
        )
        with TemporaryDirectory() as work:
            for script, *args in probes:
                with self.subTest(script=script):
                    output = subprocess.check_output(
                        [sys.executable, "-B", str(ROOT / script), *args], cwd=work, text=True,
                    )
                    self.assertTrue(output.strip())

    def test_full_simulated_workflow_has_ordered_recovery_and_quarantine(self):
        result = json.loads(self.run_cli("lab"))
        self.assertTrue(result["synthetic"])
        self.assertFalse(result["device_writes"])
        expected = ["oem-disable:com.example.promotions", "vendor-ads:recommendations", "private-dns",
                    "art:org.example.reader", "freezer", "swappiness", "io-scheduler:sda"]
        self.assertEqual(result["planned"], expected)
        self.assertEqual(result["apply_order"], expected)
        self.assertEqual(result["rollback_order"], expected[::-1])
        self.assertEqual(result["rollback"], "restored")
        self.assertEqual(result["quarantine"]["rollback_status"], "restored")
        self.assertTrue(result["original_state_matches"])

    def test_simulated_interruption_keeps_receipt_until_confirmed(self):
        result = json.loads(self.run_cli("lab", "--scenario", "disconnect"))
        self.assertEqual(result["apply"], "pending")
        self.assertEqual(result["recovery_before_confirmation"], "pending")
        self.assertEqual(result["rollback"], "restored")
        self.assertTrue(result["original_state_matches"])

    def test_confirmed_preflight_rejection_recovers_earlier_steps(self):
        result = json.loads(self.run_cli("lab", "--scenario", "reject"))
        self.assertEqual(result["apply"], "restored")
        self.assertNotIn("freezer", result["apply_order"])
        self.assertEqual(result["rollback_order"], result["apply_order"][::-1])
        self.assertTrue(result["original_state_matches"])
