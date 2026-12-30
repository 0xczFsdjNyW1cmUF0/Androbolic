"""Observe unforced foreground returns without launching or terminating an Android app."""

from datetime import datetime
import json
import re
import sys
import time

from . import cleanup, debloat, observation, performance, resource_scan, retention_report, system_profile
from . import trial, trial_series
from .adb_tools import CheckupError
from .retention_report import PHASES, RETURNS, compare


def activity(dump, package):
    """Identify one resumed screen in the primary user's task, never the last paused app."""
    error = "Cannot verify a single resumed activity for the expected app."
    if "DUMP TIMEOUT" in dump or "Permission Denial" in dump:
        raise CheckupError(error)
    for label in ("topResumedActivity", "mResumedActivity", "mFocusedActivity"):
        rows = re.findall(r"^[ \t]*" + label + r"[ \t]*[:=][ \t]*([^\r\n]*)", dump, re.M)
        if rows:
            break
    match = re.fullmatch(r"ActivityRecord\{([a-fA-F0-9]+) u0 " + re.escape(package)
                         + r"/([a-zA-Z0-9_.$]+) t([0-9]+)\}", rows[0].rstrip()) if len(rows) == 1 else None
    if not match:
        raise CheckupError(error)
    return match.groups()


def verify_focus(dump, package, component):
    """Match one current window, accepting fully qualified and abbreviated component names."""
    def absolute(name):
        return package + name if name.startswith(".") else name

    windows = re.findall(r"^[ \t]*mCurrentFocus\b([^\r\n]*)", dump, re.M)
    focus = re.fullmatch(r"[ \t]*=[ \t]*Window\{[a-fA-F0-9]+ u0 " + re.escape(package)
                         + r"/([a-zA-Z0-9_.$]+)\}", windows[0].rstrip()) if len(windows) == 1 else None
    if ("DUMP TIMEOUT" in dump or "Permission Denial" in dump or "WINDOW MANAGER LAST ANR" in dump
            or not focus or absolute(focus[1]) != absolute(component)):
        raise CheckupError("The Android window is not focused on the expected screen.")


def classify(previous, current, before, after, *, window=None):
    """Require a fresh Android exit for the exact old PID, allowing bounded history rotation."""
    if before is None or after is None:
        return "resident" if previous == current else "unknown"
    added = after.keys() - before.keys()
    if previous == current:
        if any(pid == str(previous[0]) for _, pid in added):
            raise CheckupError("The process and exit history disagree.")
        return "resident"
    if len(added) != 1:
        return "unknown"
    event, = added
    if (after[event] is None or event[1] != str(previous[0]) or any(t >= event[0] for t, _ in before)
            or window and not window[0] <= event[0].replace(microsecond=0) <= window[1]):
        return "unknown"
    missing = before.keys() - after.keys()
    if missing:
        # A reset with no overlapping history is not evidence. Only a single,
        # unambiguously oldest entry may have rolled out of the system buffer.
        if len(before) < 2 or len(missing) != 1:
            return "unknown"
        removed, = missing
        if any(t <= removed[0] for t, _ in before.keys() - missing):
            return "unknown"
    if any(before[key] != after[key] for key in before.keys() & after.keys()):
        return "unknown"
    return "low_memory" if after[event] == 3 else "other"


_PROCESS = r"""
set -f
pid=$(pidof "$1") || exit 1
case "$pid" in ''|*[!0-9]*) exit 1 ;; esac
dir=/proc/$pid
IFS= read -r stat < "$dir/stat" || exit 1
while read -r field real effective saved fs other; do
    if [ "$field" = Uid: ]; then
        [ "$real:$real:$real" = "$effective:$saved:$fs" ] || exit 1
        uid=$real
        break
    fi
done < "$dir/status"
[ "$pid" = "$(pidof "$1")" ] || exit 1
IFS= read -r check < "$dir/stat" || exit 1
for row in "$stat" "$check"; do
    set -- ${row##*) }
    [ "$#" -ge 20 ] && [ "$1" != Z ] || exit 1
    [ "${start:-${20}}" = "${20}" ] || exit 1
    start=${20}
done
printf 'main %s %s %s\n' "$pid" "$uid" "$start"
date '+%Y-%m-%d %H:%M:%S'
"""


def _main(device, package, uid):
    row = device.shell("sh", "-c", _PROCESS, "androbolic-retention", package)
    match = re.fullmatch(r"main ([1-9][0-9]{0,6}) (1[0-9]{4}) ([1-9][0-9]{0,17})\n(.{19})", row)
    if not match or int(match[2]) != uid:
        raise CheckupError("Cannot verify the main process, UID and start time for this app.")
    try:
        when = datetime.strptime(match[4], "%Y-%m-%d %H:%M:%S")
    except ValueError as error:
        raise CheckupError("Cannot verify the device clock.") from error
    return (int(match[1]), int(match[3])), when


def _prompt(package, number):
    if not sys.stdin.isatty():
        raise CheckupError("Use an interactive terminal. Do not close a task or force a process to stop.")
    print(f"{number}/{RETURNS} · Switch to {package} on Android. Press Enter when ready.", file=sys.stderr)
    input()


def _screen(device, package, number):
    _prompt(package, number)
    dump = device.shell("dumpsys", "activity", "activities")
    current = activity(dump, package)
    windows = device.shell("dumpsys", "window", "displays" if device.api >= 29 else "windows")
    verify_focus(windows, package, current[1])
    return current, dump


def low_data_space(text):
    """Some Android builds list a different mount name for df -k /data."""
    fields = re.fullmatch(r"([1-9][0-9]{0,8}):([1-9][0-9]{0,19}):([0-9]{1,20})", text)
    if not fields:
        return None
    size, total, available = map(int, fields.groups())
    if size & (size - 1) or available > total or total >= 2**64:
        return None
    return 10 * available < total


def cpu_busy(first, last):
    """Time executing across the guest, excluding idle, I/O wait and stolen time."""
    counters = []
    for data in (first, last):
        rows = [line.split()[1:] for line in data.splitlines() if re.match(r"^cpu\s", line)]
        if (len(rows) != 1 or not 8 <= len(rows[0]) <= 10
                or any(not re.fullmatch(r"[0-9]{1,20}", field) for field in rows[0])):
            return None
        # The guest columns are already included in user and nice.
        counters.append([int(field) for field in rows[0][:8]])
    diff = [end - start for start, end in zip(*counters)]
    total = sum(diff)
    if min(diff) < 0 or not total:
        return None
    return round(100 * sum(diff[i] for i in (0, 1, 2, 5, 6)) / total, 2)


def _observe(device, target, partner, uid):
    expected, _ = _screen(device, target, 0)
    previous, start = _main(device, target, uid)
    history = observation.app_exit_snapshot(device, target, uid, main_only=True)
    other = None
    samples = []
    outcomes = []
    for number in range(1, RETURNS+1):
        cpu_start = performance._read(device.shell, "cat", "/proc/stat")
        active, dump = _screen(device, partner, number)
        background = re.findall(r"^[ \t]*(?:\*[ \t]*)?Hist[ \t]+#[0-9]+:[ \t]+ActivityRecord\{([a-fA-F0-9]+) u0 "
                                + re.escape(target) + r"/([a-zA-Z0-9_.$]+) t([0-9]+)\}[ \t]*\r?$", dump, re.M)
        if (other is not None and active != other or active[2] == expected[2]
                or [item for item in background if item[1] == expected[1]] != [expected]):
            raise CheckupError("Return to the same two tasks. Do not replace or dismiss a task.")
        other = active
        cpu_end = performance._read(device.shell, "cat", "/proc/stat")
        sample = performance.resource_snapshot(device.shell, include_swap=True)
        samples.append(dict(sample, cpu_busy_percent=cpu_busy(cpu_start, cpu_end)))
        if _screen(device, target, number)[0] != expected:
            raise CheckupError("The original screen or task did not survive the switch.")
        current, end = _main(device, target, uid)
        exits = observation.app_exit_snapshot(device, target, uid, main_only=True)
        outcomes.append(classify(previous, current, history, exits, window=(start, end)))
        previous, start, history = current, end, exits
    total = samples[0]["total_kib"]
    if not total or any(sample["total_kib"] != total for sample in samples):
        raise CheckupError("Cannot verify a constant Android memory size.")
    return dict(outcomes=outcomes, screens_digest=cleanup.digest(expected[1], other[1]), total_kib=total,
                available_kib=[s["available_kib"] for s in samples],
                swap_used_kib=[s["swap_used_kib"] for s in samples],
                cpu_busy_percent=[s["cpu_busy_percent"] for s in samples],
                cpu_psi=[s["cpu_some_avg10_percent"] for s in samples],
                memory_psi=[s["memory_some_avg10_percent"] for s in samples])


def _environment(device, keep):
    device.require_supported()
    boot = trial.boot_marker(device)
    if not boot or device.user != "0" or device.shell("am", "get-current-user") != "0":
        raise CheckupError("Retention measurements require a verified boot with Android user 0.")
    protected = trial.return_scope(device, keep)
    stamps = {app: cleanup.installation_stamp(device, app, cleanup.package_details(device, app))
              for app in sorted(set(keep))}
    return dict(device_build=trial.device_build(device), api_level=device.api, boot_marker=boot,
                home_digest=cleanup.digest(debloat.launcher(device.shell)),
                return_scope=cleanup.digest(protected, stamps))


def verify_baseline(device, directory, row, keep, functions):
    retention_report.validate(row, "before")
    if (any(row[k] != value for k, value in _environment(device, keep).items())
            or set(functions) != row["checks"].keys() or "fails" in row["checks"].values()):
        raise CheckupError("Keep the same boot, app installations, protected apps and function checks.")
    current = trial.change_marker(device, directory)
    if current != row["change_marker"]:
        raise CheckupError("An operation intervened. Record a fresh baseline.")
    device.baseline_marker = current


def _state(device, directory, phase, keep, baseline, checks):
    initial = _environment(device, keep)
    initial["change_marker"] = trial.change_marker(device, directory)
    trial_id = cleanup.digest(baseline) if baseline else None
    receipt, functions, plan = cleanup.trial_checkpoint(device, directory, phase, trial_id)
    if baseline:
        if (any(baseline[k] != value for k, value in initial.items() if k != "change_marker")
                or not plan.get("installation") or plan.get("kind") not in (None, "background")
                or cleanup.digest(plan.get("home")) != initial["home_digest"]
                or set(plan.get("keep_packages", [])) != set(keep) or set(functions) != checks.keys()
                or baseline["checks"].keys() != checks.keys()
                or initial["change_marker"] != cleanup.digest(device.key, receipt)):
            raise CheckupError("The active or restored operation does not match the baseline protections.")
    return dict(**initial, receipt=receipt, baseline_digest=trial_id,
                change_scope=trial_series.change_scope(plan) if plan else None)


def capture(device, directory, args):
    if args.output.exists() or args.output.is_symlink():
        raise CheckupError("Choose a new local file for the measurement.")
    target, partner, phase = args.target, args.partner, args.phase
    if target == partner:
        raise CheckupError("Choose two different apps and keep both enabled.")
    keep = {target, partner, *args.keep_package}
    pair = cleanup.digest(target, partner)
    started = time.time_ns()
    answers = trial._answers(args.check_function)
    baseline = None
    if phase == "before":
        if args.baseline or args.same_conditions or not trial.valid_scenario(args.conditions):
            raise CheckupError("Use --conditions with a short, repeatable description on the baseline only.")
        conditions = cleanup.digest(args.conditions)
    else:
        if not args.baseline or args.conditions is not None or not args.same_conditions:
            raise CheckupError("Supply the original --baseline and confirm --same-conditions.")
        baseline = trial.load_record(args.baseline)
        retention_report.validate(baseline, "before")
        if (baseline["pair_digest"] != pair or started <= baseline["recorded_at_ns"]
                or answers.keys() - baseline["checks"].keys()):
            raise CheckupError("Match target, partner and required functions to the original baseline.")
        conditions = baseline["conditions_digest"]
        answers = {**dict.fromkeys(baseline["checks"], "unchecked"), **answers}
    initial = _state(device, directory, phase, keep, baseline, answers)
    if phase == "after" and "fails" in answers.values():
        raise CheckupError("A required function failed. Stop this trial and ask the owner before rollback.")
    ownership = resource_scan.package_uids(device)
    uid = ownership.get(target)
    if not uid or not 10000 <= uid < 20000 or list(ownership.values()).count(uid) != 1:
        raise CheckupError("The target needs its own verified application UID.")
    readings = _observe(device, target, partner, uid)
    if baseline and any(readings[k] != baseline[k] for k in ("screens_digest", "total_kib")):
        raise CheckupError("The same task screens and RAM size are required throughout the cycle.")
    state = system_profile.sample(device)
    low_storage = state.pop("low_storage")
    if low_storage is None:
        low_storage = low_data_space(performance._read(device.shell, "stat", "-f", "-c", "%S:%b:%a", "/data"))
    current = cleanup.Device(device.adb, (device.serial, device.transport))
    final_uids = resource_scan.package_uids(current)
    if (initial != _state(current, directory, phase, keep, baseline, answers)
            or final_uids.get(target) != uid or list(final_uids.values()).count(uid) != 1):
        raise CheckupError("Android or its recovery state changed during measurement.")
    row = dict(kind=retention_report.KIND, phase=phase, pair_digest=pair, conditions_digest=conditions,
               checks=answers, started_at_ns=started, recorded_at_ns=time.time_ns(), low_storage=low_storage,
               system_snapshot=state, **initial, **readings)
    retention_report.validate(row, phase)
    with open(args.output, "x", encoding="utf-8", opener=trial._private_file) as file:
        json.dump(row, file, indent=2)
        file.write("\n")
    return dict(phase=phase, returns=RETURNS, live_writes=False, **retention_report.summary(row))
