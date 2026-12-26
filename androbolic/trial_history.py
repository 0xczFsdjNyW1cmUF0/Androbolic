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


def timings(row):
    """Align the same task across all phases and variants. Never pool unlike activities."""
    return {"samples_ms": row["timing"], **{key + "_ms": item["timing"]
                                          for key, item in row.get("activities", {}).items()}}


def reference_drift(timeline, error, *, fresh=None):
    tracks = [timings(row) for row in timeline]
    for key in tracks[0]:
        references = [row[key][phase] for row in tracks for phase in (row[key]["reference"], "restored")]
        if fresh is not None:
            references.append(trial.stats(fresh, key))
        if max(r["min_ms"] for r in references) > min(r["max_ms"] for r in references) + 2 * error:
            return True
    return False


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
        for key in timings(timeline[0]):
            slowest = max(timings(timeline[n-1])[key]["after"]["max_ms"] for n in variant["cycles"])
            if any(r["variant"] != variant["variant"] and timings(r)[key]["after"]["min_ms"] <= slowest + 2 * error
                   for r in timeline):
                break
        else:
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
        row = {"cycle": len(timeline) + 1, "variant": variant, "missing": missing}
        if missing:
            trial.validate_cycle(records)
            row["issues"] = ["incomplete_trial"]
            if any("fails" in item["checks"].values() for item in ordered):
                row["issues"].append("function_failed")
            row["timing"] = {item["phase"]: trial.stats(item) for item in ordered}
            if "work_ms" in before:
                row["activities"] = {
                    name: {"timing": {item["phase"]: trial.stats(item, name + "_ms") for item in ordered}}
                    for name in trial_series.activities(before)}
        else:
            result = trial.report(**records, profile_checks=profile_checks)
            row.update(result["criterion"], timing=result["timing"])
            for field in ("activities", "system", "intervals", "resource_snapshots"):
                if field in result:
                    row[field] = result[field]
        # Only index a track once every phase has passed schema and receipt binding checks.
        readings = trial_series.sample_sets(ordered)
        if before["recorded_at_ns"] <= previous_end or readings & samples:
            raise CheckupError("Sessions must be independent and must not overlap.")
        samples.update(readings)
        previous_end = ordered[-1]["recorded_at_ns"]
        timeline.append(row)
    trial_series.check_context(timeline)
    variants = []
    for index in range(1, len(scopes) + 1):
        rows = [r for r in timeline if r["variant"] == index]
        verdict = trial_series.verdict(rows)
        if (verdict == "repeated_in_records" and "activities" in rows[0]
                and reference_drift(rows, before["protocol"]["timing_error_ms"])):
            verdict = "inconclusive"
        variants.append({"variant": index, "cycles": [r["cycle"] for r in rows], "verdict": verdict})
    rules = before["protocol"]
    winner, decision = _choice(timeline, variants, rules["timing_error_ms"])
    public = {"live_writes": False, "hardware_qualified": False, "api_level": rules["api_level"],
              "task": before["task"], "mode": before["mode"], "collection": before["collection"],
              "threshold": trial_series.threshold(rules), "preferred_variant": winner,
              "decision": decision, "variants": variants, "timeline": timeline}
    return public, sessions[-1], scopes


def report(folder, *, profile_checks=()):
    return review(folder, profile_checks=profile_checks)[0]
