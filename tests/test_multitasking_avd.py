"""Acceptance checks use only a disposable guest. No real device or ADB subprocess in these tests."""
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / ".github"), *sys.path]):
    import pressure_trial as lab
    import rc_avd as rc
    import multitasking_trial as mixed
    import return_trial as rt


def phase(available=175, cpu=79):
    return {"available_mib": [available] * 5, "cpu_percent": cpu}


class CombinedTests(unittest.TestCase):
    def test_incomplete_or_contradictory_evidence_cannot_confirm_mixed_load(self):
        off = phase(612, 0)
        good = [phase(), off, phase()]
        self.assertTrue(lab.pressure_verified([good, good], 1000))
        for bad in ([], [[phase(), phase(612, 12), phase()]], [[phase(), off, phase(250)]],
                    [[phase(), off, phase(177, float("nan"))]], [[phase(0), off, phase()]],
                    [[phase(), dict(off, available_mib=[612]*4), phase()]],
                    [[phase(), off, phase(175, True)]], [[phase(), phase(275, 0), phase()]]):
            with self.subTest(bad=bad):
                self.assertFalse(lab.pressure_verified(bad, 1000))

    def test_active_memory_mode_needs_the_expected_heartbeat(self):
        guest = object.__new__(lab.Trial)
        guest.guard = lambda: None
        guest.mb = 500
        pids = iter([None, "42"])
        guest.pid = lambda pkg: next(pids)
        calls = []

        def read(*args):
            calls.append(args)
            return "OK" if args[0] == "am" else guest.token + " 42 500 1000 500"

        guest.read = read
        with patch.object(lab.time, "sleep"), self.assertRaises(ValueError):
            guest.start_worker(stream=True)
        self.assertEqual(calls[0][-3:], ("--ez", "stream", "true"))
        with self.assertRaises(ValueError):
            guest.start_worker(cpu=False, stream=True)

    def test_rounds_require_all_workers_to_continue_during_a_phase(self):
        token = "b" * 32
        with self.assertRaises(ValueError):
            lab.cpu_percent((1000, 500, 9, 2, 2, 2), (3000, 1500, 9, 3, 3, 3))
        a = lab.pulse(token + " 42 500 1000 500 stream 9 2 2 2", token, "42", 500, stream=True)
        for suffix in ("", " stream 0", " stream -1", " stream 1 4", " stream 1 1 0 1", " stale"):
            with self.assertRaises(ValueError):
                lab.pulse(token + " 42 500 1000 500" + suffix, token, "42", 500, stream=True)
        for stale in ((3100, 900), (3100, 900, 2), (3100, 900, 12, 4, 4, 2), (3100, 900, 12, 4, 1, 4)):
            with self.assertRaises(ValueError):
                lab.cpu_percent(a, stale)
        self.assertEqual(lab.cpu_percent(a, (3000, 1500, 12, 4, 3, 8)), 50)

    def test_pilot_calibrates_memory_before_timing_then_stops_it(self):
        for api, total, cap, free, samples in ((25, 1000, 500, 717, [170, 182, 180]),
                                                (34, 3072, 1024, 1480, [431, 416, 460]),
                                                (34, 2475, 825, 1480, [431, 416, 460])):
            events = []
            available = iter([free, *samples, free])
            guest = SimpleNamespace(api=api, total=total, available=lambda: next(available),
                                    heartbeat=lambda: None,
                                    start_worker=lambda **kw: events.append((guest.mb, kw)))
            with patch.object(rc, "stop_worker", lambda _: events.append("stop")), patch.object(rc.time, "sleep"), (
                redirect_stdout(io.StringIO())
            ):
                amount = rc.calibrate(guest, mixed=True)
            self.assertEqual(amount, cap)
            self.assertEqual(events, [(cap, {"stream": True}), "stop"])
            guest.available = lambda: cap + 50
            with patch.object(rc.time, "sleep"), self.assertRaises(ValueError):
                rc.require_headroom(guest, mixed=True)
            guest.available = lambda: 90
            with self.assertRaises(ValueError):
                rc.calibrate(guest, mixed=True)
        guest = SimpleNamespace(api=25, total=1000, available=lambda: 720,
                                start_worker=lambda **kw: (_ for _ in ()).throw(RuntimeError("lost reply")))
        with patch.object(rc, "stop_worker") as stop, self.assertRaises(RuntimeError):
            rc.calibrate(guest, mixed=True)
        stop.assert_called_once_with(guest)

    def test_android14_pilot_checks_drift_during_the_protected_scan_before_locking(self):
        # The first six seconds of the 716 MiB pilot showed 441–444 MiB available.
        # By the protected scan it was 510–547 MiB, outside the scanner's threshold.
        readings = iter([995, 441, 441, 444, 547, 510, 512, 1250,
                         350, 348, 361, 365, 368, 369, 1265])
        events = []
        guest = SimpleNamespace(api=34, total=2475, available=lambda: next(readings), heartbeat=lambda: None,
                                start_worker=lambda **kw: events.append(("start", guest.mb, kw)))
        with patch.object(rc, "stop_worker", lambda _: events.append("stop")), patch.object(rc.time, "sleep"), (
            redirect_stdout(io.StringIO())
        ):
            size = rc.calibrate(guest, mixed=True, check_loaded=lambda: events.append("protected"))
        self.assertEqual(size, 825)
        self.assertEqual(events, [("start", 716, {"stream": True}), "protected", "stop",
                                  ("start", 825, {"stream": True}), "protected", "stop"])
        guest.available = lambda: 1240
        with patch.object(rc, "stop_worker") as stop, patch.object(rc.time, "sleep"), self.assertRaises(RuntimeError):
            rc.calibrate(guest, mixed=True, check_loaded=lambda: (_ for _ in ()).throw(RuntimeError("lost scan")))
        stop.assert_called_once_with(guest)

    def test_api34_leaves_replay_room_with_the_two_resident_apps(self):
        # The previous pilot selected 940 MiB. Two tasks stayed resident and
        # only 1118 MiB was available, below 940 + the 247 MiB reserve.
        readings = iter([989, 455, 460, 456, 576, 578, 558, 1220,
                         413, 404, 400, 359, 361, 362, 1263])
        attempts = []
        guest = SimpleNamespace(api=34, total=2475, available=lambda: next(readings), heartbeat=lambda: None,
                                start_worker=lambda **kw: attempts.append(guest.mb))
        with patch.object(rc, "stop_worker"), patch.object(rc.time, "sleep"), redirect_stdout(io.StringIO()):
            guest.mb = rc.calibrate(guest, mixed=True, check_loaded=lambda: None)
            guest.available = lambda: 1118
            rc.require_headroom(guest, mixed=True)
            self.assertEqual(attempts, [710, 825])
            self.assertEqual(guest.mb, 825)
            guest.available = lambda: 1071
            with self.assertRaisesRegex(ValueError, "insufficient headroom"):
                rc.require_headroom(guest, mixed=True)
            self.assertEqual(guest.mb, 825)

    def test_pilot_can_fall_back_to_a_smaller_verified_size_after_an_unsafe_larger_one(self):
        data = iter([527, 310, 313, 311, 368, 371, 369, 1400,
                     310, 313, 311, 368, 371, 369, 1400,
                     516, 519, 517, 212, 215, 213, 1400])
        attempts = []
        guest = SimpleNamespace(api=34, total=2475, available=lambda: next(data), heartbeat=lambda: None,
                                start_worker=lambda **kw: attempts.append(guest.mb))
        with patch.object(rc, "stop_worker"), patch.object(rc.time, "sleep"), redirect_stdout(io.StringIO()):
            chosen = rc.calibrate(guest, mixed=True, check_loaded=lambda: None)
        self.assertEqual(attempts, [248, 271, 294])
        self.assertEqual(chosen, 248)

    def test_mixed_pilot_never_increases_after_an_unsafe_early_low(self):
        # Even when memory recovers by the protected scan, an earlier 8% dip
        # makes this allocation ineligible and can only reduce the next one.
        data = iter([995, 205, 441, 444, 547, 510, 512, 1250,
                     440, 441, 447, 567, 569, 571, 1250,
                     315, 322, 310, 357, 356, 350, 1250])
        attempts = []
        guest = SimpleNamespace(api=34, total=2475, available=lambda: next(data), heartbeat=lambda: None,
                                start_worker=lambda **kw: attempts.append(guest.mb))
        with patch.object(rc, "stop_worker"), patch.object(rc.time, "sleep"), redirect_stdout(io.StringIO()):
            rc.calibrate(guest, mixed=True, check_loaded=lambda: None)
        self.assertLess(attempts[1], attempts[0])
        self.assertTrue(all(size < attempts[0] for size in attempts[1:]), attempts)

    def test_pilot_cannot_reuse_a_previously_valid_size_after_a_later_dip(self):
        data = iter([995, 441, 441, 444, 547, 510, 512, 1250,
                     237, 244, 250, 290, 300, 310, 1250,
                     210, 299, 320, 420, 491, 465, 1250])
        attempts = []
        guest = SimpleNamespace(api=34, total=2475, available=lambda: next(data), heartbeat=lambda: None,
                                start_worker=lambda **kw: attempts.append(guest.mb))
        with patch.object(rc, "stop_worker") as stop, patch.object(rc.time, "sleep"), redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, "no verified memory load"):
                rc.calibrate(guest, mixed=True, check_loaded=lambda: None)
        self.assertEqual(attempts, [716, 825, 716])
        self.assertEqual(stop.call_count, 3)

    def test_first_draw_only_on_same_task_window_with_fresh_unambiguous_data(self):
        def dump(v, extra="", modern=True):
            fields = "Flags,FrameTimelineVsyncId,IntendedVsync,Vsync" if modern else "Flags,IntendedVsync,Vsync"
            row = "0,450," if modern else "0,"
            return ("** Graphics info for pid 42 [com.android.settings] **\nProfile data in ms:\n"
                    "\tcom.android.settings/.Settings/android.view.ViewRootImpl@ab (visibility=0)\n"
                    "---PROFILEDATA---\n" + fields + ",DrawStart,FrameCompleted,\n"
                    + row + f"{v},{v+1000},{v+2000},{v+17500000},\n" + extra + "---PROFILEDATA---\n")

        def compare(before, after):
            return mixed.first_draw(before, after, "com.android.settings", ".Settings", "42")

        for modern in (False, True):
            first = dump(1000000000, modern=modern).replace("visibility=0", "visibility=8")
            extra = ("0,451," if modern else "0,") + "1100000000,1100000200,1100000400,1124000000,\n"
            valid = dump(1000000000, extra, modern)
            self.assertEqual(compare(first, valid), 24.0)
            self.assertIsNone(compare(first.replace("visibility=8", "visibility=0"), valid))
            for bad in (first, None, "Permission Denial\n" + valid, valid.replace("pid 42", "pid 7"),
                        valid.replace("/.Settings", "/.Other"), valid + valid, valid.replace("@ab", "@ae"),
                        valid.replace("FrameCompleted", "GpuCompleted"), valid.replace("1124000000", "100"),
                        valid.replace("1124000000", "9223372036854775807"), valid.replace(extra, extra + extra),
                        valid.replace(extra, "1" + extra[1:]), valid.replace("visibility=0", "visibility=8"),
                        valid.replace("1000000000", "1020000000"), "DUMP TIMEOUT\n" + valid):
                with self.subTest(bad=str(bad)[:40]):
                    self.assertIsNone(compare(first, bad))

    def test_refuse_arbitrary_canary_and_unselected_transport(self):
        host = SimpleNamespace(SERIAL="emulator-5554")
        host.invoke = lambda *a: SimpleNamespace(stdout="List of devices attached\nemulator-5554 device transport_id:5")
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "MULTITASK_TRIAL": "yes",
                                     "CANDIDATE_TRIAL": "no", "RC_TRIAL": "no"}):
            self.assertEqual(mixed.runner_transport(host, 25), "5")
            self.assertEqual(mixed.runner_transport(host, 34), "5")
            with self.assertRaises(ValueError):
                mixed.runner_transport(host, 28)
            for key, value in (("GITHUB_ACTIONS", ""), ("MULTITASK_TRIAL", "no"), ("RC_TRIAL", "yes"),
                               ("CANDIDATE_TRIAL", "yes")):
                with patch.dict(os.environ, {key: value}), self.assertRaises(ValueError):
                    mixed.runner_transport(host, 25)
            host.SERIAL = "emulator-5556"
            with self.assertRaises(ValueError):
                mixed.runner_transport(host, 34)
            host.SERIAL = "emulator-5554"
            host.invoke = lambda *a: SimpleNamespace(
                stdout="List of devices attached\nemulator-5554 device transport_id:5\nother offline")
            with self.assertRaises(ValueError):
                mixed.runner_transport(host, 25)

    def test_real_and_estimated_signals_cannot_be_substituted(self):
        pss = [245000, 245000]
        snapshot = dict(total_kib=1024000, available_kib=175000, memory_some_avg10_percent=None)
        finding = dict(package=lab.PACKAGE, cpu_percent=[12, 17, 15], pss_kib=pss,
                       pss_sources=["compact"]*2, reasons=["sustained_cpu", "large_pss_under_pressure"],
                       decision="confirm_unused_app", requires_baseline=True, expected_effect="stop_optional_work",
                       next_plan="cleanup-plan", rollback="rollback", risks=["app_unavailable", "delayed_notifications"])
        result = dict(api_level=34, live_writes=False, speedup_measured=False, hardware_qualified=False,
                      requires_owner_approval=True, recovery=[], home_resolution="verified", symptom="multitasking",
                      measurement_tasks=["cold", "work", "switch"], resource_snapshots=[snapshot]*2,
                      keep_functions=["home"], memory_signal="observed", recommendation=finding,
                      next_step="record_baseline",
                      steps=["record_baseline", "cleanup-plan", "owner_approval", "cleanup", "trial-report",
                             "rollback", "rollback-check"],
                      recovery_check=dict(original_readable=True, home_resolved=True, journal_roundtrip=True,
                                          device_writes=False, rollback_verified=False))
        self.assertTrue(mixed.joint_evidence(result, 34, 1000))
        for change in (dict(recommendation=dict(finding, package="other")), dict(recommendation=dict(finding, pss_kib=[1, 200000])),
                       dict(live_writes=True), dict(plan_id="bad"), dict(speedup_measured=True), dict(recovery_check=None),
                       dict(resource_snapshots=[snapshot, dict(snapshot, available_kib=300000)]),
                       dict(recommendation=dict(finding, cpu_percent=[10, 0, 40])),
                       dict(recommendation=dict(finding, reasons=["sustained_cpu"])), dict(memory_signal="unavailable")):
            with self.assertRaises(ValueError):
                mixed.joint_evidence(dict(result, **change), 34, 1000)
        proxy = dict(snapshot, available_kib=None, free_plus_file_kib=190000)
        legacy = dict(result, api_level=25, memory_signal="estimated_low", resource_snapshots=[proxy]*2,
                      recommendation=dict(finding, reasons=["sustained_cpu", "large_pss_low_file_headroom"]))
        self.assertTrue(mixed.joint_evidence(legacy, 25, 1000))
        for base, api in ((legacy, 25), (result, 34)):
            apply = ["guide --trial BEFORE", "cleanup-plan", "owner_approval", "cleanup"]
            timing = ["trial-record before", *apply, "trial-record after", "trial-report", "rollback",
                      "rollback-check", "trial-record restored", "trial-report --restored"]
            counts = ["retention-record before"]
            if api >= 30:
                counts += [*apply, "retention-record after", "rollback", "rollback-check",
                           "retention-record restored", "retention-report"]
            reload = dict(base, symptom="reload", measurement_tasks=["resident", "work", "reload", "reload_work"],
                          steps=["record_baseline", "guide --trial BEFORE"],
                          keep_functions=["home", "notifications", "sync"] if api >= 30 else ["home"],
                          measurement_routes=dict(retention=counts, timing=timing),
                          retention_protocol=dict(returns=20, cycles=2, minimum_reduction_percent=30,
                                                  exit_history_supported=api >= 30))
            self.assertTrue(mixed.joint_evidence(reload, api, 1000, symptom="reload"))
            for key, route in reload["measurement_routes"].items():
                for index in range(len(route)):
                    routes = dict(reload["measurement_routes"], **{key: route[:index] + route[index+1:]})
                    with self.subTest(api=api, key=key, missing=index), self.assertRaises(ValueError):
                        mixed.joint_evidence(dict(reload, measurement_routes=routes), api, 1000, symptom="reload")
            changes = [dict(steps=result["steps"]), dict(measurement_routes=dict(retention=timing, timing=counts)),
                       dict(retention_protocol=dict(reload["retention_protocol"], cycles=1))]
            if api >= 30:
                changes.append(dict(keep_functions=["home"]))
            else:
                changes.append(dict(measurement_routes=dict(retention=counts+apply, timing=timing)))
            for change in changes:
                with self.assertRaises(ValueError):
                    mixed.joint_evidence(dict(reload, **change), api, 1000, symptom="reload")
        self.assertFalse(mixed.joint_evidence(dict(result, recommendation=None, recovery_check=None,
                                                   next_step="review_joint_pressure"), 34, 1000))
        for bad in (dict(legacy, api_level=34), dict(legacy, resource_snapshots=[snapshot]*2)):
            with self.assertRaises(ValueError):
                mixed.joint_evidence(bad, bad["api_level"], 1000)

    def test_mixed_verdict_requires_all_three_and_both_resource_windows(self):
        def row(ms, enabled):
            load = phase() if enabled else phase(651, 0)
            return {"apps": {"files": dict(load, cold_ms=[2*ms]*5, screen_ms=[ms+50]*5)},
                    "switches": {"files": dict(load, switch_ms=[ms]*5)}}
        cycles = [[row(230, True), row(100, False), row(230, True)],
                  [row(230, True), row(105, False), row(230, True)]]
        good = mixed.assess(cycles, "files", 1000)
        self.assertTrue(good["joint_target_20"])
        self.assertFalse(good["input_readiness_verified"] or good["hardware_qualified"])
        cycles[1][1]["switches"]["files"]["switch_ms"][0] = 224
        partial = mixed.assess(cycles, "files", 1000)
        self.assertFalse(partial["joint_target_20"])
        self.assertTrue(partial["metrics"]["cold_ms"]["target_20_percent"])
        cycles[1][1]["switches"]["files"]["switch_ms"][0] = 105
        cycles[0][-1]["switches"]["files"]["available_mib"] = [550]*5
        self.assertFalse(mixed.assess(cycles, "files", 1000)["joint_target_20"])
        with self.assertRaises(ValueError):
            mixed.assess(cycles[:1], "files", 1000)

    def test_reordering_complete_tracks_in_another_cycle_does_not_count_as_repetition(self):
        def row(n, index):
            shared = phase(600, 0) if index == 1 else phase()
            values = [([100 + 10*i]*5 if index == 1 else [300 + 5*i]*5) for i in range(3)]
            a, b, c = values[n:] + values[:n]
            return {"apps": {"settings": dict(shared, cold_ms=a, screen_ms=b)},
                    "switches": {"settings": dict(shared, switch_ms=c)}}
        cycles = [[row(n, index) for index in range(3)] for n in range(2)]
        self.assertFalse(mixed.assess(cycles, "settings", 1000)["joint_target_20"])

    def test_live_cli_contract_including_guidance_receipts_and_unchecked_owner_functions(self):
        from androbolic import resource_scan
        from test_cleanup import cli, PACKAGE
        from test_pressure_advice import ObservedAndroid

        # No Android transport. Exercise the same parser, decisions, receipts and
        # report paths as the runner, against a synthetic ADB implementation.
        for driver, api in ((mixed.JointTrial, 25), (mixed.JointTrial, 34),
                            (rt.ReturnTrial, 25), (rt.ReturnTrial, 34)):
            android = ObservedAndroid()
            android.api = str(api)
            android.extra_enabled_apps = ("com.android.documentsui", "com.android.settings")
            android.available = 154000
            guest = object.__new__(driver)
            guest.api, guest.total, guest.mb = api, 976, 420
            guest.source = "free_plus_file_pages" if api == 25 else "mem_available"
            guest.protections = tuple(arg for app in android.extra_enabled_apps for arg in ("--keep-package", app))
            guest.guard = guest.heartbeat = lambda: None
            guest.read = lambda *a: None
            guest.available = lambda: 700
            guest.await_exit = lambda _: None
            guest.check_state = lambda off: self.assertEqual(android.state, 3 if off else 0)

            def worker(*, stream):
                self.assertTrue(stream)
                android.pos = 0
                android.foreground = ["com.android.settings"] * 12
                android.cpu, android.status = ["0.00"]*10, [0]*10
                android.io, android.power = ["0.00"]*10, [False]*10

            def adb(*args, **kw):
                if args[3:] == ("cat", "/proc/meminfo"):
                    data = "MemTotal: 1000000 kB\n"
                    value = 600000 if android.state == 3 else 90000
                    if api == 25:
                        return data + f"MemFree: {value} kB\nActive(file): 42000 kB\nInactive(file): 31000 kB"
                    return data + f"MemAvailable: {value} kB"
                if args[3:] == ("cat", "/proc/pressure/memory"):
                    return ""
                if args[3:5] == ("pm", "list") and "-e" in args:
                    return "\n".join(sorted(set(android.adb(*args, **kw).splitlines())))
                return android.adb(*args, **kw)

            def observe(tasks, name):
                off = name == "disabled"
                guest.check_state(off)
                load = phase(650, 0) if off else phase()
                times = [90 if off else 210]*4 + [(90 if off else 210)+len(android.writes)]
                if driver is rt.ReturnTrial:
                    return {name: dict(load, return_ms=[t+i for t in times], work_ms=[t+10+i for t in times])
                            for i, name in enumerate(rt.MODES)}
                return {"apps": {"files": dict(load, cold_ms=[2*n for n in times], screen_ms=times)},
                        "switches": {"files": dict(load, switch_ms=[n+10 for n in times])}}

            guest.measure = observe
            guest.start_worker = worker
            with TemporaryDirectory() as root, patch.object(lab, "PACKAGE", PACKAGE), (
                patch.object(resource_scan.time, "sleep")
            ), redirect_stdout(io.StringIO()):
                guest.host = SimpleNamespace(cli=lambda *a: cli(adb, Path(root), *a))
                choice = guest.host.cli("discover", "--wait", "0")["devices"][0]["id"]
                parts = [guest.cycle(choice, ["files"], Path(root), n) for n in (1, 2)]
                self.assertTrue(all(result[2] for result in parts))
                self.assertEqual(android.writes, ["disable-user", "default-state"]*2)
                series = guest.host.cli("trial-series", "--cycle", *parts[0][0], "--cycle", *parts[1][0])
                self.assertEqual(series["verdict"], "inconclusive")
                self.assertIsNone(guest.host.cli("trial-history", root)["preferred_variant"])
                if api == 34:
                    # An aborted replay must still verify the restored receipt.
                    # Never record a full restored sample or resize the fixture.
                    guest.available = lambda: 700 if len(android.writes) < 6 else 550
                    log = io.StringIO()
                    with redirect_stdout(log), self.assertRaisesRegex(ValueError, "insufficient headroom"):
                        guest.cycle(choice, ["files"], Path(root), 3)
                    self.assertIn("PASS RC read-only restoration recheck unknown", log.getvalue())
                    self.assertNotIn(guest.label + "_ROLLBACK", log.getvalue())
                    self.assertNotIn("active_receipt", guest.host.cli("cleanup-plan", choice))
                    self.assertEqual(android.writes, ["disable-user", "default-state"]*3)
                    self.assertEqual(guest.mb, 420)
                    self.assertFalse((Path(root) / "joint-3-restored.trial.json").exists())

    def test_an_error_after_disable_restores_before_exiting_and_stops_worker(self):
        events = []
        guest = object.__new__(mixed.JointTrial)
        guest.api, guest.total, guest.mb = 25, 1000, 460
        guest.available = lambda: 700
        guest.guard = lambda: None
        guest.check_state = lambda off: events.append(("state", off))
        guest.start_worker = lambda **kw: events.append("load")
        guest.diagnose = lambda choice: (("home",), True)
        guest.protections = ()
        guest.read = lambda *args: events.append(args[1])
        guest.await_exit = lambda _: events.append("exited")
        def take(tasks, name):
            if name == "disabled":
                raise ValueError("measurement interrupted")
            return {"apps": {"files": dict(phase(), cold_ms=[500]*5, screen_ms=[350]*5)},
                    "switches": {"files": dict(phase(), switch_ms=[170]*5)}}
        guest.measure = take

        def cli(key, *args):
            events.append(key)
            if key == "cleanup-plan":
                self.assertIn("--trial", args)
                return dict(action="disable-user", previous_state="default", plan_id="a")
            if key == "cleanup":
                self.assertEqual(args[-2:], ("--confirm", "a"))
                return dict(status="disabled", receipt="r")
            if key == "rollback":
                self.assertEqual(args, ("choice", "r"))
                return dict(status="restored", restored_state="default")
            if key != "trial-record":
                raise AssertionError(key)

        guest.host = SimpleNamespace(cli=cli)
        with self.assertRaisesRegex(ValueError, "measurement interrupted"):
            guest.cycle("choice", ["files"], Path("local"), 1)
        self.assertLess(events.index("cleanup"), events.index("rollback"))
        self.assertLess(events.index("rollback"), events.index("force-stop"))
        self.assertEqual(events[-1], ("state", False))
