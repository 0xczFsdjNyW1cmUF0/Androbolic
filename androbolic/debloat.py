"""Preview candidate Android packages and revert a narrowly scoped trial."""

import argparse
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from .checkup import CheckupError, run_adb, select_device

TRIAL_PACKAGE = "com.android.egg"
ANIMATION_KEY = "window_animation_scale"
ANIMATION_TRIAL = "0.5"
KNOWN_ADS = {
    "com.miui.msa.global": "Reported Xiaomi system advertising package; dependencies vary by firmware.",
    "com.miui.analytics": "Reported Xiaomi analytics package; dependencies vary by firmware.",
    "com.google.android.tvrecommendations": "Android TV recommendations; the stock Home screen may depend on it.",
}
NAME_SIGNALS = {"ads", "advertising", "analytics", "promo", "telemetry", "tracking"}
PROTECTED_NAMES = {
    "androidauto", "audio", "avm", "bluetooth", "bt", "camera", "can", "canbus",
    "carplay", "dialer", "dvr", "home", "inputmethod", "launcher", "mcu", "nav",
    "navigation", "phone", "radio", "security", "settings", "setupwizard",
    "systemui", "vehicle",
}
PROTECTED_PREFIXES = ("com.syu.", "com.tw.", "com.microntek.")
PACKAGE_NAME = r"[a-zA-Z]\w*(?:\.[a-zA-Z]\w*)+"
PACKAGE_LINE = re.compile(rf"^package:({PACKAGE_NAME})$", re.ASCII)
INVENTORY_LINE = re.compile(rf"^package:(android|{PACKAGE_NAME})$", re.ASCII)
HOME_COMPONENT = re.compile(r"^[a-zA-Z][a-zA-Z0-9_.]*/[a-zA-Z0-9_.$]+$", re.M)


def target(adb):
    serial = select_device(adb("devices"))

    def shell(*args):
        return adb("-s", serial, "shell", *args).strip()

    if shell("am", "get-current-user") != "0":
        raise CheckupError("Only a device with Android user 0 in the foreground is supported.")
    return serial, shell


def packages(shell, *flags):
    output = shell("pm", "list", "packages", "--user", "0", *flags)
    matches = {match[1] for line in output.splitlines() if (match := INVENTORY_LINE.fullmatch(line))}
    if not matches:
        raise CheckupError("Package inventory is unavailable or uses an unknown format.")
    return matches


def home_activities(shell):
    arguments = (
        "--components", "--user", "0", "-a", "android.intent.action.MAIN", "-c", "android.intent.category.HOME",
    )
    resolved = HOME_COMPONENT.findall(shell("cmd", "package", "resolve-activity", *arguments))
    if len(resolved) != 1 or resolved[0].rsplit(".", 1)[-1] == "FallbackHome":
        raise CheckupError("Could not verify the current launcher.")
    candidates = HOME_COMPONENT.findall(shell("cmd", "package", "query-activities", *arguments))
    if resolved[0] not in candidates:
        raise CheckupError("Could not verify the current launcher.")
    return resolved[0], candidates


def launcher(shell):
    return home_activities(shell)[0]


def plan(adb):
    _, shell = target(adb)
    installed = packages(shell)
    system = packages(shell, "-s")
    try:
        home = launcher(shell).split("/", 1)[0]
    except CheckupError:
        home = None
    protected = 0
    candidates = []
    for package in sorted(installed):
        tokens = set(re.split(r"[._-]", package.lower()))
        if package == home or tokens & PROTECTED_NAMES or package.startswith(PROTECTED_PREFIXES):
            protected += 1
            continue
        if package == TRIAL_PACKAGE and package in system:
            action, reason = "review_only", "Android Easter Egg by package name; this firmware has not been validated."
        elif package in KNOWN_ADS:
            action, reason = "review_only", KNOWN_ADS[package]
        elif tokens & NAME_SIGNALS:
            action, reason = "review_only", "Package name is a clue, not evidence that it is unnecessary."
        else:
            continue
        candidates.append({"package": package, "action": action, "reason": reason})
    return {
        "package_count": len(installed),
        "protected_count": protected,
        "launcher_verified": home is not None,
        "candidates": candidates,
    }


def device_key(serial, shell):
    fingerprint = shell("getprop", "ro.build.fingerprint")
    if not fingerprint or not fingerprint.isprintable():
        raise CheckupError("Could not identify the selected Android build.")
    return hashlib.sha256(f"{serial}\n{fingerprint}".encode()).hexdigest()


def package_state(shell, package):
    output = shell("dumpsys", "package", package)
    lines = re.findall(r"^[ \t]*User 0:[^\r\n]*$", output, re.M)
    if len(lines) == 1 and re.search(r"\binstalled=true\b", lines[0]):
        match = re.search(r"\benabled=([0-4])\b", lines[0])
        if match:
            return int(match[1])
    raise CheckupError("Could not verify the package's installed and enabled state.")


def change_state(shell, package, action):
    shell("pm", action, "--user", "0", package)


def restore_state(shell, package, previous):
    current = package_state(shell, package)
    if current == previous:
        return
    if current != 3:
        raise CheckupError("The package changed outside this tool; refusing to overwrite its state.")
    change_state(shell, package, {0: "default-state", 1: "enable"}[previous])
    if package_state(shell, package) != previous:
        raise CheckupError("Android did not restore the recorded package state.")


def write_receipt(receipt, record):
    with receipt.open("x", encoding="utf-8") as file:
        json.dump(record, file, indent=2)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())


def consume_receipt(receipt, record):
    record["restored"] = True
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=receipt.parent, delete=False
    ) as file:
        temporary = Path(file.name)
        try:
            json.dump(record, file, indent=2)
            file.write("\n")
        except Exception:
            file.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(receipt)
    finally:
        temporary.unlink(missing_ok=True)


def animation_value(shell, setting=ANIMATION_KEY):
    value = shell("settings", "get", "global", setting)
    if value == "null":
        return None
    if not re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,4})?", value):
        raise CheckupError("The animation setting uses an unknown format.")
    return value


def restore_animation(shell, previous):
    current = animation_value(shell)
    if current == previous:
        return
    if current != ANIMATION_TRIAL:
        raise CheckupError("The animation scale changed outside this tool.")
    if previous is None:
        shell("settings", "delete", "global", ANIMATION_KEY)
    else:
        shell("settings", "put", "global", ANIMATION_KEY, previous)
    if animation_value(shell) != previous:
        raise CheckupError("Could not verify the restored animation scale.")


def tune_animations(adb, confirmation, receipt):
    if confirmation != "animations":
        raise CheckupError("Explicitly confirm the animation trial.")
    serial, shell = target(adb)
    home = launcher(shell)
    previous = animation_value(shell)
    if previous is not None and float(previous) <= float(ANIMATION_TRIAL):
        raise CheckupError("The current animation scale is already at or below the trial value.")
    record = {
        "version": 1,
        "kind": "animation",
        "previous_value": previous,
        "device_key": device_key(serial, shell),
    }
    write_receipt(receipt, record)
    try:
        shell("settings", "put", "global", ANIMATION_KEY, ANIMATION_TRIAL)
        if animation_value(shell) != ANIMATION_TRIAL or launcher(shell) != home:
            raise CheckupError("The animation scale or launcher check failed.")
    except CheckupError as error:
        if device_key(serial, shell) != record["device_key"]:
            raise CheckupError("The device connection changed; keep the receipt.") from error
        restore_animation(shell, previous)
        consume_receipt(receipt, record)
        raise CheckupError("Verification failed; the previous animation setting was restored.") from error
    return {"setting": ANIMATION_KEY, "status": "changed", "speedup_measured": False}


def disable(adb, package, confirmation, receipt):
    if package != TRIAL_PACKAGE or confirmation != package:
        raise CheckupError("Choose the supported trial package and explicitly confirm its exact name.")
    serial, shell = target(adb)
    home = launcher(shell)
    if package == home.split("/", 1)[0]:
        raise CheckupError("The package is the current launcher.")
    if package not in packages(shell, "-s"):
        raise CheckupError("The trial package is not installed as a system package.")
    previous = package_state(shell, package)
    if previous not in (0, 1) or package not in packages(shell, "-e"):
        raise CheckupError("Only a package confirmed enabled can be disabled by this tool.")
    record = {
        "version": 1,
        "kind": "package",
        "package": package,
        "previous_state": previous,
        "device_key": device_key(serial, shell),
    }
    write_receipt(receipt, record)
    try:
        change_state(shell, package, "disable-user")
        if package_state(shell, package) != 3 or launcher(shell) != home:
            raise CheckupError("The package state or launcher check failed.")
    except CheckupError as error:
        try:
            if device_key(serial, shell) != record["device_key"]:
                raise CheckupError("The device connection changed.")
            restore_state(shell, package, previous)
        except CheckupError as recovery_error:
            raise CheckupError("Could not confirm rollback. Keep the receipt and run restore on the same connection.") from recovery_error
        consume_receipt(receipt, record)
        raise CheckupError("Verification failed; the previous package state was restored.") from error
    return {"package": package, "status": "disabled", "launcher_resolution": "unchanged"}


def restore(adb, receipt):
    record = json.loads(receipt.read_text(encoding="utf-8"))
    if not isinstance(record, dict) or type(record.get("version")) is not int or record["version"] != 1:
        raise CheckupError("Invalid Android Checkup recovery receipt.")
    if record.get("restored"):
        raise CheckupError("This recovery receipt has already been used.")
    kind = record.get("kind")
    if kind == "package":
        valid = (
            record.get("package") == TRIAL_PACKAGE
            and type(record.get("previous_state")) is int
            and record["previous_state"] in (0, 1)
        )
    elif kind == "animation":
        valid = "previous_value" in record
        previous = record.get("previous_value")
        valid = valid and (previous is None or (
            isinstance(previous, str) and re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,4})?", previous)
        ))
    else:
        valid = False
    if not valid:
        raise CheckupError("Invalid Android Checkup recovery receipt.")
    serial, shell = target(adb)
    if device_key(serial, shell) != record.get("device_key"):
        raise CheckupError("Receipt belongs to a different device, build or connection.")
    if kind == "package":
        if TRIAL_PACKAGE not in packages(shell, "-s"):
            raise CheckupError("The trial package is not installed as a system package.")
        restore_state(shell, TRIAL_PACKAGE, record["previous_state"])
        result = {"package": TRIAL_PACKAGE, "status": "restored"}
    else:
        restore_animation(shell, record["previous_value"])
        result = {"setting": ANIMATION_KEY, "status": "restored"}
    consume_receipt(receipt, record)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("plan", help="list real device candidates without making changes")
    simulation = commands.add_parser("simulate", help="exercise changes and rollback on a virtual device")
    simulation.add_argument("--launcher-failure", action="store_true", help="simulate a failed launcher check")
    args = parser.parse_args()
    try:
        if args.command == "plan":
            output = plan(run_adb)
        else:
            from .simulator import simulate
            output = simulate(disable, tune_animations, restore, args.launcher_failure)
        print(json.dumps(output, indent=2))
    except (CheckupError, OSError, ValueError) as error:
        parser.exit(1, f"Android Checkup: {error}\n")


if __name__ == "__main__":
    main()
