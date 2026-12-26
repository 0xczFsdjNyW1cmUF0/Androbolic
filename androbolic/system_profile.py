"""Read-only trial context. Keep instantaneous conditions distinct from work and energy."""

import re

from . import kernel_trial, performance
from .features import storage_details
from .adb_tools import CheckupError


_LIMITS = {"thermal_status": (0, 6), "battery_temperature_deci_c": (-500, 1000),
           "battery_percent": (0, 100), "swap_used_kib": (0, 2**64 - 1),
           "zram_used_kib": (0, 2**64 - 1)}


def _battery(text):
    """Treat simulated, ambiguous or incomplete BatteryService readings as unknown."""
    lines = [line.strip() for line in text.splitlines()]
    result = dict.fromkeys(("battery_percent", "battery_temperature_deci_c", "external_power"))
    if not lines or lines[0] != "Current Battery Service state:" or "UPDATES STOPPED" in text:
        return result

    def read(name, pattern):
        entries = [line.split(":", 1)[1].strip() for line in lines if line.startswith(name + ":")]
        if len(entries) == 1 and re.fullmatch(pattern, entries[0]):
            return entries[0]

    names = ["AC powered", "USB powered", "Wireless powered"]
    if any(line.startswith("Dock powered:") for line in lines):
        names.append("Dock powered")
    values = [read(name, "true|false") for name in names]
    if None not in values and sum(line.partition(":")[0].endswith(" powered") for line in lines) == len(names):
        result["external_power"] = "true" in values
    if read("present", "true|false") != "true":
        return result
    level, scale = (read(name, r"[0-9]{1,6}") for name in ("level", "scale"))
    if level and scale and int(scale) > 0 and int(level) <= int(scale):
        result["battery_percent"] = round(100 * int(level) / int(scale))
    temperature = read("temperature", r"-?[0-9]{1,4}")
    if temperature and -500 <= int(temperature) <= 1000:
        result["battery_temperature_deci_c"] = int(temperature)
    return result


def snapshot(shell, api):
    read = performance._read
    state = _battery(read(shell, "dumpsys", "battery"))
    thermal = read(shell, "dumpsys", "thermalservice") if api is not None and api >= 29 else ""
    swap = performance._swap(read(shell, "cat", "/proc/swaps"))
    if swap and swap["used_kib"] >= 2**64:
        swap = None
    pressure = performance._psi(read(shell, "cat", "/proc/pressure/io"), "io")
    return {**state, "thermal_status": performance._thermal_status(thermal),
            "io_some_avg10_percent": pressure["some_avg10_percent"],
            "swap_used_kib": swap and swap["used_kib"], "zram_used_kib": swap and swap["zram_used_kib"]}


def validate(state):
    if not isinstance(state, dict) or set(state) != {*_LIMITS, "external_power", "io_some_avg10_percent"}:
        raise CheckupError("Invalid system observations.")
    for name, (low, high) in _LIMITS.items():
        value = state[name]
        if value is not None and (type(value) is not int or not low <= value <= high):
            raise CheckupError("Invalid system reading.")
    power, io = state["external_power"], state["io_some_avg10_percent"]
    swap, zram = state["swap_used_kib"], state["zram_used_kib"]
    if (power is not None and type(power) is not bool
            or io is not None and (type(io) not in (int, float) or not 0 <= io <= 100)
            or (swap is None) != (zram is None) or swap is not None and swap < zram):
        raise CheckupError("Inconsistent system observations.")


def conditions(states):
    power = {state["external_power"] for state in states}
    thermal = {state["thermal_status"] for state in states}
    issues = []
    if any(thermal):
        issues.append("thermal_mitigation")
    if True in power and False in power:
        issues.append("power_changed")
    if any(None in values and len(values) > 1 for values in (thermal, power)):
        issues.append("conditions_partially_observed")
    comparable = False if issues else None if None in power or None in thermal else True
    return issues, comparable


def compare(records, reference):
    snapshots = {phase: row["system_snapshot"] for phase, row in records.items()}
    issues, comparable = conditions(snapshots.values())
    before, after = snapshots[reference], snapshots["after"]
    delta = {key: round(after[key] - value, 2) for key, value in before.items()
             if key not in ("external_power", "thermal_status") and value is not None and after[key] is not None}
    return {"snapshots": snapshots, "after_minus_reference": delta, "energy_saving_measured": False,
            "conditions_comparable": comparable, "issues": issues}


def sample(device):
    result = snapshot(device.shell, device.api)
    storage = storage_details(performance._read(device.shell, "df", "-k", "/data"))
    result["low_storage"] = storage["below_phone_guidance_percent"] if storage else None
    return result


def memory_pressure(snapshot):
    available = snapshot["available_kib"]
    psi = snapshot["memory_some_avg10_percent"]
    if available is None and psi is None:
        return None
    return ((available is not None and 5 * available <= snapshot["total_kib"])
            or (psi is not None and psi >= 1))


def governor(device, policies):
    """Offer one existing automatic policy only after the backend's writable read."""
    for policy in policies:
        if policy["governor"] != "powersave":
            continue
        for value in ("schedutil", "ondemand"):
            if value not in (policy["available_governors"] or []):
                continue
            try:
                state = kernel_trial.prepare(device, policy["id"], value)
            except CheckupError:
                break
            if state["previous"] != policy["governor"]:
                return None
            return {"next_plan": "governor-plan", "policy": state["policy"], "previous": state["previous"],
                    "value": state["value"], "requires_baseline": True, "rollback": "rollback"}


def assess(device, resources, states, *, investigate_cpu):
    """Classify two possibly overlapping PSI windows. These are screening thresholds."""
    def stall(percent):
        return None if percent is None else percent >= 1

    def pattern(values):
        observations = list(values)
        if None in observations:
            return "unknown"
        return ("neither", "one", "both")[sum(observations)]

    patterns = {"memory": pattern(memory_pressure(r) for r in resources),
                "cpu": pattern(stall(r["cpu_some_avg10_percent"]) for r in resources),
                "io": pattern(stall(s["io_some_avg10_percent"]) for s in states),
                "low_storage": pattern(s["low_storage"] for s in states)}
    issues, comparable = conditions(states)
    if resources[0]["total_kib"] != resources[1]["total_kib"]:
        issues.append("memory_capacity_changed")
    checks = []
    if patterns["low_storage"] == "both":
        checks.append("storage-scan")
    if patterns["io"] == "both":
        checks.append("compare_local_io")
    if patterns["memory"] == "both":
        checks.append("compare_app_switch")
        if device.api >= 30:
            checks.append("runtime-profile")
    candidate = None
    if "both" in (patterns["cpu"], patterns["memory"]):
        checks.append("kernel-profile")
    if (investigate_cpu and comparable and not issues and patterns["cpu"] == "both"
            and all(patterns[key] == "neither" for key in ("io", "memory", "low_storage"))):
        policies = performance.kernel_profile(device.shell)["cpufreq"]
        if policies["status"] == "observed":
            candidate = governor(device, policies["policies"])
    return {"snapshots": states, "patterns": patterns, "defer": issues, "next_checks": checks,
            "system_trial": candidate, "energy_saving_measured": False}
