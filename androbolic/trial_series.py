"""Conservative comparisons across independent owner-recorded timing sessions."""

import re

from . import cleanup, debloat
from .adb_tools import CheckupError


def _digest(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value)


def _threshold(gain, error):
    if type(gain) is not int or not 1 <= gain <= 600000 or type(error) is not int or not 0 <= error <= 300000:
        raise CheckupError("Specify a positive --min-gain-ms and a nonnegative --timing-error-ms.")


def protocol(device, gain, error, conditions):
    if gain is None and error is None and conditions is None:
        return None
    _threshold(gain, error)
    if not isinstance(conditions, str) or not conditions.strip() or len(conditions) > 400 or not conditions.isprintable():
        raise CheckupError("Describe the comparison conditions in --conditions (1 to 400 printable characters).")
    return {"min_gain_ms": gain, "timing_error_ms": error, "conditions_digest": cleanup.digest(conditions),
            "home_digest": cleanup.digest(debloat.launcher(device.shell)), "api_level": device.api}


def verify_environment(device, rules):
    if rules and (rules["api_level"] != device.api or
                  rules["home_digest"] != cleanup.digest(debloat.launcher(device.shell))):
        raise CheckupError("Android API or Home resolution differs from the baseline.")


def validate(record, phase):
    if "protocol" in record:
        rules = record["protocol"]
        if (phase != "before" or not isinstance(rules, dict)
                or set(rules) != {"min_gain_ms", "timing_error_ms", "conditions_digest", "home_digest", "api_level"}
                or not _digest(rules["conditions_digest"]) or not _digest(rules["home_digest"])
                or type(rules["api_level"]) is not int or not 24 <= rules["api_level"] <= 36):
            raise CheckupError("Invalid trial protocol.")
        _threshold(rules["min_gain_ms"], rules["timing_error_ms"])
    if "same_conditions" in record and (phase == "before" or type(record["same_conditions"]) is not bool):
        raise CheckupError("Invalid conditions confirmation.")
    if "change_scope" in record and (phase not in ("after", "restored") or not _digest(record["change_scope"])):
        raise CheckupError("Invalid trial change identity.")


def check_binding(before, record):
    planned = "protocol" in before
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


def criterion(records, timing, checks):
    """Use the worst case after two per-reading errors and both reference ranges."""
    rules = records["before"]["protocol"]
    issues = []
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
        lower = min(reference["min_ms"], restored["min_ms"]) - timing["after"]["max_ms"] - margin
        regression = ("conditions_unconfirmed" not in issues and "restored_timing_drift" not in issues
                      and timing["after"]["min_ms"] > max(reference["max_ms"], restored["max_ms"]) + margin)
        if lower < rules["min_gain_ms"]:
            issues.append("below_threshold")
    if timing["result"] == "slower":
        issues.append("regression" if regression else "slower_observed")
    return {"lower_bound_ms": lower, "issues": issues}


def report(cycles, *, profile_checks=()):
    from . import trial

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
        # A requested review profile can add unanswered checks, never mask differences in the original records.
        recorded_checks = set().union(*(record["checks"] for record in records))
        key = (before["device_build"], before["task"], before["mode"], before["collection"], before["scenario"],
               before["protocol"], "resource_snapshot" in before, bool(controls), after["change_scope"],
               after.get("operation"), recorded_checks)
        if not rows:
            expected = key
            rules = before["protocol"]
        elif key != expected:
            raise CheckupError("Trials must match the device, task, method, change, conditions and checks.")
        readings = tuple(tuple(item["samples_ms"]) for item in records)
        if after["receipt"] in receipts or readings in samples or before["recorded_at_ns"] <= previous_end:
            raise CheckupError("Use independent, non-overlapping trials in chronological order.")
        receipts.add(after["receipt"])
        samples.add(readings)
        previous_end = restored["recorded_at_ns"]
        timing = summary["timing"]
        rows.append({"reference": timing["reference"], "timing": timing,
                     "functional_checks": summary["functional_checks"], **summary["criterion"]})
    failures = {issue for row in rows for issue in row["issues"]}
    verdict = "inconclusive" if failures else "repeated_in_records"
    for issue in ("function_failed", "regression"):
        if issue in failures:
            verdict = issue
            break
    return {"verdict": verdict, "live_writes": False, "hardware_qualified": False,
            "task": before["task"], "mode": before["mode"], "collection": before["collection"],
            "api_level": rules["api_level"], "conditions": "owner_reported",
            "threshold": {k: rules[k] for k in ("min_gain_ms", "timing_error_ms")}, "cycles": rows}
