"""Find, inspect and clean up an Android device selected by the owner."""

import argparse
import getpass
import hashlib
import ipaddress
import json
import platform
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import urllib.request
import warnings
import zipfile
from collections import Counter
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from uuid import uuid4

import batch
import cleanup
import trial
from adb_tools import ADB_SERIAL, TRANSPORT_ID, CheckupError, TransportError, adb_supported, cache_dir, find_adb, run_adb
from cleanup import state_dir as cleanup_state_dir


PAIR = "_adb-tls-pairing._tcp"
TLS = "_adb-tls-connect._tcp"
LEGACY = "_adb._tcp"
INSTANCE = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,253}"


def download_archive(url, destination):
    with urllib.request.urlopen(url, timeout=30) as response, destination.open("wb") as file:
        shutil.copyfileobj(response, file)


def ensure_adb(cache, system=None, download=download_archive):
    system = system or platform.system()
    executable = "adb.exe" if system == "Windows" else "adb"
    installed = cache / "platform-tools" / executable
    candidate = find_adb(cache, system, supported_only=True)
    if candidate is not None:
        return candidate

    platform_suffix = {"Windows": "windows", "Darwin": "darwin", "Linux": "linux"}.get(system)
    if platform_suffix is None:
        raise CheckupError("Install Android Platform-Tools for this operating system.")
    if system == "Linux" and platform.machine().lower() not in ("x86_64", "amd64"):
        raise CheckupError("Install adb for this Linux architecture with the system package manager.")

    print("Downloading Android Platform-Tools from Google…", file=sys.stderr, flush=True)
    url = f"https://dl.google.com/android/repository/platform-tools-latest-{platform_suffix}.zip"
    files = {executable, "NOTICE.txt"}
    if system == "Windows":
        files.update(("AdbWinApi.dll", "AdbWinUsbApi.dll"))
    try:
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as temporary:
            staging = Path(temporary)
            archive = staging / "tools.zip"
            download(url, archive)
            unpacked = staging / "platform-tools"
            unpacked.mkdir()
            with zipfile.ZipFile(archive) as package:
                for name in files:
                    member = f"platform-tools/{name}"
                    if member in package.namelist():
                        with package.open(member) as source, (unpacked / name).open("wb") as destination:
                            shutil.copyfileobj(source, destination)
            binary = unpacked / executable
            binary.chmod(0o755)
            if not adb_supported(binary):
                raise CheckupError("The downloaded ADB could not run on this laptop.")
            try:
                unpacked.rename(installed.parent)
            except OSError:
                if installed.is_file() and adb_supported(installed):
                    return installed
                if not installed.parent.exists():
                    raise
                # Keep the existing directory intact and publish the verified replacement separately.
                installed = cache / f"platform-tools-{uuid4().hex}" / executable
                unpacked.rename(installed.parent)
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        raise CheckupError("Could not prepare Android Platform-Tools. Check internet access and the local cache.") from error
    return installed


@dataclass(frozen=True)
class Transport:
    serial: str
    state: str
    number: str
    usb: str
    model: str

    @property
    def target(self):
        return self.serial, self.number


def transports(adb, notes=None):
    _, header, listing = adb("devices", "-l").partition("List of devices attached")
    if not header:
        raise CheckupError("ADB could not list devices. Check Android Platform-Tools.")
    result = []
    for line in listing.splitlines():
        if re.match(r"^\s*(?:\(no serial number\)|\S+)\s+no permissions\b", line):
            if notes is not None:
                notes.add("usb_permissions")
            continue
        fields = line.split()
        if len(fields) < 2 or not re.fullmatch(ADB_SERIAL, fields[0]):
            continue
        attributes = dict(value.split(":", 1) for value in fields[2:] if ":" in value)
        number = attributes.get("transport_id", "")
        if re.fullmatch(TRANSPORT_ID, number):
            result.append(Transport(fields[0], fields[1], number, attributes.get("usb", ""),
                                    attributes.get("model", "")))
    return result


@dataclass(frozen=True)
class Service:
    instance: str
    kind: str
    host: str
    endpoint: str

    def matches(self, transport):
        return transport.serial.rstrip(".") in (self.endpoint, f"{self.instance}.{self.kind}")


def services(adb):
    try:
        output = adb("mdns", "services")
    except CheckupError:
        return None
    _, header, listing = output.partition("List of discovered mdns services")
    if not header:
        return None
    found = set()
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) != 3:
            continue
        instance, kind, address = fields
        kind = kind.rstrip(".")
        if kind not in (PAIR, TLS, LEGACY) or not re.fullmatch(INSTANCE, instance):
            continue
        host, _, port = address.rpartition(":")
        if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
            continue
        try:
            ip = ipaddress.ip_address(host.removeprefix("[").removesuffix("]"))
        except ValueError:
            continue
        if ip.is_unspecified or ip.is_loopback or ip.is_multicast or getattr(ip, "scope_id", None):
            continue
        endpoint = f"[{ip}]:{int(port)}" if ip.version == 6 else f"{ip}:{int(port)}"
        found.add(Service(instance, kind, str(ip), endpoint))
    return sorted(found, key=lambda service: (service.instance, service.kind, service.endpoint))


@dataclass(frozen=True)
class Candidate:
    status: str
    link: str
    label: str
    device: Transport = None
    service: Service = None
    usb_approval_id: str = None

    @property
    def id(self):
        if self.device:
            # An unauthorised USB connection can get a new transport ID once approved.
            if self.status == "authorize_usb" and self.usb_approval_id is not None:
                return self.usb_approval_id
            identity = ("adb", *self.device.target)
        else:
            identity = ("mdns", self.service.kind, self.service.instance, self.service.endpoint)
        return choice_id(identity)

    def summary(self):
        return {"id": self.id, "label": self.label, "connection": self.link, "status": self.status}


def choice_id(identity):
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]


def discover(adb, notes=None, *, include_connected_services=False):
    devices = transports(adb, notes)
    advertised = services(adb)
    if advertised is None and notes is not None:
        notes.add("wifi_discovery_unavailable")
    listed = []
    usb_paths = Counter((row.serial, row.usb) for row in devices if row.usb)
    serial_counts = Counter(row.serial for row in devices)
    for device in devices:
        if device.usb or not any(marker in device.serial for marker in (":", "._adb")):
            link = "emulator" if device.serial.startswith("emulator-") else "usb"
        else:
            link = "wifi"
        model = device.model.replace("_", " ")
        label = model if model.isprintable() and len(model) <= 80 else "Android"
        usb_key = (device.serial, device.usb)
        approval_id = choice_id(("usb", *usb_key)) if link == "usb" and usb_paths[usb_key] == 1 else None
        if link == "usb" and notes is not None and serial_counts[device.serial] > 1:
            notes.add("duplicate_usb_serial")
        if device.state == "device":
            listed.append(Candidate("ready", link, label, device=device, usb_approval_id=approval_id))
        elif link == "usb" and device.state == "unauthorized":
            listed.append(Candidate("authorize_usb", link, label, device=device, usb_approval_id=approval_id))
        elif device.state == "offline" and notes is not None:
            notes.add("device_offline")

    pairings = {(service.instance, service.host) for service in advertised or () if service.kind == PAIR}
    for service in advertised or ():
        if service.kind == TLS and (service.instance, service.host) in pairings:
            continue
        status = {PAIR: "pairing_code", TLS: "connect_wifi", LEGACY: "connect_legacy_wifi"}[service.kind]
        candidate = Candidate(status, "wifi", "Android", service=service)
        if not include_connected_services and service.kind != PAIR:
            if any(service.matches(item.device) for item in listed if item.device):
                continue
        listed.append(candidate)
    return {item.id: item for item in listed}


def publish_choices(directory, candidates):
    # Only an explicit scan rotates these handles. Rechecking live transports
    # during authorisation or Wi-Fi autoconnection must preserve the owner's choice.
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    choices = {uuid4().hex: candidate for candidate in candidates.values()}
    with tempfile.TemporaryDirectory(dir=directory) as staging:
        snapshot = Path(staging) / "choices.json"
        snapshot.write_text(json.dumps({key: item.id for key, item in choices.items()}), encoding="utf-8")
        snapshot.replace(directory / "latest-discovery.json")
    return [{**item.summary(), "id": key} for key, item in choices.items()]


def latest_choice(directory, key):
    try:
        mapping = json.loads((directory / "latest-discovery.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        mapping = None
    choice = mapping.get(key) if isinstance(mapping, dict) else None
    if not isinstance(choice, str) or not re.fullmatch(r"[a-f0-9]{24}", choice):
        raise CheckupError("Run discover and choose a device from the latest list.")
    return choice


def poll(read, seconds, *, stop_on_result=True):
    deadline = time.monotonic() + seconds
    while True:
        value = read()
        remaining = deadline - time.monotonic()
        if (stop_on_result and value) or remaining <= 0:
            return value
        time.sleep(min(1, remaining))


def read_pairing_code():
    terminal_required = "Open this command in a local terminal to enter the Android pairing code privately."
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise CheckupError(terminal_required)
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass("Android pairing code (hidden): ")
        except getpass.GetPassWarning as error:
            raise CheckupError(terminal_required) from error


def connect(adb, selected, request_code=read_pairing_code, wait=25):
    attempted = set()
    device = selected.device
    service = selected.service
    paired_serial = None
    if service and service.kind == PAIR:
        code = request_code()
        if not re.fullmatch(r"[0-9]{6}", code):
            raise CheckupError("Enter the six-digit code shown by Android.")
        response = adb("pair", service.endpoint, input_text=code + "\n")
        paired = re.search(rf"Successfully paired to [^\s]+ \[guid=({INSTANCE})\]", response)
        if not paired:
            raise CheckupError("Pairing failed. Open a new pairing code on Android and scan again.")
        guid = paired.group(1)
        paired_serial = f"{guid}.{TLS}"

    def selected_transport():
        current = transports(adb)
        if device:
            if selected.status == "ready" or selected.usb_approval_id is None:
                matches = [row for row in current if row.target == device.target]
            else:
                matches = [row for row in current if (row.serial, row.usb) == (device.serial, device.usb)]
        else:
            endpoints = [service]
            if service.kind == PAIR:
                # The ADB server can connect by GUID as soon as pairing finishes.
                known = [row for row in current if row.state == "device" and row.serial.rstrip(".") == paired_serial]
                if len(known) == 1:
                    return known[0].target
                if len(known) > 1:
                    raise CheckupError("More than one ADB transport matches this choice. Scan again or use USB.")
                endpoints = [entry for entry in services(adb) or ()
                             if entry.kind == TLS and (entry.instance, entry.host) == (guid, service.host)]
            matches = [row for row in current if any(entry.matches(row) for entry in endpoints)]
            if not any(row.state == "device" for row in matches) and len(endpoints) == 1:
                endpoint = endpoints[0].endpoint
                if endpoint not in attempted:
                    attempted.add(endpoint)
                    adb("connect", endpoint)
                    current = transports(adb)
                    matches = [row for row in current if endpoints[0].matches(row)]
        online = [row for row in matches if row.state == "device"]
        if len(online) > 1:
            raise CheckupError("More than one ADB transport matches this choice. Scan again or use USB.")
        return online[0].target if online else None

    if selected.status == "authorize_usb":
        print("Confirm USB debugging on the selected Android device.", file=sys.stderr, flush=True)
    target = poll(selected_transport, wait)
    if target is None or adb("-t", target[1], "get-state").strip() != "device":
        if service and service.kind == TLS:
            raise CheckupError("Wi-Fi connection unavailable. Open “Pair device with pairing code” on Android and scan again.")
        raise CheckupError("The selected device did not become ready. Check Android's debugging screen and scan again.")
    return target


def connect_choice(adb, choice, request_code=read_pairing_code, wait=25, *, ready_only=False):
    candidates = discover(adb, include_connected_services=True)
    selected = candidates.get(choice)
    if selected is None:
        approved = [item for item in candidates.values()
                    if item.link == "usb" and item.status == "ready" and item.usb_approval_id == choice]
        if len(approved) == 1:
            selected = approved[0]
    if selected is None:
        raise CheckupError("The selected device is no longer available. Scan again and choose from the new list.")
    if ready_only:
        if selected.status != "ready" or selected.device is None:
            raise CheckupError("Finish USB authorisation or Wi-Fi pairing and select a connected device.")
        return selected.device.target
    return connect(adb, selected, request_code, wait)


def inspect_choice(adb, choice, request_code=read_pairing_code, wait=25):
    return batch.inspect(adb, connect_choice(adb, choice, request_code, wait))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")
    scan = commands.add_parser("discover", help="find USB and Wi-Fi devices")
    scan.add_argument("--wait", type=int, default=8, metavar="SECONDS",
                      help="time to keep scanning for USB and Wi-Fi devices (default: 8)")
    inspect = commands.add_parser("inspect", help="connect to the chosen device and run read-only diagnostics")
    inspect.add_argument("choice", help="the ID returned by discover")
    plan = commands.add_parser("cleanup-plan", help="show optional apps or prepare a verified plan for one app")
    plan.add_argument("choice", help="the ID returned by discover")
    plan.add_argument("package", nargs="?", help="the package to check")
    clean = commands.add_parser("cleanup", help="disable one optional app using an owner-approved plan")
    clean.add_argument("choice", help="the ID returned by discover")
    clean.add_argument("package", help="the package approved by the owner")
    clean.add_argument("--confirm", required=True, metavar="PLAN_ID")
    for action in (plan, clean):
        action.add_argument("--trial", type=Path, help="bind this cleanup to a saved baseline measurement")
        action.add_argument("--keep-package", action="append", default=[], metavar="PACKAGE",
                            help="keep a required app enabled; repeat for each app")
        action.add_argument("--keep-function", action="append", default=[], choices=cleanup.OWNER_FUNCTIONS,
                            help="record a function the owner needs to check; repeat for each function")
    rollback = commands.add_parser("rollback", help="restore the app's original enabled state")
    rollback.add_argument("choice", help="the ID returned by discover")
    rollback.add_argument("receipt", help="the active cleanup receipt")
    rollback.add_argument("--confirm-uncertain", action="store_true",
                          help="confirm no independent app change after an interrupted cleanup")
    archive = commands.add_parser("archive-receipt", help="close a stale local receipt after manual review")
    archive.add_argument("choice", help="the ID returned by discover")
    archive.add_argument("receipt", help="the active cleanup receipt")
    archive.add_argument("--confirm-reviewed", action="store_true", required=True,
                         help="confirm the owner checked the current app state and accepts closing this recovery record")
    record = commands.add_parser("trial-record", help="save timings for one task on the selected Android")
    record.add_argument("choice", help="the ID returned by discover")
    record.add_argument("phase", choices=trial.PHASES)
    record.add_argument("task", choices=trial.TASKS)
    record.add_argument("output", type=Path, help="new local measurement file")
    record.add_argument("--mode", choices=trial.MODES, help="timing mode; later phases inherit the baseline mode")
    record.add_argument("--scenario", help="private description of the specific task for the baseline")
    record.add_argument("--baseline", type=Path, help="original baseline measurement for later phases")
    record.add_argument("--confirm-reboot", action="store_true",
                        help="confirm a control restart if the Android boot marker cannot be read")
    record.add_argument("--samples-ms", type=int, nargs="+", help="5–30 owner-measured times in milliseconds")
    record.add_argument("--check-function", action="append", default=[], metavar="FUNCTION=RESULT",
                        help="report works, fails or unchecked; repeat for each function")
    record.add_argument("--ad-events", type=int, help="ad events the owner observed during the same task")
    report = commands.add_parser("trial-report", help="compare saved measurements without a connected device")
    report.add_argument("before", type=Path)
    report.add_argument("after", type=Path)
    report.add_argument("--control", type=Path, help="optional reboot-only measurement")
    report.add_argument("--restored", type=Path, help="optional measurement after rollback")
    report.add_argument("--include-device-profile", action="store_true",
                        help="include the recorded model, Android API and build in the report")
    commands.add_parser("demo", help="show a synthetic cleanup, functional failure and rollback without ADB")
    args = parser.parse_args()
    try:
        if args.command == "demo":
            print(json.dumps(trial.demo(), indent=2))
            return
        if args.command == "trial-report":
            print(json.dumps(trial.report(
                trial.load_record(args.before), trial.load_record(args.after),
                control=trial.load_record(args.control) if args.control else None,
                restored=trial.load_record(args.restored) if args.restored else None,
                include_device_profile=args.include_device_profile,
            ), indent=2))
            return
        directory = cleanup_state_dir()
        choice = latest_choice(directory, args.choice) if hasattr(args, "choice") else None
        adb = partial(run_adb, executable=ensure_adb(cache_dir()))
        if args.command == "inspect":
            result = inspect_choice(adb, choice)
        elif args.command in ("cleanup-plan", "cleanup", "rollback", "trial-record", "archive-receipt"):
            target = connect_choice(adb, choice, ready_only=args.command in ("trial-record", "archive-receipt"))
            receipt_lookup = args.command == "archive-receipt" or (args.command == "cleanup-plan" and args.package is None)
            device = cleanup.Device(adb, target, receipt_lookup=receipt_lookup)
            trial_path = getattr(args, "trial", None)
            trial_id = cleanup.digest(trial.baseline_for(device, trial_path)) if trial_path else None
            if args.command == "cleanup-plan":
                result = cleanup.cleanup_plan(device, directory, args.package, args.keep_package, args.keep_function,
                                              trial_id)
            elif args.command == "cleanup":
                result = cleanup.apply(device, directory, args.package, args.confirm,
                                       args.keep_package, args.keep_function, trial_id)
            elif args.command == "archive-receipt":
                result = cleanup.archive_receipt(device, directory, args.receipt)
            elif args.command == "trial-record":
                baseline = trial.baseline_for(device, args.baseline) if args.baseline else None
                result = trial.capture(device, directory, args.phase, args.task, args.output, args.samples_ms,
                                       mode=args.mode, checks=args.check_function, ad_events=args.ad_events,
                                       baseline=baseline, scenario=args.scenario, confirm_reboot=args.confirm_reboot)
            else:
                result = cleanup.rollback(device, directory, args.receipt, args.confirm_uncertain)
        else:
            notes = set()

            def scan_devices():
                notes.clear()
                return discover(adb, notes)

            wait = getattr(args, "wait", 8)
            found = poll(scan_devices, wait, stop_on_result=False)
            result = {"devices": publish_choices(directory, found), "notes": sorted(notes)}
        print(json.dumps(result, indent=2))
    except (CheckupError, TransportError, EOFError, OSError, sqlite3.Error) as error:
        parser.exit(1, f"Androbolic: {error}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Androbolic: cancelled.\n")


if __name__ == "__main__":
    main()
