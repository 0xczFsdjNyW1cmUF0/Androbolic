"""Record an owner-timed task and compare reversible cleanup on one Android."""

import json
import os
import re
import sys
import time
from statistics import median

from . import checkup
from . import cleanup
from . import debloat, observation, system_profile, trial_series
from .adb_tools import CheckupError


PHASES = ("before", "control", "after", "restored")
TASKS = ("app-start", "app-switch", "home", "custom")
MODES = ("cold", "warm", "manual") + trial_series.RETURN_MODES
CHECK_RESULTS = ("works", "fails", "unchecked")
CONTROL_VERIFICATIONS = ("device_reported_boot_change", "owner_confirmed")
PROFILE_PATTERNS = {"model": r"[a-zA-Z0-9_ .()+-]{1,80}", "build": r"[a-zA-Z0-9_./:+-]{1,200}"}


def samples(values):
    if not isinstance(values, list) or not 5 <= len(values) <= 30 or any(
        type(value) is not int or not 1 <= value <= 600_000 for value in values
    ):
        raise CheckupError("Use 5 to 30 whole-millisecond timings between 1 ms and 10 minutes.")
    return values


def time_task():
    if not sys.stdin.isatty():
        raise CheckupError("Use an interactive terminal for timing, or provide --samples-ms.")
    values = []
    for index in range(1, 6):
        print(f"Run {index}/5. Set up the task, press Enter, then start the action on Android.", file=sys.stderr)
        input()
        start = time.monotonic_ns()
        print("Press Enter when the task is ready to use.", file=sys.stderr)
        input()
        values.append(round((time.monotonic_ns() - start) / 1_000_000))
    return values


def device_build(device):
    return cleanup.digest(device.key, device.build)


def describe_device(device):
    profile = {"api_level": device.api}
    try:
        model = device.shell("getprop", "ro.product.model")
    except CheckupError:
        model = ""
    hardware, android_id, _ = device.identity
    identifiers = {hardware.lower(), android_id.lower(), device.serial.lower()}
    host, separator, port = device.serial.rpartition(":")
    if separator and port.isdecimal() and host:
        identifiers.add(host.strip("[]").lower())
    for field, value in (("model", model), ("build", device.build)):
        if re.fullmatch(PROFILE_PATTERNS[field], value) and not any(
            identifier in value.lower() for identifier in identifiers
        ):
            profile[field] = value
    return profile


def change_marker(device, directory):
    with cleanup.journal(directory) as database:
        return cleanup.change_marker(database, device.key)


def return_scope(device, keep_packages):
    packages = sorted(set(keep_packages))
    if len(packages) < 2 or set(packages) - cleanup.inventory(device, "-e"):
        raise CheckupError("Protect both enabled switch targets with separate --keep-package options.")
    return cleanup.digest("app-switch", packages)


def baseline_for(device, path, *, starting_in=None, keep_packages=(), retention_checks=None):
    baseline = load_record(path)
    if retention_checks is not None and starting_in is not None and "kind" in baseline:
        from . import retention
        retention.verify_baseline(device, starting_in, baseline, keep_packages, retention_checks)
        return baseline
    validate(baseline, "before")
    if baseline["synthetic"] or baseline["device_build"] != device_build(device):
        raise CheckupError("The baseline belongs to a different physical device or Android build.")
    if starting_in is not None:
        if (baseline["schema_version"] == 3
                and baseline["return_scope"] != return_scope(device, keep_packages)):
            raise CheckupError("Keep the same switch targets and protected apps as in the baseline.")
        trial_series.verify_environment(device, baseline.get("protocol"))
        marker = change_marker(device, starting_in)
        if marker != baseline.get("change_marker"):
            raise CheckupError("An operation intervened. Record a fresh baseline.")
        device.baseline_marker = marker
    return baseline


def boot_marker(device):
    try:
        value = device.shell("cat", "/proc/sys/kernel/random/boot_id")
    except CheckupError:
        return None
    if re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", value):
        return cleanup.digest(value.lower())
    return None


def verify_control(baseline, marker, confirmed):
    original = baseline.get("boot_marker")
    if original and marker:
        if original == marker:
            raise CheckupError("The device reports the same boot. Restart Android before measuring the control.")
        return "device_reported_boot_change"
    if not confirmed:
        raise CheckupError("Android did not expose a boot marker. Use --confirm-reboot after a real restart.")
    return "owner_confirmed"


def _checkpoint(device, directory, phase, trial_id, group_receipt, *, verify_plan_home=False):
    if group_receipt is None:
        receipt, functions, plan = cleanup.trial_checkpoint(device, directory, phase, trial_id)
        scope = trial_series.change_scope(plan) if plan else None
        plans = [plan] if plan else []
        homes = set()
    else:
        from .device_batch import DeviceBatch

        batch = DeviceBatch(device, directory, None)
        receipt, functions = batch.measurement_checkpoint(group_receipt, phase, trial_id)
        scope = trial_series.group_scope(batch, functions)
        plans = [s["before"]["plan"] for s in batch.steps.values() if "plan" in s["before"]]
        homes = {batch.original_home} if batch.original_home else set()
    if verify_plan_home and any("package" in item and not item.get("installation") for item in plans):
        raise CheckupError("The receipt has no installation identity for this app.")
    homes.update(item.get("home") for item in plans)
    if verify_plan_home and homes != {debloat.launcher(device.shell)}:
        raise CheckupError("The original Home resolution cannot be confirmed from this receipt.")
    return receipt, functions, scope


def _answers(checks):
    answers = {}
    for item in checks:
        name, _, result = item.partition("=")
        if name not in cleanup.OWNER_FUNCTIONS or result not in CHECK_RESULTS or name in answers:
            raise CheckupError("Use one result per known function, in the form FUNCTION=works|fails|unchecked.")
        answers[name] = result
    return answers


def capture(device, directory, phase, task, output, timings=None, *,
            mode=None, checks=(), ad_events=None, baseline=None, scenario=None, confirm_reboot=False,
            group_receipt=None, resources=False, min_gain_ms=None, timing_error_ms=None,
            conditions=None, same_conditions=False, min_gain_percent=None, system=False,
            observe_seconds=None, watch_package=None, work_ms=None, switch_ms=None,
            reload_ms=None, reload_work_ms=None, keep_packages=()):
    if group_receipt is not None and (phase not in ("after", "restored")
                                      or not re.fullmatch(r"[a-f0-9]{32}", group_receipt)):
        raise CheckupError("Use a valid --group receipt only for the after or restored measurement.")
    collection = "terminal_timer" if timings is None else "owner_entered"
    mode = mode or (baseline["mode"] if baseline else "manual")
    tracks = {key: values for key, values in zip(trial_series.TRACKS, (work_ms, switch_ms, reload_ms, reload_work_ms))
              if values is not None}
    version = 3 if mode in trial_series.RETURN_MODES else 2 if tracks else 1
    if keep_packages and (version != 3 or phase != "before"):
        raise CheckupError("Declare protected switch targets only on the app return baseline.")
    protected = return_scope(device, keep_packages) if version == 3 and phase == "before" else None
    names = trial_series.activities({"schema_version": version, "mode": mode})
    if (set(tracks) != {name + "_ms" for name in names}
            or names and (timings is None or any(len(samples(t)) != len(timings) for t in tracks.values()))):
        raise CheckupError("Supply equal sample counts for every required task in this mode.")
    if baseline is not None and (version != baseline["schema_version"]
                                 or names and len(timings) != len(baseline["samples_ms"])):
        raise CheckupError("Use the same tasks and sample counts as the baseline.")
    reference_window = baseline.get("interval") if baseline else None
    if phase != "before":
        if observe_seconds is not None:
            raise CheckupError("Only set an observation length on the baseline.")
        if reference_window is not None:
            observe_seconds = reference_window["seconds"]
    if watch_package is not None and observe_seconds is None:
        raise CheckupError("Watching an app needs an observation interval.")
    system = system or bool(names) or observe_seconds is not None
    resources = resources or system
    if phase == "before":
        if baseline is not None or not isinstance(scenario, str) or not valid_scenario(scenario):
            raise CheckupError("Describe the exact baseline task with --scenario.")
        trial_id = None
        if same_conditions:
            raise CheckupError("Declare the baseline conditions first.")
        rules = trial_series.protocol(device, min_gain_ms, timing_error_ms, conditions, min_gain_percent)
    else:
        if baseline is None or scenario is not None:
            raise CheckupError("Give the original --baseline file for this measurement.")
        if (task, mode, collection) != (baseline["task"], baseline["mode"], baseline["collection"]):
            raise CheckupError("Use the baseline task, timing mode and measurement method.")
        scenario = baseline["scenario"]
        trial_id = cleanup.digest(baseline)
        if resources and "resource_snapshot" not in baseline:
            raise CheckupError("Enable --resources when recording the baseline.")
        resources = "resource_snapshot" in baseline
        if system and "system_snapshot" not in baseline:
            raise CheckupError("Enable --system when recording the baseline.")
        system = "system_snapshot" in baseline
        if any(value is not None for value in (min_gain_ms, timing_error_ms, conditions, min_gain_percent)):
            raise CheckupError("Choose thresholds and conditions only when recording the baseline.")
        rules = baseline.get("protocol")
        if same_conditions and not rules:
            raise CheckupError("The baseline has no declared trial conditions.")
        trial_series.verify_environment(device, rules)
    if version == 2 and (task != "app-start" or mode != "cold" or not rules or "min_gain_percent" not in rules):
        raise CheckupError("Joint trials need cold app-start, declared conditions and both gain thresholds.")
    if version == 3 and (task != "app-switch" or not rules or "min_gain_percent" not in rules):
        raise CheckupError("Return trials need app-switch, declared conditions and both gain thresholds.")
    answers = _answers(checks)
    if ad_events is not None and not 0 <= ad_events <= 100_000:
        raise CheckupError("Use a nonnegative ad count for the recorded task.")
    if confirm_reboot and phase != "control":
        raise CheckupError("A reboot confirmation applies only to the control phase.")

    initial_change = change_marker(device, directory) if phase in ("before", "control") else None
    if phase == "control" and initial_change != baseline.get("change_marker"):
        raise CheckupError("Record a fresh baseline before measuring a control.")
    receipt, required, scope = _checkpoint(device, directory, phase, trial_id, group_receipt)
    if output.exists():
        raise CheckupError("Choose a new file for the measurement record.")
    marker = boot_marker(device)
    control_verification = verify_control(baseline, marker, confirm_reboot) if phase == "control" else None
    values = samples(time_task() if timings is None else timings)
    if observe_seconds is not None:
        interval = observation.measure(device.shell, observe_seconds, device=device, package=watch_package,
                                       expected=reference_window)
    if resources:
        from .performance import resource_snapshot
        snapshot = resource_snapshot(device.shell)
    if system:
        context = system_profile.snapshot(device.shell, device.api)
    try:
        storage = checkup.storage_available(device.shell("df", "-k", "/data"))
    except CheckupError:
        storage = None
    same = cleanup.Device(device.adb, (device.serial, device.transport))
    trial_series.verify_environment(same, rules)
    if ((phase in ("before", "control") and initial_change != change_marker(same, directory))
            or same.identity != device.identity or marker != boot_marker(same)
            or _checkpoint(same, directory, phase, trial_id, group_receipt) != (receipt, required, scope)):
        raise CheckupError("The Android device or cleanup state changed during recording.")
    record = {
        "schema_version": 1, "synthetic": False, "phase": phase, "task": task, "mode": mode,
        "device_build": device_build(device), "receipt": receipt, "baseline_digest": trial_id,
        "scenario": scenario, "collection": collection,
        "boot_marker": marker, "control_verification": control_verification,
        "recorded_at_ns": time.time_ns(), "samples_ms": values,
        "checks": {**dict.fromkeys(required, "unchecked"), **answers},
        "storage_available_kib": storage, "ad_events": ad_events,
    }
    if resources:
        record["resource_snapshot"] = snapshot
    if system:
        record["system_snapshot"] = context
    if observe_seconds is not None:
        record["interval"] = interval
    if group_receipt is not None:
        record["operation"] = "group"
    if rules:
        if phase == "before":
            record["protocol"] = rules
        else:
            record["same_conditions"] = same_conditions
            if phase in ("after", "restored"):
                record["change_scope"] = scope
    if phase == "before":
        record["device_profile"] = describe_device(same)
        record["change_marker"] = initial_change
    if protected:
        if return_scope(same, keep_packages) != protected:
            raise CheckupError("The protected apps changed while recording.")
        record["return_scope"] = protected
    if names:
        # A reader unaware of these additional tasks must reject the entire record.
        record.update(schema_version=version, **tracks)
        validate(record, phase)
    with open(output, "x", encoding="utf-8", opener=_private_file) as file:
        json.dump(record, file, indent=2)
        file.write("\n")
    return {"phase": phase, "sample_count": len(values), "collection": collection,
            "checks": record["checks"]}


def recheck(device, directory, before, restored, checks, *, profile_checks=()):
    """Re-read restored state without repeating any action or assuming a reboot."""
    validate(before, "before")
    validate(restored, "restored")
    trial_series.check_binding(before, restored)
    trial_id = cleanup.digest(before)
    if (before["synthetic"] or restored["synthetic"] or before["device_build"] != device_build(device)
            or restored["baseline_digest"] != trial_id or restored["recorded_at_ns"] <= before["recorded_at_ns"]
            or any(restored[k] != before[k] for k in ("device_build", "task", "mode", "collection", "scenario"))):
        raise CheckupError("The recovery measurement does not match this device and baseline.")
    return check_restore(device, directory, restored["receipt"], checks, group=restored.get("operation") == "group",
                         before=before, restored=restored, profile_checks=profile_checks)


def check_restore(device, directory, receipt, checks, *, group=False, before=None, restored=None, profile_checks=()):
    """Verify the latest closed receipt. No timing data is needed after a failed trial."""
    if not re.fullmatch(r"[a-f0-9]{32}", receipt) or (group and device.user != "0"):
        raise CheckupError("Use the original receipt and the same foreground user. Groups require user 0.")
    answers = _answers(checks)
    timed = before is not None
    trial_id = cleanup.digest(before) if timed else None
    rules = before.get("protocol") if timed else None
    marker = boot_marker(device)

    def verified_state(current):
        trial_series.verify_environment(current, rules)
        return _checkpoint(current, directory, "restored" if timed else "recheck", trial_id,
                           receipt if group else None, verify_plan_home=rules is None)

    checkpoint = verified_state(device)
    recorded_receipt, required, scope = checkpoint
    if receipt != recorded_receipt or (rules and scope != restored["change_scope"]):
        raise CheckupError("The recorded change does not match the latest restored receipt.")
    same = cleanup.Device(device.adb, (device.serial, device.transport), user=device.user)
    if (same.identity != device.identity or marker != boot_marker(same)
            or checkpoint != verified_state(same)):
        raise CheckupError("The device or restoration state changed while rechecking.")
    functions = {"home", *required, *profile_checks}
    if timed:
        functions.update(before["checks"], restored["checks"])
    statuses = {**dict.fromkeys(sorted(functions), "unchecked"), **answers}
    result = "state_and_checks_passed"
    if "fails" in statuses.values():
        result = "function_failed"
    elif "unchecked" in statuses.values():
        result = "check_required_functions"
    return {"state_verified": True, "home_resolution": "matches", "live_writes": False, "result": result,
            "boot_comparability": compare_boot(restored, {"boot_marker": marker}) if timed else "unknown",
            "functional_checks": statuses}


def _private_file(path, flags):
    return os.open(path, flags, 0o600)


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate measurement field")
    return fields


def _invalid_constant(value):
    raise ValueError("Unexpected numeric constant")


def load_record(path):
    with path.open("rb") as file:
        raw = file.read(65537)
    if len(raw) > 65536:
        raise CheckupError("Measurement files must be 64 KiB or smaller.")
    try:
        record = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields, parse_constant=_invalid_constant)
        if not isinstance(record, dict):
            raise ValueError("Expected a measurement object")
        # Records have one object level underneath the root plus arrays of scalars.
        for field in record.values():
            contents = field.values() if isinstance(field, dict) else field if isinstance(field, list) else ()
            if any(isinstance(item, (list, dict)) for item in contents):
                raise ValueError("Unexpected nested measurement")
        return record
    except (ValueError, RecursionError) as error:
        raise CheckupError("The measurement file is not valid JSON.") from error


def valid_scenario(value):
    return isinstance(value, str) and 1 <= len(value) <= 160 and bool(value.strip()) and value.isprintable()


def validate_resources(snapshot):
    pressure = ("cpu_some_avg10_percent", "memory_some_avg10_percent")
    if not isinstance(snapshot, dict) or set(snapshot) != {"total_kib", "available_kib", *pressure}:
        raise CheckupError("Invalid resource snapshot fields.")
    total, available = snapshot["total_kib"], snapshot["available_kib"]
    if (total is not None and (type(total) is not int or not 0 < total < 10**20)
            or available is not None and (type(available) is not int or not total or not 0 <= available <= total)):
        raise CheckupError("Invalid memory snapshot.")
    for key in pressure:
        value = snapshot[key]
        if value is not None and (type(value) not in (int, float) or not 0 <= value <= 100):
            raise CheckupError("Invalid pressure snapshot.")


def validate(record, phase):
    valid = (
        isinstance(record, dict) and type(record.get("schema_version")) is int
        and record.get("schema_version") in (1, 2, 3) and record.get("phase") == phase
        and type(record.get("synthetic")) is bool and record.get("task") in TASKS and record.get("mode") in MODES
        and isinstance(record.get("device_build"), str)
        and re.fullmatch(r"[a-f0-9]{64}", record["device_build"])
        and type(record.get("recorded_at_ns")) is int and record["recorded_at_ns"] > 0
        and valid_scenario(record.get("scenario"))
        and record.get("collection") in ("terminal_timer", "owner_entered")
        and isinstance(record.get("checks"), dict)
        and all(key in cleanup.OWNER_FUNCTIONS and val in CHECK_RESULTS for key, val in record["checks"].items())
    )
    if not valid:
        raise CheckupError(f"Invalid {phase} measurement record.")
    trial_series.validate(record, phase)
    if "resource_snapshot" in record:
        validate_resources(record["resource_snapshot"])
    if "system_snapshot" in record:
        if "resource_snapshot" not in record:
            raise CheckupError("System readings also require a resource snapshot.")
        system_profile.validate(record["system_snapshot"])
    if "interval" in record:
        if "system_snapshot" not in record:
            raise CheckupError("An observation interval needs the related system snapshot.")
        observation.validate(record["interval"])
    for field in ("ad_events", "storage_available_kib"):
        value = record.get(field)
        if value is not None and (type(value) is not int or value < 0):
            raise CheckupError(f"Invalid measurement field: {field}.")
    receipt = record.get("receipt")
    if phase in ("before", "control"):
        valid_receipt = receipt is None
    else:
        valid_receipt = isinstance(receipt, str) and re.fullmatch(r"[a-f0-9]{32}", receipt)
    if not valid_receipt:
        raise CheckupError(f"Invalid cleanup receipt for the {phase} measurement.")
    operation = record.get("operation")
    if operation is not None and (operation != "group" or phase not in ("after", "restored")):
        raise CheckupError(f"Invalid operation for the {phase} measurement.")
    baseline = record.get("baseline_digest")
    if phase == "before":
        valid_baseline = baseline is None
    else:
        valid_baseline = isinstance(baseline, str) and re.fullmatch(r"[a-f0-9]{64}", baseline)
    if not valid_baseline:
        raise CheckupError(f"Invalid baseline reference for the {phase} measurement.")
    marker = record.get("boot_marker")
    control_verification = record.get("control_verification")
    if marker is not None and (not isinstance(marker, str) or not re.fullmatch(r"[a-f0-9]{64}", marker)):
        raise CheckupError("Invalid boot marker.")
    if phase == "control" and control_verification not in CONTROL_VERIFICATIONS:
        raise CheckupError("The control has no reboot evidence.")
    if phase != "control" and control_verification is not None:
        raise CheckupError("Unexpected reboot evidence.")
    samples(record.get("samples_ms"))
    version = record["schema_version"]
    names = trial_series.activities(record)
    expected = {name + "_ms" for name in names}
    if ((version == 3) != (record["mode"] in trial_series.RETURN_MODES)
            or expected != set(trial_series.TRACKS).intersection(record)):
        raise CheckupError("Measurement format, mode and activity samples must agree.")
    if names and (version == 2 and (record["task"], record["mode"]) != ("app-start", "cold")
                  or version == 3 and record["task"] != "app-switch"
                  or record["collection"] != "owner_entered" or record["synthetic"] or "system_snapshot" not in record
                  or phase == "before" and "min_gain_percent" not in record.get("protocol", {})
                  or phase != "before" and "same_conditions" not in record
                  or any(len(samples(record[key])) != len(record["samples_ms"]) for key in expected)):
        raise CheckupError("Invalid multi-activity measurement.")


def stats(record, key="samples_ms"):
    values = record[key]
    return {"sample_count": len(values), "median_ms": median(values),
            "min_ms": min(values), "max_ms": max(values)}


def compare_boot(reference, measurement):
    reference_boot = reference.get("boot_marker")
    measurement_boot = measurement.get("boot_marker")
    if not reference_boot or not measurement_boot:
        return "unknown"
    return "same_boot" if reference_boot == measurement_boot else "different_boot"


def compare_restored_timing(reference, restored, boot_comparability):
    result = "unclear"
    if boot_comparability == "same_boot":
        if reference["min_ms"] <= restored["median_ms"] <= reference["max_ms"]:
            result = "median_in_reference_range"
        else:
            result = "median_outside_reference_range"
    return {"boot_comparability": boot_comparability,
            "median_change_ms": restored["median_ms"] - reference["median_ms"],
            "result": result}


def emulator_series(series):
    """Summarise repeated A/B/A observations from one isolated, same-boot harness."""
    rounds = []
    seen = set()
    for row in series:
        if set(row) != {"before", "after", "restored"}:
            raise CheckupError("An emulator round requires all three phases.")
        values = {key: stats({"samples_ms": samples(times)}) for key, times in row.items()}
        seen.add(tuple(tuple(row[phase]) for phase in ("before", "after", "restored")))
        baseline = values["before"]
        values["separated"] = values["after"]["max_ms"] < baseline["min_ms"]
        values["returned"] = baseline["min_ms"] <= values["restored"]["median_ms"] <= baseline["max_ms"]
        rounds.append(values)
    repeatable = len(seen) >= 2 and all(r["separated"] and r["returned"] for r in rounds)
    return {"rounds": rounds, "result": "repeatable_in_emulator" if repeatable else "unclear"}


def optimization_review(timing, checks):
    """Interpret one resource trial. Recovering a setting alone is not timing evidence."""
    if any("fails" in row.values() for row in checks.values()):
        return "investigate_failed_functions"
    if timing["result"] == "slower":
        return "avoid_regression"
    if timing["result"] != "faster":
        return "benefit_not_established"
    if "restored" not in timing:
        return "measure_after_rollback"
    if (timing["rollback_comparison"]["result"] != "median_in_reference_range"
            or timing["after"]["max_ms"] >= timing["restored"]["min_ms"]):
        return "benefit_not_established"
    phases = {"before", "after", "restored"} | ({"control"} if "control" in timing else set())
    if not checks or any(row.get(phase) != "works" for row in checks.values() for phase in phases):
        return "verify_required_functions"
    return "benefit_observed_in_one_trial"


def validate_cycle(records):
    before = records["before"]
    control, after, restored = (records.get(phase) for phase in ("control", "after", "restored"))
    for phase, record in records.items():
        validate(record, phase)
        if phase != "before":
            trial_series.check_binding(before, record)
        if ("resource_snapshot" in before) != ("resource_snapshot" in record):
            raise CheckupError("Resource snapshots must follow the baseline for all phases.")
        if ("system_snapshot" in before) != ("system_snapshot" in record):
            raise CheckupError("System snapshots must follow the baseline for all phases.")
        if observation.protocol(before) != observation.protocol(record):
            raise CheckupError("Observation length and watched installation must match the baseline.")
        if any(record[key] != before[key] for key in
               ("synthetic", "device_build", "task", "mode", "scenario", "collection")):
            raise CheckupError("Measurements must use the same device, build, scenario and timing method.")
        if phase != "before" and record["baseline_digest"] != cleanup.digest(before):
            raise CheckupError("Measurements reference a different trial baseline.")
    order = [records[phase]["recorded_at_ns"] for phase in PHASES if phase in records]
    if order != sorted(set(order)) or restored is not None and after is not None and (
        restored["receipt"] != after["receipt"] or restored.get("operation") != after.get("operation")
        or restored.get("change_scope") != after.get("change_scope")
    ):
        raise CheckupError("Measurement order or rollback receipt does not match the trial.")
    if control is not None:
        expected = control["control_verification"]
        if verify_control(before, control.get("boot_marker"), expected == "owner_confirmed") != expected:
            raise CheckupError("Reboot evidence does not match the control measurement.")


def _timing(records, key):
    control, restored = records.get("control"), records.get("restored")
    reference = "control" if control is not None else "before"
    timing = {phase: stats(record, key) for phase, record in records.items()}
    a, b = timing[reference], timing["after"]
    boot_comparability = compare_boot(records[reference], records["after"])
    result = "unclear"
    if boot_comparability == "same_boot":
        if b["max_ms"] < a["min_ms"]:
            result = "faster"
        elif b["min_ms"] > a["max_ms"]:
            result = "slower"
    timing.update(reference=reference, change_ms=b["median_ms"] - a["median_ms"], result=result,
                  boot_comparability=boot_comparability)
    if control is not None:
        timing["control_verification"] = control["control_verification"]
    if restored is not None:
        timing["rollback_comparison"] = compare_restored_timing(
            a, timing["restored"], compare_boot(records[reference], restored))
    return timing


def _activities(records, checks, environment, issues):
    # Each activity shares the same receipt, environment, checks and threshold.
    results = {}
    for name in trial_series.activities(records["before"]):
        timing = _timing(records, name + "_ms")
        result = trial_series.criterion(records, timing, checks, environment)
        if "restored" not in records:
            # Even before rollback, an unconvincing secondary task must block a keep decision.
            _, unmet = trial_series.gain_issues(timing[timing["reference"]]["min_ms"],
                                                timing["after"]["max_ms"], records["before"]["protocol"])
            result["issues"].extend(unmet)
        issues.extend(issue for issue in result["issues"] if issue not in issues)
        results[name] = {"timing": timing, **result}
    return results


def report(before, after, *, control=None, restored=None, include_device_profile=False, profile_checks=()):
    records = {"before": before, "after": after}
    if control is not None:
        records["control"] = control
    if restored is not None:
        records["restored"] = restored
    validate_cycle(records)
    reference = "control" if control is not None else "before"
    timing = _timing(records, "samples_ms")
    names = sorted(set(profile_checks).union(*(record["checks"] for record in records.values())))
    checks = {name: {phase: record["checks"].get(name, "unchecked") for phase, record in records.items()}
              for name in names}
    # A profile review covers the full cycle, including baseline and reboot control.
    # Keep the original post-change recommendation for reports without that request.
    results = {value for row in checks.values() for phase, value in row.items()
               if profile_checks or phase in ("after", "restored")}
    recommendation = "review_result"
    if "fails" in {row.get("restored") for row in checks.values()}:
        recommendation = "review_failed_functions_after_restore"
    elif "fails" in results:
        recommendation = "review_failed_functions"
    elif "unchecked" in results:
        recommendation = "check_required_functions"
    effects = {}
    for field in ("storage_available_kib", "ad_events"):
        original, final = records[reference].get(field), after.get(field)
        if original is not None and final is not None:
            effects[field] = {"reference": original, "after": final, "change": final - original}
    summary = {"synthetic": before["synthetic"], "task": before["task"], "mode": before["mode"],
               "collection": before["collection"], "timing": timing, "functional_checks": checks,
               "effects": effects, "recommendation": recommendation}
    environment = []
    if "resource_snapshot" in before:
        summary["resource_snapshots"] = {key: record["resource_snapshot"] for key, record in records.items()}
        summary["optimization_review"] = optimization_review(timing, checks)
        if len({s["total_kib"] for s in summary["resource_snapshots"].values()}) != 1:
            environment.append("memory_capacity_changed")
    if "system_snapshot" in before:
        summary["system"] = system_profile.compare(records, reference)
        environment.extend(summary["system"]["issues"])
    if "interval" in before:
        summary["intervals"] = observation.compare(records, reference)
        environment.extend(summary["intervals"]["issues"])
    if environment:
        summary["environment_issues"] = environment
        if summary["optimization_review"] in ("benefit_observed_in_one_trial", "measure_after_rollback",
                                               "avoid_regression"):
            summary["optimization_review"] = "benefit_not_established"
    if "protocol" in before:
        summary["threshold"] = trial_series.threshold(before["protocol"])
        summary["criterion"] = trial_series.criterion(records, timing, checks, environment)
        issues = summary["criterion"]["issues"]
        if trial_series.activities(before):
            summary["activities"] = _activities(records, checks, environment, issues)
            if len(trial_series.sample_sets(list(records.values()))) != 1 + len(summary["activities"]):
                issues.append("duplicate_activity_samples")
            if before["mode"] == "controlled-pair":
                issues.append("controlled_reload")
        summary["next_step"] = trial_series.next_step(records, timing, issues)
        if ((issues and summary.get("optimization_review") == "benefit_observed_in_one_trial")
                or ("slower_observed" in issues and summary.get("optimization_review") == "avoid_regression")):
            summary["optimization_review"] = "benefit_not_established"
        if "activities" in summary and "function_failed" not in issues:
            if "regression" in issues:
                summary["optimization_review"] = "avoid_regression"
            elif summary["next_step"] == "offer_rollback":
                summary["optimization_review"] = "benefit_not_established"
    if after.get("operation") == "group":
        summary["operation"] = "group"
    if include_device_profile:
        profile = before.get("device_profile")
        if not isinstance(profile, dict) or type(profile.get("api_level")) is not int or not 24 <= profile["api_level"] <= 36:
            raise CheckupError("The baseline has no valid device profile to share.")
        public = {"api_level": profile["api_level"]}
        for field, pattern in PROFILE_PATTERNS.items():
            value = profile.get(field)
            if isinstance(value, str) and re.fullmatch(pattern, value):
                public[field] = value
        summary["device_profile"] = public
    return summary


def demo():
    from . import batch
    from . import quarantine
    from .simulator import simulate_app_cleanup, simulate_system_trial

    cleanup_example = batch.simulate_batch(24, False)
    example = {"schema_version": 1, "synthetic": True, "task": "home", "mode": "manual",
               "device_build": "0" * 64, "scenario": "Open a TV app", "collection": "owner_entered"}
    before = {**example, "phase": "before", "receipt": None, "recorded_at_ns": 1,
              "samples_ms": [900, 910, 920, 930, 940], "checks": {"remote-buttons": "works"}, "baseline_digest": None}
    after = {**example, "phase": "after", "receipt": "0" * 32, "recorded_at_ns": 2,
             "samples_ms": [700, 710, 720, 730, 740], "checks": {"remote-buttons": "fails"},
             "baseline_digest": cleanup.digest(before)}
    restored = {**before, "phase": "restored", "receipt": after["receipt"], "recorded_at_ns": 3,
                "baseline_digest": after["baseline_digest"]}
    return {"synthetic": True, "app_cleanup": simulate_app_cleanup(), "system_trial": simulate_system_trial(),
            "file_quarantine": quarantine.demo(),
            "cleanup": cleanup_example,
            "automatic_recovery_example": batch.simulate_batch(24, True),
            "trial": report(before, after, restored=restored)}
