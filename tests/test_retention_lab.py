"""Offline guards for the Debian-only retention rehearsal. No ADB connection."""
import unittest
from unittest.mock import Mock, patch

from tools.retention import protocol


class RehearsalTests(unittest.TestCase):
    def test_generation_selection_includes_the_old_and_new_cli_consumers_without_a_guest(self):
        from tools import test_levels
        _, files, profiles = test_levels.plan(["quick", "--suite", "generations"])
        self.assertFalse(profiles)
        for suite in ("batch", "simulator", "generations", "workload", "guide", "resource_scan",
                      "retention_cli", "multitasking_avd"):
            self.assertIn(f"tests/test_{suite}.py", files)
        self.assertEqual(len(files), len(set(files)))

    def test_windows_dispatch_refuses_suites_with_real_journals_before_staging(self):
        from tools import test_levels
        with patch.object(test_levels.sys, "platform", "win32"), \
                patch.object(test_levels, "snapshot", side_effect=AssertionError), \
                patch.object(test_levels.subprocess, "run", side_effect=AssertionError):
            for suite in ("retention", "cleanup", "guide", "performance", "generations"):
                with self.subTest(suite=suite), self.assertRaisesRegex(SystemExit, "Debian"):
                    test_levels.main(["quick", "--suite", "smoke", "--suite", suite])
            with patch("builtins.print"):
                self.assertEqual(test_levels.main(["quick", "--suite", "retention", "--plan"]), 0)
                self.assertEqual(test_levels.main(["quick", "--plan"]), 0)

    def test_one_quiet_block_wraps_only_the_serial_guests_and_stops_on_a_miss(self):
        from contextlib import contextmanager
        import os
        from tools import test_levels

        events = []
        @contextmanager
        def prepare():
            events.append("build")
            try:
                yield {"ANDROBOLIC_FIXTURES": "owned"}
            finally:
                events.append("removed")

        @contextmanager
        def quiet(stage):
            events.append("enter-" + stage)
            try:
                yield
            finally:
                events.append("exit")
                os.environ["LAB_WORKERS"] = "2"

        def invoke(stage, cmd, extra=None):
            events.append(stage)
            if stage in test_levels.PROFILES:
                self.assertEqual(extra, {"ANDROBOLIC_FIXTURES": "owned"})
                self.assertEqual(cmd, ["-u", "-m", "tools.retention.run", *test_levels.PROFILES[stage]])
            return 2 if stage == stop else 0

        offline = [(key, []) for key in ("discovery", "rollback", "boundary")]
        first, second, third = list(test_levels.PROFILES)[:3]
        with patch.dict(os.environ, LAB_QUIET_STAGE="timing", LAB_WORKERS="1"), \
                patch("tools.retention.run.prepared_fixtures", prepare, create=True), \
                patch("runpy.run_path", return_value={"quiet": quiet}), patch("builtins.print") as output:
            stop = "boundary"
            self.assertEqual(test_levels.dispatch(offline, [first], invoke), 2)
            self.assertEqual(events, ["discovery", "rollback", "boundary"])
            events.clear()
            stop = second
            self.assertEqual(test_levels.dispatch(offline, [first, second, third], invoke), 2)
            self.assertEqual(events, ["discovery", "rollback", "boundary", "build", "enter-timing",
                                      first, second, "exit", "removed"])
            self.assertIn("workers after timing 2", " ".join(
                " ".join(map(str, item.args)) for item in output.call_args_list))

    def test_fixture_build_uses_the_selected_jdk_and_private_environment(self):
        import os
        from pathlib import Path
        import tempfile
        from tools.retention import run

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            java, sdk = work / "jdk", work / "sdk"
            (java / "bin").mkdir(parents=True)
            (java / "bin/javac").touch()
            sdk.mkdir()
            env = dict(JAVA_HOME=str(java), ANDROID_SDK_ROOT=str(sdk), PATH="unrelated",
                       _JAVA_OPTIONS="other", JAVA_TOOL_OPTIONS="other", JDK_JAVA_OPTIONS="other",
                       ANDROID_USER_HOME="shared", XDG_CACHE_HOME="shared", UNRELATED="ignore")
            with patch.dict(os.environ, env), patch.object(run.subprocess, "run") as call, \
                    patch("builtins.print"):
                run.build(work, work, "load", sdk / "android.jar", sdk / "tools")
            self.assertEqual(call.call_args_list[0].args[0][0], java / "bin/javac")
            self.assertEqual(call.call_args_list[-1].args[0][1], "verify")
            commands = [item.args[0] for item in call.call_args_list]
            self.assertEqual(commands[2][0], java / "bin/java")
            self.assertEqual(commands[2][-1], "org.androbolic.acceptance.ReaderPulseCheck")
            self.assertIn("ReaderPulseCheck.java", str(commands[1][-1]))
            self.assertEqual(commands[3][0], sdk / "tools/d8")
            self.assertNotIn("host-tests", str(commands[3]))
            for item in call.call_args_list:
                actual = item.kwargs["env"]
                self.assertEqual(actual["JAVA_HOME"], str(java))
                self.assertEqual(actual["PATH"].split(os.pathsep)[0], str(java / "bin"))
                self.assertFalse({"_JAVA_OPTIONS", "JDK_JAVA_OPTIONS", "UNRELATED"} & actual.keys())
                for key in ("TMPDIR", "HOME", "ANDROID_USER_HOME", "XDG_CACHE_HOME"):
                    self.assertTrue(Path(actual[key]).is_relative_to(work))
                self.assertIn("-Djava.io.tmpdir=" + actual["TMPDIR"], actual["JAVA_TOOL_OPTIONS"])

    def test_guest_entry_preserves_the_toolchain_and_propagates_a_missed_goal(self):
        from contextlib import nullcontext
        import os
        from pathlib import Path
        import tempfile
        from tools.retention import run

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            jar, tools = root / "stub.jar", root / "build-tools"
            stamps = {"ANDROBOLIC_FIXTURES": "owned"}
            with patch.dict(os.environ, JAVA_HOME=str(root), ANDROID_SDK_ROOT=str(root), PRIVATE="hidden", **stamps), \
                    patch.object(run.sys, "argv", ["run", "--ram", "1280", "--app", "clock"]), \
                    patch.object(run, "build_tools", return_value=(jar, tools)), \
                    patch.object(Path, "is_file", return_value=True), patch.object(os, "umask"), \
                    patch.object(run, "workspace", return_value=nullcontext(root)), \
                    patch.object(run, "PrivateAVD") as guest, patch.object(run, "stage_fixtures") as stage, \
                    patch.object(run, "execute", return_value={"goal_met": False}) as execute:
                self.assertEqual(run.main(), 2)
                self.assertIn(str(tools), os.environ["PATH"])
                self.assertNotIn("PRIVATE", os.environ)
                self.assertNotIn("ANDROBOLIC_FIXTURES", os.environ)
                stage.assert_called_once_with(root, stamps)
                execute.assert_called_once_with(guest.return_value, "clock", protocol.PROFILES[1280])

    def test_lab_success_needs_matching_memory_pressure_as_well_as_fewer_restarts(self):
        from tools.retention import run
        for goal, pressure in ((True, False), (False, True), (False, False), (True, True)):
            report = dict(goal_met=goal, all_reference_returns_under_pressure=pressure)
            with self.subTest(goal=goal, pressure=pressure):
                self.assertEqual(run.result_code(report), 0 if goal and pressure else 2)

    def test_failed_build_leaves_no_apk_or_private_key(self):
        from pathlib import Path
        import tempfile
        from tools.retention import run

        def stop(root, *args):
            (root / "key.pem").write_bytes(b"disposable")
            raise KeyboardInterrupt

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            with patch.object(run, "lab_directory", return_value=work), \
                    patch.object(run, "build", side_effect=stop), \
                    patch.object(run, "build_tools", return_value=("jar", "tools")), \
                    self.assertRaises(KeyboardInterrupt):
                with run.prepared_fixtures():
                    self.fail("An incomplete build cannot be used.")
            self.assertFalse(list(work.iterdir()))

    def test_fixture_handoff_is_private_digest_checked_and_cleaned(self):
        from pathlib import Path
        import tempfile
        from tools.retention import run

        def build(folder, source, name, jar, tools):
            (folder / name).mkdir()
            (folder / name / "fixture.apk").write_bytes(name.encode())
            (folder / name / "key.pem").write_bytes(b"disposable")

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            guest = work / "guest"
            guest.mkdir()
            with patch.object(run, "lab_directory", return_value=work), \
                    patch.object(run, "build", side_effect=build), \
                    patch.object(run, "build_tools", return_value=("jar", "tools"), create=True):
                with run.prepared_fixtures() as stamps:
                    source = work / stamps["ANDROBOLIC_FIXTURES"]
                    self.assertFalse(list(work.rglob("key.pem")))
                    run.stage_fixtures(guest, stamps)
                    for name in ("load", "turn"):
                        self.assertEqual((guest / name / "fixture.apk").read_bytes(), name.encode())
                    with self.assertRaises(RuntimeError):
                        run.stage_fixtures(guest, dict(stamps, ANDROBOLIC_FIXTURES="../other"))
                    (source / "load.apk").write_bytes(b"wrong")
                    with self.assertRaises(RuntimeError):
                        run.stage_fixtures(guest, stamps)
                self.assertFalse(source.exists())

    def test_lab_id_selects_a_private_pair_of_ports_and_server_or_refuses(self):
        for bad in ("", "a" * 31, "a" * 33, "Z" * 32, "1" * 32 + "\n"):
            with self.assertRaises(RuntimeError):
                protocol.endpoints(bad)
        ports = set()
        for name in ("0" * 32, "f" * 32, "1328ff49" + "0" * 24):
            console, server = protocol.endpoints(name)
            self.assertEqual(console % 2, 0)
            self.assertTrue(5554 <= console <= 5664)
            self.assertTrue(20000 <= server <= 29999)
            ports.add((console, server))
        self.assertEqual(len(ports), 3)

    def test_expect_an_active_private_dispatch_directory(self):
        from tools.retention.avd import lab_directory
        for fields in ({}, {"LAB_ID": "f" * 32, "LAB_RUN": "."}, {"LAB_ID": "bad", "LAB_RUN": "/tmp"}):
            with patch.dict("os.environ", fields, clear=True), self.assertRaises(RuntimeError):
                lab_directory()

    def test_require_the_named_guest_transport_uid_and_api(self):
        name = "and12-0123456789"
        info = ("1", "34", "0", name + "\nOK", "List of devices attached\nemulator-5578 device transport_id:5")
        self.assertEqual(protocol.authorize(name, *info, serial="emulator-5578"), "5")
        with self.assertRaises(RuntimeError):
            protocol.authorize(name, *info, serial="emulator-5580")
        for index, replacement in ((0, "0"), (1, "35"), (2, "10"), (3, "different\nOK"),
                                   (4, info[4] + "\nphysical device transport_id:6"),
                                   (4, info[4].replace("emulator-5578", "usb")),
                                   (4, info[4].replace(" device ", " offline "))):
            with self.subTest(index=index), self.assertRaises(RuntimeError):
                protocol.authorize(name, *info[:index], replacement, *info[index+1:], serial="emulator-5578")
        with self.assertRaises(RuntimeError):
            protocol.authorize("daily", *info[:3], "daily\nOK", info[4], serial="emulator-5578")

    def test_stale_mismatched_paused_or_interrupted_service_is_not_a_replay(self):
        value = "5"*32
        idle = value + " 234 320 18000 7400"
        row = idle + " paced-2m25-h4-local 2181"
        self.assertEqual(protocol.heartbeat(row, value, "234", 320, 18500), (18000, 7400, 2181))
        for bad in (row.replace("234", "235"), row.replace("320", "300"), row.replace("18000", "1"),
                    row.replace("18000", "80000"), row + " worker", "", row+"\n"+value+" truncated",
                    idle, idle + " paced 2181", idle + " paced-2m25 2181", idle + " paced-2m25-h4 2181",
                    idle + " paced-2m25-h4-local 0", idle + " paced-2m25-h4-local -5",
                    idle + " stream 1234"):
            with self.assertRaises(RuntimeError):
                protocol.heartbeat(bad, value, "234", 320, 18500)
        for last in ((950, 510), (1000, 501), (1100, 500), (1100, 490)):
            with self.assertRaises(RuntimeError):
                protocol.cpu_percent((1000, 500), last)
        self.assertEqual(protocol.cpu_percent((1000, 500), (2000, 850)), 35)

    def test_reader_fails_closed_with_separate_reasons_for_stalled_counters(self):
        for last, reason in (((10, 5, 25), "timestamp"), ((12, 4, 25), "CPU"),
                             ((12, 5, 24), "block"), ((12, 5, 25), "buffer")):
            with self.subTest(last=last), self.assertRaisesRegex(RuntimeError, reason):
                protocol.read_mib((10, 4, 24), last, minimum=1)

    def test_cpu_time_alone_cannot_confirm_memory_work_in_a_turn_or_phase(self):
        first = (2000, 610, 700)
        for last in ((2100, 620, 700), (2100, 620, 699), (2100, 610, 900), (2000, 620, 900)):
            with self.subTest(last=last), self.assertRaises(RuntimeError):
                protocol.read_mib(first, last)
        self.assertEqual(protocol.read_mib(first, (2500, 760, 718)), 1.125)
        self.assertEqual(protocol.read_mib(first, (12000, 3610, 5820), minimum=320), 320)
        with self.assertRaises(RuntimeError):
            protocol.read_mib(first, (12000, 3610, 5819), minimum=320)

    def test_each_loaded_switch_needs_fresh_reader_progress_before_the_return(self):
        from tools.retention.rehearsal import Rehearsal

        lab = Mock(target=protocol.TARGET, loaded=True, pulse=(2000, 610, 700))
        lab.check_load.side_effect = [(3100, 810, 1120), (4100, 995, 1190), (5200, 1230, 1190)]
        Rehearsal.turn(lab, lab.target, 1)
        self.assertEqual(lab.pulse, (4100, 995, 1190))
        with self.assertRaisesRegex(RuntimeError, "reader"):
            Rehearsal.turn(lab, lab.target, 2)
        lab.back.assert_called_once()

    def test_peak_requires_two_advancing_pulses_during_input_and_two_more_after_ready(self):
        token = "5" * 32

        def pulse(at, cpu, blocks):
            return f"{token} 234 320 {at} {cpu} paced-2m25-h4-local {blocks}"

        def measure(*lines, elapsed=18500):
            return protocol.heartbeat("\n".join(lines), token, "234", 320, elapsed,
                                      input_window=(13500, 16800), ready_ms=17000)

        one, two = pulse(15300, 430, 410), pulse(15600, 550, 690)
        onset, valid = pulse(17310, 620, 1010), pulse(17610, 710, 1190)
        self.assertEqual(measure(one, two, onset, valid), (17610, 710, 1190))
        self.assertEqual(measure(one, two, onset, valid, elapsed=19110), (17610, 710, 1190))
        for elapsed in (19111, 29000, 17500):
            with self.subTest(stale=elapsed), self.assertRaises(RuntimeError):
                measure(one, two, onset, valid, elapsed=elapsed)
        for bad in ((valid,), (pulse(16500, 540, 15), pulse(16950, 615, 960)),
                    (pulse(17000, 610, 899), valid), (pulse(16990, 612, 993), valid),
                    (onset, pulse(17610, 710, 1010)), (onset, pulse(17610, 620, 1190)),
                    (onset.replace("234", "235"), valid), (valid, onset)):
            with self.subTest(events=bad), self.assertRaises(RuntimeError):
                measure(one, two, *bad)
        for missing in ((), (one,), (one, pulse(16800, 510, 460)), (one, pulse(17000, 510, 460)), (pulse(13500, 120, 10), two),
                        (one, pulse(15900, 510, 410)), (one, pulse(16500, 430, 450)),
                        (one, pulse(16600, 690, 1140)), (one, two.replace("234", "235"))):
            with self.subTest(read=missing), self.assertRaises(RuntimeError):
                measure(*missing, onset, valid)
        with self.assertRaises(RuntimeError):
            protocol.heartbeat("\n".join((one, two, onset, valid)), token, "234", 320, 18500, ready_ms=17000)

    def test_reader_pulses_while_logging_the_result_do_not_prove_concurrent_input(self):
        token = "5" * 32
        def check(first, second, window):
            log = "\n".join(f"{token} 234 320 {at} {100*i} paced-2m25-h4-local {256*i}"
                            for i, at in enumerate((first, second, 18400, 18700), 1))
            return protocol.heartbeat(log, token, "234", 320, 19000, input_window=window, ready_ms=18000)
        self.assertEqual(check(15200, 16499, (13325, 16500)), (18700, 400, 1024))
        for start, end, pair in ((13325, 16500, (16600, 16900)), (13325, 16500, (15500, 16500)),
                                 (13325, 16499, (15200, 15500)), (15000, 18001, (15200, 15500))):
            with self.subTest(pair=pair), self.assertRaises(RuntimeError):
                check(*pair, (start, end))

    def test_peak_samples_the_same_sources_even_after_disabling_the_worker(self):
        from tools.retention.rehearsal import Rehearsal
        lab = Mock()
        lab.pid.return_value = ""
        lab.shell.return_value = "18.5 1"
        with patch("tools.retention.rehearsal.headroom", return_value=2000):
            self.assertIsNone(Rehearsal.check_load(lab, False, ready_ms=17000, input_window=(13500, 16900)))
        lab.logs.assert_called_once_with("LabLoad")
        lab.shell.assert_called_once_with("cat", "/proc/uptime")

    def test_peak_time_comes_from_the_current_foreground_allocation(self):
        from tools.retention.rehearsal import Rehearsal
        lab = Mock(target=protocol.TARGET, loaded=True, burst=308, pulse=(2000, 610, 700))
        lab.wait_event.return_value = ("12900", "9500", "12890")
        lab.open.side_effect = lambda size: Rehearsal.open(lab, size)
        lab.check_load.side_effect = [(14100, 810, 1120), (15000, 995, 1190)]
        with patch("tools.retention.rehearsal.time.sleep"):
            Rehearsal.turn(lab, protocol.PARTNER, 1)
            Rehearsal.turn(lab, lab.target, 1)
        self.assertEqual(lab.check_load.call_args_list[0].kwargs, {"ready_ms": 12900, "input_window": (9500, 12890)})
        self.assertIn("ready 308 ", lab.wait_event.call_args.args[1])
        lab.back.assert_called_once()

    def test_only_a_complete_and_matching_burst_is_valid(self):
        value = "7"*32
        source = value + " input 134217728 1116822187 parts 128 pause 25"
        ready = value + " ready 295 17729 from 14000 until 17720"
        end = value + " released"
        protocol.check_burst("\n".join((source, ready, end)), value, 295, 17729, (14000, 17720))
        for bad in ((end,), (ready,), (source, end, ready), (source, ready, value+" expired", end),
                    (source, ready, end, end), (source, ready.replace("295", "266"), end),
                    (source, ready.replace("17729", "17728"), end), (ready, end), (source, source, ready, end),
                    (ready, source, end), (source.replace("728", "727"), ready, end),
                    (source.replace("2187", "2186"), ready, end), (source[:-9], ready, end),
                    (source.replace("parts 128", "parts 4"), ready, end), (source[:-10], ready, end),
                    (source.replace("pause 25", "pause 100"), ready, end),
                    (source, ready.replace("17720", "17719"), end),
                    (source, ready.replace("14000", "15000"), end)):
            with self.subTest(events=bad), self.assertRaises(RuntimeError):
                protocol.check_burst("\n".join(bad), value, 295, 17729, (14000, 17720))

    def test_paced_input_requires_the_same_full_reads_even_for_warmups(self):
        token = "9" * 32
        for mib in (110, 164, 308, 326, 436):
            source = f"{token} input 134217728 1116822187 parts 128 pause 25"
            tail = f"\n{token} ready {mib} 18700 from 15525 until 18700\n{token} released"
            protocol.check_burst(source + tail, token, mib, 18700, (15525, 18700))
            for wrong in (0, 1, 4, 8, 14, 16, 32):
                with self.assertRaises(RuntimeError):
                    protocol.check_burst(source.replace("parts 128", f"parts {wrong}") + tail, token, mib, 18700, (15525, 18700))
            for invalid in (15526, 18800, 0):
                with self.assertRaises(RuntimeError):
                    protocol.check_burst(source + tail.replace("15525", str(invalid)), token, mib, 18700, (invalid, 18700))

    def test_guest_paging_stats_are_differences_not_identifiers_or_exit_causes(self):
        base = ("pgmajfault 15\nworkingset_refault_file 130\npswpin 310\npswpout 92\n"
                "irrelevant 90\nworkingset_refault_anon 999")
        current = "pswpin 355\npswpout 117\npgmajfault 26\nworkingset_refault_file 183\n"
        diff = protocol.paging_delta(base, current)
        self.assertEqual(diff, dict(pgmajfault=11, workingset_refault_file=53, pswpin=45, pswpout=25))
        self.assertEqual(protocol.paging_delta(current, current), dict.fromkeys(diff, 0))

    def test_guest_paging_is_unknown_on_missing_access_rotation_or_ambiguity(self):
        sample = "pgmajfault 5\nworkingset_refault_file 13\npswpin 51\npswpout 29\n"
        for bad in ("", "Permission denied", sample.replace("pswpin 51", "missing 40"),
                    sample + "pgmajfault 19", sample + "pswpout ?", sample.replace("51", "-1"),
                    sample.replace("29", "0" * 100), sample.replace("13", str(2**64))):
            with self.subTest(sample=bad):
                self.assertIsNone(protocol.paging_delta(bad, sample))
                self.assertIsNone(protocol.paging_delta(sample, bad))
        self.assertIsNone(protocol.paging_delta(sample, sample.replace("51", "50")))

    def test_guest_paging_reads_only_the_connected_guest_and_ignores_failed_output(self):
        from tools.retention.rehearsal import Rehearsal
        lab = Mock()
        lab.guest.run.return_value = Mock(returncode=1, stdout="pgmajfault 5")
        self.assertEqual(Rehearsal.paging(lab), "")
        lab.guest.run.assert_called_once_with("shell", "cat", "/proc/vmstat")
        lab.guest.run.return_value = Mock(returncode=0, stdout="pgmajfault 10\n")
        self.assertEqual(Rehearsal.paging(lab), "pgmajfault 10\n")

    def test_optional_paging_does_not_swallow_transport_errors(self):
        from subprocess import TimeoutExpired
        from tools.retention.rehearsal import Rehearsal
        lab = Mock()
        for error in (TimeoutExpired("adb", 30), RuntimeError("Private server stopped")):
            lab.guest.run.side_effect = error
            with self.subTest(error=type(error)), self.assertRaises(type(error)):
                Rehearsal.paging(lab)

    def test_document_input_digest_covers_every_numbered_block(self):
        import zlib
        block = bytearray((i ^ (i >> 8)) & 255 for i in range(65536))
        digest = 0
        for index in range(2048):
            block[:2] = index.to_bytes(2, "little")
            digest = zlib.crc32(block, digest)
        self.assertEqual(protocol.INPUT_MIB, 128)
        self.assertEqual(digest, protocol.INPUT_CRC32)

    def test_sample_export_identifies_the_exact_background_workload_even_when_disabled(self):
        import json
        from pathlib import Path
        from tools.retention.rehearsal import Rehearsal

        lab = Mock(warmups=(), keep=(), checks=(), app="clock", steady=320, burst=308)
        lab.guest.root = Path("unused")
        lab.paging.return_value = ""
        stats = dict(low_memory=0, resident=20, other=0, unknown=0, available_kib_median=50000, pressure_samples=20)
        row = dict(outcomes=["resident"]*20, available_kib=[50000]*20, cpu_psi=[], memory_psi=[], swap_used_kib=[],
                   cpu_busy_percent=[], low_storage=False, system_snapshot={}, total_kib=1000000, receipt="private")
        for phase in ("before", "after", "restored"):
            lab.cli.side_effect = [stats, dict(recommendation=None, next_step="check_required_functions")]
            lab.check_load.side_effect = [(100, 10, 1), (20100, 6010, 20481)]
            with self.subTest(phase=phase), patch("androbolic.trial.load_record", return_value=row), \
                    patch("builtins.print") as output:
                Rehearsal.record(lab, 1, phase, None if phase == "before" else "baseline")
                sample, = [json.loads(c.args[1]) for c in output.call_args_list if c.args[0] == "SAMPLES"]
                self.assertEqual(sample["worker_profile"], protocol.PACE_TAG)
                self.assertEqual(sample["phase"], phase)
                self.assertEqual(sample["worker_read_mib"], 0 if phase == "after" else 1280)
                self.assertNotIn("receipt", sample)
        # Three out of four reads revisit the hot region. Only a fourth
        # of the total assures traversal of the whole buffer.
        lab.cli.side_effect = [stats, dict(recommendation=None, next_step="check_required_functions")]
        lab.check_load.side_effect = [(100, 10, 1), (20100, 6010, 20480)]
        with patch("androbolic.trial.load_record", return_value=row), patch("builtins.print") as output, \
                self.assertRaisesRegex(RuntimeError, "full buffer"):
            Rehearsal.record(lab, 1, "before")
        self.assertNotIn("SAMPLES", [c.args[0] for c in output.call_args_list])

    def test_interrupted_measurement_rolls_back_and_rechecks_prior_to_propagating(self):
        from tools.retention.rehearsal import Rehearsal
        lab = Mock(target=protocol.TARGET, keep=())
        lab.choice = "test"
        lab.record.side_effect = ["b1", KeyboardInterrupt]
        lab.cli.side_effect = [
            {"action": "disable-user", "package": protocol.WORKER, "plan_id": "test",
             "protected_packages": [protocol.TARGET, protocol.PARTNER]},
            {"status": "disabled", "receipt": "example"},
            {"status": "restored", "home_check": "matches"},
            {"state_verified": True, "home_resolution": "matches"},
        ]
        lab.pid.return_value = ""
        with self.assertRaises(KeyboardInterrupt):
            Rehearsal.cycle(lab, 1)
        self.assertEqual([call.args[0] for call in lab.cli.call_args_list],
                         ["cleanup-plan", "cleanup", "rollback", "rollback-check"])
        self.assertEqual(lab.cli.call_args.args[1:], ("test", "example"))
        lab.start_worker.assert_not_called()

    def test_scan_checks_the_unnamed_competitor_before_the_explicit_lab_trial(self):
        from tools.retention.rehearsal import Rehearsal
        lab = Mock(warmups=(110, 164), keep=("--keep-package", protocol.TARGET))
        lab.choice = "test"
        lab.guest.total_kib = 1505216
        review = dict(package=protocol.WORKER, decision="review_only", pss_kib=[221000, 225000],
                      reasons=["large_pss_under_pressure"], cpu_percent=[20, 25, 30])
        observed = dict(next_step="review_memory_app", recommendation=None, memory_review=review,
                        live_writes=False, memory_signal="observed",
                        resource_snapshots=[dict(total_kib=lab.guest.total_kib)]*2)
        named = dict(next_step="record_baseline", recommendation=dict(next_plan="cleanup-plan", package=protocol.WORKER))
        lab.cli.side_effect = [observed, named]
        Rehearsal.scan(lab)
        self.assertEqual(lab.cli.call_args_list[0].args, ("guide", "test", "--symptom", "reload", *lab.keep))
        self.assertIn("--unused-package", lab.cli.call_args_list[1].args)
        absent = {k: v for k, v in observed.items() if k != "memory_review"}
        for bad in (absent, dict(observed, memory_review={}),
                    dict(observed, next_step="review_reload_pressure"),
                    dict(observed, memory_signal="not_observed"),
                    dict(observed, memory_review={**review, "pss_kib": [221000, None]}),
                    dict(observed, memory_review={**review, "pss_kib": [1, 1]}),
                    dict(observed, memory_review={**review, "pss_kib": [221000, 150521]}),
                    dict(observed, memory_review={**review, "pss_kib": [1505217, 227000]}),
                    dict(observed, resource_snapshots=[dict(total_kib=1400000)]*2),
                    dict(observed, resource_snapshots=[]),
                    dict(observed, recommendation=named["recommendation"]),
                    dict(observed, memory_review={**review, "package": protocol.PARTNER}),
                    dict(observed, memory_review={**review, "next_plan": "cleanup-plan"}),
                    dict(observed, live_writes=True)):
            lab.cli.reset_mock()
            lab.cli.side_effect = [bad, named]
            with self.assertRaises(RuntimeError):
                Rehearsal.scan(lab)
            lab.cli.assert_called_once()
        lab.cli.side_effect = [dict(absent, next_step="review_reload_pressure"), named]
        with patch("builtins.print") as output:
            Rehearsal.scan(lab)
        self.assertIn("abstained", output.call_args_list[0].args)

    def test_refuse_a_plan_for_a_different_package_or_missing_protection(self):
        from tools.retention.rehearsal import Rehearsal
        for package, keep in ((protocol.WORKER, [protocol.TARGET]),
                              (protocol.TARGET, [protocol.TARGET, protocol.PARTNER])):
            lab = Mock(target=protocol.TARGET, keep=())
            lab.cli.return_value = dict(action="disable-user", package=package, protected_packages=keep)
            with self.assertRaises(RuntimeError):
                Rehearsal.cycle(lab, 1)
            lab.cli.assert_called_once()
            self.assertEqual(lab.cli.call_args.args[0], "cleanup-plan")
            lab.start_worker.assert_not_called()

    def test_boot_dialog_selects_only_one_system_wait_button_in_bounds(self):
        title = "=Window{a55 u0 Application Not Responding: com.android.systemui}"
        xml = ('<hierarchy><node package="android" text="Wait" enabled="true" '
               'clickable="true" bounds="[15,280][295,322]"/></hierarchy>')
        self.assertEqual(protocol.boot_wait(title, xml), (155, 301))
        identified = xml.replace('text="Wait"', 'text="Wait" resource-id="android:id/aerr_wait"')
        for component in ("system", "android", "com.android.launcher3", "com.android.phone"):
            startup = title.replace("com.android.systemui", component)
            self.assertEqual(protocol.boot_wait(startup, identified), (155, 301))
            self.assertIsNone(protocol.boot_wait(startup, xml))
        for component in ("org.another.app", "com.android.unknown", "system extra"):
            self.assertIsNone(protocol.boot_wait(title.replace("com.android.systemui", component), identified))
        for window in (title.replace("systemui", "other"), title.replace(" u0 ", " u1 "), "=null"):
            self.assertIsNone(protocol.boot_wait(window, xml))
        for bad in (xml.replace("android", "fake"), xml.replace("Wait", "Close app"),
                    xml.replace("15,280", "-15,280"), xml.replace("295,322", "950,330"),
                    xml.replace("true", "false"), "<hierarchy>" + 2 * xml + "</hierarchy>", "<oops>"):
            self.assertIsNone(protocol.boot_wait(title, bad))

    def test_direct_writes_are_bound_to_the_previously_verified_transport(self):
        from tools.retention.avd import PrivateAVD
        from pathlib import Path
        guest = object.__new__(PrivateAVD)
        guest.server = Mock()
        guest.server.poll.return_value = None
        guest.root = Path("unused")
        guest.adb_port = 20456
        guest.serial = "emulator-5578"
        guest.transport = None
        actions = (("install", "fixture.apk"), ("uninstall", protocol.WORKER),
                   ("shell", "am", "start"), ("shell", "input", "tap"))
        with patch("tools.retention.avd.subprocess.run") as run:
            for command in actions:
                with self.assertRaises(RuntimeError):
                    guest.run(*command)
            run.assert_not_called()
            guest.transport = "453"
            for command in actions:
                guest.run(*command)
                self.assertEqual(run.call_args.args[0], ["adb", "-P", "20456", "-t", "453", *command])

    def test_interrupted_apply_reopens_journal_for_only_the_expected_load(self):
        from tools.retention.rehearsal import Rehearsal
        for package in (protocol.WORKER, protocol.TARGET):
            lab = Mock(target=protocol.TARGET, keep=())
            lab.choice = "test"
            lab.cli.side_effect = [
                {"action": "disable-user", "package": protocol.WORKER, "plan_id": "test",
                 "protected_packages": [protocol.TARGET, protocol.PARTNER]},
                KeyboardInterrupt,
                {"outcome": "verified", "active_receipt": "owned", "package": package},
                {"status": "restored", "home_check": "matches"},
                {"state_verified": True, "home_resolution": "matches"},
            ]
            with self.assertRaises(KeyboardInterrupt if package == protocol.WORKER else RuntimeError):
                Rehearsal.cycle(lab, 1)
            called = ["cleanup-plan", "cleanup", "cleanup-plan"]
            if package == protocol.WORKER:
                called += ["rollback", "rollback-check"]
            self.assertEqual([call.args[0] for call in lab.cli.call_args_list], called)
            lab.start_worker.assert_not_called()

    def test_validate_workspace_before_cleaning_and_verify_removal_on_errors(self):
        from pathlib import Path
        import os
        from tools.retention.run import dispose
        root = Path.cwd()
        owned = root.lstat()
        workspace = Mock()
        workspace.name = str(root)
        with patch("tools.retention.run.wait_helpers") as helpers:
            with self.assertRaises(RuntimeError):
                dispose(workspace, root, os.stat_result([0]*10))
            workspace.cleanup.assert_not_called()
            helpers.side_effect = RuntimeError("Still active")
            with self.assertRaises(RuntimeError):
                dispose(workspace, root, owned)
            workspace.cleanup.assert_not_called()
            helpers.side_effect = None
            with self.assertRaisesRegex(RuntimeError, "not removed"):
                dispose(workspace, root, owned)
            workspace.cleanup.assert_called_once()

    def test_wait_for_a_stable_desktop_even_on_slow_cold_boot(self):
        from tools.retention.avd import PrivateAVD
        guest = Mock()
        guest.shell.side_effect = ["mCurrentFocus=null"]*3 + [
            "mCurrentFocus=Window{111 u0 initial}",
            "mCurrentFocus=Window{abc u0 home}",
            "mCurrentFocus=Window{abc u0 home}",
        ]
        with patch("tools.retention.avd.time.sleep"):
            PrivateAVD.settle(guest)
        self.assertEqual(guest.shell.call_count, 6)
        guest.run.assert_not_called()

    def test_choose_an_independent_fixed_peak_before_boot_without_tuning_to_results(self):
        for ram, peak in ((1536, 436), (1280, 308)):
            self.assertEqual(protocol.profile(ram, None), protocol.PROFILES[ram])
            self.assertEqual(protocol.profile(ram, peak), protocol.PROFILES[ram])
        steady, burst, warmups = protocol.profile(1280, 326)
        self.assertEqual((steady, burst), (320, 326))
        self.assertEqual(warmups, (*protocol.PROFILES[1280][2], 312, 320))
        for ram, mb in ((1536, 326), (1280, 436), (1280, 344), (1280, -1), (1024, 308)):
            with self.assertRaises(RuntimeError):
                protocol.profile(ram, mb)

    def test_only_stock_scenarios_are_available_and_clock_protects_alarms(self):
        from tools.retention.rehearsal import Rehearsal

        guest = Mock()
        guest.shell.return_value = "same-boot"
        for app, package in (("files", "com.android.documentsui"), ("clock", "com.android.deskclock")):
            lab = Rehearsal(guest, *protocol.PROFILES[1536], app=app)
            self.assertEqual(lab.target, package)
            self.assertTrue(lab.component.startswith(package + "/"))
            self.assertIn(package, lab.keep)
            self.assertIn(protocol.PARTNER, lab.keep)
            self.assertNotIn(protocol.WORKER, lab.keep)
            self.assertEqual("alarm" in lab.keep, app == "clock")
            self.assertEqual("alarm=unchecked" in lab.checks, app == "clock")
        with self.assertRaises(RuntimeError):
            Rehearsal(guest, *protocol.PROFILES[1280], app="another.package/.Activity")
        guest.run.assert_not_called()

    def test_uncertain_write_never_infers_consent_or_reports_success_and_disposes_the_guest(self):
        from tools.retention.rehearsal import Rehearsal
        from tools.retention.run import execute

        guest = Mock()
        guest.ram = 1280
        guest.shell.return_value = "same-boot"
        lab = Rehearsal(guest, *protocol.PROFILES[1280])
        lab.choice = "test"
        for method in ("install", "prime", "start_worker", "check_load", "foreground", "scan", "record", "uninstall"):
            setattr(lab, method, Mock())
        lab.cli = Mock(side_effect=[
            {"action": "disable-user", "package": protocol.WORKER, "plan_id": "test",
             "protected_packages": [protocol.TARGET, protocol.PARTNER]},
            RuntimeError("Lost connection"),
            {"outcome": "unverified", "active_receipt": "owned", "package": protocol.WORKER},
            RuntimeError("Confirmation required"),
        ])
        with patch("tools.retention.run.Rehearsal", return_value=lab), patch("tools.retention.rehearsal.time.sleep"), \
                self.assertRaisesRegex(RuntimeError, "Confirmation required"):
            execute(guest, "files", protocol.PROFILES[1280])
        self.assertEqual([call.args[0] for call in lab.cli.call_args_list],
                         ["cleanup-plan", "cleanup", "cleanup-plan", "rollback"])
        self.assertEqual(lab.cli.call_args.args, ("rollback", "test", "owned"))
        lab.record.assert_called_once_with(1, "before")
        lab.start_worker.assert_called_once()
        lab.uninstall.assert_called_once()
        guest.close.assert_called_once()

    def test_guest_memory_snapshot_waits_for_swap_and_rejects_an_inconsistent_boot(self):
        from tools.retention.rehearsal import Rehearsal

        lab = Mock()
        lab.swap_total = None
        values = "MemAvailable: 600000 kB\nSwapTotal: 935372 kB\nSwapFree: 915372 kB"
        lab.shell.side_effect = [values.replace("935372", "0").replace("915372", "0"), values, values,
                                 values.replace("935372", "925372")]
        with patch("tools.retention.rehearsal.time.sleep") as pause:
            Rehearsal.memory(lab, initial=True)
        pause.assert_called_once()
        self.assertEqual(lab.swap_total, 935372)
        Rehearsal.memory(lab)
        with self.assertRaises(RuntimeError):
            Rehearsal.memory(lab)

    def test_no_contact_or_cleanup_probe_when_an_unrelated_listener_blocks_boot(self):
        from tools.retention.avd import PrivateAVD
        from tools.retention.run import execute

        guest = object.__new__(PrivateAVD)
        guest.workers = []
        guest.ports = (5558, 5559, 26678)
        with patch("tools.retention.avd.signal"), patch("tools.retention.avd.time.sleep"), \
                patch("tools.retention.avd._free", return_value=False) as free, \
                patch("tools.retention.avd.socket.socket") as socket, \
                self.assertRaisesRegex(RuntimeError, "three free"):
            socket.return_value.__enter__.return_value.connect_ex.return_value = 0
            execute(guest, "files", protocol.PROFILES[1280])
        free.assert_called_once_with(5558)
        socket.assert_not_called()

    def test_partial_start_teardown_only_checks_the_port_it_started_without_connecting(self):
        from tools.retention.avd import PrivateAVD
        guest = object.__new__(PrivateAVD)
        guest.server = Mock()
        guest.server.poll.return_value = 1
        guest.workers = [guest.server]
        guest.ports = (5558, 5559, 26678)
        guest.adb_port = 26678
        with patch("tools.retention.avd.signal"), patch("tools.retention.avd.time.sleep"), \
                patch("tools.retention.avd.socket.socket") as socket:
            sock = socket.return_value.__enter__.return_value
            guest.close()
            sock.connect_ex.assert_not_called()
            sock.bind.assert_called_once_with(("127.0.0.1", guest.adb_port))

    def test_loss_lookback_excludes_a_previous_process_with_the_same_pid_and_uid(self):
        from datetime import datetime
        from tools.retention.rehearsal import Rehearsal
        lab = Mock()
        earlier = ("Kill 'org.androbolic.acceptance' (135), uid 10555, oom_score_adj 200 to free "
                   "240690kB rss, 61412kB swap; reason: device is not responding")
        # Simulate the Android log reader with a stale matching row just before the cutoff.
        def logs(*args):
            if "-T" in args and args[args.index("-T") + 1] == "'2026-03-01 00:00:00.000'":
                return ""
            return earlier
        lab.shell.side_effect = logs
        log = Rehearsal.logs(lab, "lowmemorykiller", since=datetime(2026, 3, 1))
        self.assertIsNone(protocol.worker_signal(log, "135", 10555))
        self.assertEqual(Rehearsal.logs(lab, "LabLoad"), earlier)
        lab.shell.assert_called_with("logcat", "-b", "main", "-d", "-v", "raw", "-s", "LabLoad:I")

    def test_low_swap_diagnostic_keeps_only_the_watermark_and_bounded_numbers(self):
        intro = f"Kill '{protocol.WORKER}' (135), uid 10555, oom_score_adj 200 to free 240690kB rss, 61412kB swap; reason: "
        data = intro + "min watermark is breached and swap is low (7104kB < 42000kB)"
        self.assertEqual(protocol.low_swap_detail(data, "135", 10555), ("min", 7104, 42000))
        for bad in (data + "\n" + data, data + "\n" + intro + "anything", data + " extra", data.replace("min", "raw"),
                    data.replace("7104kB", "42000kB"), data.replace("42000kB", "1" * 24 + "kB"),
                    data.replace("135)", "136)"), data.replace("10555", "10556"), data.replace("7104kB", "-1kB")):
            with self.subTest(message=bad):
                self.assertIsNone(protocol.low_swap_detail(bad, "135", 10555))

    def test_loss_context_is_a_fixed_category_for_the_matching_lab_worker_only(self):
        intro = f"Kill '{protocol.WORKER}' (135), uid 10555, oom_score_adj 200 to free 240690kB rss, 61412kB swap; reason: "
        for detail, category in (("device is not responding", "critical_stall"),
                                 ("min watermark is breached even after kill", "pressure_after_kill"),
                                 ("low watermark is breached and thrashing (128%)", "cache_thrashing"),
                                 ("device is in direct reclaim and thrashing (140%)", "direct_reclaim"),
                                 ("high watermark is breached and swap is low (20kB < 25kB)", "low_swap")):
            with self.subTest(category=category):
                data = intro + detail
                self.assertEqual(protocol.worker_signal(data, "135", 10555), category)
                for bad in (data + "\n" + data, data.replace("135)", "136)"), data.replace("10555", "10556"),
                            data.replace(protocol.WORKER, "another.app"), data + " extra", "", intro + "other detail"):
                    self.assertIsNone(protocol.worker_signal(bad, "135", 10555))

    def test_an_interrupted_background_load_checks_only_its_own_exit_before_refusing(self):
        from datetime import datetime, timedelta
        from tools.retention.rehearsal import Rehearsal

        lab = Mock()
        lab.pid.return_value = ""
        lab.process = "135"
        lab.logs.return_value = ""
        lab.worker_uid = 10555
        lab.worker_since = datetime(2026, 1, 1, 8)
        lab.shell.return_value = "2026-01-01T08:00:10"
        first_second = (lab.worker_since + timedelta(milliseconds=500), "135")
        old = (lab.worker_since - timedelta(days=1), "135")
        recent = (lab.worker_since + timedelta(seconds=5), "135")
        future = (lab.worker_since + timedelta(days=1), "135")
        other = (recent[0], "136")
        for before, after, code in (({}, {recent: 3}, 3), ({old: 5}, {recent: 3, old: 5}, 3),
                                    ({}, {first_second: 3}, 3),
                                    ({old: 3}, {old: 3}, None), ({}, {old: 3}, None),
                                    ({}, {future: 3}, None), ({}, {other: 3}, None),
                                    ({}, {recent: 3, other: 2}, None), (None, {recent: 3}, None),
                                    ({old: 3}, {recent: 3}, None), ({}, None, None)):
            lab.logs.reset_mock()
            lab.worker_exits = before
            with self.subTest(before=before, after=after), \
                    patch("tools.retention.rehearsal.headroom", return_value=2000), \
                    patch("androbolic.observation.app_exit_snapshot", return_value=after) as history, \
                    self.assertRaisesRegex(RuntimeError, rf"service.*code: {code}\."):
                Rehearsal.check_load(lab, True)
            history.assert_called_once_with(lab, protocol.WORKER, lab.worker_uid, main_only=True)
            lab.shell.assert_called_with("date", "+%Y-%m-%dT%H:%M:%S")
            if code == 3 and first_second not in after:
                lab.logs.assert_called_once_with("lowmemorykiller", since=lab.worker_since + timedelta(seconds=1))
            else:
                lab.logs.assert_not_called()

    def test_wait_for_a_transitional_window_only_before_answering_a_prompt(self):
        from tools.retention.rehearsal import Rehearsal

        lab = Mock()
        lab.target = protocol.TARGET
        lab.component = protocol.FILES
        wanted = "mCurrentFocus=Window{1b u0 " + protocol.FILES + "}"
        lab.shell.side_effect = ["mCurrentFocus=null",
                                 "mCurrentFocus=Window{ed u0 Splash Screen " + protocol.TARGET + "}", wanted]
        with patch("tools.retention.rehearsal.time.sleep") as pause:
            Rehearsal.wait_focus(lab, protocol.TARGET)
        self.assertEqual(pause.call_count, 2)
        for other in ("mCurrentFocus=Window{ab u0 Application Not Responding: com.android.systemui}",
                      wanted.replace("FilesActivity", "DifferentActivity"),
                      wanted.replace(" u0 ", " u1 "), wanted + "\n" + wanted, "Permission Denial"):
            lab.shell.reset_mock()
            lab.shell.side_effect = [other, wanted]
            with self.assertRaises(RuntimeError):
                Rehearsal.wait_focus(lab, protocol.TARGET)
            lab.shell.assert_called_once_with("dumpsys", "window", "displays")
