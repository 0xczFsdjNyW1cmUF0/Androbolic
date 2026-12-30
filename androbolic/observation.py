"""Read bounded device-wide counters over a separate, owner-repeated task window."""
from datetime import datetime
import re
import sys
from time import monotonic as _now, sleep as _sleep

from . import cleanup, performance, system_profile
from .adb_tools import CheckupError


_DISK = r"mmcblk[0-9]{1,3}|[sv]d[a-z]|nvme[0-9]{1,3}n[0-9]{1,3}"
_EXIT_HEADER = "ACTIVITY MANAGER PROCESS EXIT INFO (dumpsys activity exit-info)"
_MAX = 2**64 - 1
_KEYS = {"seconds", "elapsed_ms", "watch_scope", "disk_scope", "disk_source", "reads", "writes",
         "mean_read_ms", "mean_write_ms", "swap_in_pages", "swap_out_pages", "major_faults",
         "zram_change_kib", "new_low_memory_reports", "charge_used_uah", "start_level", "end_level",
         "start_deci_c", "end_deci_c", "start_power", "end_power"}


def _uint(number):
    if re.fullmatch(r"[0-9]{1,20}", number) and int(number) <= _MAX:
        return int(number)


def _vm(text):
    result = {}
    for key in ("pgmajfault", "pswpin", "pswpout"):
        rows = [r.split() for r in text.splitlines() if r.split()[:1] == [key]]
        if len(rows) == 1 and len(rows[0]) == 2:
            result[key] = _uint(rows[0][1])
    return result


def data_disk(mounts):
    """Recognise only a directly named whole device or its partition on /data."""
    devices = [line.split()[0] for line in mounts.splitlines() if line.split()[1:2] == ["/data"]]
    if len(devices) != 1:
        return None
    match = re.fullmatch(r"/dev/(?:block/)?(" + _DISK + r")((?:p?[1-9][0-9]{0,3})?)", devices[0])
    if match and (not match[2] or match[2].startswith("p") == match[1][-1].isdigit()):
        return match[1]


def _disk(text, mounts):
    rows = [line.split() for line in text.splitlines()]
    names = [row for row in rows if len(row) >= 3 and re.fullmatch(_DISK, row[2])]
    direct = data_disk(mounts)
    selected = [row for row in names if row[2] == direct] if direct else names
    if len(selected) != 1:
        return None
    row, values = selected[0], selected[0][3:]
    if len(values) not in (11, 15, 17) or any(_uint(n) is None for n in row[:2] + values):
        return None
    return (cleanup.digest(row[:3]), "data_device" if direct else "single_block_device",
            tuple(int(values[i]) for i in (0, 3, 4, 7)))


def _io(first, last):
    values = dict.fromkeys(("disk_scope", "disk_source", "reads", "writes", "mean_read_ms", "mean_write_ms"))
    if first is None or last is None or first[:2] != last[:2]:
        return values
    dr, read, dw, write = [b-a for a, b in zip(first[2], last[2])]
    if min(dr, read, dw, write) < 0:
        return values
    values.update(disk_scope=last[0], disk_source=last[1], reads=dr, writes=dw,
                  mean_read_ms=round(read/dr, 3) if dr else None,
                  mean_write_ms=round(write/dw, 3) if dw else None)
    return values


def _battery(text):
    state = system_profile._battery(text)
    state["counter"] = None
    lines = [line.strip() for line in text.splitlines()]
    status = [line for line in lines if line.startswith("status:")]
    charge = [line for line in lines if line.startswith("Charge counter:")]
    if (state["external_power"] is False and state["battery_percent"] is not None
            and status == ["status: 3"] and len(charge) == 1):
        value = _uint(charge[0].partition(":")[2].strip())
        if value and value < 2**31 - 1:
            state["counter"] = value
    return state


def _watched(device, package):
    if package is None:
        return None
    if device is None or not 30 <= device.api <= 36 or device.user != "0":
        raise CheckupError("An app exit observation needs Android API 30–36 and foreground user 0.")
    from .resource_scan import package_uids

    details = cleanup.package_details(device, package)
    stamp = cleanup.installation_stamp(device, package, details)
    uid = stamp[0]
    installed = package_uids(device)
    if (not re.fullmatch(r"1[0-9]{4}", uid) or installed.get(package) != int(uid)
            or list(installed.values()).count(int(uid)) != 1
            or device.shell("am", "get-current-user") != "0"):
        raise CheckupError("Could not verify an unshared application UID for the observation.")
    return uid, cleanup.digest("watch", device.key, package, stamp)


# Numeric Android ApplicationExitInfo reasons and their dumpsys labels.
# A package may have non-LMK entries, including nested parentheses in crash labels.
_EXIT_REASONS = (
    "UNKNOWN", "EXIT_SELF", "SIGNALED", "LOW_MEMORY", "APP CRASH(EXCEPTION)", "APP CRASH(NATIVE)",
    "ANR", "INITIALIZATION FAILURE", "PERMISSION CHANGE", "EXCESSIVE RESOURCE USAGE", "USER REQUESTED",
    "USER STOPPED", "DEPENDENCY DIED", "OTHER KILLS BY SYSTEM", "FREEZER", "STATE CHANGE", "PACKAGE UPDATED",
)


def _exit_time(value):
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}", value):
        try:
            return datetime.strptime(value, "%Y-%m-%d %H:%M:%S.%f")
        except ValueError:
            return None


def _exit_event(lines, package, uid, android_11, *, main_only=False):
    """Recognise the multiline Android 11–12 and compact Android 13+ record layouts."""
    if len(lines) < 2:
        return None
    if not android_11 and " pid=" in lines[0]:
        identity, cause = lines[:2]
        if len(lines) != 3:
            return None
        details = lines[2]
    else:
        fields = ("timestamp", "pid", "realUid", "packageUid", "definingUid", "user", "process", "reason")
        fields += ("status",) if android_11 else ("subreason", "status")
        if tuple(line.partition("=")[0] for line in lines[:len(fields)]) != fields:
            return None
        identity = " ".join(lines[:6])
        cause = " ".join(lines[6:len(fields)])
        tail = lines[len(fields):]
        if tuple(line.partition("=")[0] for line in tail) != ("importance", "pss", "rss", "description", "state", "trace"):
            return None
        details = " ".join(tail)
    # A truncated dump can otherwise look like a complete history with no memory exits.
    if not re.fullmatch(r"importance=-?[0-9]{1,10} pss=\S{1,32} rss=\S{1,32} description=.{0,4096} "
                        r"state=(?:empty|[1-9][0-9]{0,9} bytes) trace=\S{1,4096}", details):
        return None
    stamp = re.fullmatch(r"timestamp=(.{23}) pid=([1-9][0-9]{0,8}) realUid=" + uid +
                         " packageUid=" + uid + r" definingUid=-?[0-9]{1,10} user=0", identity)
    subreason = "" if android_11 else r" subreason=([0-9]{1,3} \([A-Z_0-9 ]{1,80}\))"
    reason = re.fullmatch(r"process=" + re.escape(package) + r"(?::[a-zA-Z0-9_.]+)? reason=(0|[1-9][0-9]?) "
                          r"\(([A-Z_0-9 ()]{1,60})\)" + subreason + r" status=-?[0-9]{1,10}", cause)
    if not stamp or not reason:
        return None
    code = int(reason[1])
    if code >= len(_EXIT_REASONS) or _EXIT_REASONS[code] != reason[2]:
        return None
    if code == 3 and not android_11 and reason[3] not in ("0 (UNKNOWN)", "6 (MEMORY PRESSURE)", "30 (OOM KILL)"):
        return None
    when = _exit_time(stamp[1])
    if when is None:
        return None
    # Keep secondary events in the rolling history without using them to explain a main-process exit.
    if main_only and not cause.startswith("process=" + package + " "):
        code = None
    return (when, stamp[2]), code


def _exits(text, package, uid, *, main_only=False):
    """Keep local identities for every reason so a reset cannot look like zero memory exits."""
    lines = [row.strip() for row in text.splitlines() if row.strip()]
    prefix = "Last Timestamp of Persistence Into Persistent Storage: "
    if (len(lines) < 2 or lines[0] != _EXIT_HEADER
            or not lines[1].startswith(prefix) or _exit_time(lines[1][len(prefix):]) is None):
        return None
    if len(lines) == 2:
        return {}
    if len(lines) < 5 or lines[2] != "package: " + package:
        return None
    # AppExitInfoTracker on Android 11 calls this map key userId but stores the full package UID.
    android_11 = lines[3] == "Historical Process Exit for userId=" + uid
    if not android_11 and lines[3] != "Historical Process Exit for uid=" + uid:
        return None
    indices = [i for i, line in enumerate(lines) if line.startswith("ApplicationExitInfo #")]
    if not indices or indices[0] != 4 or len(indices) > 1024:
        return None
    events = {}
    for index, (i, end) in enumerate(zip(indices, indices[1:] + [len(lines)])):
        if lines[i] != f"ApplicationExitInfo #{index}:":
            return None
        event = _exit_event(lines[i+1:end], package, uid, android_11, main_only=main_only)
        if not event or event[0] in events:
            return None
        events[event[0]] = event[1]
    return events


def app_exit_snapshot(device, package, uid, *, main_only=False):
    """Read the Android exit history only for an already verified unshared app UID."""
    if not 30 <= device.api <= 36:
        return None
    data = performance._read(device.shell, "dumpsys", "activity", "exit-info", package)
    return _exits(data, package, str(uid), main_only=main_only)


def new_memory_reports(before, after):
    if before is None or after is None or not before.items() <= after.items():
        return None
    return sum(code == 3 and identity not in before for identity, code in after.items())


def _snapshot(shell, package, watched, spans):
    def read(_shell, *command):
        begin = _now()
        text = performance._read(_shell, *command)
        spans.append((begin, _now()))
        return text

    exits = (_exits(read(shell, "dumpsys", "activity", "exit-info", package), package, watched[0])
             if watched else None)
    disk = _disk(read(shell, "cat", "/proc/diskstats"), read(shell, "cat", "/proc/mounts"))
    vm = _vm(read(shell, "cat", "/proc/vmstat"))
    swap = performance._swap(read(shell, "cat", "/proc/swaps"))
    return disk, vm, swap, exits


def _check_spans(first, last, seconds):
    # Each reading occurred somewhere inside its own ADB call. Bound both ends
    # of each possible interval, including time lost to neighbouring commands.
    tolerance = max(1.0, seconds / 50)
    if len(first) != len(last) or any(
            c - b < seconds - tolerance or d - a > seconds + tolerance
            for (a, b), (c, d) in zip(first, last)):
        raise CheckupError("An ADB reading was delayed. Repeat the observation in stable conditions.")


def _anchor(shell):
    read = performance._read
    build = read(shell, "getprop", "ro.build.fingerprint")
    boot = read(shell, "cat", "/proc/sys/kernel/random/boot_id")
    marker = boot.lower() if re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", boot) else None
    uptime = read(shell, "cat", "/proc/uptime")
    match = re.fullmatch(r"([0-9]{1,12}\.[0-9]{2}) [0-9]{1,15}\.[0-9]{2}", uptime)
    if not build or not (marker or match):
        raise CheckupError("Could not establish a build and boot reference for this observation.")
    return (build, marker), float(match[1]) if match else None, _now()


def _difference(left, right, key):
    if left.get(key) is not None and right.get(key) is not None and right[key] >= left[key]:
        return right[key] - left[key]


def measure(shell, seconds, *, device=None, package=None, expected=None):
    if type(seconds) is not int or not 5 <= seconds <= 600:
        raise CheckupError("An observation needs 5 to 600 seconds.")
    watched = _watched(device, package)
    scope = watched[1] if watched else None
    if expected is not None and (expected["seconds"], expected["watch_scope"]) != (seconds, scope):
        raise CheckupError("Repeat the same observation length and watched installation as the baseline.")
    initial, uptime, clock = _anchor(shell)
    samples, repeat = [], []
    disk, vm, swap, exits = _snapshot(shell, package, watched, samples)
    battery_started = _now()
    first = _battery(performance._read(shell, "dumpsys", "battery"))
    if sys.stderr.isatty():
        print(f"Repeat the same task now for {seconds} seconds.", file=sys.stderr, flush=True)
    start = _now()
    _sleep(seconds)
    stop = _now()
    if sys.stderr.isatty():
        print("Observation window complete.", file=sys.stderr, flush=True)
    last = _battery(performance._read(shell, "dumpsys", "battery"))
    elapsed = round(1000 * (_now() - start))
    samples.append((battery_started, start))
    repeat_battery_end = _now()
    disk2, vm2, swap2, exits2 = _snapshot(shell, package, watched, repeat)
    repeat.append((stop, repeat_battery_end))
    _check_spans(samples, repeat, seconds)
    final, uptime2, clock2 = _anchor(shell)
    if (initial != final or (uptime is None) != (uptime2 is None)
            or uptime is not None and abs((uptime2 - uptime) - (clock2 - clock)) > 1.5
            or watched != _watched(device, package)):
        raise CheckupError("Build, boot or watched installation changed during observation.")
    used = _difference(last, first, "counter")
    if (seconds < 60 or not used or None in (first["battery_percent"], last["battery_percent"])
            or last["battery_percent"] > first["battery_percent"]):
        used = None
    result = {"seconds": seconds, "elapsed_ms": elapsed, "watch_scope": scope, **_io(disk, disk2),
              "swap_in_pages": _difference(vm, vm2, "pswpin"), "swap_out_pages": _difference(vm, vm2, "pswpout"),
              "major_faults": _difference(vm, vm2, "pgmajfault"),
              "zram_change_kib": swap2["zram_used_kib"] - swap["zram_used_kib"] if swap and swap2 else None,
              "new_low_memory_reports": new_memory_reports(exits, exits2),
              "charge_used_uah": used, "start_level": first["battery_percent"], "end_level": last["battery_percent"],
              "start_deci_c": first["battery_temperature_deci_c"], "end_deci_c": last["battery_temperature_deci_c"],
              "start_power": first["external_power"], "end_power": last["external_power"]}
    validate(result)
    return result


def validate(window):
    if not isinstance(window, dict) or set(window) != _KEYS:
        raise CheckupError("Invalid observation fields.")

    def number(key, low, high, *, required=False):
        value = window[key]
        if value is not None or required:
            if type(value) is not int or not low <= value <= high:
                raise CheckupError("Invalid observation counter.")

    number("seconds", 5, 600, required=True)
    target = window["seconds"] * 1000
    number("elapsed_ms", target - 20, target + max(1000, target // 50), required=True)
    for name in ("watch_scope", "disk_scope"):
        key = window[name]
        if key is not None and (not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{64}", key)):
            raise CheckupError("Invalid observation identity.")
    for name in ("reads", "writes", "swap_in_pages", "swap_out_pages", "major_faults"):
        number(name, 0, _MAX)
    number("zram_change_kib", -_MAX, _MAX)
    number("new_low_memory_reports", 0, 1024)
    if window["watch_scope"] is None and window["new_low_memory_reports"] is not None:
        raise CheckupError("No app was selected for these exit observations.")
    missing = window["disk_scope"] is None
    if (window["disk_source"] not in (None, "data_device", "single_block_device")
            or any((window[key] is None) != missing for key in ("reads", "writes", "disk_source"))):
        raise CheckupError("Inconsistent storage observations.")
    for op in ("read", "write"):
        mean = window["mean_" + op + "_ms"]
        if (bool(window[op+"s"]) != (mean is not None)
                or mean is not None and (type(mean) not in (float, int) or not 0 <= mean <= _MAX)):
            raise CheckupError("Invalid request timing.")
    number("charge_used_uah", 1, 2**31 - 2)
    for endpoint in ("start", "end"):
        number(endpoint + "_deci_c", -500, 1000)
        number(endpoint + "_level", 0, 100)
        power = window[endpoint + "_power"]
        if power is not None and type(power) is not bool:
            raise CheckupError("Invalid battery power observation.")
    if (window["charge_used_uah"] is not None
            and (window["seconds"] < 60 or window["start_power"] is not False or window["end_power"] is not False
                 or None in (window["start_level"], window["end_level"]) or window["start_level"] < window["end_level"])):
        raise CheckupError("Inconsistent charge observation.")


def public(window):
    return {k: v for k, v in window.items() if k not in ("watch_scope", "disk_scope")}


def protocol(record):
    window = record.get("interval")
    if window is not None:
        return window["seconds"], window["watch_scope"]


def drift(windows):
    """Conservative comparison limits, not device health or safety thresholds."""
    for name, margin in (("start_level", 5), ("start_deci_c", 20)):
        known = [row[name] for row in windows if row[name] is not None]
        if known and (len(known) < len(windows) or max(known) - min(known) > margin):
            return True
    return len({w[key] for w in windows for key in ("start_power", "end_power")}) > 1


def compare(records, reference):
    windows = {key: record["interval"] for key, record in records.items()}
    old, new = windows[reference], windows["after"]
    issues = []
    if drift(windows.values()):
        issues.append("interval_start_drift")
    if any(w["end_power"] != records[key]["system_snapshot"]["external_power"]
           for key, w in windows.items()):
        issues.append("interval_power_mismatch")
    if len({(w["disk_scope"], w["disk_source"]) for w in windows.values()}) > 1:
        issues.append("storage_observation_changed")
    if old["watch_scope"] is not None and any(w["new_low_memory_reports"] is None for w in windows.values()):
        issues.append("incomplete_exit_observations")
    if (None not in (old["new_low_memory_reports"], new["new_low_memory_reports"])
            and new["new_low_memory_reports"] > old["new_low_memory_reports"]):
        issues.append("more_low_memory_reports")
    delta = None
    if not issues and all(w["charge_used_uah"] is not None and w["start_deci_c"] is not None
                          and w["end_deci_c"] is not None for w in windows.values()):
        delta = new["charge_used_uah"] - old["charge_used_uah"]
        if delta > 0:
            issues.append("higher_observed_charge_use")
    if all(w["start_deci_c"] is not None and w["end_deci_c"] is not None for w in (old, new)):
        if new["end_deci_c"] - new["start_deci_c"] > old["end_deci_c"] - old["start_deci_c"] + 20:
            issues.append("larger_observed_temperature_rise")
    return {"phases": {k: public(v) for k, v in windows.items()}, "charge_delta_uah": delta,
            "issues": issues, "energy_saving_measured": False, "scope": "device"}
