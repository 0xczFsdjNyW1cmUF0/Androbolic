"""Read-only capability probing and an offline, versioned optimization catalogue."""

import argparse
import json
import re
from pathlib import Path

from .checkup import CheckupError, run_adb, select_device

CATALOG = Path(__file__).with_name("features.json")
TIERS = {"baseline", "automatic", "opt_in", "expert", "excluded"}
STATUSES = {"available", "experimental", "simulated", "planned", "excluded"}
SYMPTOMS = ("startup", "home", "app", "storage", "heat", "streaming", "memory")


def load_catalog():
    rules = json.loads(CATALOG.read_text(encoding="utf-8"))
    seen = set()
    for rule in rules:
        name = rule["id"]
        if (
            name in seen
            or rule["tier"] not in TIERS
            or rule["status"] not in STATUSES
            or not set(rule["symptoms"]).issubset(SYMPTOMS)
            or (rule["tier"] == "excluded") != (rule["status"] == "excluded")
            or rule.get("min_api", 0) > rule.get("max_api", 999)
        ):
            raise CheckupError("The bundled feature catalogue contains an invalid rule.")
        seen.add(name)
    return rules


def load_profile(path):
    profile = json.loads(path.read_text(encoding="utf-8-sig"))
    if (
        not isinstance(profile, dict)
        or profile.get("kind") != "android_checkup_capabilities"
        or type(profile.get("schema_version")) is not int
        or profile["schema_version"] != 1
        or "api_level" not in profile
        or "capabilities" not in profile
    ):
        raise CheckupError("Expected an Android Checkup v1 capability profile from features.py probe.")
    return profile


def build_plan(rules, profile, symptom=None):
    if not isinstance(profile, dict):
        raise CheckupError("The device profile must be a JSON object.")
    api = profile.get("api_level")
    capabilities = profile.get("capabilities", {})
    if api is not None and (type(api) is not int or not 1 <= api <= 999):
        raise CheckupError("The Android API level must be a positive integer or null.")
    if not isinstance(capabilities, dict) or any(
        flag is not None and type(flag) is not bool for flag in capabilities.values()
    ):
        raise CheckupError("Capability flags must be true, false or null.")
    selected = []
    for rule in rules:
        if symptom and symptom not in rule["symptoms"]:
            continue
        required = rule["requires"]
        missing = [key for key in required if capabilities.get(key) is None]
        unavailable = [key for key in required if capabilities.get(key) is False]
        if api is None and ("min_api" in rule or "max_api" in rule):
            missing.insert(0, "api_level")
        if rule["tier"] == "excluded":
            availability = "excluded"
        elif unavailable or (api is not None and not rule.get("min_api", 0) <= api <= rule.get("max_api", 999)):
            availability = "unsupported"
        elif missing:
            availability = "unverified"
        else:
            availability = "prerequisites_met"
        selected.append({
            **rule,
            "availability": availability,
            "unverified_checks": missing,
            "unavailable_checks": unavailable,
        })
    return {"schema_version": 1, "live_writes": False, "features": selected}


def storage_details(output):
    def summary(total, available):
        if total > 0 and 0 <= available <= total:
            return {"total_kib": total, "available_kib": available,
                    "free_percent": round(100 * available / total, 1),
                    "below_phone_guidance_percent": 10 * available < total}

    size = r"([0-9]{1,12}(?:\.[0-9]{1,3})?[KMGT])"
    def kib(value):
        return int(float(value[:-1]) * 1024 ** "KMGT".index(value[-1]))

    for line in output.splitlines():
        fields = line.split()
        if (
            len(fields) >= 6 and fields[-1] == "/data" and fields[-2].endswith("%")
            and re.fullmatch(r"[0-9]{1,20}", fields[-5])
            and re.fullmatch(r"[0-9]{1,20}", fields[-3])
        ):
            total, available = int(fields[-5]), int(fields[-3])
            return summary(total, available)
        old = re.fullmatch(rf"/data:\s+{size} total, {size} used, {size} available(?: \(block size \d+\))?",
                           line.strip()) or re.fullmatch(rf"/data\s+{size}\s+{size}\s+{size}\s+\d+", line.strip())
        if old and kib(old[2]) <= kib(old[1]):
            return summary(kib(old[1]), kib(old[3]))
    return None


def zram_activity(swaps):
    rows = swaps.splitlines()
    if not rows or rows[0].split() != ["Filename", "Type", "Size", "Used", "Priority"]:
        return None
    return any(re.match(r"^/dev/(?:block/)?zram[0-9]+\s", row) for row in rows[1:])


def probe(adb):
    serial = select_device(adb("devices"))

    def read(*command):
        try:
            return adb("-s", serial, "shell", *command).strip()
        except CheckupError:
            return ""

    api = read("getprop", "ro.build.version.sdk")
    release_hint = None
    if not api:
        release_hint = {"1.0": 1, "1.1": 2, "1.5": 3, "1.6": 4}.get(read("getprop", "ro.build.version.release"))
    fingerprint = read("getprop", "ro.build.fingerprint")
    kernel = read("uname", "-r")
    pressure = read("cat", "/proc/pressure/memory")
    zram = read("cat", "/sys/block/zram0/disksize")
    governors = read("cat", "/sys/devices/system/cpu/cpufreq/policy0/scaling_available_governors")
    if not governors:
        governors = read("cat", "/sys/devices/system/cpu/cpu0/cpufreq/scaling_available_governors")
    mounts = read("cat", "/proc/mounts")
    swaps = read("cat", "/proc/swaps")
    storage = storage_details(read("df", "-k", "/data")) or storage_details(read("df", "/data"))
    identity = {
        "api_level": int(api) if re.fullmatch(r"[1-9][0-9]{0,2}", api) else release_hint,
        "firmware_build": fingerprint if re.fullmatch(r"[a-zA-Z0-9_./:+-]{1,200}", fingerprint) else None,
        "kernel_release": kernel if re.fullmatch(r"[a-zA-Z0-9_.+-]{1,100}", kernel) else None,
    }
    if all(value is None for value in identity.values()):
        raise CheckupError("No usable device identity readings. Check the authorised ADB connection.")
    standard_governors = {"performance", "powersave", "userspace", "ondemand",
                          "conservative", "schedutil", "interactive"}
    return {
        "schema_version": 1,
        "kind": "android_checkup_capabilities",
        **identity,
        **({"api_source": "release_hint"} if release_hint else {}),
        "storage": storage,
        "capabilities": {
            "psi_visible": True if re.search(r"^some avg10=", pressure, re.M) else None,
            "zram0_configured": int(zram) > 0 if re.fullmatch(r"[0-9]{1,20}", zram) else None,
            "zram_active": zram_activity(swaps),
            "cpu_policies_visible": True if standard_governors.intersection(governors.split()) else None,
            "cgroup_v2_visible": True if any(
                len(line.split()) >= 3 and line.split()[2] == "cgroup2"
                for line in mounts.splitlines()
            ) else None,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("catalog", help="list researched features and implementation status")
    inspect = commands.add_parser("probe", help="collect a read-only device capability profile")
    inspect.add_argument("--output", type=Path, help="write profile JSON to a new file")
    plan = commands.add_parser("plan", help="rate prerequisites using a saved profile, offline")
    plan.add_argument("--profile", type=Path)
    plan.add_argument("--symptom", choices=SYMPTOMS)
    args = parser.parse_args()
    try:
        if args.command == "probe":
            result = probe(run_adb)
        elif args.command == "catalog":
            result = build_plan(load_catalog(), {})
        else:
            profile = load_profile(args.profile) if args.profile else {}
            result = build_plan(load_catalog(), profile, args.symptom)
        rendered = json.dumps(result, indent=2)
        if getattr(args, "output", None):
            with args.output.open("x", encoding="utf-8") as file:
                file.write(rendered + "\n")
        else:
            print(rendered)
    except (CheckupError, OSError, ValueError) as error:
        parser.exit(1, f"Android Checkup: {error}\n")


if __name__ == "__main__":
    main()
