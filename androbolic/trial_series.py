"""Conservative comparisons across independent owner-recorded timing sessions."""

import re

from . import cleanup, debloat, observation
from .adb_tools import CheckupError


RETURN_MODES = ("resident", "reloaded", "observed-pair", "controlled-pair")
TRACKS = ("work_ms", "switch_ms", "reload_ms", "reload_work_ms")


def activities(record):
    """Extra measurements required by each record format, in comparison order."""
    if record["schema_version"] == 2:
        return ("work", "switch")
    if record["schema_version"] == 3:
        if record["mode"] in ("observed-pair", "controlled-pair"):
            return ("work", "reload", "reload_work")
        return ("work",)
    return ()


def _digest(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value)


def validate_threshold(gain, error, percent=None):
    if type(gain) is not int or not 1 <= gain <= 600000 or type(error) is not int or not 0 <= error <= 300000:
        raise CheckupError("Specify a positive --min-gain-ms and a nonnegative --timing-error-ms.")
    if percent is not None and (type(percent) is not int or not 1 <= percent <= 99):
        raise CheckupError("Specify --min-gain-percent as a whole percentage from 1 to 99.")


def protocol(device, gain, error, conditions, percent=None):
    if gain is None and error is None and conditions is None and percent is None:
        return None
    validate_threshold(gain, error, percent)
    if not isinstance(conditions, str) or not conditions.strip() or len(conditions) > 400 or not conditions.isprintable():
        raise CheckupError("Describe the comparison conditions in --conditions (1 to 400 printable characters).")
    rules = {"min_gain_ms": gain, "timing_error_ms": error, "conditions_digest": cleanup.digest(conditions),
             "home_digest": cleanup.digest(debloat.launcher(device.shell)), "api_level": device.api}
    if percent is not None:
        rules["min_gain_percent"] = percent
    return rules


def verify_environment(device, rules):
    if rules and (rules["api_level"] != device.api or
                  rules["home_digest"] != cleanup.digest(debloat.launcher(device.shell))):
        raise CheckupError("Android API or Home resolution differs from the baseline.")


def validate(record, phase):
    needs_scope = record.get("schema_version") == 3 and phase == "before"
    if needs_scope != ("return_scope" in record) or needs_scope and not _digest(record["return_scope"]):
        raise CheckupError("Invalid app return protections.")
    if "protocol" in record:
        rules = record["protocol"]
        if (phase != "before" or not isinstance(rules, dict)
                or set(rules) - {"min_gain_percent"} != {
                    "min_gain_ms", "timing_error_ms", "conditions_digest", "home_digest", "api_level"}
                or "min_gain_percent" in rules and rules["min_gain_percent"] is None
                or not _digest(rules["conditions_digest"]) or not _digest(rules["home_digest"])
                or type(rules["api_level"]) is not int or not 24 <= rules["api_level"] <= 36):
            raise CheckupError("Invalid trial protocol.")
        validate_threshold(rules["min_gain_ms"], rules["timing_error_ms"], rules.get("min_gain_percent"))
    if "same_conditions" in record and (phase == "before" or type(record["same_conditions"]) is not bool):
        raise CheckupError("Invalid conditions confirmation.")
    if "change_scope" in record and (phase not in ("after", "restored") or not _digest(record["change_scope"])):
        raise CheckupError("Invalid trial change identity.")


def check_binding(before, record):
    planned = "protocol" in before
    if (before["schema_version"] != record["schema_version"]
            or before["schema_version"] >= 2 and len(before["samples_ms"]) != len(record["samples_ms"])):
        raise CheckupError("Match all the measured tasks and counts to the original baseline.")
    if (planned != ("same_conditions" in record) or
            record["phase"] in ("after", "restored") and planned != ("change_scope" in record)):
        raise CheckupError("The measurement does not follow the baseline protocol.")


def _plan_fields(plan):
    # The receipt and baseline must be fresh. The intended change, original
    # state, installation and protections must match across independent runs.
    return {key: value for key, value in plan.items() if key not in ("trial_id", "verified")}


def change_scope(plan):
    return cleanup.digest("single", _plan_fields(plan))


def group_scope(batch, required):
    changes = []
    for key, step in batch.steps.items():
        if key.startswith("firmware:"):
            changes.append((key, step["before"], step["after"]))
        else:
            changes.append((key, _plan_fields(step["before"]["plan"])))
    return cleanup.digest("group", changes, sorted(batch.kept), sorted(required))


def threshold(rules):
    return {k: rules[k] for k in ("min_gain_ms", "timing_error_ms", "min_gain_percent") if k in rules}


def gain_issues(reference, after, rules):
    # Compare the fastest plausible reference to the slowest plausible result.
    fastest = reference - rules["timing_error_ms"]
    lower = fastest - after - rules["timing_error_ms"]
    issues = []
    if lower < rules["min_gain_ms"]:
        issues.append("below_threshold")
    if "min_gain_percent" in rules and (fastest <= 0 or lower * 100 < rules["min_gain_percent"] * fastest):
        issues.append("below_percent_target")
    return lower, issues


def criterion(records, timing, checks, environment_issues=()):
    """Use the worst case after two per-reading errors and both reference ranges."""
    rules = records["before"]["protocol"]
    issues = list(environment_issues)
    if any("fails" in row.values() for row in checks.values()):
        issues.append("function_failed")
    if "home" not in checks or any("unchecked" in row.values() for row in checks.values()):
        issues.append("checks_incomplete")
    if any(not row["same_conditions"] for phase, row in records.items() if phase != "before"):
        issues.append("conditions_unconfirmed")
    lower = None
    regression = False
    if "restored" not in records:
        issues.append("missing_restored")
    elif (timing["boot_comparability"] != "same_boot"
          or timing["rollback_comparison"]["boot_comparability"] != "same_boot"
          or "control" in records and timing["control_verification"] != "device_reported_boot_change"):
        issues.append("boot_unverified")
    else:
        if timing["rollback_comparison"]["result"] != "median_in_reference_range":
            issues.append("restored_timing_drift")
        reference, restored = timing[timing["reference"]], timing["restored"]
        margin = 2 * rules["timing_error_ms"]
        lower, unmet = gain_issues(min(reference["min_ms"], restored["min_ms"]), timing["after"]["max_ms"], rules)
        regression = (not environment_issues and "conditions_unconfirmed" not in issues
                      and "restored_timing_drift" not in issues
                      and timing["after"]["min_ms"] > max(reference["max_ms"], restored["max_ms"]) + margin)
        issues.extend(unmet)
    if timing["result"] == "slower":
        issues.append("regression" if regression else "slower_observed")
    return {"lower_bound_ms": lower, "issues": issues}


def next_step(records, timing, issues):
    if "restored" in records:
        if "function_failed" in issues:
            return "investigate_failed_functions"
        if "restored_timing_drift" in issues or "boot_unverified" in issues:
            return "check_restoration"
        return "do_not_repeat" if issues else "repeat_independently"
    if "function_failed" in issues:
        return "offer_rollback_now"
    reference = timing[timing["reference"]]
    _, unmet = gain_issues(reference["min_ms"], timing["after"]["max_ms"], records["before"]["protocol"])
    if unmet or set(issues) - {"missing_restored"} or timing["boot_comparability"] != "same_boot":
        return "offer_rollback"
    return "measure_after_rollback"


def comparison_key(before, records):
    # A review profile can add unanswered checks, never mask differences in the original records.
    return (before["device_build"], before["task"], before["mode"], before["collection"], before["scenario"],
            before["protocol"], "resource_snapshot" in before, "system_snapshot" in before,
            observation.protocol(before), before.get("return_scope"),
            len(before["samples_ms"]) if before["schema_version"] >= 2 else None,
            before.get("interval", {}).get("disk_scope"), before.get("interval", {}).get("disk_source"),
            set().union(*(record["checks"] for record in records)))


def check_context(rows):
    """Keep all sessions visible when recorded conditions disagree across trials."""
    capacities = {row["resource_snapshots"]["before"]["total_kib"] for row in rows if "resource_snapshots" in row}
    if len(capacities) > 1:
        for row in rows:
            row["issues"].append("capacity_differs_between_trials")
    windows = [row["intervals"]["phases"]["before"] for row in rows if "intervals" in row]
    if windows and observation.drift(windows):
        for row in rows:
            row["issues"].append("different_observation_conditions")
    for field, issue in (("external_power", "power_differs_between_trials"),
                         ("thermal_status", "thermal_differs_between_trials")):
        states = [row["system"]["snapshots"]["before"] for row in rows if "system" in row]
        if len({s[field] for s in states}) > 1:
            for row in rows:
                row["issues"].append(issue)


def verdict(rows):
    failures = {issue for row in rows for issue in row["issues"]}
    for issue in ("function_failed", "regression"):
        if issue in failures:
            return issue
    return "inconclusive" if failures or len(rows) < 2 else "repeated_in_records"


def sample_sets(records):
    """Reuse of a whole timing track cannot establish an independent repeat."""
    keys = ("samples_ms", *(name + "_ms" for name in activities(records[0])))
    return {tuple(tuple(item[key]) for item in records) for key in keys}


def report(cycles, *, profile_checks=()):
    from . import trial, trial_history

    if not 2 <= len(cycles) <= 30:
        raise CheckupError("Provide 2 to 30 independent --cycle BEFORE [CONTROL] AFTER RESTORED sets.")
    receipts, samples, rows = set(), set(), []
    previous_end = 0
    for paths in cycles:
        if len(paths) not in (3, 4):
            raise CheckupError("Each --cycle needs BEFORE [CONTROL] AFTER RESTORED in recording order.")
        records = [trial.load_record(path) for path in paths]
        before, *controls, after, restored = records
        summary = trial.report(before, after, control=controls[0] if controls else None, restored=restored,
                               profile_checks=profile_checks)
        if before["synthetic"] or "protocol" not in before:
            raise CheckupError("Use measured trials with thresholds and conditions declared before the change.")
        key = comparison_key(before, records), bool(controls), after["change_scope"], after.get("operation")
        if not rows:
            expected = key
            rules = before["protocol"]
        elif key != expected:
            raise CheckupError("Trials must match the device, task, method, change, conditions and checks.")
        readings = sample_sets(records)
        if after["receipt"] in receipts or readings & samples or before["recorded_at_ns"] <= previous_end:
            raise CheckupError("Use independent, non-overlapping trials in chronological order.")
        receipts.add(after["receipt"])
        samples.update(readings)
        previous_end = restored["recorded_at_ns"]
        timing = summary["timing"]
        rows.append({"reference": timing["reference"], "timing": timing,
                     "functional_checks": summary["functional_checks"], **summary["criterion"]})
        for field in ("activities", "system", "intervals", "resource_snapshots"):
            if field in summary:
                rows[-1][field] = summary[field]
    check_context(rows)
    if "activities" in rows[0] and trial_history.reference_drift(rows, rules["timing_error_ms"]):
        for row in rows:
            row["issues"].append("reference_drift")
    return {"verdict": verdict(rows), "live_writes": False, "hardware_qualified": False,
            "task": before["task"], "mode": before["mode"], "collection": before["collection"],
            "api_level": rules["api_level"], "conditions": "owner_reported",
            "threshold": threshold(rules), "cycles": rows}
