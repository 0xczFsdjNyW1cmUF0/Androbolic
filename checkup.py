"""Read-only Android diagnostics through one authorised local ADB device."""

import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path


class CheckupError(Exception):
    """An expected connection, input or output problem."""


DEVICE_FIELDS = {
    "manufacturer": "ro.product.manufacturer",
    "model": "ro.product.model",
    "android_release": "ro.build.version.release",
    "api_level": "ro.build.version.sdk",
}
METRICS = (
    "storage_available_kib",
    "memory_total_kib",
    "memory_available_kib",
)
ADB_SERIAL = r"(?:[a-zA-Z0-9][a-zA-Z0-9_.:\-\[\]]*|\[[0-9A-Fa-f:.]+\]:[0-9]+)"


def select_device(output):
    _, header, listing = output.partition("List of devices attached")
    devices = [line.split() for line in listing.splitlines() if line.strip()]
    if not header or len(devices) != 1 or len(devices[0]) != 2 or devices[0][1] != "device":
        raise CheckupError("Connect exactly one authorised ADB device and try again.")
    serial = devices[0][0]
    if not re.fullmatch(ADB_SERIAL, serial):
        raise CheckupError("The ADB device identifier uses an unsupported format.")
    return serial


def storage_available(output):
    for line in output.splitlines():
        fields = line.split()
        if len(fields) >= 6 and fields[-2].endswith("%") and fields[-3].isdigit():
            return int(fields[-3])
    return None


def memory_numbers(output):
    fields = re.findall(r"^(MemTotal|MemAvailable):\s+([0-9]+)\s+kB\s*$", output, re.M)
    return {name: int(number) for name, number in fields}


def snapshot(adb):
    device_serial = select_device(adb("devices"))
    failed_reads = []

    def read(label, *command):
        try:
            return adb("-s", device_serial, "shell", *command).strip()
        except CheckupError:
            failed_reads.append(label)
            return ""

    device = {}
    for field, prop in DEVICE_FIELDS.items():
        value = read(field, "getprop", prop)
        if field == "api_level":
            device[field] = int(value) if re.fullmatch(r"[0-9]{1,3}", value) else None
        else:
            device[field] = value if value.isprintable() and len(value) <= 120 else None
    storage = storage_available(read("storage", "df", "-k", "/data"))
    memory = memory_numbers(read("memory", "cat", "/proc/meminfo"))
    if not device["model"] and not device["api_level"] and storage is None and not memory:
        raise CheckupError("No usable readings. Check the authorised ADB connection.")
    metrics = {
        "storage_available_kib": storage,
        "memory_total_kib": memory.get("MemTotal"),
        "memory_available_kib": memory.get("MemAvailable"),
    }
    return {
        "schema_version": 1,
        "device": device,
        "metrics": metrics,
        "missing_metrics": [key for key, value in metrics.items() if value is None],
        "failed_reads": failed_reads,
    }


def compare(before, after):
    for report in (before, after):
        if (
            not isinstance(report, dict)
            or report.get("schema_version") != 1
            or not isinstance(report.get("device"), dict)
            or not isinstance(report.get("metrics"), dict)
        ):
            raise CheckupError("Expected two Android Checkup v1 snapshots.")
    if not before["device"].get("model") or before["device"] != after["device"]:
        raise CheckupError("Use snapshots from the same device profile.")
    delta = {}
    for field in METRICS:
        old = before["metrics"].get(field)
        new = after["metrics"].get(field)
        delta[field] = new - old if type(old) is type(new) is int else None
    return {"schema_version": 1, "delta_kib": delta, "responsiveness": "not_measured"}


def run_adb(*args, executable=None, input_text=None):
    executable = executable or shutil.which("adb")
    if executable is None:
        raise CheckupError("Install Android Platform-Tools and add adb to PATH.")
    local_env = os.environ.copy()
    for key in ("ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT"):
        local_env.pop(key, None)
    try:
        completed = subprocess.run(
            [executable, *args], capture_output=True, check=True, text=True,
            encoding="utf-8", errors="replace", timeout=15, env=local_env, input=input_text,
        )
    except FileNotFoundError as error:
        raise CheckupError("Install Android Platform-Tools and add adb to PATH.") from error
    except (subprocess.SubprocessError, OSError) as error:
        raise CheckupError("ADB could not read from the selected connection.") from error
    return completed.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("snapshot", help="read one authorised ADB device")
    capture.add_argument("--output", type=Path, help="write JSON to a new file")
    diff = commands.add_parser("compare", help="compare two JSON snapshots offline")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "snapshot":
            report = snapshot(run_adb)
        else:
            report = compare(
                json.loads(args.before.read_text(encoding="utf-8-sig")),
                json.loads(args.after.read_text(encoding="utf-8-sig")),
            )
        rendered = json.dumps(report, indent=2)
        if getattr(args, "output", None):
            with args.output.open("x", encoding="utf-8") as file:
                file.write(rendered + "\n")
        else:
            print(rendered)
    except (CheckupError, OSError, ValueError) as error:
        parser.exit(1, f"Android Checkup: {error}\n")


if __name__ == "__main__":
    main()
