"""Sanitised, read-only performance observations for a selected Android device."""

import re

from .adb_tools import CheckupError
from .features import SYMPTOMS, storage_details


PRESSURE_RESOURCES = ("memory", "io", "cpu")
MAX_READING_LENGTH = 65536
_KERNEL_HEADER = "ANDROBOLIC-KERNEL-1"
_POLICY_LIMIT = 16
_ZRAM_LIMIT = 8
_CPU_FIELDS = ("scaling_driver", "scaling_governor", "scaling_available_governors",
               "scaling_min_freq", "scaling_max_freq")
_ZRAM_FIELDS = ("disksize", "mm_stat", "orig_data_size", "compr_data_size", "mem_used_total")

# The fixed sysfs roots and attribute lists avoid device-supplied shell operands.
# Sysfs attributes are single-line values. Cap records and emitted field lengths.
_KERNEL_SYSFS = rf"""
export LC_ALL=C
read_attributes() {{
    attribute_root=$1
    shift
    have_mm_stat=false
    for attribute do
        case "$attribute" in
            orig_data_size|compr_data_size|mem_used_total)
                if [ "$have_mm_stat" = true ]; then
                    printf '\000'
                    continue
                fi ;;
        esac
        value=
        if IFS= read -r value < "$attribute_root/$attribute"; then
            [ "$attribute" = mm_stat ] && have_mm_stat=true
            [ "${{#value}}" -le 512 ] || value=
        else
            value=
        fi
        printf '%s\000' "$value"
    done
}}
read_group() {{
    root=$1
    prefix=$2
    limit=$3
    shift 3
    group_status=observed
    count=0
    if [ ! -r "$root" ] || [ ! -x "$root" ] || [ ! -d "$root" ]; then
        group_status=unavailable
        return
    fi
    for entry in "$root"/"$prefix"[0-9]*; do
        [ -d "$entry" ] || continue
        name=${{entry##*/}}
        index=${{name#"$prefix"}}
        case "$index" in
            ''|0?*|*[!0-9]*|?????*) continue ;;
        esac
        count=$((count + 1))
        if [ "$count" -gt "$limit" ]; then
            group_status=limited
            return
        fi
        printf '%s\000' "$name"
        read_attributes "$entry" "$@"
    done
}}
printf '%s\000' '{_KERNEL_HEADER}'
read_group /sys/devices/system/cpu/cpufreq policy {_POLICY_LIMIT} {' '.join(_CPU_FIELDS)}
cpu_status=$group_status
cpu0=/sys/devices/system/cpu/cpu0/cpufreq
if [ "$count" -eq 0 ] && [ -d "$cpu0" ] && [ -r "$cpu0" ] && [ -x "$cpu0" ]; then
    cpu_status=limited
    printf 'cpu0\000'
    read_attributes "$cpu0" {' '.join(_CPU_FIELDS)}
fi
read_group /sys/block zram {_ZRAM_LIMIT} {' '.join(_ZRAM_FIELDS)}
printf 'END\000%s\000%s\000' "$cpu_status" "$group_status"
"""

PRESSURE_SIGNALS = {
    "memory_pressure": ("memory", "Tasks stalled waiting for memory in the recent PSI window."),
    "io_pressure": ("io", "Tasks stalled waiting for I/O in the recent PSI window."),
    "cpu_pressure": ("cpu", "Runnable tasks waited for CPU time in the recent PSI window."),
}
SYMPTOM_CHECKS = {
    "startup": (
        ("io_pressure", "cpu_pressure", "memory_pressure", "thermal"),
        "Time from power-on to a usable Home screen on comparable starts and record whether the "
        "device was already warm. A post-start sample cannot reconstruct stalls during boot.",
        "The slow startup stage and the responsible processes.",
    ),
    "home": (
        ("cpu_pressure", "memory_pressure", "io_pressure", "thermal"),
        "Time the same return to Home several times. Note whether Home reloads and sample while lag occurs.",
        "Whether Home itself reloads or another workload delays the transition.",
    ),
    "app": (
        ("memory_pressure", "cpu_pressure", "io_pressure", "thermal"),
        "Time one app opening until the same screen accepts input. Compare first and repeat launches separately.",
        "The responsible app or process and how much of the delay comes from its own work or network waits.",
    ),
    "storage": (
        ("data_space", "io_pressure"),
        "Check Android Storage for what occupies space. Repeat the same slow local operation and sample during it.",
        "The cause of I/O waits, storage health and the response-time effect of reclaiming space.",
    ),
    "heat": (
        ("thermal", "cpu_pressure"),
        "Repeat the same short task under normal operating conditions and compare Android's thermal status "
        "and the task time when cool and during the symptom.",
        "The source of the heat and whether thermal mitigation explains the delay.",
    ),
    "streaming": (
        ("cpu_pressure", "io_pressure", "memory_pressure", "thermal"),
        "Compare a local clip with a comparable stream. Observe buffering separately from playback stutter.",
        "Network quality, decoder activity and the cause of buffering or dropped frames.",
    ),
    "memory": (
        ("memory_pressure", "swap"),
        "Repeat the same app switch and note whether the app reloads. Sample memory pressure during the switch.",
        "The affected processes, any app kills and the response-time effect of changing memory use.",
    ),
}


def _read(shell, *command):
    try:
        output = shell(*command)
    except CheckupError:
        # A failed optional command is unknown. A selected transport loss is an OSError.
        return ""
    if not isinstance(output, str) or len(output) > MAX_READING_LENGTH or "\0" in output:
        return ""
    if command[:1] == ("dumpsys",) and any(marker in output for marker in
                                           ("DUMP TIMEOUT", "Permission Denial", "Permission denied")):
        return ""
    return output.strip()


def _psi(output, resource):
    result = {}
    rows = [line.split() for line in output.splitlines()]
    # System-wide CPU 'full' is undefined, including kernels that print zero.
    for kind in ("some",) if resource == "cpu" else ("some", "full"):
        matching = [parts[1:] for parts in rows if parts[:1] == [kind]]
        numbers = [part for part in matching[0] if part.startswith("avg10=")] if len(matching) == 1 else []
        number = re.fullmatch(r"avg10=([0-9]{1,3}\.[0-9]{2})", numbers[0]) if len(numbers) == 1 else None
        value = float(number[1]) if number else None
        result[f"{kind}_avg10_percent"] = value if value is not None and value <= 100 else None
    some, full = result["some_avg10_percent"], result.get("full_avg10_percent")
    if some is not None and full is not None and full > some:
        result["full_avg10_percent"] = None
    return result


def _load_1min(output):
    load = r"[0-9]{1,12}\.[0-9]{2}"
    match = re.fullmatch(rf"({load}) {load} {load} [0-9]+/[0-9]+ [0-9]+", output)
    return float(match[1]) if match else None


def _online_cpus(output):
    previous_end, count = -1, 0
    for span in output.split(","):
        match = re.fullmatch(r"([0-9]{1,6})(?:-([0-9]{1,6}))?", span)
        if not match:
            return None
        start, end = int(match[1]), int(match[2] or match[1])
        if end < start or start <= previous_end:
            return None
        count += end - start + 1
        previous_end = end
    return count


def _memory_fields(output, *fields):
    values = {}
    for field in fields:
        rows = [s for s in output.splitlines() if s.startswith(field + ":")]
        match = re.fullmatch(field + r":[ \t]+([0-9]{1,20})[ \t]+kB", rows[0]) if len(rows) == 1 else None
        values[field] = int(match[1]) if match else None
    return values


def _memory(output):
    values = _memory_fields(output, "MemTotal", "MemAvailable")
    total = values["MemTotal"] or None
    available = values["MemAvailable"]
    if not total or (available is not None and available > total):
        available = None
    return {"total_kib": total, "available_kib": available}


def _legacy_headroom(text, total):
    """Old kernels can lack MemAvailable. File pages are not necessarily reclaimable."""
    if not total or re.search(r"^\s*MemAvailable\b", text, re.M):
        return None
    size = 0
    for field in ("MemFree", "Active(file)", "Inactive(file)"):
        rows = [s for s in text.splitlines() if s.lstrip().startswith(field + ":")]
        match = re.fullmatch(re.escape(field) + r":[ \t]+([0-9]{1,20})[ \t]+kB", rows[0]) if len(rows) == 1 else None
        if not match:
            return None
        size += int(match[1])
    return size if 0 < size <= total else None


def legacy_memory(output):
    """Keep actual MemAvailable and the older file-page estimate separate."""
    unknown = {"total_kib": None, "available_kib": None}
    if not isinstance(output, str) or len(output) > MAX_READING_LENGTH or "\0" in output:
        return unknown
    text = output.strip()
    if any(len(re.findall(r"^[ \t]*" + field + r"\b", text, re.M)) > 1
           for field in ("MemTotal", "MemAvailable")):
        return unknown
    reading = _memory(text)
    if not reading["total_kib"] or reading["total_kib"] > 2**48:
        return unknown
    estimate = _legacy_headroom(text, reading["total_kib"])
    if estimate is not None:
        reading["free_plus_file_kib"] = estimate
    return reading


def resource_snapshot(shell, *, legacy_estimate=False, include_swap=False):
    """Optional end-of-record observations, separate from the task timer."""
    text = _read(shell, "cat", "/proc/meminfo")
    result = _memory(text)
    if include_swap:
        values = _memory_fields(text, "SwapTotal", "SwapFree")
        size, free = values["SwapTotal"], values["SwapFree"]
        result["swap_used_kib"] = size - free if None not in (size, free) and free <= size < 2**64 else None
    for name in ("cpu", "memory"):
        psi = _psi(_read(shell, "cat", "/proc/pressure/" + name), name)
        result[name + "_some_avg10_percent"] = psi["some_avg10_percent"]
    if legacy_estimate and result["memory_some_avg10_percent"] is None:
        estimate = _legacy_headroom(text, result["total_kib"])
        if estimate is not None:
            result["free_plus_file_kib"] = estimate
    return result


def _swap(output):
    lines = output.splitlines()
    if not lines or lines[0].split() != ["Filename", "Type", "Size", "Used", "Priority"]:
        return None
    total = used = zram_used = 0
    zram_active = False
    seen = set()
    for line in lines[1:]:
        row = re.fullmatch(
            r"(/\S+)\s+(?:partition|file)\s+([0-9]{1,20})\s+([0-9]{1,20})\s+-?[0-9]+",
            line.strip(),
        )
        if not row or row[1] in seen:
            return None
        seen.add(row[1])
        capacity, occupied = int(row[2]), int(row[3])
        if occupied > capacity:
            return None
        total += capacity
        used += occupied
        if re.fullmatch(r"/dev/(?:block/)?zram[0-9]+", row[1]):
            zram_active = True
            zram_used += occupied
    return {"total_kib": total, "used_kib": used, "zram_active": zram_active, "zram_used_kib": zram_used}


def _thermal_status(output):
    statuses = re.findall(r"^[ \t]*Thermal Status: ([0-6])[ \t\r]*$", output, re.M)
    hal_ready = re.findall(r"^[ \t]*HAL Ready: (true|false)[ \t\r]*$", output, re.M)
    override = re.findall(r"^[ \t]*IsStatusOverride: (true|false)[ \t\r]*$", output, re.M)
    if len(statuses) == 1 and hal_ready == ["true"] and override == ["false"]:
        return int(statuses[0])
    return None


def _evidence(shell, api):
    def cat(path):
        return _read(shell, "cat", path)

    psi = {name: _psi(cat(f"/proc/pressure/{name}"), name) for name in PRESSURE_RESOURCES}
    disksize = cat("/sys/block/zram0/disksize")
    thermal = _read(shell, "dumpsys", "thermalservice") if api >= 29 else ""
    return {
        "psi": psi,
        "load_1min": _load_1min(cat("/proc/loadavg")),
        "online_cpus": _online_cpus(cat("/sys/devices/system/cpu/online")),
        "memory": _memory(cat("/proc/meminfo")),
        "swap": _swap(cat("/proc/swaps")),
        "zram0_disksize_bytes": int(disksize) if re.fullmatch(r"[0-9]{1,20}", disksize) else None,
        "storage": (storage_details(_read(shell, "df", "-k", "/data"))
                    or storage_details(_read(shell, "df", "/data"))),
        "thermal_status": _thermal_status(thermal),
    }


def _signal(identifier, value, observed, absent, unknown):
    if value is None:
        status, explanation = "unknown", unknown
    elif value:
        status, explanation = "observed", observed
    else:
        status, explanation = "not_observed", absent
    return {"id": identifier, "status": status, "explanation": explanation}


def _signals(evidence):
    signals = {
        identifier: _signal(
            identifier, evidence["psi"][resource]["some_avg10_percent"], explanation,
            "The recent PSI some average rounded to zero. A short or earlier stall can be missed.",
            "No usable PSI some average was available for this resource.",
        )
        for identifier, (resource, explanation) in PRESSURE_SIGNALS.items()
    }
    storage, swap = evidence["storage"], evidence["swap"]
    signals["data_space"] = _signal(
        "data_space", None if storage is None else storage["below_phone_guidance_percent"],
        "Free space on /data is below the 10% Android phone guidance. It warrants a storage check.",
        "Free space on /data meets the 10% Android phone guidance.",
        "Free space on /data could not be determined.",
    )
    signals["swap"] = _signal(
        "swap", None if swap is None else swap["used_kib"],
        "Some swap is occupied. This reading cannot show current swapping activity or its cost.",
        "The swap table reports zero occupied KiB.",
        "The swap table could not be read or verified.",
    )
    signals["thermal"] = _signal(
        "thermal", evidence["thermal_status"],
        "Android reported a nonzero thermal mitigation status at the time of the read.",
        "Android reported thermal status 0 at the time of the read. The status can change during use.",
        "No verified Android thermal status was available.",
    )
    return signals


def diagnose(shell, api, symptom=None):
    """Read kernel and Android signals through a shell bound to the selected transport."""
    from .decisions import assess

    if type(api) is not int or not 1 <= api <= 999:
        raise CheckupError("A valid Android API level is required for performance diagnosis.")
    if symptom is not None and symptom not in SYMPTOMS:
        raise CheckupError("Choose a supported performance symptom.")
    evidence = _evidence(shell, api)
    signals = _signals(evidence)
    symptoms = {}
    for name in (symptom,) if symptom is not None else SYMPTOMS:
        identifiers, next_check, unknown = SYMPTOM_CHECKS[name]
        symptoms[name] = {
            "signals": [signals[identifier] for identifier in identifiers],
            "next_check": next_check,
            "unknown": unknown,
        }
    return {
        "schema_version": 1,
        "kind": "android_performance_diagnosis",
        "assessment": assess(evidence, api, symptom),
        "api_level": api,
        "live_writes": False,
        "evidence": evidence,
        "symptoms": symptoms,
        "limits": [
            "The reads describe different instants. Repeat the same task and sample during the symptom.",
            "Load includes runnable and uninterruptible tasks and is distinct from CPU utilization.",
            "System-wide observations cannot establish an app-level cause or a performance gain.",
        ],
    }


def _uint64(value):
    if re.fullmatch(r"[0-9]{1,20}", value) and int(value) < 2**64:
        return int(value)
    return None


def _policy_record(identifier, fields):
    driver, governor, choices, lower, upper = fields
    token = r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,47}"
    available = choices.split() if re.fullmatch(rf"{token}(?:[ \t]+{token}){{0,31}}[ \t]*", choices) else None
    if available is not None and len(set(available)) != len(available):
        available = None
    minimum, maximum = _uint64(lower) or None, _uint64(upper) or None
    if minimum is not None and maximum is not None and minimum > maximum:
        minimum = maximum = None
    return {
        "id": identifier, "driver": driver if re.fullmatch(token, driver) else None,
        "governor": governor if re.fullmatch(token, governor) else None, "available_governors": available,
        "min_khz": minimum, "max_khz": maximum,
    }


def _zram_record(identifier, fields):
    disksize, mm_stat, *legacy = fields
    # These first three columns are stable across the kernel's mm_stat layouts.
    counters = [_uint64(value) for value in (mm_stat.split() if mm_stat else legacy)]
    original, compressed, memory = (counters[:3] if 3 <= len(counters) <= 16 and None not in counters
                                    else (None, None, None))
    return {
        "id": identifier, "disksize_bytes": _uint64(disksize), "orig_data_size_bytes": original,
        "compr_data_size_bytes": compressed, "mem_used_total_bytes": memory,
    }


def _kernel_sysfs(shell):
    try:
        output = shell("sh", "-c", _KERNEL_SYSFS)
    except CheckupError:
        return "unavailable", [], "unavailable", []

    incomplete = ("incomplete", [], "incomplete", [])
    if not isinstance(output, str) or len(output) > MAX_READING_LENGTH:
        return incomplete
    fields = output.split("\0")
    if len(fields) < 5 or fields[0] != _KERNEL_HEADER or fields[-4] != "END" or fields[-1]:
        return incomplete
    cpu_status, zram_status = fields[-3:-1]
    statuses = {"observed", "unavailable", "limited"}
    if cpu_status not in statuses or zram_status not in statuses:
        return incomplete

    buckets = {
        "policy": (cpu_status, len(_CPU_FIELDS), _POLICY_LIMIT, _policy_record, {}),
        "zram": (zram_status, len(_ZRAM_FIELDS), _ZRAM_LIMIT, _zram_record, {}),
    }
    position = 1
    while position < len(fields) - 4:
        identifier = fields[position]
        if identifier == "cpu0" and cpu_status == "limited":
            group, index = "policy", 0
        else:
            match = re.fullmatch(r"(policy|zram)(0|[1-9][0-9]{0,3})", identifier)
            if not match:
                return incomplete
            group, index = match[1], int(match[2])
        status, width, limit, parse, rows = buckets[group]
        end = position + 1 + width
        if status == "unavailable" or index in rows or len(rows) >= limit or end > len(fields) - 4:
            return incomplete
        values = fields[position + 1:end]
        if any(len(value) > 512 for value in values):
            return incomplete
        rows[index] = parse(identifier, values)
        position = end

    policies, devices = (buckets[prefix][-1] for prefix in ("policy", "zram"))
    if len(policies) > 1 and policies.get(0, {}).get("id") == "cpu0":
        return incomplete
    return (
        cpu_status, [policies[index] for index in sorted(policies)],
        zram_status, [devices[index] for index in sorted(devices)],
    )


def kernel_profile(shell):
    """Read CPUFreq and zRAM configuration and counters through a pinned shell."""
    release = _read(shell, "uname", "-r")
    swap = _swap(_read(shell, "cat", "/proc/swaps"))
    cpu_status, policies, zram_status, devices = _kernel_sysfs(shell)
    return {
        "live_writes": False,
        "kernel_release": release if re.fullmatch(r"[0-9]{1,5}\.[0-9]{1,5}[A-Za-z0-9._+~-]{0,116}", release) else None,
        "cpufreq": {"status": cpu_status, "policies": policies},
        "zram": {
            "status": zram_status, "devices": devices,
            "swap_active": swap["zram_active"] if swap is not None else None,
            "swap_used_kib": swap["zram_used_kib"] if swap is not None else None,
        },
    }
