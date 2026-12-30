"""Version-specific planning for one Android target and offline rollback drills."""

import argparse
import json
import platform
import re
from functools import partial
from pathlib import Path

from . import checkup
from . import debloat
from . import features
from . import performance
from . import reuse
from .adb_tools import TRANSPORT_ID, cache_dir, find_adb
from .checkup import CheckupError, run_adb, select_device
from .simulator import simulate

MATRIX = Path(__file__).with_name("android-batches.json")
BASE_FEATURES = ("device_profile", "storage_pressure", "memory_pressure", "package_inventory",
                 "roles_and_dependencies", "app_startup", "regression_checks")
SIMULATED_FEATURES = ("verified_package_disable", "window_animation", "rollback_batch")


def load_matrix():
    data = json.loads(MATRIX.read_text(encoding="utf-8"))
    rows = data["versions"]
    matrix = {row["api_level"]: row for row in rows}
    if data["schema_version"] != 1 or len(matrix) != len(rows):
        raise CheckupError("The Android batch matrix is invalid.")
    return matrix


def build_batch(profile, matrix=None, *, purpose=None, device_type=None, ram_mib=None):
    if matrix is None:
        matrix = load_matrix()
    rules = features.load_catalog()
    feature_plan = features.build_plan(rules, profile)
    api = profile.get("api_level")
    version = matrix.get(api, {})
    baseline = version.get("simulation_baseline")
    ids = list(BASE_FEATURES) + version.get("feature_ids", [])
    stages = [
        {"id": "probe", "mode": "read_only", "device_writes": False},
        {"id": "snapshot", "mode": "read_only", "device_writes": False},
        {"id": "package_review", "mode": "read_only", "device_writes": False},
    ]
    if baseline:
        ids.extend(SIMULATED_FEATURES)
        stages.append({"id": "rollback_drill", "mode": "synthetic_only", "device_writes": False})
    return {
        "schema_version": 1,
        "api_level": api,
        "android": version.get("android"),
        "reuse": reuse.plan(profile, purpose, device_type, ram_mib=ram_mib),
        "mode": "read_only_with_simulation" if baseline else "read_only_only",
        "live_writes": False,
        "checks": version.get("checks", ["unverified_firmware_policy"]),
        "stages": stages,
        "feature_scope": "release_priorities",
        "feature_ids": ids,
        "features": [row for row in feature_plan["features"] if row["id"] in ids],
    }


def listed_target(adb, target=None):
    _, header, listing = adb("devices", "-l").partition("List of devices attached")
    rows = [line.split() for line in listing.splitlines() if line.strip()]
    if target is not None:
        serial, transport = target
        if sum(row[0] == serial for row in rows) > 1:
            raise CheckupError("ADB reports more than one device with the same identifier. Disconnect the other device and scan again.")
        rows = [row for row in rows
                if row[:2] == [serial, "device"] and f"transport_id:{transport}" in row[2:]]
        if len(rows) != 1:
            raise CheckupError("The selected ADB device changed during batch inspection.")
    plain = header + "\n" + "\n".join("\t".join(row[:2]) for row in rows)
    serial = select_device(plain)
    transport_ids = [value.split(":", 1)[1] for value in rows[0][2:]
                     if value.startswith("transport_id:")]
    if len(transport_ids) != 1 or not re.fullmatch(TRANSPORT_ID, transport_ids[0]):
        raise CheckupError("Could not pin an ADB transport. Update Android Platform-Tools.")
    return serial, transport_ids[0], plain


def inspect(adb, target=None, *, purpose=None, device_type=None):
    serial, transport, listing = listed_target(adb, target)
    memory = []

    def bound(*args):
        if args == ("devices",):
            return listing
        if args[:3] != ("-s", serial, "shell"):
            raise CheckupError("Read requested outside the selected ADB device.")
        response = adb(*args, transport_id=transport)
        if args[3:] == ("cat", "/proc/meminfo"):
            # Reuse the two existing snapshot and hardware reads. Keep only the counters.
            memory.append(performance.legacy_memory(response))
        return response

    profile = features.probe(bound)
    snapshot = checkup.snapshot(bound)
    profile_api = profile["api_level"]
    snapshot_api = snapshot["device"]["api_level"]
    if profile_api is not None and snapshot_api is not None and profile_api != snapshot_api:
        raise CheckupError("Android API level changed during batch inspection.")
    if profile_api is None:
        profile["api_level"] = snapshot_api
    api = profile["api_level"]
    legacy = api is not None and api < 24
    observations = None
    if legacy or purpose or device_type:
        observations = reuse.observe(lambda *cmd: bound("-s", serial, "shell", *cmd), api)
    if legacy:
        packages = None
        package_scan_error = "Legacy inventory only. Home and protected handlers are unverified."
        if profile["storage"] and snapshot["metrics"]["storage_available_kib"] is None:
            snapshot["metrics"]["storage_available_kib"] = profile["storage"]["available_kib"]
            snapshot["missing_metrics"].remove("storage_available_kib")
    else:
        try:
            packages = debloat.plan(bound)
            package_scan_error = None
        except CheckupError as error:
            packages, package_scan_error = None, str(error)
    if listed_target(adb, target)[:2] != (serial, transport):
        raise CheckupError("The selected ADB device changed during batch inspection.")
    result = build_batch(profile, purpose=purpose, device_type=device_type)
    advice = result.pop("reuse")
    if observations is not None:
        advice = reuse.plan(profile, purpose, device_type, observations)
    if legacy:
        advice["memory_readings"] = memory
    return {
        "profile": profile,
        "snapshot": snapshot,
        "package_plan": packages,
        "package_scan_error": package_scan_error,
        "batch": result,
        "reuse": advice,
    }


def simulate_batch(api, fail_home):
    version = load_matrix().get(api, {})
    baseline = version.get("simulation_baseline")
    if baseline not in ("unset", "explicit"):
        raise CheckupError("This Android API level has no verified synthetic batch.")
    original = "null" if baseline == "unset" else "1.0"
    result = simulate(debloat.disable, debloat.tune_animations, debloat.restore, fail_home, original)
    return {"api_level": api, "android": version["android"], **result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="select a batch offline")
    reuse.arguments(plan)
    plan.add_argument("--ram-mib", type=int, help="estimated memory for an offline workload plan")
    input_group = plan.add_mutually_exclusive_group()
    input_group.add_argument("--api-level", type=int)
    input_group.add_argument("--profile", type=Path)
    scan = commands.add_parser("inspect", help="read one authorised ADB device as a batch")
    reuse.arguments(scan)
    demo = commands.add_parser("simulate", help="perform and undo a synthetic batch")
    demo.add_argument("--api-level", type=int, required=True)
    demo.add_argument("--launcher-failure", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "plan":
            profile = features.load_profile(args.profile) if args.profile else {"api_level": args.api_level}
            result = build_batch(profile, purpose=args.purpose, device_type=args.device_type, ram_mib=args.ram_mib)
        elif args.command == "inspect":
            executable = find_adb(cache_dir(), platform.system(), supported_only=True)
            if executable is None:
                raise CheckupError("Run start.py discover to prepare compatible Android Platform-Tools.")
            result = inspect(partial(run_adb, executable=executable), purpose=args.purpose, device_type=args.device_type)
        else:
            result = simulate_batch(args.api_level, args.launcher_failure)
        print(json.dumps(result, indent=2))
    except (CheckupError, OSError, ValueError) as error:
        parser.exit(1, f"Androbolic: {error}\n")


if __name__ == "__main__":
    main()
