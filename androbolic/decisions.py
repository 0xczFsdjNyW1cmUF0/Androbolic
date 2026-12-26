"""Prioritise measurements and review a live trial without approving or changing it."""

from . import cleanup, trial, trial_history, trial_series
from .adb_tools import CheckupError


def assess(evidence, api, symptom=None):
    """Classify a snapshot without extrapolating app ownership or sustained load."""
    observed = []
    memory = evidence["memory"]
    if evidence["thermal_status"]:
        observed.append("thermal")
    for group in ("memory", "cpu", "io"):
        psi = evidence["psi"][group]["some_avg10_percent"]
        if (psi is not None and psi >= 1 or group == "memory" and memory["available_kib"] is not None
                and 5 * memory["available_kib"] <= memory["total_kib"]):
            observed.append(group)
    if evidence["storage"] and evidence["storage"]["below_phone_guidance_percent"]:
        observed.append("low_storage")
    if symptom == "storage":
        observed.sort(key=lambda name: ("thermal", "low_storage", "io", "memory", "cpu").index(name))
    primary = observed[0] if observed else None
    supported = 24 <= api <= 36
    task = {None: "repeat_during_symptom", "thermal": "repeat_when_stable",
            "io": "compare_local_io", "low_storage": "storage-scan" if supported else "review_storage",
            "memory": "resource-scan" if supported else "compare_app_switch",
            "cpu": "resource-scan" if supported else "compare_local_workload"}[primary]
    return {"priority": primary, "observed": observed, "next_check": task, "independent_readings": 1,
            "app_attributed": False, "speedup_measured": False, "live_writes": False}


def _verify(device, directory, before, after):
    if (before["synthetic"] or trial.device_build(device) != before["device_build"]
            or not before.get("protocol") or trial.boot_marker(device) != after.get("boot_marker")
            or not after.get("boot_marker")):
        raise CheckupError("The live trial needs a measured protocol and the same device, build and boot.")
    trial_series.verify_environment(device, before["protocol"])
    group = after["receipt"] if after.get("operation") == "group" else None
    receipt, required, scope = trial._checkpoint(device, directory, "after", cleanup.digest(before), group,
                                                  verify_plan_home=True)
    if (receipt, scope) != (after["receipt"], after["change_scope"]):
        raise CheckupError("The record does not match the active verified change.")
    return set(required) | {"home"}


def _supports_current(history, latest, scopes, device, before, after, report):
    winner = history["preferred_variant"]
    if winner is None:
        return False
    current_timings = trial_history.timings(report)
    # A phone may have been unplugged between two otherwise stable sessions.
    # Reuse the same context checks as the offline comparison without changing its output.
    current = {**report, "issues": []}
    trial_series.check_context([*({**row, "issues": []} for row in history["timeline"]), current])
    if current["issues"]:
        return False
    if ("control" in latest or before.get("change_marker") != cleanup.digest(device.key, latest["restored"]["receipt"])
            or scopes[winner - 1] != (after["change_scope"], after.get("operation"))
            or before["recorded_at_ns"] <= latest["restored"]["recorded_at_ns"]
            or trial_series.comparison_key(before, [before, after]) !=
            trial_series.comparison_key(latest["before"], latest.values())):
        return False
    rules = before["protocol"]
    margin = 2 * rules["timing_error_ms"]
    for row in history["timeline"]:
        prior = trial_history.timings(row)
        for key, timing in current_timings.items():
            for phase in ("before", "restored"):
                old, new = prior[key][phase], timing["before"]
                if (old["min_ms"] > new["max_ms"] + margin or new["min_ms"] > old["max_ms"] + margin
                        or trial_series.gain_issues(old["min_ms"], timing["after"]["max_ms"], rules)[1]):
                    return False
            if row["variant"] != winner and prior[key]["after"]["min_ms"] <= timing["after"]["max_ms"] + margin:
                return False
    return True


def review(device, directory, before, after, folder, *, profile_checks=()):
    """Verify the active receipt twice. Historical timings and checks are owner observations."""
    trial.validate(before, "before")
    trial.validate(after, "after")
    trial_series.check_binding(before, after)
    required = _verify(device, directory, before, after)
    checks = required | set(profile_checks)
    report = trial.report(before, after, profile_checks=checks)
    outcome = {"next_step": report["next_step"], "live_writes": False, "hardware_qualified": False,
               "active_state_verified": True, "supporting_cycles": 0, "history_authenticated": False,
               "timing": report["timing"], "functional_checks": report["functional_checks"],
               "threshold": report["threshold"], "criterion": report["criterion"], "keep_receipt": True}
    if before["schema_version"] == 3:
        outcome["mode"] = before["mode"]
    for key in ("activities", "system", "intervals", "resource_snapshots"):
        if key in report:
            outcome[key] = report[key]
    if report["next_step"] == "measure_after_rollback":
        history, latest, scopes = trial_history.review(folder, profile_checks=checks)
        outcome["history_decision"] = history["decision"]
        if _supports_current(history, latest, scopes, device, before, after, report):
            count = len(history["variants"][history["preferred_variant"]-1]["cycles"])
            outcome.update(next_step="consider_keeping_with_owner", supporting_cycles=count)
    same = cleanup.Device(device.adb, (device.serial, device.transport))
    if same.identity != device.identity or required != _verify(same, directory, before, after):
        raise CheckupError("The live change or its protections changed during review.")
    return outcome
