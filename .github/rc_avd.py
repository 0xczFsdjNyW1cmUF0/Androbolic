"""Opt-in RC rehearsal on a single disposable API 34 runner, never a device flow."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import time

from pressure_trial import PACKAGE, Trial, disabled, focus, guided, validate_window, verify_snapshots

OP = "RUN_ANY_IN_BACKGROUND"


@contextmanager
def restricted(cli, choice, guard, protections=("--keep-function", "home", "--keep-function", "notifications")):
    """Only restore a verified operation on this disposable package."""
    options = (choice, PACKAGE, *protections)

    def expected(data):
        return isinstance(data, dict) and data.get("package") == PACKAGE and data.get("operation") == OP

    def undo(receipt):
        guard()
        result = cli("rollback", choice, receipt)
        if (not expected(result) or result["status"] != "restored" or result["restored_state"] != "allow"
                or result["home_check"] != "matches"):
            raise ValueError("background trial or Home was not restored")

    guard()
    plan = cli("background-plan", *options)
    if not expected(plan) or plan["previous_state"] != "allow" or plan["value"] != "ignore":
        raise ValueError("unexpected background plan")
    guard()
    try:
        change = cli("background", *options, "--confirm", plan["plan_id"])
        if (not expected(change) or change.get("status") != "changed"
                or not isinstance(change.get("receipt"), str) or not change["receipt"].strip()):
            raise ValueError("unverified background change, discard disposable guest")
    except (RuntimeError, ValueError, KeyboardInterrupt):
        guard()
        active = cli("cleanup-plan", choice)
        if (expected(active) and active.get("outcome") == "verified"
                and isinstance(active.get("active_receipt"), str) and active["active_receipt"].strip()
                and "recovery_blocked" not in active):
            undo(active["active_receipt"])
        raise
    try:
        yield
    finally:
        undo(change["receipt"])


def check_appop(guest, mode, *, restored=False):
    """Check Android independently of the CLI response and reject UID overrides."""
    guest.check_state(False)
    matches = re.findall(r"^package:" + re.escape(PACKAGE) + r" uid:(1\d{4})$",
                         guest.read("pm", "list", "packages", "--user", "0", "-U"), re.M)
    if len(matches) != 1:
        raise ValueError("fixture UID unavailable")
    args = ("cmd", "appops", "get", "--user", "0")
    default = "No operations.\nDefault mode: allow"
    uid = guest.read(*args, matches[0], OP)
    package = guest.read(*args, PACKAGE, OP)
    pruned = restored and mode == "allow" and package == default
    if uid != default or not (pruned or re.fullmatch(OP + ": " + mode + r"(?:; .*)?", package)):
        raise ValueError("expected an explicit fixture mode and no UID override")


def stop_worker(guest):
    guest.guard()
    guest.read("am", "force-stop", "--user", "0", PACKAGE)
    guest.await_exit(PACKAGE)
    guest.check_state(False)


def appops(guest, choice):
    guest.mb = 0
    try:
        # The test app notes its own operation. It never sets an AppOps mode.
        guest.start_worker(note_op=True)
        check_appop(guest, "allow")
        row = guest.scan(choice, "background")
        if row["next_plan"] != "background-plan" or row["decision"] != "check_notifications_and_sync":
            raise ValueError("sustained CPU did not yield an eligible package-only plan")
        protections = guided(guest, choice, unused=False)
        with restricted(guest.host.cli, choice, guest.guard, protections):
            check_appop(guest, "ignore")
            running = guest.pid(PACKAGE) == guest.worker
        check_appop(guest, "allow", restored=True)
        print("PASS RC AppOps package allow -> ignore -> allow, UID and Home unchanged.",
              "Original process still present under restriction:", running)
    finally:
        stop_worker(guest)


def memory_load(total, available):
    # Bound one fixture to 40% of the guest and leave at least 10% available at allocation.
    size = min(1024, total * 2 // 5, available - max(200, total // 10))
    if not 0 < available <= total or size * 10 < total:
        raise ValueError("insufficient headroom for a memory-only trial")
    return size


def _reserve(guest, mixed):
    return max(128 if mixed and guest.api == 25 else 200, guest.total // 10)


def calibrate(guest, *, mixed=False, check_loaded=None):
    """Measure reclaimed page cache before fixing one allocation for both cycles."""
    total = guest.total
    reserve = _reserve(guest, mixed)

    def limit(idle):
        if not mixed:
            return memory_load(total, idle - 48)
        if guest.api not in (25, 34) or not 0 < idle <= total:
            raise ValueError("unexpected mixed-load guest")
        # On API 34 both switch targets can still be resident at replay.
        # Leave room for them before locking one size across all six phases.
        cap = min(768, total // 2) if guest.api == 25 else min(1024, total // 3)
        size = min(cap, idle - reserve - 32)
        if size < 64 or size * 10 < total:
            raise ValueError("insufficient headroom for a mixed trial")
        return size

    # The protected pilot runs longer than the original quick calibration.
    floor = total // 10 if check_loaded is None else (total + 9) // 10
    ceiling = 20 if check_loaded is None else 15
    max_size = total
    size = limit(guest.available())
    candidates = []
    for _ in range(3):
        guest.mb = size
        readings = []
        try:
            if mixed:
                guest.start_worker(stream=True)
            else:
                guest.start_worker(cpu=False)
            for batch in range(1 if check_loaded is None else 2):
                if batch:
                    # The cache can still be shrinking during a real scan. Observe
                    # the same worker on both sides, before taking any timings.
                    check_loaded()
                for _ in range(3):
                    time.sleep(2)
                    guest.heartbeat()
                    readings.append(guest.available())
        finally:
            stop_worker(guest)
        idle = guest.available()
        # pidof can report exit before the kernel has released all shared pages.
        for _ in range(5):
            if idle >= min(readings) + size - 48:
                break
            time.sleep(1)
            idle = guest.available()
        print("RC_CALIBRATION", size, readings, idle)
        # Select a tested allocation, not a pressure verdict. The scanner uses its
        # own two snapshots and each timing phase checks all five observations.
        late = readings[-3:]
        middle = sorted(late)[1]
        low = min(readings)
        if (low >= floor and idle - middle >= floor
                and idle - size >= reserve):
            candidates.append(size)
            if (max(late) + 1) * 100 <= total * ceiling:
                return size
        # Aim for 14%, leaving margin to either side. Never add pages to a live worker.
        if check_loaded is not None and low < floor:
            # Even one low reading disqualifies this size and larger ones,
            # including any earlier candidate. Keep the missing reserve free.
            max_size = min(max_size, size - (floor - low))
            candidates = [v for v in candidates if v <= max_size]
            middle = low
        target = size + middle - total * 14 // 100
        updated = min(target, limit(idle), max_size)
        if updated == size or updated * 10 < total or mixed and updated < 64:
            break
        size = updated
    if not candidates:
        raise ValueError("no verified memory load within the fixture budget")
    return candidates[-1]


def comparable(row, total, *, loaded):
    values = row["available_mib"]
    # Both readings were rounded down to MiB. Never confirm a phase if its
    # real KiB value could lie on the other side of the pressure threshold.
    return (len(values) == 5 and 0 <= row["cpu_percent"] < 10
            and all(0 < value <= total and (5 * (value + 1) <= total if loaded else 5 * value > total)
                    for value in values))


def require_headroom(guest, *, mixed=False):
    needed = guest.mb + _reserve(guest, mixed)
    readings = []
    for _ in range(5):
        readings.append(guest.available())
        if readings[-1] >= needed:
            return
        time.sleep(1)
    if mixed:
        print("MIXED_INSUFFICIENT_HEADROOM", guest.api, needed, readings)
    raise ValueError("insufficient headroom to repeat the calibrated load")


def memory_evidence(result, total, *, unused):
    rows = [r for r in result["findings"] if r["package"] == PACKAGE]
    if len(rows) != 1 or result["live_writes"] is not False or result["speedup_measured"] is not False:
        return False
    row, snapshots = rows[0], result["resource_snapshots"]
    expected = ("cleanup-plan", "confirm_unused_app") if unused else (None, "review_only")
    return (row["reasons"] == ["large_pss_under_pressure"]
            and (row["next_plan"], row["decision"]) == expected
            and len(row["cpu_percent"]) == 3 and all(0 <= v < 10 for v in row["cpu_percent"])
            and len(snapshots) == len(row["pss_kib"]) == len(row.get("pss_sources", [])) == 2
            and all(source in ("compact", "local_summary") for source in row["pss_sources"])
            and all(type(size) is int and s["total_kib"] // 1024 == total
                    and type(s["available_kib"]) is int and 0 < 5 * s["available_kib"] <= s["total_kib"]
                    and 10 * size >= s["total_kib"] >= size for size, s in zip(row["pss_kib"], snapshots)))


def scan_memory(guest, choice, unused):
    flags = ("--unused-package", PACKAGE, "--keep-function", "home") if unused else ()
    # A compact memory dump can be incomplete while processes are starting.
    # Retain both observations. Never retry a wrong action or a conflicting reading.
    for attempt in range(2):
        result = guest.scan_result(choice, "memory-unused" if unused else "memory-review", *flags)
        guest.heartbeat()
        if result["live_writes"] is not False or result["speedup_measured"] is not False:
            raise ValueError("unexpected claim or write in read-only scan")
        if memory_evidence(result, guest.total, unused=unused):
            return True
        if any(r["package"] == PACKAGE for r in result["findings"]):
            raise ValueError("memory-only pressure or review policy not verified")
        if attempt:
            print("RC memory evidence inconclusive. No fixture recommendation verified.")
            return False
        print("RC memory preflight had no sustained finding. Resampling once before any change.")


def verify_recovery(result, boot, functions=("home",)):
    if (result["state_verified"] is not True or result["live_writes"] is not False
            or result["home_resolution"] != "matches" or result["boot_comparability"] != boot
            or result["result"] != "check_required_functions"
            or result["functional_checks"] != dict.fromkeys(functions, "unchecked")):
        raise ValueError("recovery, restart or owner check status unverified")
    print("PASS RC read-only restoration recheck", boot, "Home resolver matched. Owner checks unchecked.")


def recheck(cli, choice, paths, boot):
    verify_recovery(cli("trial-recheck", choice, paths[0], paths[-1]), boot)


def check_receipt(cli, choice, restored_path):
    receipt = json.loads(Path(restored_path).read_text(encoding="utf-8"))["receipt"]
    verify_recovery(cli("rollback-check", choice, receipt), "unknown")


def single_transport(listing):
    lines = [row.split() for row in listing.splitlines() if row.strip()]
    if (len(lines) != 2 or lines[0] != ["List", "of", "devices", "attached"]
            or lines[1][:2] != ["emulator-5554", "device"]):
        raise ValueError("expected exactly one disposable emulator")
    ids = [part.partition(":")[2] for part in lines[1] if part.startswith("transport_id:")]
    if len(ids) != 1 or not re.fullmatch(r"[1-9]\d*", ids[0]):
        raise ValueError("ambiguous emulator transport")
    return ids[0]


def runner_transport(host, api):
    if (os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RC_TRIAL") != "yes"
            or host.SERIAL != "emulator-5554" or api != 34):
        raise ValueError("use only the dedicated API 34 rehearsal")
    return single_transport(host.invoke("adb", "devices", "-l").stdout)


def ready_home(guest):
    """Wait for two consistent foreground observations on the isolated launcher."""
    package, _, component = guest.home.partition("/")
    stable = 0
    for attempt in range(25):
        if attempt in (0, 6, 16):
            guest.guard()
            guest.read("input", "keyevent", "224")  # WAKEUP has no effect on an awake screen.
            guest.read("input", "keyevent", "3")    # HOME on the credential-free disposable image.
        time.sleep(2)
        # On Nougat mCurrentFocus is printed in the windows section.
        section = "windows" if getattr(guest, "api", 34) == 25 else "displays"
        text = guest.read("dumpsys", "window", section)
        rows = re.findall(r"^[ \t]*mCurrentFocus=([^\r\n]+)", text, re.M)
        try:
            focus(text, package, component)
        except ValueError:
            stable = 0
            if attempt in (0, 6, 16, 24):
                print("RC waiting for Home, live focus count:", len(rows), "null:", rows.count("null"),
                      "launcher:", any(" " + package + "/" in row for row in rows),
                      "dialog:", any("Application " in row for row in rows),
                      "keyguard:", any("Keyguard" in row or "LockScreen" in row for row in rows))
        else:
            stable += 1
            if stable == 2:
                return
    raise ValueError("no stable foreground Home on the dedicated AVD")


def ready_tasks(guest):
    # An unmeasured launch can race first boot. Never discard or repeat a timing phase.
    ready_home(guest)
    try:
        return guest.preflight()
    except ValueError:
        print("RC initial unmeasured preflight failed. Recheck Home and launch eligibility once.")
        ready_home(guest)
        return guest.preflight()


class Rehearsal(Trial):
    def __init__(self, host, api, avd):
        self.transport = runner_transport(host, api)
        super().__init__(host, api, avd)

    def guard(self):
        if runner_transport(self.host, self.api) != self.transport:
            raise ValueError("disposable transport changed")
        super().guard()

    def phase(self, tasks, name, loaded):
        ready_home(self)
        return super().phase(tasks, name, loaded)


def restart(guest):
    """Restart only the already verified CI transport after all timings and rollback."""
    host = guest.host
    if (os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RC_TRIAL") != "yes"
            or host.SERIAL != "emulator-5554" or guest.api != 34):
        raise ValueError("restart requires the dedicated disposable runner")
    guest.guard()
    transport = guest.transport
    guest.check_state(False)

    def identity():
        return (guest.read("getprop", "ro.serialno"), guest.read("getprop", "ro.build.fingerprint"),
                guest.read("settings", "--user", "0", "get", "secure", "android_id"))

    original = identity()
    guest.guard()
    if not all(original) or runner_transport(host, guest.api) != transport:
        raise ValueError("disposable target changed")
    host.invoke("adb", "-t", transport, "reboot", timeout=30)
    for _ in range(75):
        time.sleep(3)
        ready = host.shell("getprop", "sys.boot_completed", check=False)
        if ready.returncode or ready.stdout.strip() != "1":
            continue
        marker = guest.read("cat", "/proc/sys/kernel/random/boot_id")
        if marker == guest.boot:
            continue
        if not re.fullmatch(r"[a-f0-9-]{36}", marker) or identity() != original:
            raise ValueError("the original guest did not return")
        guest.transport = runner_transport(host, guest.api)
        guest.boot = marker
        guest.check_state(False)
        return host.choose()
    raise ValueError("no confirmed boot change on disposable guest")


def validate_decision(result):
    criterion = result.get("criterion")
    if (result.get("next_step") != "offer_rollback" or result.get("live_writes") is not False
            or result.get("hardware_qualified") is not False or result.get("keep_receipt") is not True
            or result.get("supporting_cycles") != 0 or result.get("active_state_verified") is not True
            or not isinstance(criterion, dict) or "checks_incomplete" not in criterion.get("issues", [])):
        raise ValueError("the active decision overlooked unchecked functions or the recovery path")


def validate_intervals(result):
    allowed = {"interval_start_drift", "interval_power_mismatch", "storage_observation_changed",
               "incomplete_exit_observations", "more_low_memory_reports", "higher_observed_charge_use",
               "larger_observed_temperature_rise"}
    if (not isinstance(result, dict)
            or set(result) != {"phases", "issues", "scope", "charge_delta_uah", "energy_saving_measured"}
            or not isinstance(result["issues"], list) or len(result["issues"]) > len(allowed)
            or any(not isinstance(issue, str) or issue not in allowed for issue in result["issues"])):
        raise ValueError("unexpected observation fields or issues")
    phases = result["phases"]
    if (result.get("scope") != "device" or result.get("energy_saving_measured") is not False
            or result.get("charge_delta_uah", 0) is not None
            or not isinstance(phases, dict) or set(phases) != {"before", "after", "restored"}):
        raise ValueError("incomplete or overstated interval observations")
    for row in phases.values():
        validate_window(row)
    missing = any(row["new_low_memory_reports"] is None for row in phases.values())
    if missing != ("incomplete_exit_observations" in result["issues"]):
        raise ValueError("exit history coverage does not match the observed phases")
    return not missing


def local_pss(guest):
    """Exercise the fallback even when Android happened to give complete compact reports."""
    from androbolic.resource_scan import process_pss

    guest.guard()
    guest.heartbeat()
    sample = process_pss(guest.read, PACKAGE, int(guest.worker))
    guest.heartbeat()
    guest.guard()
    total_kib = guest.total * 1024
    if sample is None or sample.process != PACKAGE or 10 * sample.kib < total_kib or sample.kib > total_kib:
        print("RC_LOCAL_PSS_KIB unavailable")
        return False
    print("RC_LOCAL_PSS_KIB", sample.kib)
    return True


def cycle(guest, choice, task, lab, number):
    candidate = os.environ.get("CANDIDATE_TRIAL") == "yes"
    exits_complete = None
    cli = guest.host.cli
    paths = [str(lab / f"rc-{number}-{phase}.trial.json") for phase in ("before", "after", "restored")]

    comparable_phases = {}
    screens = []

    def record(phase, path, *flags):
        row = guest.phase([task], "disabled" if phase == "after" else phase, phase != "after")[task]
        comparable_phases[phase] = comparable(row, guest.total, loaded=phase != "after")
        screens.extend(("--" + phase + "-ms", *map(str, row["screen_ms"])))
        if phase != "before" and comparable_phases["before"] and comparable_phases[phase]:
            flags += ("--same-conditions",)
        if candidate:
            flags += ("--watch-package", PACKAGE)
            if phase == "before":
                flags += ("--observe-seconds", "5")
        cli("trial-record", choice, phase, "app-start", path, "--check-function", "home=unchecked",
            *flags, "--samples-ms", *map(str, row["cold_ms"]))

    require_headroom(guest)
    try:
        guest.start_worker(cpu=False)
        review_ok = True
        if number == 1:
            review_ok = scan_memory(guest, choice, unused=False)
            guest.scan(choice, "required", "--keep-package", PACKAGE)
        unused_ok = scan_memory(guest, choice, unused=True)
        summary_ok = not candidate or local_pss(guest)
        # This separate rollback test is pre-authorised for our disposable fixture
        # only. A missing finding is never counted as a scanner recommendation.
        record("before", paths[0], "--scenario", "Cold start of " + task + " on a disposable emulator",
               "--mode", "cold", "--system", "--min-gain-ms", "100", "--min-gain-percent", "20",
               "--timing-error-ms", "10",
               "--conditions", f"API 34, fixed AVD, same {task} task, memory-only worker {guest.mb} MiB in references")
        follow = ("--baseline", paths[0])
        with disabled(cli, choice, guest.guard, ("--trial", paths[0], "--keep-function", "home")):
            pending = cli("guide", choice)
            if (pending["next_step"] != "check_active_change" or pending["recovery"] != ["cleanup-plan"]
                    or pending["recommendation"] is not None or pending["live_writes"] or "plan_id" in pending):
                raise ValueError("guide failed to prioritise an active recovery")
            print("PASS RC guide prioritised recovery")
            record("after", paths[1], *follow)
            if candidate:
                decision = cli("trial-decision", choice, paths[0], paths[1], "--history", str(lab))
                validate_decision(decision)
                print("PASS RC active decision", number, decision["next_step"])
        guest.check_state(False)
        require_headroom(guest)
        guest.start_worker(cpu=False)
        record("restored", paths[2], *follow)
        report = cli("trial-report", paths[0], paths[1], "--restored", paths[2])
        verify_snapshots(report["resource_snapshots"], guest.total, guest.source)
        if (set(report["system"]["snapshots"]) != {"before", "after", "restored"}
                or report["system"]["energy_saving_measured"] is not False):
            raise ValueError("missing system readings or unverified energy claim")
        if candidate:
            exits_complete = validate_intervals(report["intervals"])
            print("RC_WINDOWS", number, json.dumps(report["intervals"]))
        verified = (all(comparable_phases.values()) and not report.get("environment_issues")
                    and report["system"]["conditions_comparable"] is True)
        confirm = ("--same-conditions",) if verified else ()
        inside = cli("workload-check", "--device-type", "unknown", "--purpose", "everyday",
                     "--min-gain-ms", "50", "--min-gain-percent", "20", "--timing-error-ms", "10",
                     *screens, *confirm)
        if inside["rollback_verified"] or inside["hardware_qualified"] or "checks_incomplete" not in inside["issues"]:
            raise ValueError("in-app observation promoted to device verification")
        print("RC_SCREEN", number, json.dumps(inside))
        if ("checks_incomplete" not in report["criterion"]["issues"]
                or report["optimization_review"] == "benefit_observed_in_one_trial"):
            raise ValueError("unverified function treated as a measured benefit")
        recheck(cli, choice, paths, "same_boot")
        check_receipt(cli, choice, paths[-1])
        print("RC_SNAPSHOTS", number, comparable_phases, json.dumps(report["resource_snapshots"]))
    finally:
        stop_worker(guest)
    return paths, review_ok and unused_ok, exits_complete, summary_ok


def run(guest, choice, lab):
    if not isinstance(guest, Rehearsal) or guest.source != "mem_available":
        raise ValueError("use only the dedicated API 34 rehearsal")
    guest.guard()
    guest.original = guest.host.package_state()
    if guest.original not in (0, 1) or guest.pid(PACKAGE):
        raise ValueError("unexpected initial fixture state")
    guest.check_state(False)
    windows = guest.read("dumpsys", "window")
    print("RC full window dump, saved ANR:", bool(re.search(r"^[ \t]+ANR time:", windows, re.M)),
          "focus count:", len(re.findall(r"^[ \t]*mCurrentFocus\b", windows, re.M)))
    tasks = ready_tasks(guest)
    task = "files" if "files" in tasks else tasks[0]
    guest.scan(choice, "idle")
    memory_only = os.environ.get("RC_MEMORY_ONLY") == "yes"
    if not memory_only:
        appops(guest, choice)
    guest.mb = calibrate(guest)
    print("RC_LAB", guest.api, guest.total, guest.mb, task)
    first, first_ok, first_exits, first_summary = cycle(guest, choice, task, lab, 1)
    second, second_ok, second_exits, second_summary = cycle(guest, choice, task, lab, 2)
    result = guest.host.cli("trial-series", "--cycle", *first, "--cycle", *second)
    if (result["verdict"] not in ("inconclusive", "regression") or len(result["cycles"]) != 2
            or result["live_writes"] or result["hardware_qualified"]
            or any("checks_incomplete" not in row["issues"] for row in result["cycles"])):
        raise ValueError("unexpected series verdict or missing observations")
    print("RC_SERIES", json.dumps(result))
    history = guest.host.cli("trial-history", str(lab))
    if (history["preferred_variant"] is not None or history["live_writes"] or history["hardware_qualified"]
            or history["threshold"].get("min_gain_percent") != 20 or len(history["variants"]) != 1
            or [r["timing"] for r in history["timeline"]] != [r["timing"] for r in result["cycles"]]
            or any("checks_incomplete" not in row["issues"] for row in history["timeline"])):
        raise ValueError("history changed the evidence or inferred missing checks")
    print("RC_HISTORY", history["decision"], json.dumps(history["variants"]))
    choice = restart(guest)
    recheck(guest.host.cli, choice, second, "different_boot")
    check_receipt(guest.host.cli, choice, second[-1])
    if "active_receipt" in guest.host.cli("cleanup-plan", choice):
        raise ValueError("unexpected pending receipt after restart")
    if not memory_only:
        check_appop(guest, "allow", restored=True)
    elif os.environ.get("CANDIDATE_TRIAL") == "yes":
        ready_home(guest)
        appops(guest, choice)
        if "active_receipt" in guest.host.cli("cleanup-plan", choice):
            raise ValueError("pending operation after AppOps recovery")
        guest.switch_results(comparable)
    # Missing optional data on a device is safe. It cannot certify this candidate test.
    # Report it after exercising both rollbacks, the reboot and package-mode recovery.
    if os.environ.get("CANDIDATE_TRIAL") == "yes":
        if not (first_exits and second_exits):
            raise ValueError("incomplete package exit history in one or more measured windows")
        print("PASS RC watched package exit history available in all six windows.")
    if not (first_ok and second_ok):
        raise ValueError("incomplete memory evidence for the fixture in one or more scans")
    if not (first_summary and second_summary):
        raise ValueError("incomplete local PSS for the test process")
