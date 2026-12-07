"""Discover and inspect a device selected by the owner."""

import argparse
import getpass
import hashlib
import ipaddress
import json
import os
import platform
import re
import shutil
import sys
import tempfile
import time
import urllib.request
import warnings
import zipfile
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from uuid import uuid4

import batch
from checkup import ADB_SERIAL, CheckupError, run_adb


PAIR = "_adb-tls-pairing._tcp"
TLS = "_adb-tls-connect._tcp"
LEGACY = "_adb._tcp"
INSTANCE = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,253}"
TRANSPORT = r"[1-9][0-9]{0,15}"


def cache_dir():
    if platform.system() == "Windows":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Androbolic"
    if platform.system() == "Darwin":
        return Path.home() / "Library" / "Caches" / "Androbolic"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "androbolic"


def download_archive(url, destination):
    with urllib.request.urlopen(url, timeout=30) as response, destination.open("wb") as file:
        shutil.copyfileobj(response, file)


def adb_supported(executable):
    try:
        version = run_adb("version", executable=executable)
    except CheckupError:
        return False
    revision = re.search(r"^Version (?:[0-9]+:)?([0-9]+)\.([0-9]+)\.([0-9]+)\b", version, re.M)
    return bool(revision and tuple(map(int, revision.groups())) >= (30, 0, 2))


def ensure_adb(cache, system=None, download=download_archive):
    system = system or platform.system()
    executable = "adb.exe" if system == "Windows" else "adb"
    installed = cache / "platform-tools" / executable
    on_path = shutil.which(executable)
    if on_path and adb_supported(Path(on_path)):
        return Path(on_path)

    sdk_roots = [Path(os.environ[key]) for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT")
                 if os.environ.get(key)]
    sdk_roots.append(Path.home() / ".local")
    if system == "Windows" and os.environ.get("LOCALAPPDATA"):
        sdk_roots.append(Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk")
    elif system == "Darwin":
        sdk_roots.append(Path.home() / "Library" / "Android" / "sdk")
    elif system == "Linux":
        sdk_roots.append(Path.home() / "Android" / "Sdk")
    cached = [installed, *(entry / executable for entry in cache.glob("platform-tools-*"))]
    for candidate in [*(root / "platform-tools" / executable for root in sdk_roots), *cached]:
        if candidate.is_file() and adb_supported(candidate):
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


def transports(adb):
    _, header, listing = adb("devices", "-l").partition("List of devices attached")
    if not header:
        raise CheckupError("ADB could not list devices. Check Android Platform-Tools.")
    result = []
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) < 2 or not re.fullmatch(ADB_SERIAL, fields[0]):
            continue
        attributes = dict(value.split(":", 1) for value in fields[2:] if ":" in value)
        number = attributes.get("transport_id", "")
        if re.fullmatch(TRANSPORT, number):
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

    @property
    def id(self):
        if self.device:
            # An unauthorised USB connection can get a new transport ID once approved.
            if self.status == "authorize_usb":
                return self.usb_approval_id
            identity = ("adb", *self.device.target)
        else:
            identity = ("mdns", self.service.kind, self.service.instance, self.service.endpoint)
        return choice_id(identity)

    @property
    def usb_approval_id(self):
        return choice_id(("usb", self.device.serial, self.device.usb))

    def summary(self):
        return {"id": self.id, "label": self.label, "connection": self.link, "status": self.status}


def choice_id(identity):
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]


def discover(adb, notes=None, *, include_connected_services=False):
    devices = transports(adb)
    advertised = services(adb)
    if advertised is None and notes is not None:
        notes.add("wifi_discovery_unavailable")
    listed = []
    for device in devices:
        if device.usb or not any(marker in device.serial for marker in (":", "._adb")):
            link = "emulator" if device.serial.startswith("emulator-") else "usb"
        else:
            link = "wifi"
        model = device.model.replace("_", " ")
        label = model if model.isprintable() and len(model) <= 80 else "Android"
        if device.state == "device":
            listed.append(Candidate("ready", link, label, device=device))
        elif link == "usb" and device.state == "unauthorized":
            listed.append(Candidate("authorize_usb", link, label, device=device))
        elif device.state == "offline" and notes is not None:
            notes.add("device_offline")
        elif device.state == "no" and notes is not None:
            notes.add("usb_permissions")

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


def poll(read, seconds):
    deadline = time.monotonic() + seconds
    while True:
        value = read()
        remaining = deadline - time.monotonic()
        if value or remaining <= 0:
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
            if selected.status == "ready":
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


def inspect_choice(adb, choice, request_code=read_pairing_code, wait=25):
    candidates = discover(adb, include_connected_services=True)
    selected = candidates.get(choice)
    if selected is None:
        approved = [item for item in candidates.values()
                    if item.link == "usb" and item.status == "ready" and item.usb_approval_id == choice]
        if len(approved) == 1:
            selected = approved[0]
    if selected is None:
        raise CheckupError("The selected device is no longer available. Scan again and choose from the new list.")
    target = connect(adb, selected, request_code, wait)
    return batch.inspect(adb, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")
    scan = commands.add_parser("discover", help="find USB and Wi-Fi devices")
    scan.add_argument("--wait", type=int, default=8, metavar="SECONDS",
                      help="time for ADB's discovery on an initially empty list (default: 8)")
    inspect = commands.add_parser("inspect", help="connect to the chosen device and run read-only diagnostics")
    inspect.add_argument("choice", help="the ID returned by discover")
    args = parser.parse_args()
    try:
        adb = partial(run_adb, executable=ensure_adb(cache_dir()))
        if args.command == "inspect":
            result = inspect_choice(adb, args.choice)
        else:
            notes = set()

            def scan_devices():
                notes.clear()
                return discover(adb, notes)

            # Give mDNS a head start even when a USB transport is already online.
            wait = getattr(args, "wait", 8)
            if wait > 0:
                scan_devices()
                time.sleep(min(2, wait))
            found = poll(scan_devices, max(0, wait - 2))
            result = {"devices": [item.summary() for item in found.values()], "notes": sorted(notes)}
        print(json.dumps(result, indent=2))
    except (CheckupError, EOFError) as error:
        parser.exit(1, f"Androbolic: {error}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Androbolic: cancelled.\n")


if __name__ == "__main__":
    main()
