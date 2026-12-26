"""Attribute sustained load to optional apps. Never issue an approval or a device write."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import re
from statistics import median
import time

from . import background_trial, cleanup, performance, system_profile, trial
from .adb_tools import CheckupError


# No package, process name or device-provided operand is interpolated into this script.
# Field 3 follows the final ') ' in /proc/PID/stat. With globbing off, fields
# 14/15/22 become positional parameters 12/13/20. Ignore inaccessible processes.
COUNTERS = r"""
export LC_ALL=C
read -r up idle < /proc/uptime || exit 1
hz=$(getconf CLK_TCK 2>/dev/null) || hz=0
echo clock "$up" "$hz"
if [ "$hz" = 0 ]; then
    n=0
    while read -r key a b c d e f g h rest; do
        case "$key" in
            cpu) echo ticks "$a" "$b" "$c" "$d" "$e" "$f" "$g" "$h" ;;
            cpu[0-9]*) n=$((n+1)) ;;
            *) break ;;
        esac
    done < /proc/stat
else
    set -- /sys/devices/system/cpu/cpu[0-9]*
    n=$#
fi
echo cores "$n"
for dir in /proc/[0-9]*; do
    uid=
    while read -r label real effective saved fs other; do
        if [ "$label" = Uid: ]; then
            if [ "$real" = "$effective" ] && [ "$real" = "$saved" ] && [ "$real" = "$fs" ]; then
                uid=$real
            fi
            break
        fi
    done < "$dir/status" 2>/dev/null || continue
    case "$uid" in 1[0-9][0-9][0-9][0-9]) ;; *) continue ;; esac
    IFS= read -r row < "$dir/stat" || continue
    set -f
    set -- ${row##*) }
    set +f
    [ "$#" -ge 20 ] || continue
    printf 'proc %s %s %s %s %s\n' "$uid" "${dir##*/}" "${20}" "${12}" "${13}"
done
echo end
"""


@dataclass
class Frame:
    uptime: float
    hz: int
    processes: dict
    total: int = 0
    cores: int = 0


def parse_frame(text):
    error = "Unverified process counters. No optimization selected."
    lines = text.splitlines()
    if len(lines) < 2 or lines[-1] != "end" or len(lines) > 32768:
        raise CheckupError(error)
    clock = re.fullmatch(r"clock ([0-9]{1,12}\.[0-9]{1,6}) ([0-9]{1,5})", lines[0])
    if not clock:
        raise CheckupError(error)
    frame = Frame(float(clock[1]), int(clock[2]), {})
    rows = lines[1:-1]
    if not frame.hz:
        if not rows or not re.fullmatch(r"ticks(?: [0-9]{1,18}){8}", rows[0]):
            raise CheckupError(error)
        frame.total = sum(map(int, rows[0].split()[1:]))
        rows = rows[1:]
    if not rows or not re.fullmatch(r"cores [1-9][0-9]{0,2}", rows[0]):
        raise CheckupError(error)
    frame.cores = int(rows[0].split()[1])
    seen = set()
    for row in rows[1:]:
        if not re.fullmatch(r"proc 1[0-9]{4} [1-9][0-9]{0,6} [1-9][0-9]{0,17}(?: [0-9]{1,18}){2}", row):
            raise CheckupError(error)
        uid, pid, start, user, system = map(int, row.split()[1:])
        if pid in seen:
            raise CheckupError(error)
        seen.add(pid)
        frame.processes.setdefault(uid, {})[pid, start] = user + system
    return frame


def ticks_per_core(left, right):
    elapsed = right.uptime - left.uptime
    if not 1 <= elapsed <= 60 or left.hz != right.hz or left.cores != right.cores:
        raise CheckupError("Process sampling clock changed or stalled.")
    ticks = elapsed * left.hz if left.hz else (right.total - left.total) / left.cores
    if not 10 <= ticks / elapsed <= 10000:
        raise CheckupError("Unusable CPU clock.")
    return ticks


def cpu_samples(uid, frames, intervals):
    readings = []
    for left, right, ticks in zip(frames, frames[1:], intervals):
        old = left.processes.get(uid)
        new = right.processes.get(uid)
        if not old or not new or old.keys() != new.keys() or any(new[k] < old[k] for k in old):
            return None
        used = sum(new[k] - old[k] for k in old)
        # Per-process counters are read a little later than the sampling clock.
        if used > ticks * left.cores * 1.10 + 2:
            return None
        readings.append(100 * used / ticks)
    return readings


def pss(text, package, pids, api=None):
    # AOSP compact reports contain one PSS section or an RSS section followed
    # by PSS. Never add duplicate rows or rely on process names alone.
    if "DUMP TIMEOUT" in text:
        return None
    values = defaultdict(list)
    header = complete = False
    for line in text.splitlines():
        if line.startswith("version,"):
            if header or line != "version,1":
                return None
            header = True
        if line.startswith("ram,"):
            if complete or not header or not re.fullmatch(r"ram,(?:[0-9]{1,12},){2}[0-9]{1,12}", line):
                return None
            complete = True
        if not line.startswith("proc,"):
            continue
        row = line.split(",")
        if (not header or complete or len(row) != 7 or not re.fullmatch(r"[1-9][0-9]{0,6}", row[3])
                or not re.fullmatch(r"[0-9]{1,12}", row[4]) or row[6] not in ("a", "e")):
            return None
        pid = int(row[3])
        if pid in pids and row[2].split(":", 1)[0] != package:
            return None
        values[pid].append(int(row[4]))
    counts = {len(v) for v in values.values()}
    if not complete or not pids <= values.keys() or counts not in ({1}, {2}):
        return None
    if api is not None and api >= 34 and counts != {2}:
        return None
    return sum(values[pid][-1] for pid in pids)


def package_uids(device):
    # Nougat does not implement pm list packages -U.
    pairs = {}
    if device.api <= 25:
        raw = device.shell("dumpsys", "package", "--checkin")
        rows = (line for line in raw.splitlines() if line.startswith("pkg,"))
        pattern = re.compile(r"pkg,([^,]+),([0-9]{1,5}),[0-9]+,[0-9]+,[0-9]+,.*")
    else:
        raw = device.shell("pm", "list", "packages", "--user", "0", "-U")
        rows = raw.splitlines()
        pattern = background_trial.INVENTORY_ROW
    for row in rows:
        match = pattern.fullmatch(row)
        if not match or match[1] in pairs:
            raise CheckupError("Unverified package ownership inventory.")
        pairs[match[1]] = int(match[2])
    if not pairs or "DUMP TIMEOUT" in raw:
        raise CheckupError("Missing package ownership inventory.")
    return pairs


def _foreground_packages(dump, fields, kind):
    error = "Cannot verify the foreground app. Return to Home and repeat."
    if "DUMP TIMEOUT" in dump or "Permission Denial" in dump:
        raise CheckupError(error)
    pattern = re.compile(r"[ \t]*[:=][ \t]*" + kind +
                         r"\{[a-fA-F0-9]+ u0 ([a-zA-Z0-9_.]+)/[\w.$]+(?: [^{}]*)?\}")
    packages = set()
    for row in re.findall(r"^[ \t]*(?:" + fields + r")\b([^\r\n]*)", dump, re.M):
        # An inactive stack can have no resumed activity. Another must be verified.
        if kind == "ActivityRecord" and re.fullmatch(r"[ \t]*[:=][ \t]*null", row.rstrip()):
            continue
        match = pattern.fullmatch(row.rstrip())
        if not match:
            raise CheckupError(error)
        packages.add(match[1])
    if not packages:
        raise CheckupError(error)
    return packages


def _display_packages(current):
    visible = _foreground_packages(current, "mCurrentFocus", "Window")
    # Include other windows (split screen, PiP) even without input focus.
    visible.update(re.findall(r"^[ \t]*Window #\d+ Window\{[a-fA-F0-9]+ u0 ([a-zA-Z0-9_.]+)/", current, re.M))
    return visible


def _window_focus(device, windows):
    # AOSP can prepend a saved display dump from the last ANR. Its focus may
    # be stale or null. Require live focus in both the current section and
    # a separate display query before accepting a dump with this history.
    error = "Cannot verify the foreground app. Return to Home and repeat."
    history = "WINDOW MANAGER LAST ANR"
    if history not in windows:
        return _display_packages(windows)
    header = r"\s*WINDOW MANAGER LAST ANR \(dumpsys window lastanr\)\r?\n[ \t]+"
    if windows.count(history) != 1 or "DUMP TIMEOUT" in windows or "Permission Denial" in windows:
        raise CheckupError(error)
    if re.match(header + r"<no ANR has occurred since boot>\r?\n", windows):
        return _display_packages(windows)
    sections = re.split(r"^WINDOW MANAGER POLICY STATE \(dumpsys window policy\)\r?$", windows, flags=re.M)
    if len(sections) != 2 or not re.match(header + "ANR time: ", sections[0]):
        raise CheckupError(error)
    visible = _display_packages(sections[1])
    if re.search(r"^[ \t]*mCurrentFocus\b", sections[0], re.M):
        displays = device.shell("dumpsys", "window", "displays")
        if history in displays:
            raise CheckupError(error)
        visible.update(_display_packages(displays))
    return visible


def foreground(device):
    windows = device.shell("dumpsys", "window")
    activities = device.shell("dumpsys", "activity", "activities")
    visible = _window_focus(device, windows)
    visible.update(_foreground_packages(activities, "topResumedActivity|mResumedActivity|mFocusedActivity",
                                        "ActivityRecord"))
    return visible


def guarded_boot(device, directory):
    cleanup.require_no_active(device, directory)
    marker = trial.boot_marker(device)
    if not marker or device.shell("am", "get-current-user") != "0":
        raise CheckupError("Resource scan requires the same boot and active user 0.")
    return marker, trial.change_marker(device, directory)


def memory_reading(device):
    try:
        table = device.shell("dumpsys", "meminfo", "-c")
    except CheckupError:
        table = ""
    return table, performance.resource_snapshot(device.shell)


def under_pressure(snapshot):
    return system_profile.memory_pressure(snapshot) is True


def propose(device, app, uid, reasons, keep, functions, unused):
    try:
        plan = cleanup.prepare(device, app, keep, functions)
    except CheckupError:
        return None
    if plan["installation"][0] != str(uid):
        return None
    if app in unused:
        return "cleanup-plan", "confirm_unused_app"
    if "sustained_cpu" in reasons and device.api >= 28:
        try:
            mode = background_trial.prepare(device.shell, device.api, app)
        except CheckupError:
            pass
        else:
            if mode["uid"] == uid:
                return "background-plan", "check_notifications_and_sync"
    return None, "review_only"


def scan(device, directory, keep=(), functions=(), unused=(), *, system=False):
    device.require_supported()
    if device.user != "0" or set(keep) & set(unused):
        raise CheckupError("Use user 0 and keep required and unused apps separate.")
    initial = guarded_boot(device, directory)
    ownership = package_uids(device)
    counts = Counter(ownership.values())
    enabled = cleanup.inventory(device, "-e")
    if set(keep) - enabled:
        raise CheckupError("At least one required app could not be verified as enabled.")
    optional = cleanup.inventory(device, "-3") & enabled
    optional -= cleanup.inventory(device, "-s") | set(keep)
    candidates = {name: ownership[name] for name in optional if name in ownership and
                  10000 <= ownership[name] < 20000 and counts[ownership[name]] == 1
                  and not cleanup.protected_name(name)}
    if set(unused) - set(candidates):
        raise CheckupError("Unused app is missing, protected, disabled or does not have a dedicated UID.")
    frames, visible = [], set()
    states = []
    if system:
        states.append(system_profile.sample(device))
    for i in range(4):
        if i:
            time.sleep(2)
        if i == 3:
            last = memory_reading(device)
        visible.update(foreground(device))
        frames.append(parse_frame(device.shell("sh", "-c", COUNTERS, "androbolic-resources")))
        if i == 0:
            first = memory_reading(device)
    visible.update(foreground(device))
    if system:
        states.append(system_profile.sample(device))
    intervals = [ticks_per_core(a, b) for a, b in zip(frames, frames[1:])]
    if package_uids(device) != ownership:
        raise CheckupError("Package ownership changed during sampling.")
    findings = []
    stable = ineligible = 0
    for name, uid in sorted(candidates.items()):
        cpu = cpu_samples(uid, frames, intervals)
        if cpu is None or name in visible:
            continue
        stable += 1
        pids = {pid for pid, _ in frames[0].processes[uid]}
        sizes = [pss(table, name, pids, device.api) for table, _ in (first, last)]
        reasons = []
        if min(cpu) >= 10:
            reasons.append("sustained_cpu")
        if all(size is not None and snapshot["total_kib"] and size * 10 >= snapshot["total_kib"]
               and under_pressure(snapshot) for size, (_, snapshot) in zip(sizes, (first, last))):
            reasons.append("large_pss_under_pressure")
        if not reasons:
            continue
        proposal = propose(device, name, uid, reasons, keep, functions, unused)
        if proposal is None:
            ineligible += 1
            continue
        next_plan, decision = proposal
        findings.append(dict(package=name, cpu_percent=[round(v, 2) for v in cpu], pss_kib=sizes,
                             reasons=reasons, next_plan=next_plan, decision=decision,
                             owner_checks=sorted(set(functions))))
    resources = [first[1], last[1]]
    context = {}
    if system:
        context["system"] = system_profile.assess(device, resources, states,
                                                   investigate_cpu=bool(stable and not findings and not ineligible))
        if context["system"]["defer"]:
            for item in findings:
                item.update(next_plan=None, decision="repeat_when_stable")
    if guarded_boot(device, directory) != initial:
        raise CheckupError("The boot or cleanup state changed during sampling.")
    findings.sort(key=lambda r: (-len(r["reasons"]), -median(r["cpu_percent"]), r["package"]))
    status = "no_sustained_load" if stable else "no_stable_background_sample"
    if ineligible:
        status = "no_eligible_findings"
    return dict(api_level=device.api, live_writes=False, speedup_measured=False,
                elapsed_seconds=round(frames[-1].uptime - frames[0].uptime, 2),
                cpu_unit="percent_of_one_core", intervals=3, stable_background_apps=stable,
                status="review" if findings else status, excluded_findings=ineligible,
                resource_snapshots=resources, findings=findings, **context)
