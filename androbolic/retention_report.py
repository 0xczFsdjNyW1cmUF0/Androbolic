"""Compare complete app-retention records locally. No package names, receipts or timings in the report."""

import re
from statistics import median

from . import cleanup, system_profile, trial
from .adb_tools import CheckupError


KIND = "app-retention-v1"
RETURNS = 20
MIN_REDUCTION = 30
PHASES = ("before", "after", "restored")
OUTCOMES = ("resident", "low_memory", "other", "unknown")
_SCOPES = ("device_build", "boot_marker", "return_scope", "pair_digest",
           "conditions_digest", "home_digest", "screens_digest")
_SERIES = ("outcomes", "available_kib", "cpu_psi", "memory_psi", "cpu_busy_percent", "swap_used_kib")
_FIELDS = {*_SCOPES, *_SERIES, "kind", "phase", "api_level", "checks", "started_at_ns", "recorded_at_ns",
           "total_kib", "low_storage", "system_snapshot", "baseline_digest", "receipt", "change_marker",
           "change_scope"}


def _hex(value, size=64):
    return isinstance(value, str) and len(value) == size and re.fullmatch("[a-f0-9]+", value)


def validate(row, phase):
    error = "Invalid app retention record. Use all 20 unforced returns from one phase."
    if (not isinstance(row, dict) or set(row) != _FIELDS or row["kind"] != KIND
            or phase not in PHASES or row["phase"] != phase
            or any(not _hex(row[k]) for k in _SCOPES)
            or type(row["api_level"]) is not int or not 24 <= row["api_level"] <= 36
            or type(row["started_at_ns"]) is not int or type(row["recorded_at_ns"]) is not int
            or not 0 < row["started_at_ns"] < row["recorded_at_ns"]
            or type(row["total_kib"]) is not int or not 0 < row["total_kib"] < 10**20
            or not isinstance(row["checks"], dict)
            or any(k not in cleanup.OWNER_FUNCTIONS or v not in trial.CHECK_RESULTS for k, v in row["checks"].items())
            or row["low_storage"] is not None and type(row["low_storage"]) is not bool
            or any(not isinstance(row[k], list) or len(row[k]) != RETURNS for k in _SERIES)
            or any(value not in OUTCOMES for value in row["outcomes"])
            or any(v is not None and (type(v) is not int or not 0 <= v < 2**64) for v in row["swap_used_kib"])
            or any(v is not None and (type(v) not in (int, float) or not 0 <= v <= 100) for v in row["cpu_busy_percent"])
            or row["api_level"] < 30 and any(v in ("low_memory", "other") for v in row["outcomes"])):
        raise CheckupError(error)
    if phase == "before":
        if (row["change_marker"] is not None and not _hex(row["change_marker"])
                or any(row[k] is not None for k in ("receipt", "baseline_digest", "change_scope"))):
            raise CheckupError(error)
    elif not (_hex(row["receipt"], 32) and _hex(row["change_scope"]) and _hex(row["baseline_digest"])
              and _hex(row["change_marker"])):
        raise CheckupError(error)
    system_profile.validate(row["system_snapshot"])
    for available, cpu, memory in zip(row["available_kib"], row["cpu_psi"], row["memory_psi"]):
        trial.validate_resources(dict(total_kib=row["total_kib"], available_kib=available,
                                      cpu_some_avg10_percent=cpu, memory_some_avg10_percent=memory))


def _median(series):
    return median(series) if None not in series else None


def summary(row):
    counts = {v: row["outcomes"].count(v) for v in OUTCOMES}
    signals = [system_profile.memory_pressure(dict(total_kib=row["total_kib"], available_kib=available,
                                                  memory_some_avg10_percent=psi))
               for available, psi in zip(row["available_kib"], row["memory_psi"])]
    return dict(**counts, restarts=RETURNS - counts["resident"], pressure_samples=signals.count(True),
                missing_pressure_samples=signals.count(None), available_kib_median=_median(row["available_kib"]),
                cpu_psi_median=_median(row["cpu_psi"]), memory_psi_median=_median(row["memory_psi"]),
                cpu_busy_percent_median=_median(row["cpu_busy_percent"]),
                swap_used_kib_median=_median(row["swap_used_kib"]),
                swap_used_kib=row["system_snapshot"]["swap_used_kib"], low_storage=row["low_storage"],
                checks=row["checks"])


def reduction(before, after, restored):
    """Compare equal-size counts to each reference. This says nothing about the cause."""
    reference = min(before, restored)
    if not reference:
        return None, False
    return (round(100 * (reference - after) / reference, 2),
            after * 100 <= reference * (100 - MIN_REDUCTION))


def _cycle(records):
    first, active, restored = records
    if (active["receipt"] != restored["receipt"] or active["change_marker"] != restored["change_marker"]
            or active["change_marker"] == first["change_marker"]
            or any(r["baseline_digest"] != cleanup.digest(first) for r in (active, restored))):
        raise CheckupError("Use the original baseline and both phases from one verified receipt.")
    phases = {r["phase"]: summary(r) for r in records}
    previous, current, replay = (phases[k]["restarts"] for k in PHASES)
    percent, reached = reduction(previous, current, replay)
    issues, comparable = system_profile.conditions([r["system_snapshot"] for r in records])
    if comparable is None:
        issues.append("conditions_unavailable")
    if any(r["low_storage"] for r in records):
        issues.append("low_storage")
    if any(s["unknown"] or s["other"] for s in phases.values()):
        issues.append("unverified_memory_cause")
    if percent is None:
        issues.append("missing_reference_exits")
    elif not reached:
        issues.append("insufficient_reduction")
    return dict(phases=phases, issues=issues, goal_met=not issues, reduction_percent=percent)


def compare(cycles):
    """Use the weaker of the baseline and replay. No averaging away a failed cycle."""
    results = []
    receipts = set()
    required = {"home", "notifications", "sync"}
    states = []
    previous = None
    for records in cycles:
        if len(records) != len(PHASES):
            raise CheckupError("Each cycle needs before, after and restored.")
        for row, phase in zip(records, PHASES):
            validate(row, phase)
            if previous is not None and (
                    row["started_at_ns"] <= previous["recorded_at_ns"]
                    or any(row[k] != previous[k] for k in (*_SCOPES, "api_level", "total_kib"))
                    or row["checks"].keys() != previous["checks"].keys()
                    or phase == "before" and row["change_marker"] != previous["change_marker"]):
                raise CheckupError("Use consecutive, non-overlapping cycles on the same boot with matching protections.")
            states.append(row["system_snapshot"])
            previous = row
        current = records[1]["receipt"]
        if not results:
            scope = records[1]["change_scope"]
        if current in receipts or any(r["change_scope"] != scope for r in records[1:]):
            raise CheckupError("Use independent receipts for the same reversible change.")
        receipts.add(current)
        required.update(records[0]["checks"])
        results.append(_cycle(records))
    if not results:
        raise CheckupError("Provide at least one complete cycle.")
    checks = [r["checks"] for cycle in results for r in cycle["phases"].values()]
    failed = sorted(name for name in required if any(c.get(name) == "fails" for c in checks))
    unchecked = sorted(name for name in required if any(c.get(name, "unchecked") == "unchecked" for c in checks))
    issues, comparable = system_profile.conditions(states)
    if comparable is None:
        issues.append("conditions_unavailable")
    return dict(kind=KIND, returns_per_phase=RETURNS, minimum_reduction_percent=MIN_REDUCTION, cycles=results,
                series_issues=issues, goal_met=len(results) >= 2 and comparable is True
                and all(r["goal_met"] for r in results),
                all_reference_returns_under_pressure=all(
                    cycle["phases"][phase]["pressure_samples"] == RETURNS
                    for cycle in results for phase in ("before", "restored")),
                functions_verified=not (failed or unchecked), failed=failed, unchecked=unchecked,
                automatic_changes=False, speedup_measured=False)


def report(paths):
    return compare([[trial.load_record(path) for path in cycle] for cycle in paths])
