"""Choose a read-only next step. Never issue an approval, execute a plan or reveal a receipt."""

import re
from types import SimpleNamespace

from . import batch, cleanup, debloat, observation, performance, resource_scan, reuse, system_profile
from . import trial, trial_history, trial_series
from .adb_tools import CheckupError


def _recovery(device, directory):
    checks = []
    with cleanup.journal(directory) as database:
        if cleanup.active(database, device):
            checks.append("cleanup-plan")
        if cleanup.active_on(database, device.key):
            checks.append("group-status")
    if (directory / "quarantine.sqlite3").exists():
        from . import quarantine_cli

        if quarantine_cli.run(device, directory, SimpleNamespace(command="quarantine-status"))["status"] != "idle":
            checks.append("quarantine-status")
    return checks


def _manual_memory(rows):
    if len(rows) != 2 or not rows[0]["total_kib"] or rows[0]["total_kib"] != rows[1]["total_kib"]:
        return "unavailable"
    total = rows[0]["total_kib"]
    if all(r["available_kib"] is not None for r in rows):
        low = sum(5 * r["available_kib"] <= total for r in rows)
        return ("not_observed", "transient", "observed")[low]
    if all(r.get("free_plus_file_kib") and 5 * r["free_plus_file_kib"] <= total for r in rows):
        return "estimated_low"
    return "unavailable"


def _manual(adb, target, args, result):
    inspection = batch.inspect(adb, target, purpose=args.purpose, device_type=args.device_type)
    advice = inspection["reuse"]
    api = inspection["batch"]["api_level"]
    if api is not None and 24 <= api <= 36:
        raise CheckupError("The Android version changed or could not be verified. Select the device again.")
    if api is not None and api < 24 and args.symptom in ("memory", "multitasking", "reload"):
        readings = advice.get("memory_readings", [])
        signal = _manual_memory(readings)
        result.update(resource_snapshots=readings, memory_signal=signal)
        advice["workload"]["pressure_measured"] = signal in ("observed", "transient", "not_observed")
    if args.symptom == "reload":
        from .retention_report import RETURNS
        result["manual_returns"] = dict(returns_per_phase=RETURNS, collection="owner_entered",
                                        memory_cause_verified=False, option="--reload-counts")
    result.update(api_level=api, next_step="workload-check", workload=advice["workload"],
                  emulator_observations=advice["emulator_observations"],
                  keep_functions=sorted(set(advice["keep_functions"]) | set(args.keep_function)),
                  device_type=advice["device_type"], purpose=advice["purpose"])
    return result


def _estimated_low(scan):
    rows = scan["resource_snapshots"]
    return (scan["api_level"] in (24, 25) and len(rows) == 2
            and rows[0]["total_kib"] == rows[1]["total_kib"]
            and all(item.get("free_plus_file_kib") and 5 * item["free_plus_file_kib"] <= item["total_kib"]
                    for item in rows))


def _reload_rank(finding):
    # A large, persistent memory footprint matters even for a sleeping process.
    return -min(finding["pss_kib"]), -min(finding["cpu_percent"]), finding["package"]


def _memory_review(scan):
    """Expose one measured competitor for identification without asking for an app name up front."""
    if scan["system"]["defer"]:
        return None
    measured = [item for item in scan["findings"] if "large_pss_under_pressure" in item["reasons"]]
    if not measured:
        return None
    item = min(measured, key=_reload_rank)
    fields = ("package", "pss_kib", "pss_sources", "cpu_percent", "reasons")
    return dict(decision="review_only", **{key: item[key] for key in fields})


def _options(scan, symptom):
    if symptom in ("heat", "storage", "streaming") or scan["system"]["defer"]:
        return []
    choices = []
    for finding in scan["findings"]:
        command = finding["next_plan"]
        if not command:
            continue
        if symptom in ("memory", "multitasking", "reload") and command != "cleanup-plan":
            continue
        if symptom == "multitasking" and "sustained_cpu" not in finding["reasons"]:
            continue
        if symptom in ("memory", "multitasking", "reload") and "large_pss_under_pressure" not in finding["reasons"]:
            sizes = finding["pss_kib"]
            if (symptom not in ("multitasking", "reload") or "sustained_cpu" not in finding["reasons"]
                    or not _estimated_low(scan) or len(sizes) != 2
                    or any(v is None or v * 10 < scan["resource_snapshots"][0]["total_kib"] for v in sizes)):
                continue
            finding = {**finding, "reasons": [*finding["reasons"], "large_pss_low_file_headroom"]}
        keys = ("next_plan", "package", "decision", "reasons", "cpu_percent", "pss_kib", "pss_sources")
        choices.append({**{k: finding[k] for k in keys}, "rollback": "rollback", "requires_baseline": True})
    candidate = scan["system"]["system_trial"]
    if symptom == "multitasking":
        # Favor persistent contention, not a short spike that skews the average.
        choices.sort(key=lambda r: (-min(r["cpu_percent"]), -min(r["pss_kib"]), r["package"]))
    elif symptom == "reload":
        choices.sort(key=_reload_rank)
    elif candidate and symptom != "memory":
        choices.append({**candidate, "reasons": ["cpu_wait_both_samples", "writable_powersave_policy"]})
    return choices


def _prepare(device, choice, keep, functions, baseline):
    target = choice["next_plan"]
    if target == "governor-plan":
        plan = cleanup.prepare_governor(device, choice["policy"], choice["value"], functions, baseline)
        if plan["previous"] != choice["previous"]:
            raise CheckupError("The CPU policy changed during review.")
    else:
        prepare = cleanup.prepare_background if target == "background-plan" else cleanup.prepare
        plan = prepare(device, choice["package"], keep, functions, baseline)
    return plan


_ACTION = {
    "background-plan": ("background", "reduce_background_cpu", ["delayed_notifications", "delayed_sync"]),
    "cleanup-plan": ("cleanup", "stop_optional_work", ["app_unavailable", "delayed_notifications"]),
    "governor-plan": ("governor", "respond_to_cpu_demand", ["power_and_heat"]),
}


def _recommend(device, directory, choice, plan, result):
    command = choice["next_plan"]
    action, effect, risks = _ACTION[command]
    if plan is not None:
        result["recovery_check"] = cleanup.recovery_readiness(device, directory, plan)
    result["recommendation"] = {**choice, "expected_effect": effect, "risks": list(risks)}
    result["steps"] = [command, "owner_approval", action, "trial-report", "rollback", "rollback-check"]
    if result["symptom"] == "reload":
        result["steps"].insert(3, "trial-record after")
        result["steps"].extend(["trial-record restored", "trial-report --restored"])


def _missing_task(symptom, baseline):
    if symptom == "multitasking" and baseline["schema_version"] != 2:
        return "record_joint_baseline"
    if symptom == "reload" and baseline["mode"] not in ("observed-pair", "reloaded"):
        return "record_return_baseline"
    return None


def _history(device, directory, folder, functions, baseline, options, result):
    public, last, scopes = trial_history.review(folder, profile_checks=functions)
    previous = last["before"]
    if previous["device_build"] != trial.device_build(device):
        raise CheckupError("Choose trials from the selected device and build.")
    trial_series.verify_environment(device, previous["protocol"])
    missing = _missing_task(result["symptom"], previous)
    if missing:
        return missing
    history = {"decision": public["decision"], "matched_variant": None, "task": public["task"],
               "mode": public["mode"], "threshold": public["threshold"], "cycles": len(public["timeline"])}
    result["history"] = history
    winner = public["preferred_variant"]
    if winner is None:
        return history["decision"]
    # Reconnect the report to the last actual closed receipt and its restored values.
    trial.recheck(device, directory, previous, last["restored"], (), profile_checks=functions)
    if baseline is None:
        return "record_matching_baseline"
    if (trial_series.comparison_key(previous, last.values()) != trial_series.comparison_key(baseline, [baseline])
            or baseline["recorded_at_ns"] <= last["restored"]["recorded_at_ns"]):
        raise CheckupError("Use a new baseline matching the task, checks, method and conditions in this history.")
    if "control" in last:
        return "review_controlled_trials"
    if not _compatible(previous, result):
        return "review_conditions"
    if "interval" in baseline:
        intervals = [row["intervals"]["phases"]["before"] for row in public["timeline"]]
        if observation.drift([*intervals, baseline["interval"]]):
            return "review_conditions"
    if trial_history.reference_drift(public["timeline"], baseline["protocol"]["timing_error_ms"],
                                     fresh=baseline):
        return "reference_drift"
    for choice in options:
        plan = _prepare(device, choice, result["keep_packages"], functions, cleanup.digest(baseline))
        if (trial_series.change_scope(plan), None) == scopes[winner-1]:
            history["matched_variant"] = winner
            _recommend(device, directory, choice, plan, result)
            return "review_fresh_plan"
    return "no_matching_change"


def _compatible(baseline, result):
    if "system_snapshot" in baseline:
        states = [baseline["system_snapshot"], *result["system"]["snapshots"]]
        if system_profile.conditions(states)[0]:
            return False
    if "resource_snapshot" in baseline:
        sizes = [baseline["resource_snapshot"], *result["resource_snapshots"]]
        if len({s["total_kib"] for s in sizes}) > 1:
            return False
    return True


def _measure(device, directory, args, result):
    hints = reuse.form_factors(performance._read(device.shell, "getprop", "ro.build.characteristics"))
    observations = {"form_factors": hints}
    advice = reuse.plan({"api_level": device.api}, args.purpose, args.device_type, observations)
    retention_checks = args.keep_function if args.symptom == "reload" and not args.history else None
    baseline = (trial.baseline_for(device, args.trial, starting_in=directory, keep_packages=args.keep_package,
                                   retention_checks=retention_checks) if args.trial else None)
    retention = bool(baseline and "kind" in baseline)
    functions = sorted({*advice["keep_functions"], *args.keep_function, *(baseline["checks"] if baseline else ())})
    result.update(keep_functions=functions, device_type=advice["device_type"], purpose=advice["purpose"])
    if args.symptom == "multitasking":
        result["measurement_tasks"] = ["cold", "work", "switch"]
    if args.symptom == "reload":
        result["measurement_tasks"] = ["resident", "work", "reload", "reload_work"]
        if len(result["keep_packages"]) < 2:
            return "protect_switch_apps"
        if not baseline or retention:
            from .retention_report import MIN_REDUCTION, RETURNS
            if device.api >= 30:
                functions = result["keep_functions"] = sorted({*functions, "notifications", "sync"})
            result["retention_protocol"] = {"returns": RETURNS, "minimum_reduction_percent": MIN_REDUCTION,
                                            "cycles": 2, "exit_history_supported": device.api >= 30}
        if retention:
            from .retention_report import summary
            info = result["retention_baseline"] = summary(baseline)
            result.pop("measurement_tasks")
            if not info["low_memory"] or info["unknown"] or info["other"]:
                return "review_retention_cause"
            if baseline["low_storage"]:
                return "review_storage"
        elif baseline and baseline["mode"] == "reloaded":
            result["measurement_tasks"] = ["reload", "reload_work"]
    if baseline:
        if not retention:
            missing = _missing_task(args.symptom, baseline)
            if missing:
                return missing
            if (not baseline.get("protocol")
                    or trial.compare_boot(baseline, {"boot_marker": trial.boot_marker(device)}) != "same_boot"):
                raise CheckupError("Use a baseline with declared conditions from the current boot.")
        if any(baseline["checks"].get(name) != "works" for name in functions):
            return "check_required_functions"
    scan = resource_scan.scan(device, directory, args.keep_package, functions, args.unused_package, system=True,
                              watch_returns=args.symptom == "reload",
                              legacy_estimate=args.symptom in ("multitasking", "reload") and device.api in (24, 25))
    # A transport can disappear between the scan and the package-specific recovery reads.
    batch.listed_target(device.adb, (device.serial, device.transport))
    total = scan["resource_snapshots"][0]["total_kib"]
    observations["total_ram_kib"] = total
    # Expose a proposed change only after every guide-specific check has passed.
    result.update(system={k: v for k, v in scan["system"].items() if k != "system_trial"},
                  resource_snapshots=scan["resource_snapshots"],
                  workload=reuse.plan({"api_level": device.api}, args.purpose, args.device_type, observations)["workload"],
                  scan_status=scan["status"], observed_apps=len(scan["findings"]),
                  incomplete_memory_apps=scan["incomplete_memory_apps"])
    if args.symptom == "reload":
        result["target_observations"] = scan["target_observations"]
    if args.symptom in ("multitasking", "reload"):
        pattern = scan["system"]["patterns"]["memory"]
        result["memory_signal"] = {"both": "observed", "unknown": "unavailable",
                                   "one": "transient", "neither": "not_observed"}[pattern]
        if _estimated_low(scan):
            result["memory_signal"] = "estimated_low"
    if scan["system"]["defer"] or args.symptom == "heat":
        return "repeat_when_stable"
    if retention:
        states = [baseline["system_snapshot"], *scan["system"]["snapshots"]]
        if (baseline["total_kib"] != total or scan["system"]["patterns"]["low_storage"] == "both"
                or system_profile.conditions(states)[1] is not True):
            return "review_conditions"
    if baseline and not _compatible(baseline, result):
        return "review_conditions"
    if args.symptom == "storage":
        return "storage-scan" if scan["system"]["patterns"]["low_storage"] == "both" else "review_storage"
    if args.symptom == "streaming":
        return "compare_local_copy"
    options = _options(scan, args.symptom)
    if args.history:
        return _history(device, directory, args.history, functions, baseline, options, result)
    if not options:
        if args.symptom == "multitasking":
            return "review_joint_pressure"
        if args.symptom == "reload":
            review = _memory_review(scan)
            if review:
                result["memory_review"] = review
                return "review_memory_app"
            return "review_reload_pressure"
        return "review_memory" if args.symptom == "memory" else "review_observations"
    choice = options[0]
    plan = None
    if baseline or choice["next_plan"] != "governor-plan":
        plan = _prepare(device, choice, result["keep_packages"], functions,
                        cleanup.digest(baseline) if baseline else None)
    _recommend(device, directory, choice, plan, result)
    if args.symptom == "reload" and (retention or not baseline):
        # The count and timing baselines are not interchangeable. Never skip
        # the fresh guide check, which can still withhold the recommendation.
        count_steps = [*result["steps"][:3], "retention-record after", "rollback", "rollback-check",
                       "retention-record restored", "retention-report"]
        if retention:
            result["steps"] = count_steps
        else:
            count = ["retention-record before"]
            if result["retention_protocol"]["exit_history_supported"]:
                count.extend(["guide --trial BEFORE", *count_steps])
            result["measurement_routes"] = dict(retention=count, timing=[
                "trial-record before", "guide --trial BEFORE", *result["steps"]])
            result["steps"] = ["record_baseline", "guide --trial BEFORE"]
    elif not baseline:
        result["steps"].insert(0, "record_baseline")
    return "review_fresh_plan" if baseline else "record_baseline"


def run(adb, target, directory, args):
    answer = _inspect(adb, target, directory, args)
    answer.setdefault("steps", answer["recovery"] or [answer["next_step"]])
    answer.setdefault("recovery_check", None)
    return answer


def _inspect(adb, target, directory, args):
    serial, transport, _ = batch.listed_target(adb, target)

    def shell(*cmd):
        return adb("-s", serial, "shell", *cmd, transport_id=transport).strip()

    version = performance._read(shell, "getprop", "ro.build.version.sdk")
    api = int(version) if re.fullmatch(r"[1-9][0-9]{0,2}", version) else None
    result = {"api_level": api, "live_writes": False, "hardware_qualified": False, "speedup_measured": False,
              "requires_owner_approval": True, "home_resolution": "unverified", "recommendation": None,
              "recovery": [], "symptom": args.symptom, "keep_functions": sorted(set(args.keep_function))}
    if performance._read(shell, "getprop", "ro.kernel.qemu") == "1":
        avd = performance._read(shell, "getprop", "ro.boot.qemu.avd_name") or performance._read(
            shell, "getprop", "ro.kernel.qemu.avd_name")
        for prefix, status in (("androbolic-art-", "art-status"), ("androbolic-legacy-", "avd-status")):
            if avd.startswith(prefix):
                return dict(result, next_step="check_emulator_status", recovery=[status])
    if api is None or api < 24 or api > 36 and not any(
            (directory / name).exists() for name in ("cleanup.sqlite3", "quarantine.sqlite3")):
        return _manual(adb, target, args, result)
    device = cleanup.Device(adb, target, receipt_lookup=True)
    if device.api != api:
        raise CheckupError("The Android API changed during selection.")
    recovery = _recovery(device, directory)
    if recovery:
        return dict(result, next_step="check_active_change", recovery=recovery)
    if api > 36:
        return _manual(adb, target, args, result)
    initial = resource_scan.guarded_boot(device, directory)
    try:
        home = debloat.launcher(device.shell)
    except CheckupError:
        return dict(result, next_step="verify_home")
    result["home_resolution"] = "verified"
    result["keep_packages"] = sorted(set(args.keep_package))
    result["next_step"] = _measure(device, directory, args, result)
    same = cleanup.Device(adb, target)
    if (device.identity != same.identity or device.api != same.api or _recovery(same, directory)
            or resource_scan.guarded_boot(same, directory) != initial or home != debloat.launcher(same.shell)):
        raise CheckupError("The Android device, Home or recovery state changed during review.")
    return result
