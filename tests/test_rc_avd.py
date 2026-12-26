"""Guardrails for the optional, single-guest release rehearsal."""
from contextlib import nullcontext, redirect_stdout
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / ".github"), *sys.path]):
    import rc_avd as rc


class ReleaseEmulatorTests(unittest.TestCase):
    def setUp(self):
        self.events = []

    def cli(self, name, choice, *args):
        self.events.append(name)
        self.assertEqual(choice, "selected")
        base = dict(package=rc.PACKAGE, operation=rc.OP)
        if name == "background-plan":
            self.assertEqual(args[0], rc.PACKAGE)
            return dict(base, previous_state="allow", value="ignore", plan_id="approved")
        if name == "background":
            self.assertEqual(args[0], rc.PACKAGE)
            self.assertEqual(args[-2:], ("--confirm", "approved"))
            return dict(base, status="changed", receipt="recorded")
        if name == "rollback":
            self.assertEqual(args, ("recorded",))
            return dict(base, status="restored", restored_state="allow", home_check="matches")
        self.fail(name)

    def test_apply_and_recover_exact_operation_even_on_failed_observation(self):
        with self.assertRaisesRegex(ValueError, "observation"):
            with rc.restricted(self.cli, "selected", lambda: None):
                raise ValueError("observation")
        self.assertEqual(self.events, ["background-plan", "background", "rollback"])

    def test_invalid_apply_reply_cannot_reach_measurements_or_skip_confirmed_fixture_recovery(self):
        for background in (True, False):
            for reply in ("wrong", "missing", "empty", "malformed"):
                with self.subTest(background=background, reply=reply):
                    events = []
                    def broken(name, *args):
                        events.append(name)
                        detail = dict(package=rc.PACKAGE)
                        if background:
                            detail["operation"] = rc.OP
                        if name == "cleanup-plan" and len(args) > 1:
                            return dict(action="disable-user", previous_state="default", plan_id="approved")
                        if name == "background-plan":
                            return dict(detail, previous_state="allow", value="ignore", plan_id="approved")
                        if name == "cleanup-plan":
                            return dict(detail, active_receipt="recorded", outcome="verified")
                        if name == "rollback":
                            self.assertEqual(args[-1], "recorded")
                            return dict(detail, status="restored", home_check="matches",
                                        restored_state="allow" if background else "default")
                        if reply == "malformed":
                            return []
                        response = dict(detail, status="changed" if background else "disabled")
                        if reply == "wrong":
                            response.update(status="partial", receipt="untrusted")
                        elif reply == "empty":
                            response.update(receipt="")
                        return response
                    operation = rc.restricted if background else rc.disabled
                    with self.assertRaises(ValueError):
                        with operation(broken, "selected", lambda: None):
                            self.fail("no measurements after an incomplete reply")
                    self.assertEqual(events[-2:], ["cleanup-plan", "rollback"])

    def test_unrelated_or_ambiguous_receipt_cannot_authorize_recovery(self):
        def interrupted(name, *args):
            if name == "background":
                raise RuntimeError("interrupted")
            if name == "cleanup-plan":
                return active
            return self.cli(name, *args)

        for drift in [{"package": "another.app"}, {"operation": "other"}, {"outcome": "unverified"},
                      {"recovery_blocked": "build_changed"}, {}]:
            active = dict(package=rc.PACKAGE, operation=rc.OP, outcome="verified", active_receipt="recorded")
            active.update(drift)
            self.events.clear()
            with self.assertRaises(RuntimeError):
                with rc.restricted(interrupted, "selected", lambda: None):
                    self.fail("no measurement after interruption")
            self.assertEqual("rollback" in self.events, not drift)

    def test_preflight_refuses_another_operation_and_rollback_must_restore_home(self):
        for command, fields in [("background-plan", {"value": "deny"}), ("rollback", {"home_check": "changed"})]:
            def invalid(name, *args):
                value = self.cli(name, *args)
                return {**value, **fields} if command == name else value

            self.events.clear()
            with self.assertRaises(ValueError):
                with rc.restricted(invalid, "selected", lambda: None):
                    pass
            self.assertEqual("background" in self.events, command != "background-plan")

    def test_memory_alone_requires_two_pressured_samples_and_no_unrequested_action(self):
        sample = dict(total_kib=2048 * 1024, available_kib=300 * 1024)
        row = dict(package=rc.PACKAGE, cpu_percent=[0, .1, 0], reasons=["large_pss_under_pressure"],
                   pss_kib=[520000, 521000], pss_sources=["compact", "local_summary"],
                   next_plan=None, decision="review_only")
        observed = dict(findings=[row], live_writes=False, speedup_measured=False,
                        resource_snapshots=[sample, dict(sample)])
        self.assertTrue(rc.memory_evidence(observed, 2048, unused=False))
        for drift in [{"pss_kib": [None, 521000]}, {"pss_kib": [10, 521000]}, {"next_plan": "background-plan"},
                      {"cpu_percent": [0, 12, 0]}, {"reasons": ["sustained_cpu"]},
                      {"pss_sources": ["rss", "compact"]}, {"pss_kib": [520000, 2097153]}]:
            self.assertFalse(rc.memory_evidence(dict(observed, findings=[{**row, **drift}]), 2048, unused=False))
        self.assertFalse(rc.memory_evidence(observed, 2048, unused=True))
        row.update(next_plan="cleanup-plan", decision="confirm_unused_app")
        self.assertTrue(rc.memory_evidence(observed, 2048, unused=True))
        sample["available_kib"] = 700 * 1024
        self.assertFalse(rc.memory_evidence(observed, 2048, unused=True))

    def test_only_a_restored_mode_can_be_pruned_and_uid_overrides_always_fail(self):
        default = "No operations.\nDefault mode: allow"
        def read(*args):
            if args[0] == "pm":
                return "package:" + rc.PACKAGE + " uid:10234"
            return package if args[-2] == rc.PACKAGE else uid

        guest = SimpleNamespace(check_state=lambda _: None, read=read)
        uid, package = default, default
        with self.assertRaises(ValueError):
            rc.check_appop(guest, "allow")
        rc.check_appop(guest, "allow", restored=True)
        package = rc.OP + ": allow; time=+2s10ms ago"
        rc.check_appop(guest, "allow")
        uid = "Uid mode: " + rc.OP + ": ignore"
        with self.assertRaises(ValueError):
            rc.check_appop(guest, "allow", restored=True)

    def test_wait_for_consistent_awake_home_before_unmeasured_preflight(self):
        launcher = "mCurrentFocus=Window{f01 u0 com.example.home/.Launcher}"
        other = launcher.replace("com.example.home", "com.android.systemui")
        frames = iter([other + "\n" + other, other, launcher, "mCurrentFocus=null", launcher, launcher])
        events = []
        def read(*args):
            events.append(args)
            if args[0] == "dumpsys":
                return next(frames)
            self.assertIn(args, [("input", "keyevent", "224"), ("input", "keyevent", "3")])
            return ""

        guest = SimpleNamespace(guard=lambda: None, read=read, home="com.example.home/.Launcher")
        with patch.object(rc.time, "sleep"), redirect_stdout(io.StringIO()):
            rc.ready_home(guest)
        self.assertEqual(events.count(("dumpsys", "window", "displays")), 6)
        self.assertIn(("input", "keyevent", "224"), events)

    def test_android_14_measures_active_displays_without_historical_windows(self):
        guest = object.__new__(rc.Rehearsal)
        guest.api, guest.screens = 34, {}
        package = "com.android.settings"
        guest.tasks = {"settings": (package, ("first",), ("second",))}
        guest.pid = lambda name: "77"
        guest.await_exit = lambda name: None
        launches = []
        current = "mCurrentFocus=Window{f01 u0 com.android.settings/"
        def read(*args):
            if args[:2] == ("am", "force-stop"):
                return ""
            if args[:2] == ("am", "start"):
                launches.append(".Settings" if args[-1] == "first" else ".Display")
                return f"Status: ok\nActivity: {package}/{launches[-1]}\nTotalTime: 320"
            live = current + launches[-1] + "}"
            if args == ("dumpsys", "window"):
                return "mCurrentFocus=null\n" + live
            if args == ("dumpsys", "window", "displays"):
                return live + extra
            self.fail("unexpected focus fallback")
        guest.read = read
        with patch.object(rc.time, "sleep"), redirect_stdout(io.StringIO()):
            extra = ""
            self.assertEqual(guest.sample("settings"), [320, 320])
            for extra in ("\nmCurrentFocus=null", "\nDUMP TIMEOUT", "\nPermission Denial",
                          "\nmCurrentFocus = Window{def u10 org.example.other/.Activity}"):
                with self.assertRaises(ValueError):
                    guest.sample("settings")

    def test_foreign_window_timeout_and_failed_guard_cannot_be_ignored(self):
        guest = SimpleNamespace(guard=lambda: None, home="com.example.home/.Launcher")
        for bad in ["mCurrentFocus=Window{f01 u10 com.example.home/.Launcher}",
                    "mCurrentFocus=Window{f01 u0 com.example.home.other/.Launcher}",
                    "mCurrentFocus=Window{f01 u0 com.example.home/.FirstRunWizard}",
                    "mCurrentFocus=Window{f01 u0 com.example.home/.Launcher}\nDUMP TIMEOUT",
                    "mCurrentFocus=Window{f01 u0 com.example.home/.Launcher}\nPermission Denial",
                    "WINDOW MANAGER LAST ANR (dumpsys window lastanr)\nmCurrentFocus=Window{f01 u0 com.example.home/.Launcher}",
                    "mCurrentFocus=Window{f01 u0 com.example.home/.Launcher}\nmCurrentFocus=null",
                    "mCurrentFocus=Window{f01 u0 Application Error: private.app}"]:
            guest.read = lambda *args: bad
            output = io.StringIO()
            with patch.object(rc.time, "sleep"), redirect_stdout(output), self.assertRaises(ValueError):
                rc.ready_home(guest)
            self.assertNotIn("private.app", output.getvalue())
        guest.guard = lambda: (_ for _ in ()).throw(ValueError("wrong guest"))
        guest.read = lambda *args: self.fail("input on an unverified target")
        with self.assertRaisesRegex(ValueError, "wrong guest"):
            rc.ready_home(guest)

    def test_only_preflight_can_retry_before_timing(self):
        guest = SimpleNamespace(preflight=unittest.mock.Mock(side_effect=[ValueError("not focused"), ["files"]]))
        with patch.object(rc, "ready_home") as ready, redirect_stdout(io.StringIO()):
            self.assertEqual(rc.ready_tasks(guest), ["files"])
        self.assertEqual(ready.call_count, 2)
        guest.preflight = unittest.mock.Mock(side_effect=ValueError("not focused"))
        with patch.object(rc, "ready_home"), redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
            rc.ready_tasks(guest)
        self.assertEqual(guest.preflight.call_count, 2)

    def test_memory_allocation_leaves_headroom_and_is_bounded(self):
        self.assertLessEqual(rc.memory_load(4096, 3000), 1024)
        self.assertLessEqual(rc.memory_load(2475, 1200), 990)
        self.assertGreaterEqual(1150 - rc.memory_load(2475, 1150), 240)
        for total, available in [(1024, 118), (2475, 300), (2400, 2600)]:
            with self.assertRaises(ValueError):
                rc.memory_load(total, available)

    def test_calibration_allows_for_reclaim_without_changing_production_thresholds(self):
        # The first API 34 guest freed cache. A 701 MiB allocation left 541–569 MiB available.
        observed = iter([996, 541, 553, 569, 570, 582, 1244, 346, 352, 330, 1240])
        events = []
        guest = SimpleNamespace(total=2475, available=lambda: next(observed),
                                heartbeat=lambda: None, start_worker=lambda cpu: events.append((guest.mb, cpu)))
        with patch.object(rc, "stop_worker", lambda _: events.append("stop")), patch.object(rc.time, "sleep"), (
            redirect_stdout(io.StringIO())
        ):
            size = rc.calibrate(guest)
        self.assertEqual(events, [(701, False), "stop", (size, False), "stop"])
        self.assertTrue(875 <= size <= 965)

    def test_api34_reclaim_trace_keeps_a_safe_load_even_when_cache_use_varies(self):
        # Actual MiB readings from the two-vCPU API 34 guest, including an early spike.
        observed = iter([1072, 519, 491, 510, 1308, 363, 465, 456, 1434, 538, 476, 470, 1431])
        sizes = []
        guest = SimpleNamespace(total=2475, available=lambda: next(observed),
                                heartbeat=lambda: None, start_worker=lambda cpu: sizes.append(guest.mb))
        with patch.object(rc, "stop_worker"), patch.object(rc.time, "sleep"), redirect_stdout(io.StringIO()):
            size = rc.calibrate(guest)
        self.assertEqual(size, 941)
        self.assertEqual(sizes, [777, 941])
        self.assertLessEqual(max(sizes), 990)
        self.assertFalse(rc.comparable(dict(available_mib=[538, 476, 470, 475, 490], cpu_percent=0),
                                       guest.total, loaded=True))

    def test_absent_evidence_cannot_be_passed_off_as_a_recommendation(self):
        empty = dict(findings=[], live_writes=False, speedup_measured=False)
        guest = SimpleNamespace(total=2475, heartbeat=lambda: None, scan_result=lambda *args: empty)
        with redirect_stdout(io.StringIO()):
            self.assertFalse(rc.scan_memory(guest, "selected", unused=True))
        for field in ("live_writes", "speedup_measured"):
            guest.scan_result = lambda *args: {**empty, field: True}
            with self.assertRaises(ValueError):
                rc.scan_memory(guest, "selected", unused=False)
        wrong = dict(package=rc.PACKAGE, next_plan="cleanup-plan", reasons=["sustained_cpu"])
        guest.scan_result = lambda *args: dict(empty, findings=[wrong], resource_snapshots=[])
        with self.assertRaises(ValueError):
            rc.scan_memory(guest, "selected", unused=False)

    def test_guided_fixture_preflight_rejects_unsolicited_actions_and_missing_evidence(self):
        from pressure_trial import guided

        base = dict(api_level=25, live_writes=False, speedup_measured=False, hardware_qualified=False,
                    recovery=[], next_step="record_baseline", home_resolution="verified",
                    requires_owner_approval=True, keep_functions=["home", "notifications"],
                    recovery_check=dict(original_readable=True, journal_roundtrip=True, rollback_verified=False,
                                        device_writes=False, home_resolved=True),
                    steps=["record_baseline", "cleanup-plan", "owner_approval", "cleanup",
                           "trial-report", "rollback", "rollback-check"],
                    recommendation=dict(next_plan="cleanup-plan", package=rc.PACKAGE,
                                        pss_kib=[765432, 765000], pss_sources=["compact", "compact"],
                                        reasons=["sustained_cpu"], cpu_percent=[20, 25, 30], decision="confirm_unused_app",
                                        risks=["app_unavailable", "delayed_notifications"],
                                        expected_effect="stop_optional_work",
                                        rollback="rollback", requires_baseline=True))
        called = []
        def verify(result):
            def invoke(*args):
                called.append(args)
                return result
            guest = SimpleNamespace(guard=lambda: None, host=SimpleNamespace(cli=invoke),
                                    api=25, heartbeat=lambda: None, check_state=lambda disabled: None)
            with redirect_stdout(io.StringIO()):
                guided(guest, "selected", unused=True)
        verify(base)
        self.assertIn("--unused-package", called[0])
        for key in base["recovery_check"]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify(dict(base, recovery_check={**base["recovery_check"], key: not base["recovery_check"][key]}))
        for update in (dict(steps=["cleanup"]), dict(recovery_check=None), dict(steps=["owner_approval"]),
                       dict(live_writes=True), dict(hardware_qualified=True), dict(recovery=["cleanup-plan"]),
                       dict(speedup_measured=True), dict(plan_id="unexpected"), dict(recommendation=None),
                       dict(home_resolution="unverified"), dict(keep_functions=["home"])):
            with self.assertRaises(ValueError):
                verify({**base, **update})
        for update in (dict(package="org.other.example"), dict(next_plan="background-plan"), dict(cpu_percent=[0, 0, 0]),
                       dict(reasons=[]), dict(rollback="archive-receipt"), dict(plan_id="unexpected"),
                       dict(expected_effect="speedup_guaranteed"), dict(risks=[]), dict(risks=["app_unavailable"]),
                       dict(decision="review_only"), dict(pss_kib=[None, 503000]), dict(pss_kib=[-1, 502000]),
                       dict(pss_sources=["compact", "rss"]), dict(pss_sources=["local_summary", "compact"])):
            with self.assertRaises(ValueError):
                verify(dict(base, recommendation={**base["recommendation"], **update}))
        self.assertEqual({cmd[0] for cmd in called}, {"guide"})

    def test_candidate_checks_active_decision_and_three_anonymous_windows(self):
        phases = {name: dict(seconds=5, elapsed_ms=5015, charge_used_uah=None, new_low_memory_reports=0,
                             swap_in_pages=2, swap_out_pages=4, major_faults=9, disk_source=None,
                             reads=None, writes=None, mean_read_ms=None, mean_write_ms=None,
                             start_level=None, end_level=None, start_power=None, end_power=None,
                             start_deci_c=None, end_deci_c=None, zram_change_kib=-19)
                  for name in ("before", "after", "restored")}
        result = dict(scope="device", phases=phases, energy_saving_measured=False, charge_delta_uah=None, issues=[])
        active = dict(next_step="offer_rollback", live_writes=False, hardware_qualified=False, keep_receipt=True,
                      supporting_cycles=0, active_state_verified=True,
                      criterion={"issues": ["checks_incomplete", "missing_restored"]})
        rc.validate_decision(active)
        for key in active:
            with self.subTest(key=key), self.assertRaises(ValueError):
                rc.validate_decision({**active, key: None})
        rc.validate_intervals(result)
        missing = dict(phases, after={**phases["after"], "new_low_memory_reports": None})
        incomplete = ["incomplete_exit_observations"]
        rc.validate_intervals(dict(result, phases=missing, issues=incomplete))
        with self.assertRaises(ValueError):
            rc.validate_intervals(dict(result, phases=missing))
        with self.assertRaises(ValueError):
            rc.validate_intervals(dict(result, issues=incomplete))
        for update in (dict(raw="private"), dict(issues=["private"]), dict(issues=None),
                       dict(scope="package"), dict(energy_saving_measured=True), dict(charge_delta_uah=0),
                       dict(phases={"before": phases["before"]})):
            with self.subTest(update=update), self.assertRaises(ValueError):
                rc.validate_intervals({**result, **update})
        for update in (dict(serial="private"), dict(raw="private"), dict(major_faults=-1), dict(swap_out_pages=True),
                       dict(disk_source="private"), dict(start_level="private"), dict(reads=10),
                       dict(seconds=4), dict(watch_scope="private"), dict(disk_scope="private"),
                       dict(charge_used_uah=1), dict(elapsed_ms=6200)):
            with self.subTest(update=update), self.assertRaises(ValueError):
                rc.validate_intervals(dict(result, phases={**phases, "after": {**phases["after"], **update}}))

    def test_full_rehearsal_keeps_rollback_independent_of_missing_memory_evidence(self):
        for evidence in ([True, True, True], [False, True, True], [True, False, True], [True, True, False]):
            with self.subTest(evidence=evidence):
                self._rehearse(evidence)

    def test_candidate_rehearsal_real_trial_commands_and_unchecked_owner_checks(self):
        self._rehearse([True, True, True], candidate=True)

    def test_candidate_cannot_pass_with_an_unreadable_exit_window_but_still_checks_recovery(self):
        self._rehearse([True, True, True], candidate=True, missing=True)

    def test_candidate_requires_direct_pss_evidence_independently_of_the_scanner(self):
        self._rehearse([True] * 3, candidate=True, missing_pss=True)

    def test_direct_check_requires_the_controlled_worker_and_pressure_threshold(self):
        from test_resource_scan import summary

        for kib, suffix, accepted in ((1, "", False), (253439, "", False), (253440, "", True),
                                      (990000, ":other", False), (2534401, "", False)):
            with self.subTest(kib=kib, suffix=suffix), redirect_stdout(io.StringIO()):
                checks = []
                raw = summary(72319, rc.PACKAGE + suffix, kib)
                guest = SimpleNamespace(guard=lambda: checks.append("guard"), heartbeat=lambda: checks.append("alive"),
                                        worker="72319", total=2475, mb=941, read=lambda *args: raw)
                self.assertEqual(rc.local_pss(guest), accepted)
                self.assertEqual(checks, ["guard", "alive", "alive", "guard"])

    def _rehearse(self, evidence, candidate=False, missing=False, missing_pss=False):
        from test_cleanup import Android, cli
        from test_resource_scan import summary
        device = Android()
        device.api = "34"
        guest = object.__new__(rc.Rehearsal)
        guest.api, guest.total, guest.source = 34, 2475, "mem_available"
        guest.guard = lambda: None
        def read(*args):
            if args == ("dumpsys", "window"):
                return "  ANR time: example\nmCurrentFocus=null\nmCurrentFocus=private.window"
            self.assertEqual(args, ("dumpsys", "meminfo", "-s", "--local", "72319"))
            return "DUMP TIMEOUT" if missing_pss else summary(72319, rc.PACKAGE, 987654)

        guest.read, guest.worker, guest.heartbeat = read, "72319", lambda: None
        guest.available = lambda: 1410
        guest.pid = lambda package: None
        guest.start_worker = lambda cpu: self.assertFalse(cpu)
        guest.check_state = lambda disabled: self.assertEqual(device.state == 3, disabled)
        guest.scan = lambda *args: None

        def adb(*args, **kwargs):
            if args[-6:] == ("pm", "list", "packages", "--user", "0", "-U"):
                return f"package:{rc.PACKAGE} uid:{device.app_uid}"
            if args[-4:] == ("dumpsys", "activity", "exit-info", rc.PACKAGE):
                header = ("ACTIVITY MANAGER PROCESS EXIT INFO (dumpsys activity exit-info)\n"
                          "Last Timestamp of Persistence Into Persistent Storage: 2026-03-26 10:00:00.001")
                if not device.writes:
                    return header
                if missing and len(device.writes) == 1:
                    return "DUMP TIMEOUT"
                return (header + f"\npackage: {rc.PACKAGE}\nHistorical Process Exit for uid={device.app_uid}\n"
                        "ApplicationExitInfo #0:\ntimestamp=2026-03-26 10:01:07.230 pid=984 "
                        f"realUid={device.app_uid} packageUid={device.app_uid} definingUid=-1 user=0\n"
                        f"process={rc.PACKAGE} reason=10 (USER REQUESTED) subreason=21 (FORCE STOP) status=0\n"
                        "importance=200 pss=0.0 rss=0.0 description=private state=empty trace=null")
            if args[-2:] == ("dumpsys", "battery"):
                return "Current Battery Service state:\n present: true\n level: 76\n scale: 100"
            if args[-2:] == ("dumpsys", "thermalservice"):
                return ""
            if args[-2:] == ("cat", "/proc/meminfo"):
                return "MemTotal: 2534400 kB\nMemAvailable: %d kB" % (1400000 if device.state == 3 else 400000)
            return device.adb(*args, **kwargs)

        def phase(tasks, name, loaded):
            self.assertEqual(device.state == 3, not loaded)
            base = (1000 if loaded else 600) + len(device.writes)
            return {"files": dict(cold_ms=list(range(base, base + 5)), screen_ms=[base // 2]*5, cpu_percent=0,
                                  available_mib=[390 if loaded else 1400] * 5)}
        guest.phase = phase

        def reboot(guest):
            device.boot = "12345678-0000-0000-0000-000000000022"
            device.transport = "9"
            return guest.host.cli("discover", "--wait", "0")["devices"][0]["id"]

        output = io.StringIO()
        with TemporaryDirectory() as folder, redirect_stdout(output):
            lab = Path(folder)
            guest.host = SimpleNamespace(cli=lambda *args: cli(adb, lab, *args), package_state=lambda: device.state)
            choice = guest.host.cli("discover", "--wait", "0")["devices"][0]["id"]
            outcome = nullcontext() if all(evidence) else self.assertRaisesRegex(ValueError, "memory evidence")
            if missing:
                outcome = self.assertRaisesRegex(ValueError, "exit history")
            if missing_pss:
                outcome = self.assertRaisesRegex(ValueError, "local PSS")
            now = [0]
            def wait(seconds):
                now[0] += seconds
            with patch("test_cleanup.PACKAGE", rc.PACKAGE), patch.object(rc, "ready_tasks", return_value=["files"]), \
                    patch("androbolic.observation._sleep", wait), patch("androbolic.observation._now", lambda: now[0]), \
                    patch.object(rc, "ready_home"), patch.object(rc, "appops") as ops, \
                    patch.object(guest, "switch_results") as switches, \
                    patch.object(rc, "stop_worker"), patch.object(rc, "calibrate", return_value=950), \
                    patch.object(rc, "scan_memory", side_effect=evidence), patch.object(rc, "restart", reboot), \
                    patch.dict(rc.os.environ, RC_MEMORY_ONLY="yes", CANDIDATE_TRIAL="yes" if candidate else "no"), outcome:
                rc.run(guest, choice, lab)
            self.assertEqual(ops.call_count, int(candidate))
            self.assertEqual(switches.call_count, int(candidate))
            self.assertEqual(now[0], 30 if candidate else 0)
            self.assertEqual(output.getvalue().count("RC_WINDOWS"), 2 if candidate else 0)
            self.assertEqual(output.getvalue().count("RC_LOCAL_PSS_KIB 987654"), 2 if candidate and not missing_pss else 0)
            self.assertNotIn("72319", output.getvalue())
            self.assertNotIn("DUMP TIMEOUT", output.getvalue())
            if candidate:
                windows = [json.loads(line.split(" ", 2)[2]) for line in output.getvalue().splitlines()
                           if line.startswith("RC_WINDOWS ")]
                self.assertEqual([window["phases"][phase]["new_low_memory_reports"] for window in windows
                                  for phase in ("before", "after", "restored")],
                                 [0, None, 0, 0, 0, 0] if missing else [0] * 6)
                self.assertNotIn("FORCE STOP", output.getvalue())
                self.assertEqual("incomplete_exit_observations" in output.getvalue(), missing)
            self.assertEqual(output.getvalue().count("PASS RC active decision"), 2 if candidate else 0)
        self.assertEqual(device.writes, ["disable-user", "default-state"] * 2)
        self.assertEqual(device.state, 0)
        self.assertIn("saved ANR: True focus count: 2", output.getvalue())
        self.assertNotIn("private.window", output.getvalue())
        self.assertIn("RC_SERIES", output.getvalue())
        self.assertIn("RC_HISTORY", output.getvalue())
        self.assertIn("RC_SCREEN", output.getvalue())
        screens = [json.loads(line.split(" ", 2)[2]) for line in output.getvalue().splitlines()
                   if line.startswith("RC_SCREEN ")]
        self.assertEqual(len(screens), 2)
        self.assertTrue(all("conditions_unconfirmed" in row["issues"] for row in screens))
        self.assertIn("PASS RC guide prioritised recovery", output.getvalue())
        self.assertIn('"min_gain_percent": 20', output.getvalue())
        self.assertIn('"battery_percent": 76', output.getvalue())
        self.assertIn("different_boot", output.getvalue())
        self.assertNotIn("receipt", output.getvalue())

    def test_calibration_stops_the_worker_and_never_uses_an_unverified_load(self):
        guest = SimpleNamespace(total=2475, available=lambda: 1200, heartbeat=lambda: None,
                                start_worker=lambda cpu: None)
        with patch.object(rc, "stop_worker") as stop, patch.object(rc.time, "sleep"), (
            redirect_stdout(io.StringIO())
        ):
            with self.assertRaises(ValueError):
                rc.calibrate(guest)
            self.assertLessEqual(stop.call_count, 3)
            self.assertGreaterEqual(stop.call_count, 1)
            self.assertLessEqual(guest.mb, 990)
        guest.start_worker = lambda cpu: (_ for _ in ()).throw(RuntimeError("lost reply"))
        with patch.object(rc, "stop_worker") as stop, self.assertRaises(RuntimeError):
            rc.calibrate(guest)
        stop.assert_called_once_with(guest)

    def test_measured_memory_uses_the_actual_phase_readings(self):
        for loaded, readings, expected in [(True, [320, 340, 311, 358, 361], True),
                                           (True, [495] * 5, False),  # rounded MiB straddle 20%
                                           (False, [495] * 5, False),
                                           (True, [494] * 5, True),
                                           (False, [496] * 5, True),
                                           (True, [520, 530, 560, 555, 570], False),
                                           (False, [1200] * 5, True), (False, [300] * 5, False)]:
            row = dict(available_mib=readings, cpu_percent=0.1)
            self.assertEqual(rc.comparable(row, 2475, loaded=loaded), expected)
            row["cpu_percent"] = 20
            self.assertFalse(rc.comparable(row, 2475, loaded=loaded))

    def test_reboot_targets_only_one_verified_runner_guest_by_transport(self):
        listing = "List of devices attached\nemulator-5554 device product:emulator transport_id:5\n"
        self.assertEqual(rc.single_transport(listing), "5")
        for extra in [listing.replace("5554", "5556"), listing + "phone device transport_id:7\n",
                      listing.replace(" device ", " offline "), listing.replace("transport_id:5", ""),
                      listing.replace("transport_id:5", "transport_id:5 transport_id:6")]:
            with self.assertRaises(ValueError):
                rc.single_transport(extra)

    def test_restart_cannot_run_on_local_or_stale_guest(self):
        def blocked(*args, **kwargs):
            self.fail("unexpected Android command")

        guest = SimpleNamespace(api=34, host=SimpleNamespace(invoke=blocked, SERIAL="emulator-5554"),
                                guard=lambda: (_ for _ in ()).throw(ValueError("wrong guest")))
        for value in ["true", "false"]:
            with patch.dict(rc.os.environ, GITHUB_ACTIONS=value, RC_TRIAL="yes"), self.assertRaises(ValueError):
                rc.restart(guest)

    def test_require_the_same_single_transport_before_fixture_install_and_every_guard(self):
        listing = "List of devices attached\nemulator-5554 device transport_id:5\n"
        def invoke(*args):
            self.assertEqual(args, ("adb", "devices", "-l"))
            return SimpleNamespace(stdout=devices)
        host = SimpleNamespace(SERIAL="emulator-5554", PACKAGE=rc.PACKAGE, invoke=invoke)
        with patch.dict(rc.os.environ, GITHUB_ACTIONS="true", RC_TRIAL="yes"):
            devices = listing + "phone device transport_id:6\n"
            with self.assertRaises(ValueError):
                rc.Rehearsal(host, 34, "androbolic-pressure-ci")
            guest = object.__new__(rc.Rehearsal)
            guest.api, guest.host, guest.transport = 34, host, "5"
            with patch.object(rc.Trial, "guard"):
                with self.assertRaises(ValueError):
                    guest.guard()
                devices = listing.replace("transport_id:5", "transport_id:8")
                with self.assertRaises(ValueError):
                    guest.guard()
                devices = listing
                guest.guard()
                with patch.dict(rc.os.environ, GITHUB_ACTIONS="false"), self.assertRaises(ValueError):
                    guest.guard()

    def test_read_only_recheck_rejects_an_untested_boot_or_inferred_owner_check(self):
        result = dict(state_verified=True, home_resolution="matches", boot_comparability="different_boot",
                      result="check_required_functions", functional_checks={"home": "unchecked"}, live_writes=False)
        def verify(**changes):
            cli = lambda *args: {**result, **changes}
            with redirect_stdout(io.StringIO()):
                rc.recheck(cli, "selected", ["before", "after", "restored"], "different_boot")
        verify()
        for drift in [dict(state_verified=False), dict(home_resolution="changed"), dict(live_writes=True),
                      dict(functional_checks={"home": "works"}), dict(boot_comparability="unknown")]:
            with self.assertRaises(ValueError):
                verify(**drift)

    def test_receipt_only_recheck_cannot_infer_a_restart(self):
        response = dict(state_verified=True, home_resolution="matches", boot_comparability="different_boot",
                        result="check_required_functions", functional_checks={"home": "unchecked"}, live_writes=False)
        with TemporaryDirectory() as folder:
            data = Path(folder) / "restored.json"
            data.write_text(json.dumps({"receipt": "private-receipt"}), encoding="utf-8")
            cli = unittest.mock.Mock(return_value=response)
            with self.assertRaises(ValueError):
                rc.check_receipt(cli, "selected", data)
            cli.assert_called_once_with("rollback-check", "selected", "private-receipt")
            response["boot_comparability"] = "unknown"
            output = io.StringIO()
            with redirect_stdout(output):
                rc.check_receipt(cli, "selected", data)
            self.assertNotIn("private-receipt", output.getvalue())
