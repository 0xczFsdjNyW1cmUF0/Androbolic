"""Review the owner's local trials together, without exposing device or change identities."""

from . import cleanup, trial, trial_series
from .adb_tools import CheckupError


def _sessions(folder):
    groups = {}
    count = 0
    try:
        if folder.is_symlink() or not folder.is_dir():
            raise CheckupError("Select one local trial folder.")
        for path in folder.iterdir():
            if not path.name.lower().endswith(".trial.json"):
                continue
            count += 1
            if count > 120 or path.is_symlink() or not path.is_file():
                raise CheckupError("Use up to 120 regular measurement files.")
            record = trial.load_record(path)
            phase = record.get("phase")
            if phase not in trial.PHASES:
                raise CheckupError("Unknown measurement phase.")
            trial.validate(record, phase)
            identity = cleanup.digest(record) if phase == "before" else record["baseline_digest"]
            group = groups.setdefault(identity, {})
            if phase in group:
                raise CheckupError("Duplicate phase in trial history.")
            group[phase] = record
    except OSError as error:
        raise CheckupError("Cannot read the complete trial folder.") from error
    if not 1 <= len(groups) <= 30 or any("before" not in group for group in groups.values()):
        raise CheckupError("Provide 1 to 30 trials with their original baseline files.")
    return sorted(groups.values(), key=lambda group: group["before"]["recorded_at_ns"])


def reference_drift(timeline, error, *, fresh=None):
    references = [row["timing"][key] for row in timeline for key in (row["timing"]["reference"], "restored")]
    if fresh is not None:
        references.append(fresh)
    return max(r["min_ms"] for r in references) > min(r["max_ms"] for r in references) + 2 * error


def _choice(timeline, variants, error):
    all_issues = {issue for row in timeline for issue in row["issues"]}
    if "function_failed" in all_issues:
        return None, "investigate_failed_functions"
    if any(row["missing"] for row in timeline):
        return None, "check_incomplete_trials"
    if "regression" in all_issues:
        return None, "avoid_regression"
    if all_issues - {"below_threshold", "below_percent_target"}:
        return None, "review_conditions"
    if any(len(group["cycles"]) < 2 for group in variants):
        return None, "repeat_independently"
    if reference_drift(timeline, error):
        return None, "reference_drift"
    for variant in variants:
        if variant["verdict"] != "repeated_in_records":
            continue
        slowest = max(timeline[n-1]["timing"]["after"]["max_ms"] for n in variant["cycles"])
        if all(r["variant"] == variant["variant"] or r["timing"]["after"]["min_ms"] > slowest + 2 * error
               for r in timeline):
            return variant["variant"], "review_with_owner"
    return None, "no_clear_benefit"


def review(folder, *, profile_checks=()):
    """Return a shareable summary plus private scope keys for a fresh local preflight."""
    sessions = _sessions(folder)
    scopes, timeline = [], []
    receipts, samples = set(), set()
    previous_end = 0
    comparison = None
    controlled = None
    for records in sessions:
        before = records["before"]
        if before["synthetic"] or "protocol" not in before:
            raise CheckupError("History requires measured trials with predeclared conditions and thresholds.")
        missing = [phase for phase in ("after", "restored") if phase not in records]
        ordered = [records[phase] for phase in trial.PHASES if phase in records]
        key = trial_series.comparison_key(before, ordered)
        if comparison is not None and key != comparison:
            raise CheckupError("Match the device, build, task, method, conditions and checks in this folder.")
        comparison = key
        if not missing:
            if controlled is not None and controlled != ("control" in records):
                raise CheckupError("Keep the same reboot control design throughout the history.")
            controlled = "control" in records
        record = records.get("after", records.get("restored"))
        variant = None
        if record:
            trial_series.check_binding(before, record)
            if record["receipt"] in receipts:
                raise CheckupError("Each trial requires an independent receipt.")
            receipts.add(record["receipt"])
            scope = record["change_scope"], record.get("operation")
            if scope not in scopes:
                scopes.append(scope)
            variant = scopes.index(scope) + 1
        readings = tuple(tuple(item["samples_ms"]) for item in ordered)
        if before["recorded_at_ns"] <= previous_end or readings in samples:
            raise CheckupError("Sessions must be independent and must not overlap.")
        samples.add(readings)
        previous_end = ordered[-1]["recorded_at_ns"]
        row = {"cycle": len(timeline) + 1, "variant": variant, "missing": missing}
        if missing:
            trial.validate_cycle(records)
            row["issues"] = ["incomplete_trial"]
            if any("fails" in item["checks"].values() for item in ordered):
                row["issues"].append("function_failed")
            row["timing"] = {item["phase"]: trial.stats(item) for item in ordered}
        else:
            result = trial.report(**records, profile_checks=profile_checks)
            row.update(result["criterion"], timing=result["timing"])
            for field in ("system", "intervals", "resource_snapshots"):
                if field in result:
                    row[field] = result[field]
        timeline.append(row)
    trial_series.check_context(timeline)
    variants = []
    for index in range(1, len(scopes) + 1):
        rows = [r for r in timeline if r["variant"] == index]
        variants.append({"variant": index, "cycles": [r["cycle"] for r in rows],
                         "verdict": trial_series.verdict(rows)})
    rules = before["protocol"]
    winner, decision = _choice(timeline, variants, rules["timing_error_ms"])
    public = {"live_writes": False, "hardware_qualified": False, "api_level": rules["api_level"],
              "task": before["task"], "mode": before["mode"], "collection": before["collection"],
              "threshold": trial_series.threshold(rules), "preferred_variant": winner,
              "decision": decision, "variants": variants, "timeline": timeline}
    return public, sessions[-1], scopes


def report(folder, *, profile_checks=()):
    return review(folder, profile_checks=profile_checks)[0]
