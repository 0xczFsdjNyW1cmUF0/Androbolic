"""Attribute sustained load to optional apps. Never issue an approval or a device write."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import re
from statistics import median
import time

from . import background_trial, cleanup, observation, performance, system_profile, trial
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


def _belongs_to(process, package):
    return bool(process and re.fullmatch(re.escape(package) + r"(?::[a-zA-Z0-9_.]+)?", process))


def _compact_table(text, api):
    # Parse this potentially large report once per sample. Keep conflicting
    # identities even in an incomplete report so they cannot trigger a fallback.
    values, owners, order = defaultdict(list), {}, []
    header = complete = False
    invalid = any(marker in text for marker in ("DUMP TIMEOUT", "Permission Denial", "Permission denied", "\0"))
    for line in text.splitlines():
        if line.startswith("version,"):
            if header or line != "version,1":
                invalid = True
            header = True
        elif line.startswith("ram,"):
            if complete or not header or not re.fullmatch(r"ram,(?:[0-9]{1,12},){2}[0-9]{1,12}", line):
                invalid = True
            complete = True
        elif line.startswith("proc,"):
            row = line.split(",")
            if len(row) < 4 or not re.fullmatch(r"[0-9]{1,7}", row[3]):
                invalid = True
                continue
            pid = int(row[3])
            if owners.setdefault(pid, row[2]) != row[2]:
                owners[pid] = None
            if (not header or complete or len(row) != 7 or row[3].startswith("0")
                    or not re.fullmatch(r"[0-9]{1,12}", row[4]) or row[6] not in ("a", "e")
                    or not re.fullmatch(r"N/A|[0-9]{1,12}", row[5])):
                invalid = True
                continue
            order.append((pid, row[1], row[6]))
            values[pid].append((int(row[4]), None if row[5] == "N/A" else int(row[5])))
    # AOSP prints PSS alone through API 29, then RSS followed by PSS.
    counts = {len(v) for v in values.values()}
    if invalid or not complete or counts not in ({1}, {2}):
        return {}, owners
    if api is not None and counts != {2 if api >= 30 else 1}:
        return {}, owners
    # AOSP uses the same unsorted OOM groups for both compact passes. Simply
    # counting two rows per PID could turn a repeated RSS row into a PSS value.
    if counts == {2} and order[:len(values)] != order[len(values):]:
        return {}, owners
    sizes = {}
    for pid, rows in values.items():
        total, swap_pss = rows[-1]
        if (len(rows) == 2 and rows[0][1] is not None) or (swap_pss or 0) > total:
            return {}, owners
        # Android includes SwapPss in getTotalPss(). Don't count those pages as resident.
        sizes[pid] = total - (swap_pss or 0)
    return sizes, owners


def _aggregate(values, owners, package, pids):
    if not pids or any(pid not in values or not _belongs_to(owners[pid], package) for pid in pids):
        return None
    return sum(values[pid] for pid in pids)


def pss(text, package, pids, api=None):
    return _aggregate(*_compact_table(text, api), package, pids)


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


@dataclass(frozen=True)
class ProcessPss:
    process: str
    kib: int


def process_pss(shell, package, pid):
    """Read the system's local summary, never calling into the application process."""
    if type(pid) is not int or not 1 <= pid <= 9999999:
        return None
    raw = performance._read(shell, "dumpsys", "meminfo", "-s", "--local", str(pid))
    lines = [" ".join(line.split()) for line in raw.splitlines() if line.strip()]
    if (len(lines) != 15 or lines[0] != "Applications Memory Usage (in Kilobytes):"
            or not re.fullmatch(r"Uptime: [0-9]{1,16} Realtime: [0-9]{1,16}", lines[1])
            or lines[3:6] != ["App Summary", "Pss(KB) Rss(KB)", "------ ------"]):
        return None
    identity = re.fullmatch(r"\*\* MEMINFO in pid " + str(pid) + r" \[([^\]]+)\] \*\*", lines[2])
    if not identity or not _belongs_to(identity[1], package):
        return None
    # In AOSP the first five lines contribute to both totals, Private Other
    # and System only to PSS, and Unknown only to RSS. Remainders can be signed.
    fields = ("Java Heap", "Native Heap", "Code", "Stack", "Graphics", "Private Other", "System", "Unknown")
    pss_total = rss_total = 0
    for index, (label, line) in enumerate(zip(fields, lines[6:-1])):
        counters = r" (-?[0-9]{1,12})" * (2 if index < 5 else 1)
        match = re.fullmatch(label + ":" + counters, line)
        if not match:
            return None
        if label != "Unknown":
            pss_total += int(match[1])
        if index < 5 or label == "Unknown":
            rss_total += int(match[2 if index < 5 else 1])
    total = re.fullmatch(r"TOTAL PSS: ([1-9][0-9]{0,11}) TOTAL RSS: ([1-9][0-9]{0,11}) "
                         r"TOTAL SWAP (PSS|\(KB\)): ([0-9]{1,12})", lines[-1])
    if not total or (int(total[1]), int(total[2])) != (pss_total, rss_total):
        return None
    swap_pss = int(total[4]) if total[3] == "PSS" else 0
    if swap_pss > pss_total:
        return None
    return ProcessPss(identity[1], pss_total - swap_pss)


@dataclass(frozen=True)
class _AppMemory:
    kib: int
    source: str
    processes: dict


def _local_reading(shell, name, pids, owners):
    processes = {}
    size = 0
    for pid in sorted(pids):
        part = process_pss(shell, name, pid)
        if not part or (pid in owners and owners[pid] != part.process):
            return None
        processes[pid] = part.process
        size += part.kib
    return _AppMemory(size, "local_summary", processes)


def memory_reading(device, frame, candidates, visible, *, legacy_estimate=False):
    try:
        table = device.shell("dumpsys", "meminfo", "-c", "-S")
    except CheckupError:
        table = ""
    snapshot = performance.resource_snapshot(device.shell, legacy_estimate=legacy_estimate)
    values, owners = _compact_table(table, device.api)
    sizes, missing = {}, {}
    for name, uid in candidates.items():
        if name in visible or uid not in frame.processes:
            continue
        pids = {pid for pid, _ in frame.processes[uid]}
        size = _aggregate(values, owners, name, pids)
        if size is not None and (not snapshot["total_kib"] or size <= snapshot["total_kib"]):
            sizes[name] = _AppMemory(size, "compact", {pid: owners[pid] for pid in pids})
        elif (30 <= device.api <= 36 and snapshot["total_kib"] and under_pressure(snapshot)
              and all(pid not in owners or _belongs_to(owners[pid], name) for pid in pids)):
            missing[name] = pids

    # Bound extra ADB work on a struggling device. Never sum part of an app or
    # select an arbitrary subset of apps when more processes need verification.
    if missing and sum(map(len, missing.values())) <= 8:
        recovered = {}
        for name, pids in missing.items():
            reading = _local_reading(device.shell, name, pids, owners)
            if reading and reading.kib <= snapshot["total_kib"]:
                recovered[name] = reading
        if recovered:
            end = performance.resource_snapshot(device.shell)
            if end["total_kib"] == snapshot["total_kib"] and under_pressure(end):
                sizes.update(recovered)
    return sizes, snapshot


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


def process_continuity(frames, uid):
    """Compare visible (pid, start time) pairs. A UID may own several processes."""
    identities = [set(frame.processes.get(uid, ())) for frame in frames]
    if not identities or not identities[0]:
        return "unknown"
    if not identities[-1]:
        return "no_longer_visible"
    if not identities[0].intersection(identities[-1]):
        return "different_processes"
    return "common_process" if set.intersection(*identities) else "unknown"


def scan(device, directory, keep=(), functions=(), unused=(), *, system=False, legacy_estimate=False,
         watch_returns=False):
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
    # Keep target observations separate from competitors. Losing sight of
    # a process never establishes memory pressure or authorises a change.
    targets = sorted(set(keep)) if watch_returns else []
    tracked = {name: ownership[name] for name in targets if name in ownership
               and 10000 <= ownership[name] < 20000 and counts[ownership[name]] == 1}
    exits = {name: observation.app_exit_snapshot(device, name, uid) for name, uid in tracked.items()}
    frames, visible = [], set()
    states = []
    if system:
        states.append(system_profile.sample(device))
    for i in range(4):
        if i:
            time.sleep(2)
        if i == 3:
            last = memory_reading(device, frames[-1], candidates, visible, legacy_estimate=legacy_estimate)
        visible.update(foreground(device))
        frames.append(parse_frame(device.shell("sh", "-c", COUNTERS, "androbolic-resources")))
        if i == 0:
            first = memory_reading(device, frames[-1], candidates, visible, legacy_estimate=legacy_estimate)
    visible.update(foreground(device))
    if system:
        states.append(system_profile.sample(device))
    intervals = [ticks_per_core(a, b) for a, b in zip(frames, frames[1:])]
    if package_uids(device) != ownership:
        raise CheckupError("Package ownership changed during sampling.")
    findings = []
    stable = ineligible = incomplete = 0
    for name, uid in sorted(candidates.items()):
        cpu = cpu_samples(uid, frames, intervals)
        if cpu is None or name in visible:
            continue
        stable += 1
        readings = [table.get(name) for table, _ in (first, last)]
        if all(readings) and readings[0].processes != readings[1].processes:
            readings = [None, None]
        sizes = [r.kib if r else None for r in readings]
        if None in sizes and all(under_pressure(snapshot) for _, snapshot in (first, last)):
            incomplete += 1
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
                             pss_sources=[r.source if r else None for r in readings],
                             reasons=reasons, next_plan=next_plan, decision=decision,
                             owner_checks=sorted(set(functions))))
    resources = [first[1], last[1]]
    context = {}
    if watch_returns:
        context["target_observations"] = []
        for name in targets:
            state, count = "unknown", None
            if name in tracked:
                uid = tracked[name]
                state = process_continuity(frames, uid)
                current = observation.app_exit_snapshot(device, name, uid)
                count = observation.new_memory_reports(exits[name], current)
            context["target_observations"].append(dict(package=name, processes=state, new_low_memory_reports=count))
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
    if incomplete:
        status = "incomplete_memory_sample"
    if ineligible:
        status = "no_eligible_findings"
    return dict(api_level=device.api, live_writes=False, speedup_measured=False,
                elapsed_seconds=round(frames[-1].uptime - frames[0].uptime, 2),
                cpu_unit="percent_of_one_core", intervals=3, stable_background_apps=stable,
                status="review" if findings else status, excluded_findings=ineligible, incomplete_memory_apps=incomplete,
                resource_snapshots=resources, findings=findings, **context)
