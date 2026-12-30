"""Manual A/B/A experiments for devices without a reversible Android backend."""

from .adb_tools import CheckupError


_EXPERIMENTS = {
    "everyday": ("Switch between the two usual apps and wait for input.",
                 "Repeat with one optional document closed after saving it. Watch for app reloads.",
                 "Reopen the saved document at its original position and repeat the switch."),
    "music": ("Start the same track from its usual source and time the first sound.",
              "Play an existing local copy at the same volume and check screen-off audio.",
              "Return to the original source and verify audio focus and playback controls."),
    "reading": ("Open the same illustrated page and time the next page turn.",
                "Use a text-only copy of that chapter. Keep page keys and the reading position.",
                "Reopen the original book at the saved position and repeat the page turn."),
    "photo-frame": ("Time the original photo sequence until the next image is fully visible.",
                    "Use a separate set of display-sized copies with the same order and interval.",
                    "Select the original sequence again. Check image quality and the interval."),
    "navigation": ("While parked, time a route preview between two fixed points.",
                   "While parked, preview that route with an existing offline map and check voice prompts.",
                   "Restore the original map source and route options while parked. Verify directions."),
    "dashboard": ("Time a full refresh until the usual panel responds to input.",
                  "Preview one panel in a separate view. Keep alarms and updates enabled.",
                  "Return to the original layout and check every feed and alert."),
    "playback": ("Time the first frame of the usual local clip.",
                 "Try a lower-resolution copy with the same content. Check frame drops and audio sync.",
                 "Play the original clip again and check audio and remote controls."),
    "reference": ("Look up five fixed words in the original local dictionary and check the results.",
                  "Use a separate, smaller text index for the same entries. Compare matching results.",
                  "Reopen the original collection and repeat all five searches."),
    "resume": ("Save the document. Open it through the usual entry point and time the first input.",
               "Leave with Home and return to the same task from recent apps. Count reloads separately.",
               "Use the original entry point again and verify the saved position and input."),
    "kiosk": ("With the administrator, time one operation on test data.",
              "Preview a smaller test dataset in the same app. Preserve management and peripherals.",
              "Restore the original test dataset and verify offline recovery with the administrator."),
}
_MEMORY = {
    "up_to_256": "Start with one small local item. Record whether returning to Home reloads the task.",
    "up_to_512": "Compare one task with a return from one other app. Check the saved position.",
    "up_to_1024": "Repeat a two-app switch with the same content and observe reloads and background audio.",
    "above_1024": "Repeat the everyday workload and measure pressure before considering background limits.",
    "unknown": "Repeat one task without assuming a memory limit. Record any reloads.",
}


def _hardware(observations):
    arch = observations.get("cpu_arch")
    abi = observations.get("abi")
    online = observations.get("online_cpus")
    disk = observations.get("data_disk")
    cpu_task = None
    if arch in ("armv5", "armv6") or online == 1:
        cpu_task = "Compare a pre-sized copy with on-device scaling or decoding in a single task."
    elif arch or online or abi:
        cpu_task = "Compare one decode with and without a second optional task. Keep the same input."
    storage_test = None
    if disk:
        storage_test = ("Compare one local indexed lookup with an equivalent full scan. Check identical results."
                        if disk in ("mmc", "sd_card", "mmc_block") else
                        "Time the same local read with a cold and a warm app. Track I/O waits separately.")
    return {"cpu_profile": arch, "abi": abi, "online_cpus": online, "cpu_test": cpu_task,
            "runtime_hint": observations.get("runtime"), "storage_profile": disk,
            "data_scheduler": observations.get("data_scheduler"), "storage_test": storage_test,
            "latency_measured": False}


def plan(api, purpose, kind, observations, ram_mib=None):
    if ram_mib is not None and (type(ram_mib) is not int or not 1 <= ram_mib <= 1048576):
        raise CheckupError("Use a positive --ram-mib value of at most 1048576 for offline planning.")
    capacity = observations.get("total_ram_kib")
    if capacity is not None and ram_mib is not None:
        raise CheckupError("Keep measured and estimated memory in separate plans.")
    source = None
    if ram_mib is not None:
        capacity, source = ram_mib * 1024, "owner_estimate"
    elif capacity is not None:
        source = "mem_total"
    band = "unknown"
    if capacity is not None:
        band = next(("up_to_" + str(n) for n in (256, 512, 1024) if capacity <= 1024*n), "above_1024")
    baseline, alternative, restore = _EXPERIMENTS[purpose]
    old = observations.get("cpu_arch") in ("armv5", "armv6")
    hardware = _hardware(observations)
    return {"memory_band_mib": band, "memory_source": source, "memory_test": _MEMORY[band],
            "pressure_measured": False, "cpu_hint": "old_arm" if old else None,
            "cpu_test": hardware["cpu_test"], "hardware": hardware,
            "parked_only": kind == "head-unit" or "head-unit" in observations.get("form_factors", [])
            or purpose == "navigation", "live_writes": False, "manual_only": api is None or not 24 <= api <= 36,
            "baseline": baseline, "alternative": alternative, "restore": restore}


def _reload_cycle(counts, same_conditions):
    from .retention_report import PHASES, reduction

    before, after, restored = counts
    percent, reached = reduction(*counts)
    issues = []
    if percent is None:
        issues.append("missing_reference_reloads")
    elif not reached:
        issues.append("insufficient_reduction")
    if same_conditions and after > max(before, restored):
        issues.append("regression")
    return dict(visible_reloads=dict(zip(PHASES, counts)), reduction_percent=percent, issues=issues)


def _reloads(args):
    from .retention_report import MIN_REDUCTION, RETURNS

    original = args.reload_counts or []
    repeat = args.repeat_reload_counts or []
    if (len(original) != 1 or len(repeat) > 1
            or any(n < 0 or n > RETURNS for row in original + repeat for n in row)
            or any(v is not None for v in (args.before_ms, args.after_ms, args.restored_ms,
                                           args.min_gain_ms, args.min_gain_percent, args.timing_error_ms))):
        raise CheckupError("Use one --reload-counts and optionally one --repeat-reload-counts. "
                           f"Each takes three counts from 0 to {RETURNS}. Omit timing options.")
    rows = [_reload_cycle(row, args.same_conditions) for row in original + repeat]
    values = dict(returns_per_phase=RETURNS, minimum_reduction_percent=MIN_REDUCTION,
                  memory_cause_verified=False, speedup_measured=False)
    if repeat:
        values["visible_reload_cycles"] = rows
    else:
        values.update(visible_reloads=rows[0]["visible_reloads"], reduction_percent=rows[0]["reduction_percent"])
    return values, list(dict.fromkeys(issue for row in rows for issue in row["issues"]))


def _timings(args):
    from . import trial, trial_series

    if None in (args.before_ms, args.after_ms, args.restored_ms, args.min_gain_ms, args.timing_error_ms):
        raise CheckupError("Supply all three timing series with --min-gain-ms and --timing-error-ms, "
                           "or use --reload-counts alone.")
    trial_series.validate_threshold(args.min_gain_ms, args.timing_error_ms, args.min_gain_percent)
    timing = {phase: trial.stats({"samples_ms": trial.samples(getattr(args, phase + "_ms"))})
              for phase in ("before", "after", "restored")}
    before, after, restored = (timing[p] for p in ("before", "after", "restored"))
    limits = {"min_gain_ms": args.min_gain_ms, "timing_error_ms": args.timing_error_ms}
    if args.min_gain_percent is not None:
        limits["min_gain_percent"] = args.min_gain_percent
    lower, issues = trial_series.gain_issues(min(before["min_ms"], restored["min_ms"]), after["max_ms"], limits)
    if not before["min_ms"] <= restored["median_ms"] <= before["max_ms"]:
        issues.append("restored_timing_drift")
    elif args.same_conditions and after["min_ms"] > max(before["max_ms"], restored["max_ms"]) + 2*args.timing_error_ms:
        issues.append("regression")
    return dict(timing=timing, threshold=limits, lower_bound_ms=lower), issues


def compare(args):
    from . import reuse, trial

    counts = args.reload_counts is not None or args.repeat_reload_counts is not None
    values, issues = _reloads(args) if counts else _timings(args)
    required = {"home", *reuse.review_checks(device_type=args.device_type, purpose=args.purpose),
                *args.keep_function}
    checks = {**dict.fromkeys(sorted(required), "unchecked"), **trial._answers(args.check_function)}
    if not args.same_conditions:
        issues.append("conditions_unconfirmed")
    if "unchecked" in checks.values():
        issues.append("checks_incomplete")
    if "fails" in checks.values():
        issues.append("function_failed")
    success = "repeated_manual_reduction" if "visible_reload_cycles" in values else "repeat_manual_comparison"
    verdict = "inconclusive" if issues else success
    if "function_failed" in issues:
        verdict = "investigate_failed_functions"
    elif "regression" in issues:
        verdict = "avoid_regression"
    return {"collection": "owner_entered", "task": args.purpose, "device_type": args.device_type,
            **values, "functional_checks": checks,
            "issues": issues, "verdict": verdict, "live_writes": False,
            "hardware_qualified": False, "rollback_verified": False}
