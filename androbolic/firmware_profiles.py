"""Validate an explicitly selected local firmware evidence record without accessing ADB."""

import hashlib
import json
import os
import re
from pathlib import Path
from statistics import median


MAX_PROFILE_BYTES = 64 * 1024
PHASES = ("baseline", "after", "recovered")
IDENTITY_PATTERNS = {
    "manufacturer": r"[A-Za-z0-9][A-Za-z0-9 ._+&()-]{0,99}",
    "device": r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,99}",
    "fingerprint": r"[A-Za-z0-9_.+-]+/[A-Za-z0-9_./:+-]+",
    "kernel": r"[0-9][A-Za-z0-9_.+-]{0,99}",
}
BENEFIT_METRICS = {
    "responsiveness": ("task_ready_ms", 1, 600_000),
    "ads": ("ad_impressions", 0, 100_000),
    "privacy": ("tracker_requests", 0, 100_000),
}


def _report(reason, benefit=None):
    result = {"status": "review_only", "reason": reason, "write_authorized": False}
    if benefit is not None:
        result.update(status="evidence_matched", benefit=benefit)
    return result


def _exact_keys(record, *keys):
    return isinstance(record, dict) and record.keys() == set(keys)


def _unique_keys(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return record


def _read_profile(path):
    path = Path(path)
    if str(path).startswith(("\\\\", "//")) or not path.is_file():
        raise ValueError("Expected a local regular file")
    with path.open("rb") as source:
        raw = source.read(MAX_PROFILE_BYTES + 1)
    if len(raw) > MAX_PROFILE_BYTES:
        raise ValueError("Firmware evidence record exceeds the size limit")
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_keys)


def _valid_identity(identity):
    if not isinstance(identity, dict):
        return False
    sdk = identity.get("sdk")
    return type(sdk) is int and 1 <= sdk <= 999 and all(
        isinstance(identity.get(key), str) and len(identity[key]) <= 200 and re.fullmatch(pattern, identity[key])
        for key, pattern in IDENTITY_PATTERNS.items()
    )


def _valid_package(value):
    return isinstance(value, str) and len(value) <= 255 and re.fullmatch(
        r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+", value
    ) is not None


def _valid_ref(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}", value) is not None


def _valid_physical_trial(trial):
    if not _exact_keys(trial, "hardware", "evidence_ref", "package_state", "functions"):
        return False
    if trial["hardware"] != "physical" or not _valid_ref(trial["evidence_ref"]):
        return False
    state = trial["package_state"]
    # Android enabled-setting flags: default or explicitly enabled -> disabled-user -> original.
    return (_exact_keys(state, *PHASES) and all(type(value) is int for value in state.values())
            and state["baseline"] in (0, 1) and state["after"] == 3 and state["recovered"] == state["baseline"])


def _functions_verified(functions, required):
    if not isinstance(functions, dict) or not ({"home"} | set(required)) <= functions.keys():
        return False
    return all(
        re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name) and _exact_keys(checks, *PHASES)
        and all(value == "works" for value in checks.values())
        for name, checks in functions.items()
    )


def _measured_benefit(benefit):
    if not _exact_keys(benefit, "kind", "metric", "scenario_ref", *PHASES):
        return None
    kind = benefit["kind"]
    if not isinstance(kind, str) or kind not in BENEFIT_METRICS or not _valid_ref(benefit["scenario_ref"]):
        return None
    metric, minimum, maximum = BENEFIT_METRICS[kind]
    if benefit["metric"] != metric:
        return None
    baseline, after, recovered = (benefit[phase] for phase in PHASES)
    if not all(isinstance(samples, list) and 3 <= len(samples) <= 20 and all(
        type(sample) is int and minimum <= sample <= maximum for sample in samples
    ) for samples in (baseline, after, recovered)):
        return None
    if len(baseline) != len(after) or len(baseline) != len(recovered):
        return None
    recovered_median = median(recovered)
    if max(after) >= min(baseline) or not min(baseline) <= recovered_median <= max(baseline):
        return None
    return {"kind": kind, "metric": metric, "baseline": median(baseline), "after": median(after),
            "recovered": recovered_median}


def evaluate_library(directory, identity, package, required_functions=()):
    """Look up one unambiguous record in a bounded local collection, never granting write access."""
    root = Path(directory)
    if str(root).startswith(("\\\\", "//")) or root.is_symlink() or not root.is_dir():
        return _report("invalid_library")
    match = None
    try:
        with os.scandir(root) as entries:
            for index, entry in enumerate(entries):
                if index >= 256:
                    return _report("library_too_large")
                if not entry.name.lower().endswith(".json") or not entry.is_file(follow_symlinks=False):
                    continue
                try:
                    record = _read_profile(entry.path)
                except (RuntimeError, ValueError, RecursionError):
                    return _report("invalid_library")
                if not isinstance(record, dict) or record.get("identity") != identity or record.get("package") != package:
                    continue
                if match is not None:
                    return _report("multiple_matching_profiles")
                match = _evaluate(record, identity, package, required_functions, False)
    except OSError:
        return _report("invalid_library")
    return match or _report("no_matching_profile")


def evaluate_profile(path, identity, package, required_functions=(), *, bind_review=False):
    """Report matching evidence from one owner-reviewed file. Identity values come from the inspected device.

    The manual review covers the underlying purpose, dependency inspection, physical trial and repeatable
    measurement scenario. A schema match cannot attest to the truth of claims in the file.
    """
    if path is None:
        return _report("profile_not_supplied")
    if not _valid_identity(identity):
        return _report("device_identity_unavailable")
    if not _valid_package(package):
        return _report("invalid_package")
    try:
        profile = _read_profile(path)
    except (OSError, RuntimeError, TypeError, ValueError, RecursionError):
        return _report("invalid_profile")
    return _evaluate(profile, identity, package, required_functions, bind_review)


def _evaluate(profile, identity, package, required_functions, bind_review):
    if not _valid_identity(identity) or not _valid_package(package):
        return _report("invalid_profile")
    if not _exact_keys(profile, "schema_version", "identity", "package", "review_ref", "purpose",
                       "dependencies_ref", "trial", "benefit"):
        return _report("invalid_profile")
    version = profile["schema_version"]
    if type(version) is not int or version != 1:
        return _report("invalid_profile")
    recorded = profile["identity"]
    identity_keys = (*IDENTITY_PATTERNS, "sdk")
    if not _exact_keys(recorded, *identity_keys) or not _valid_identity(recorded):
        return _report("invalid_profile")
    if recorded != {key: identity[key] for key in identity_keys}:
        return _report("identity_mismatch")
    if profile["package"] != package:
        return _report("package_mismatch")
    purpose = profile["purpose"]
    if (not _valid_ref(profile["review_ref"]) or not _valid_ref(profile["dependencies_ref"])
            or not isinstance(purpose, str) or not 1 <= len(purpose.strip()) <= 500 or not purpose.isprintable()):
        return _report("purpose_or_dependencies_unverified")
    trial = profile["trial"]
    if not _valid_physical_trial(trial):
        return _report("physical_trial_unverified")
    if not _functions_verified(trial["functions"], required_functions):
        return _report("required_functions_unverified")
    benefit = _measured_benefit(profile["benefit"])
    if benefit is None:
        return _report("benefit_unverified")
    result = _report("reviewed_physical_evidence_matches", benefit)
    if bind_review:
        # Bind the same decoded evidence that passed validation, without reopening the path.
        result["review_digest"] = hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()
    return result
