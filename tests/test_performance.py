import importlib.util
import unittest

from androbolic.adb_tools import CheckupError, TransportError


class FixtureDevice:
    def __init__(self, outputs=None, api=34):
        self.api = api
        self.outputs = outputs or {}

    def shell(self, *args):
        if args not in self.outputs:
            raise CheckupError("Optional data unavailable")
        value = self.outputs[args]
        if isinstance(value, Exception):
            raise value
        return value


class PerformanceTests(unittest.TestCase):
    def diagnose(self, device, symptom=None):
        self.assertIsNotNone(importlib.util.find_spec("androbolic.performance"), "Diagnostic module is missing")
        from androbolic.performance import diagnose

        return diagnose(device.shell, device.api, symptom)

    def test_reads_recent_stalls_and_ignores_undefined_cpu_full(self):
        device = FixtureDevice({
            ("cat", "/proc/pressure/memory"): "some avg10=2.51 avg60=2.00 avg300=0.10 total=815\n"
                                               "full avg10=0.21 avg60=0.10 avg300=0.02 total=685",
            ("cat", "/proc/pressure/cpu"): "some avg10=0.00 total=500\nfull avg10=10.30 total=500",
            ("cat", "/proc/pressure/io"): "some avg10=0.03 total=500\nfull avg10=0.00 total=1",
            ("cat", "/proc/loadavg"): "1.25 0.94 0.50 1/289 456",
            ("cat", "/sys/devices/system/cpu/online"): "0-3,6-7",
        })
        report = self.diagnose(device, "app")
        evidence = report["evidence"]
        self.assertFalse(report["live_writes"])
        self.assertEqual(evidence["psi"]["memory"], {"some_avg10_percent": 2.51, "full_avg10_percent": 0.21})
        self.assertEqual(evidence["psi"]["cpu"], {"some_avg10_percent": 0.0})
        self.assertEqual(evidence["psi"]["io"]["some_avg10_percent"], 0.03)
        self.assertEqual(evidence["load_1min"], 1.25)
        self.assertEqual(evidence["online_cpus"], 6)
        self.assertEqual(set(report["symptoms"]), {"app"})
        statuses = {row["id"]: row["status"] for row in report["symptoms"]["app"]["signals"]}
        self.assertEqual(statuses["memory_pressure"], "observed")
        self.assertEqual(statuses["cpu_pressure"], "not_observed")

    def test_reports_unknown_and_sanitises_invalid_outputs(self):
        report = self.diagnose(FixtureDevice({
            ("cat", "/proc/pressure/memory"): "some avg10=104.00 private-fixture",
            ("cat", "/sys/devices/system/cpu/online"): "0-1,1-7",
            ("cat", "/proc/loadavg"): "0.61 private-fixture",
            ("cat", "/proc/meminfo"): "MemTotal: 1024 kB\nMemAvailable: 6000 kB",
            ("cat", "/proc/swaps"): "Filename Type Size Used Priority\nprivate-fixture",
        }, api=27))
        evidence = report["evidence"]
        self.assertIsNone(evidence["psi"]["memory"]["some_avg10_percent"])
        self.assertIsNone(evidence["online_cpus"])
        self.assertIsNone(evidence["load_1min"])
        self.assertIsNone(evidence["memory"]["available_kib"])
        self.assertIsNone(evidence["swap"])
        self.assertIsNone(evidence["thermal_status"])
        self.assertNotIn("private-fixture", repr(report))
        self.assertEqual(report["symptoms"]["memory"]["signals"][0]["status"], "unknown")
        self.assertIn("next_check", report["symptoms"]["streaming"])

    def test_reports_swap_capacity_and_usage_separately_from_zram_configuration(self):
        report = self.diagnose(FixtureDevice({
            ("cat", "/proc/swaps"): "Filename Type Size Used Priority\n"
                                    "/dev/block/zram0 partition 200 0 32767\n"
                                    "/data/private-fixture file 800 62 -2",
            ("cat", "/sys/block/zram0/disksize"): "204800",
        }))
        self.assertEqual(report["evidence"]["swap"], {
            "total_kib": 1000, "used_kib": 62, "zram_active": True, "zram_used_kib": 0,
        })
        self.assertEqual(report["evidence"]["zram0_disksize_bytes"], 204800)
        self.assertNotIn("private-fixture", repr(report))

    def test_measures_data_space_and_reported_thermal_status(self):
        report = self.diagnose(FixtureDevice({
            ("df", "-k", "/data"): "/dev/private-fixture 1000 910 90 91% /data",
            ("dumpsys", "thermalservice"): "IsStatusOverride: false\nThermal Status: 2\nHAL Ready: true",
        }))
        self.assertEqual(report["evidence"]["storage"]["free_percent"], 9.0)
        self.assertEqual(report["evidence"]["thermal_status"], 2)
        self.assertEqual(report["symptoms"]["heat"]["signals"][0]["status"], "observed")
        self.assertNotIn("private-fixture", repr(report))

    def test_overridden_or_unready_thermal_service_is_unknown(self):
        for overridden, ready in (("true", "true"), ("false", "false")):
            with self.subTest(overridden=overridden, ready=ready):
                report = self.diagnose(FixtureDevice({
                    ("dumpsys", "thermalservice"):
                    f"IsStatusOverride: {overridden}\nThermal Status: 1\nHAL Ready: {ready}",
                }))
                self.assertIsNone(report["evidence"]["thermal_status"])

    def test_transport_loss_aborts_partial_report(self):
        device = FixtureDevice({
            ("cat", "/proc/pressure/memory"): "some avg10=0.00 total=0",
            ("cat", "/proc/swaps"): TransportError("Selected transport lost"),
        })
        with self.assertRaises(TransportError):
            self.diagnose(device)


def kernel_batch(*records, cpu_status="observed", zram_status="observed"):
    fields = ["ANDROBOLIC-KERNEL-1"]
    for fields_in_record in records:
        fields.extend(fields_in_record)
        if fields_in_record[0].startswith("zram") and len(fields_in_record) == 3:
            fields.extend(("", "", ""))
    return "\0".join([*fields, "END", cpu_status, zram_status, ""])


class KernelProfileTests(unittest.TestCase):
    def profile(self, batch, **outputs):
        from androbolic.performance import kernel_profile

        reads = {
            ("uname", "-r"): outputs.get("release", "5.10.210-android12-9"),
            ("cat", "/proc/swaps"): outputs.get("swaps", "Filename Type Size Used Priority"),
        }

        def shell(*args):
            if len(args) == 3 and args[:2] == ("sh", "-c"):
                if isinstance(batch, Exception):
                    raise batch
                return batch
            return reads[args]

        return kernel_profile(shell)

    def test_reads_ordered_policies_and_zram_counters_in_reported_units(self):
        report = self.profile(kernel_batch(
            ("policy10", "vendor-cpufreq", "schedutil", "powersave schedutil", "300000", "2000000"),
            ("policy2", "cpufreq-dt", "ondemand", "ondemand performance", "200000", "1200000"),
            ("zram0", "2097152", "600000 260000 285000 0 295000 5 0 0 0"),
        ), swaps="Filename Type Size Used Priority\n/dev/block/zram0 partition 2000 615 32767")

        self.assertEqual(report["kernel_release"], "5.10.210-android12-9")
        self.assertFalse(report["live_writes"])
        self.assertEqual([row["id"] for row in report["cpufreq"]["policies"]], ["policy2", "policy10"])
        self.assertEqual(report["cpufreq"]["policies"][1], {
            "id": "policy10", "driver": "vendor-cpufreq", "governor": "schedutil",
            "available_governors": ["powersave", "schedutil"], "min_khz": 300000, "max_khz": 2000000,
        })
        self.assertIs(report["zram"]["swap_active"], True)
        self.assertEqual(report["zram"]["swap_used_kib"], 615)
        self.assertEqual(report["zram"]["devices"], [{
            "id": "zram0", "disksize_bytes": 2097152, "orig_data_size_bytes": 600000,
            "compr_data_size_bytes": 260000, "mem_used_total_bytes": 285000,
        }])

    def test_keeps_malformed_fields_unknown_without_echoing_them(self):
        report = self.profile(kernel_batch(
            ("policy0", "private fixture", "", "speedy speedy", "1500", "500"),
            ("zram0", "18446744073709551616", "4 3 invalid 1"),
        ), release="5.10.0 private fixture", swaps="unreadable")

        self.assertNotIn("fixture", repr(report))
        self.assertIsNone(report["kernel_release"])
        self.assertIsNone(report["zram"]["swap_active"])
        for field in ("driver", "governor", "available_governors", "min_khz", "max_khz"):
            self.assertIsNone(report["cpufreq"]["policies"][0][field])
        for field in ("disksize_bytes", "orig_data_size_bytes", "compr_data_size_bytes", "mem_used_total_bytes"):
            self.assertIsNone(report["zram"]["devices"][0][field])

    def test_reads_legacy_zram_counters_only_when_mm_stat_is_unavailable(self):
        report = self.profile(kernel_batch(
            ("zram0", "2097152", "", "600000", "260000", "285000"),
            ("zram1", "2097152", "4 3 invalid 1", "600000", "260000", "285000"),
            ("zram2", "2097152", "", "600000", "", "285000"),
        ))

        self.assertEqual(report["zram"]["status"], "observed")
        counters = ("orig_data_size_bytes", "compr_data_size_bytes", "mem_used_total_bytes")
        devices = report["zram"]["devices"]
        self.assertEqual(tuple(devices[0][field] for field in counters), (600000, 260000, 285000))
        self.assertEqual(tuple(devices[1][field] for field in counters), (None, None, None))
        self.assertEqual(tuple(devices[2][field] for field in counters), (None, None, None))

    def test_cpu0_fallback_keeps_cpu_policy_coverage_limited(self):
        cpu0 = ("cpu0", "cpufreq-dt", "ondemand", "ondemand performance", "200000", "1200000")
        legacy = self.profile(kernel_batch(cpu0, cpu_status="limited"))

        self.assertEqual(legacy["cpufreq"]["status"], "limited")
        self.assertEqual([row["id"] for row in legacy["cpufreq"]["policies"]], ["cpu0"])
        self.assertEqual(legacy["cpufreq"]["policies"][0]["min_khz"], 200000)
        self.assertEqual(self.profile(kernel_batch(cpu0))["cpufreq"]["status"], "incomplete")

    def test_rejects_truncated_batch_and_distinguishes_unavailable_or_limited_directory(self):
        batch = kernel_batch(("zram0", "0", "0 0 0"), cpu_status="unavailable", zram_status="limited")
        report = self.profile(batch)
        self.assertEqual(report["cpufreq"], {"status": "unavailable", "policies": []})
        self.assertEqual(report["zram"]["status"], "limited")
        self.assertIs(report["zram"]["swap_active"], False)
        self.assertEqual(report["zram"]["devices"][0]["disksize_bytes"], 0)
        truncated = self.profile(batch[:-2])
        self.assertEqual(truncated["cpufreq"], {"status": "incomplete", "policies": []})
        self.assertEqual(truncated["zram"]["status"], "incomplete")
        self.assertEqual(truncated["zram"]["devices"], [])
        unavailable = self.profile(CheckupError("Optional data unavailable"))
        self.assertEqual(unavailable["cpufreq"], {"status": "unavailable", "policies": []})
        self.assertEqual(unavailable["zram"]["status"], "unavailable")

    def test_propagates_loss_of_pinned_transport(self):
        with self.assertRaises(TransportError):
            self.profile(TransportError("Selected transport lost"))
