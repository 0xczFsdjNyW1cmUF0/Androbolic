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
import warnings
import zipfile
from collections import Counter
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from uuid import uuid4

from . import batch
from . import cleanup
from . import reuse
from .features import SYMPTOMS
from .kernel_trial import GOVERNORS
from .storage_inventory import MAX_LIMIT, MAX_MINIMUM_MIB
from . import trial
from .adb_download import download_https
from .adb_tools import ADB_SERIAL, TRANSPORT_ID, CheckupError, TransportError, adb_supported, cache_dir, find_adb, run_adb
from .cleanup import state_dir as cleanup_state_dir


PAIR = "_adb-tls-pairing._tcp"
TLS = "_adb-tls-connect._tcp"
LEGACY = "_adb._tcp"
INSTANCE = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,253}"
SDK_TERMS = "https://developer.android.com/studio/terms"
PLATFORM_TOOLS = "https://developer.android.com/tools/releases/platform-tools"


def download_archive(url, destination):
    download_https(url, destination, limit=64 * 1024 * 1024, timeout=30)


def confirm_platform_tools(message, phrase):
    """Keep the owner's two decisions on the terminal, separate from JSON and device approvals."""
    if not all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stderr)):
        raise CheckupError(
            "Google ADB setup needs an interactive terminal. Run start.py setup-adb --source google locally or install a "
            f"compatible ADB on PATH. Android SDK terms: {SDK_TERMS}"
        )
    print(f"{message}\nType {phrase} to continue or press Enter to cancel: ", end="", file=sys.stderr, flush=True)
    if sys.stdin.readline() != phrase + "\n":
        raise CheckupError("ADB setup cancelled. You can install a compatible ADB on PATH.")


def unpack_adb(archive, unpacked, files):
    """Keep the original notices alongside the selected files in the local cache."""
    try:
        with zipfile.ZipFile(archive) as package:
            names = package.namelist()
            if names.count("platform-tools/NOTICE.txt") != 1:
                raise CheckupError("Expected one Platform-Tools NOTICE.txt. Install ADB separately.")
            for name in files:
                member = f"platform-tools/{name}"
                if names.count(member) > 1:
                    raise CheckupError("Duplicate Platform-Tools file. Install ADB separately.")
                if member not in names or not package.getinfo(member).file_size:
                    raise CheckupError(f"Missing or empty Platform-Tools file: {name}.")
                with package.open(member) as source, (unpacked / name).open("wb") as destination:
                    shutil.copyfileobj(source, destination)
    except (RuntimeError, zipfile.BadZipFile) as error:
        raise CheckupError("Cannot read the Platform-Tools archive. Install ADB separately.") from error
    notice = unpacked / "NOTICE.txt"
    with notice.open("rb") as stream:
        if not any(line.strip() for line in stream):
            raise CheckupError("Empty Platform-Tools NOTICE.txt. Install ADB separately.")
    return notice


def ensure_adb(cache, system=None, download=download_archive, *, source="auto"):
    from . import open_adb

    system = system or platform.system()
    if source == "open":
        return open_adb.install(cache, system)
    candidate = find_adb(cache, system, supported_only=True)
    if candidate is not None:
        return candidate
    if source != "google":
        return open_adb.install(cache, system)

    executable = "adb.exe" if system == "Windows" else "adb"
    installed = cache / "platform-tools" / executable
    platform_suffix = {"Windows": "windows", "Darwin": "darwin", "Linux": "linux"}.get(system)
    if platform_suffix is None:
        raise CheckupError("Install Android Platform-Tools for this operating system.")
    if system == "Linux" and platform.machine().lower() not in ("x86_64", "amd64"):
        raise CheckupError("Install adb for this Linux architecture with the system package manager.")

    url = f"https://dl.google.com/android/repository/platform-tools-latest-{platform_suffix}.zip"
    confirm_platform_tools(
        f"Android SDK Platform-Tools from Google: {PLATFORM_TOOLS}\n"
        f"Download: {url}\nRead the Android SDK License Agreement: {SDK_TERMS}\n"
        "The SDK grant is limited to developing apps for compatible Android implementations.\n"
        "Open-source components have their own licenses (section 3.5).\n"
        "Continue only if eligible and authorized to accept the agreement for this download.",
        "I ACCEPT",
    )
    print("Downloading Android Platform-Tools from Google...", file=sys.stderr, flush=True)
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
            notice = unpack_adb(archive, unpacked, files)
            binary = unpacked / executable
            confirm_platform_tools(
                f"Review the component licenses before running ADB. Open this file now:\n{notice}\n"
                "Continue only if the licenses permit your intended use of ADB and its libraries.\n"
                "Androbolic will run adb version and cache the files locally for future commands.",
                "USE ADB",
            )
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
    except (OSError, ValueError) as error:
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


def inspect_choice(adb, choice, request_code=read_pairing_code, wait=25, *, purpose=None, device_type=None):
    return batch.inspect(adb, connect_choice(adb, choice, request_code, wait),
                         purpose=purpose, device_type=device_type)


def _show(result, args):
    language = getattr(args, "format", "json")
    if language == "json":
        print(json.dumps(result, indent=2))
        return
    from .readable import render

    text = render(result, language)
    if not sys.stdout.isatty() and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    version = (Path(__file__).resolve().parents[1] / "VERSION").read_text(encoding="ascii").strip()
    parser.add_argument("--version", action="version", version=f"Androbolic {version}")
    commands = parser.add_subparsers(dest="command")
    setup = commands.add_parser("setup-adb", help="prepare ADB without scanning devices")
    setup.add_argument("--source", choices=("auto", "open", "google"), default="auto",
                       help="auto reuses local ADB or installs the open build, open always selects the open build, "
                            "google offers the SDK download interactively only when ADB is missing")
    scan = commands.add_parser("discover", help="find USB and Wi-Fi devices")
    scan.add_argument("--wait", type=int, default=8, metavar="SECONDS",
                      help="time to keep scanning for USB and Wi-Fi devices (default: 8)")
    inspect = commands.add_parser("inspect", help="connect to the chosen device and run read-only diagnostics")
    inspect.add_argument("choice", help="the ID returned by discover")
    reuse.arguments(inspect)
    diagnosis = commands.add_parser("performance", help="read performance signals on the selected Android")
    diagnosis.add_argument("choice", help="the ID returned by discover")
    diagnosis.add_argument("--symptom", choices=SYMPTOMS)
    observe = commands.add_parser("observe", help="measure activity over a separate read-only task window")
    observe.add_argument("choice", help="the ID returned by discover")
    observe.add_argument("--seconds", type=int, default=15, help="5-600 seconds, at least 60 for charge use")
    observe.add_argument("--watch-package", help="check new low-memory reports for this exact app on API 30-36")
    kernel = commands.add_parser("kernel-profile", help="read CPU frequency policies and zRAM counters")
    kernel.add_argument("choice", help="the ID returned by discover")
    runtime = commands.add_parser("runtime-profile", help="read cached-app freezer and optional ART package status")
    runtime.add_argument("choice", help="the ID returned by discover")
    runtime.add_argument("--package", help="the exact installed app to inspect for ART compilation state")
    art_assess = commands.add_parser("art-assess", help="inspect recoverability for one installed app")
    art_assess.add_argument("choice", help="the ID returned by discover")
    art_assess.add_argument("package")
    art_plan = commands.add_parser("art-plan", help="plan a reversible ART trial on a disposable Android emulator")
    art_apply = commands.add_parser("art-apply", help="snapshot the disposable emulator and compile one app")
    art_status = commands.add_parser("art-status", help="find an active disposable emulator ART receipt")
    art_rollback = commands.add_parser("art-rollback", help="restore the whole disposable emulator snapshot")
    for action in (art_plan, art_apply, art_status, art_rollback):
        action.add_argument("choice", help="the ID returned by discover")
        action.add_argument("avd", help="the exact name of the dedicated androbolic-art-* emulator")
    for action in (art_plan, art_apply):
        action.add_argument("package")
        action.add_argument("filter")
    art_apply.add_argument("--confirm", required=True, metavar="PLAN_ID")
    art_rollback.add_argument("receipt")
    art_rollback.add_argument("--confirm", required=True, metavar="RECEIPT")
    storage_scan = commands.add_parser("storage-scan", help="list large files directly inside Downloads")
    storage_scan.add_argument("choice", help="the ID returned by discover")
    storage_scan.add_argument("--minimum-mib", type=int, default=1)
    storage_scan.add_argument("--limit", type=int, default=20)
    storage_backup = commands.add_parser("storage-backup", help="verify a local copy of one Downloads file")
    storage_backup.add_argument("choice", help="the ID returned by discover")
    storage_backup.add_argument("name", help="the exact name from storage-scan")
    storage_backup.add_argument("--output", type=Path, required=True, help="a new file on this computer")
    file_plan = commands.add_parser("quarantine-plan", help="plan a reversible move using a verified helper")
    file_apply = commands.add_parser("quarantine", help="move one approved Downloads file without overwriting")
    file_rollback = commands.add_parser("quarantine-rollback", help="restore one quarantined file without overwriting")
    file_status = commands.add_parser("quarantine-status", help="find an active quarantine receipt")
    file_archive = commands.add_parser("quarantine-archive", help="archive a stale OTA receipt with a verified copy")
    for action in (file_plan, file_apply, file_rollback, file_status, file_archive):
        action.add_argument("choice", help="the ID returned by discover")
    for action in (file_plan, file_apply, file_rollback):
        action.add_argument("--helper-sha256", help="use a manually installed helper instead of automatic setup")
    for action in (file_plan, file_apply, file_rollback):
        action.add_argument("--ndk", type=Path, help="path to a locally installed Android NDK")
    for action in (file_plan, file_apply):
        action.add_argument("name", help="the exact name from storage-scan")
        action.add_argument("--backup", required=True, type=Path, help="the verified local copy")
    file_apply.add_argument("--confirm", required=True, metavar="PLAN_ID")
    file_rollback.add_argument("receipt")
    file_archive.add_argument("receipt")
    file_archive.add_argument("--backup", required=True, type=Path)
    file_archive.add_argument("--confirm", required=True, metavar="RECEIPT")
    group_plan = commands.add_parser("group-plan", help="plan a reversible group of Android changes")
    group_apply = commands.add_parser("group-apply", help="apply the latest approved group")
    group_status = commands.add_parser("group-status", help="find an active group receipt")
    group_rollback = commands.add_parser("group-rollback", help="restore an Android group in reverse order")
    group_archive = commands.add_parser("group-archive", help="archive a blocked group after a confirmed firmware change")
    for action in (group_plan, group_apply, group_status, group_rollback, group_archive):
        action.add_argument("choice", help="the ID returned by discover")
    for action in (group_plan, group_apply):
        action.add_argument("manifest", type=Path, help="local JSON file with ordered actions")
        action.add_argument("--keep-package", action="append", default=[])
        action.add_argument("--keep-function", action="append", default=[], choices=cleanup.OWNER_FUNCTIONS)
        action.add_argument("--trial", type=Path, help="group baseline measurement, required for kernel actions")
    group_apply.add_argument("--confirm", required=True, metavar="PLAN_ID")
    group_rollback.add_argument("receipt")
    group_rollback.add_argument("--confirm-uncertain", action="store_true")
    group_archive.add_argument("receipt")
    group_archive.add_argument("--confirm", required=True, metavar="RECEIPT")
    catalog = commands.add_parser("firmware-catalog", help="show sourced emulator observations offline")
    catalog.add_argument("--api-level", type=int, help="restrict to one API level without matching a device")
    firmware_review = commands.add_parser("firmware-review", help="match reviewed package evidence to this firmware")
    firmware_review.add_argument("choice", help="the ID returned by discover")
    firmware_review.add_argument("package")
    evidence = firmware_review.add_mutually_exclusive_group()
    evidence.add_argument("--profile", type=Path, help="a local evidence record")
    evidence.add_argument("--library", type=Path, help="a local directory of reviewed firmware records")
    firmware_review.add_argument("--keep-function", action="append", default=[], choices=cleanup.OWNER_FUNCTIONS)
    tune_plan = commands.add_parser("tune-plan", help="plan a reversible system setting trial")
    tune = commands.add_parser("tune", help="apply an owner-approved system setting trial")
    for action in (tune_plan, tune):
        action.add_argument("choice", help="the ID returned by discover")
        action.add_argument("action", choices=cleanup.ANIMATION_SETTINGS)
        action.add_argument("--trial", type=Path, help="bind the change to a baseline measurement")
        action.add_argument("--keep-function", action="append", default=[], choices=cleanup.OWNER_FUNCTIONS)
    tune.add_argument("--confirm", required=True, metavar="PLAN_ID")
    governor_plan = commands.add_parser("governor-plan", help="plan a measured CPUFreq governor trial")
    governor = commands.add_parser("governor", help="run an approved governor trial on a writable CPUFreq policy")
    for action in (governor_plan, governor):
        action.add_argument("choice", help="the ID returned by discover")
        action.add_argument("policy", help="the exact CPUFreq policy, such as policy0")
        action.add_argument("governor", choices=sorted(GOVERNORS))
        action.add_argument("--trial", type=Path, required=True, help="saved baseline measurement")
        action.add_argument("--keep-function", action="append", default=[], choices=cleanup.OWNER_FUNCTIONS)
    governor.add_argument("--confirm", required=True, metavar="PLAN_ID")
    for mutates in (False, True):
        suffix = "" if mutates else "-plan"
        dns = commands.add_parser("dns" + suffix, help="trial a provider in existing strict Private DNS mode")
        resource = commands.add_parser("resource" + suffix, help="trial a writable memory or I/O setting")
        freezer = commands.add_parser("freezer" + suffix, help="trial an explicit cached-app freezer setting")
        for action in (dns, resource, freezer):
            action.add_argument("choice", help="the ID returned by discover")
            action.add_argument("--trial", type=Path, required=action is resource)
            action.add_argument("--keep-function", action="append", default=[], choices=cleanup.OWNER_FUNCTIONS)
            if mutates:
                action.add_argument("--confirm", required=True, metavar="PLAN_ID")
        dns.add_argument("hostname")
        resource.add_argument("action", choices=("swappiness", "io-scheduler"))
        resource.add_argument("selector", help="vm for swappiness or the name of the block device")
        resource.add_argument("value", help="the requested numeric value or scheduler")
        freezer.add_argument("setting", choices=("enabled", "disabled"))
    plan = commands.add_parser("cleanup-plan", help="show optional apps or prepare a verified plan for one app")
    plan.add_argument("choice", help="the ID returned by discover")
    plan.add_argument("package", nargs="?", help="the package to check")
    clean = commands.add_parser("cleanup", help="disable one optional app using an owner-approved plan")
    clean.add_argument("choice", help="the ID returned by discover")
    clean.add_argument("package", help="the package approved by the owner")
    clean.add_argument("--confirm", required=True, metavar="PLAN_ID")
    bg_plan = commands.add_parser("background-plan", help="plan a reversible restriction for an optional app")
    bg_apply = commands.add_parser("background", help="restrict a chosen app after the owner approves the plan")
    for action in (bg_plan, bg_apply):
        action.add_argument("choice", help="the ID returned by discover")
        action.add_argument("package", help="the exact app reviewed by the owner")
    bg_apply.add_argument("--confirm", required=True, metavar="PLAN_ID")
    scan = commands.add_parser("resource-scan", help="measure background CPU and memory and suggest a reversible trial")
    guide = commands.add_parser("guide", help="check recovery and choose one evidence-based next step")
    reuse.arguments(guide)
    guide.add_argument("--symptom", choices=(*SYMPTOMS, "multitasking", "reload"), default="app")
    guide.add_argument("--history", type=Path, help="review a local folder of independent completed trials")
    guide.add_argument("--trial", type=Path, help="new baseline outside the history folder")
    for action in (scan, guide):
        action.add_argument("choice", help="the ID returned by discover")
        action.add_argument("--unused-package", action="append", default=[], metavar="PACKAGE",
                            help="consider disabling only an app you have confirmed is unnecessary")
    scan.add_argument("--system", action="store_true", help="also check power, thermal, I/O and memory conditions")
    for action in (plan, clean, bg_plan, bg_apply):
        action.add_argument("--trial", type=Path, help="bind this cleanup to a saved baseline measurement")
    for action in (plan, clean, bg_plan, bg_apply, scan, guide):
        action.add_argument("--keep-package", action="append", default=[], metavar="PACKAGE",
                            help="keep a required app enabled; repeat for each app")
        action.add_argument("--keep-function", action="append", default=[], choices=cleanup.OWNER_FUNCTIONS,
                            help="record a function the owner needs to check; repeat for each function")
    rollback = commands.add_parser("rollback", help="restore the original app state or system setting")
    rollback.add_argument("choice", help="the ID returned by discover")
    rollback.add_argument("receipt", help="the active cleanup receipt")
    rollback.add_argument("--confirm-uncertain", action="store_true",
                          help="confirm no independent change after an interrupted operation")
    verify = commands.add_parser("rollback-check", help="read back the most recent restored change without timings")
    verify.add_argument("choice", help="the ID returned by discover")
    verify.add_argument("receipt", help="the most recent restored receipt")
    verify.add_argument("--group", action="store_true", help="check a restored group instead of a single change")
    archive = commands.add_parser("archive-receipt", help="close a stale local receipt after manual review")
    archive.add_argument("choice", help="the ID returned by discover")
    archive.add_argument("receipt", help="the active cleanup receipt")
    archive.add_argument("--confirm-reviewed", action="store_true", required=True,
                         help="confirm the owner checked the current app state and accepts closing this recovery record")
    for action in (plan, clean, rollback, archive, verify):
        action.add_argument("--user", default="0", help="explicit foreground Android user for app cleanup")
    observe_returns = commands.add_parser("retention-record", help="observe 20 unforced returns to one app")
    observe_returns.add_argument("choice", help="the ID returned by discover")
    observe_returns.add_argument("phase", choices=("before", "after", "restored"))
    observe_returns.add_argument("output", type=Path, help="new private measurement file")
    observe_returns.add_argument("--target", required=True, help="main-process app to watch")
    observe_returns.add_argument("--partner", required=True, help="second app for every switch")
    observe_returns.add_argument("--keep-package", action="append", default=[], help="another required app")
    observe_returns.add_argument("--conditions", help="repeatable workload description for the baseline")
    observe_returns.add_argument("--baseline", type=Path, help="original retention baseline for later phases")
    observe_returns.add_argument("--same-conditions", action="store_true", help="confirm the same workload")
    observe_returns.add_argument("--check-function", action="append", default=[], metavar="FUNCTION=RESULT",
                                 help="works, fails or unchecked for each required function")
    retained = commands.add_parser("retention-report", help="compare unforced returns after complete rollbacks")
    retained.add_argument("--cycle", type=Path, action="append", nargs=3, required=True,
                          metavar=("BEFORE", "AFTER", "RESTORED"), help="repeat for each consecutive cycle")
    record = commands.add_parser("trial-record", help="save timings for one task on the selected Android")
    record.add_argument("choice", help="the ID returned by discover")
    record.add_argument("phase", choices=trial.PHASES)
    record.add_argument("task", choices=trial.TASKS)
    record.add_argument("output", type=Path, help="new local measurement file")
    record.add_argument("--mode", choices=trial.MODES, help="timing mode; later phases inherit the baseline mode")
    record.add_argument("--scenario", help="private description of the specific task for the baseline")
    record.add_argument("--keep-package", action="append", default=[], metavar="PACKAGE",
                        help="protect both switch targets on a return baseline, one option per app")
    record.add_argument("--baseline", type=Path, help="original baseline measurement for later phases")
    record.add_argument("--group", metavar="RECEIPT", help="group receipt for the after or restored measurement")
    record.add_argument("--confirm-reboot", action="store_true",
                        help="confirm a control restart if the Android boot marker cannot be read")
    record.add_argument("--samples-ms", type=int, nargs="+", help="5–30 owner-measured times in milliseconds")
    record.add_argument("--work-ms", type=int, nargs="+", help="timings for a fixed action inside the app")
    record.add_argument("--switch-ms", type=int, nargs="+", help="timings for returning to the existing task with --work-ms")
    record.add_argument("--reload-ms", type=int, nargs="+", help="return after process loss in a paired trial")
    record.add_argument("--reload-work-ms", type=int, nargs="+", help="same first action after that return")
    record.add_argument("--check-function", action="append", default=[], metavar="FUNCTION=RESULT",
                        help="report works, fails or unchecked; repeat for each function")
    record.add_argument("--ad-events", type=int, help="ad events the owner observed during the same task")
    record.add_argument("--resources", action="store_true",
                        help="include RAM and recent CPU/memory pressure at recording time in all phases")
    record.add_argument("--observe-seconds", type=int, help="repeat a separate 5-600 second window in all phases")
    record.add_argument("--watch-package", help="same optional installed app for all observation windows")
    record.add_argument("--system", action="store_true",
                        help="include resources, I/O pressure, swap, thermal and power observations")
    record.add_argument("--min-gain-ms", type=int, help="minimum useful improvement chosen before the trial")
    record.add_argument("--min-gain-percent", type=int, help="additional relative target chosen before the trial")
    record.add_argument("--timing-error-ms", type=int, help="uncertainty per reading, set with --min-gain-ms")
    record.add_argument("--conditions", help="private baseline conditions for the timed comparison")
    record.add_argument("--same-conditions", action="store_true", help="confirm matching conditions in this phase")
    manual = commands.add_parser("workload-check", help="review owner timings or visible reloads offline")
    manual.add_argument("--purpose", required=True, choices=reuse.WORKLOADS)
    manual.add_argument("--device-type", required=True, choices=reuse.DEVICE_CHECKS)
    for phase in ("before", "after", "restored"):
        manual.add_argument("--" + phase + "-ms", type=int, nargs="+")
    manual.add_argument("--min-gain-ms", type=int)
    manual.add_argument("--timing-error-ms", type=int)
    manual.add_argument("--reload-counts", type=int, nargs=3, action="append", metavar=("BEFORE", "AFTER", "RESTORED"),
                        help="visible reloads in 20 returns per phase, instead of timing readings")
    manual.add_argument("--repeat-reload-counts", type=int, nargs=3, action="append",
                        metavar=("BEFORE", "AFTER", "RESTORED"),
                        help="additional observations from a second full cycle of the same manual comparison")
    manual.add_argument("--min-gain-percent", type=int)
    manual.add_argument("--same-conditions", action="store_true",
                        help="confirm matching conditions throughout all phases and any repeat")
    manual.add_argument("--keep-function", action="append", default=[], choices=cleanup.OWNER_FUNCTIONS)
    manual.add_argument("--check-function", action="append", default=[], metavar="FUNCTION=RESULT",
                        help="report works only if verified throughout the entire manual comparison")
    series = commands.add_parser("trial-series", help="review repeated timed changes and rollback offline")
    series.add_argument("--cycle", type=Path, action="append", nargs="+", required=True, metavar="FILE",
                        help="BEFORE [CONTROL] AFTER RESTORED, repeat in chronological order")
    history = commands.add_parser("trial-history", help="compare local experiments in one folder without ADB")
    history.add_argument("folder", type=Path, help="folder containing only related *.trial.json measurements")
    recheck = commands.add_parser("trial-recheck", help="verify the latest rollback on a reconnected device")
    recheck.add_argument("choice", help="the ID returned by discover")
    recheck.add_argument("before", type=Path)
    recheck.add_argument("restored", type=Path)
    for check in (recheck, verify):
        check.add_argument("--check-function", action="append", default=[], metavar="FUNCTION=RESULT",
                           help="fresh functional check after reconnect, repeat for each function")
    decision = commands.add_parser("trial-decision", help="review a verified active trial against past reversals")
    decision.add_argument("choice", help="the ID returned by discover")
    decision.add_argument("before", type=Path)
    decision.add_argument("after", type=Path)
    decision.add_argument("--history", required=True, type=Path, help="directory of past related *.trial.json files")
    reuse.arguments(decision)
    report = commands.add_parser("trial-report", help="compare saved measurements without a connected device")
    report.add_argument("before", type=Path)
    report.add_argument("after", type=Path)
    report.add_argument("--control", type=Path, help="optional reboot-only measurement")
    report.add_argument("--restored", type=Path, help="optional measurement after rollback")
    report.add_argument("--include-device-profile", action="store_true",
                        help="include the recorded model, Android API and build in the report")
    for review in (report, series, history, recheck, verify):
        reuse.arguments(review)
    for action in (guide, report, series, history, manual, decision, retained):
        action.add_argument("--format", choices=("json", "ru", "en"), default="json",
                            help="JSON or a short local summary in Russian or English")
    commands.add_parser("demo", help="show a synthetic cleanup, functional failure and rollback without ADB")
    for action in ("plan", "run", "status", "rollback"):
        avd = commands.add_parser("avd-" + action, help="legacy launch experiment on a disposable emulator")
        avd.add_argument("choice", help="the ID returned by discover")
        avd.add_argument("avd", help="dedicated local androbolic-legacy-* emulator")
        if action in ("run", "rollback"):
            avd.add_argument("--confirm", required=True, help="fresh plan ID or active rollback receipt")
        if action == "rollback":
            avd.add_argument("--confirm-uncertain", action="store_true",
                             help="confirm no independent change followed the lost response")
    from .lab import SCENARIOS

    lab = commands.add_parser("lab", help="rehearse a complete synthetic maintenance batch and rollback")
    lab.add_argument("--scenario", choices=SCENARIOS, default="complete")
    args = parser.parse_args()
    if args.command == "storage-scan" and not (
        1 <= args.minimum_mib <= MAX_MINIMUM_MIB and 1 <= args.limit <= MAX_LIMIT
    ):
        parser.error(f"Use a positive --minimum-mib and --limit between 1 and {MAX_LIMIT}.")
    try:
        if args.command in ("trial-report", "trial-series", "trial-history", "trial-recheck", "rollback-check"):
            profile_checks = reuse.review_checks(device_type=args.device_type, purpose=args.purpose)
        if args.command == "demo":
            print(json.dumps(trial.demo(), indent=2))
            return
        if args.command == "lab":
            from .lab import run

            print(json.dumps(run(args.scenario), indent=2))
            return
        if args.command == "firmware-catalog":
            from .firmware_catalog import catalogue

            print(json.dumps(catalogue(args.api_level), indent=2))
            return
        if args.command == "workload-check":
            from . import workload

            _show(workload.compare(args), args)
            return
        if args.command == "retention-report":
            from . import retention_report

            _show(retention_report.report(args.cycle), args)
            return
        if args.command == "trial-history":
            from . import trial_history

            _show(trial_history.report(args.folder, profile_checks=profile_checks), args)
            return
        if args.command == "trial-series":
            from . import trial_series

            _show(trial_series.report(args.cycle, profile_checks=profile_checks), args)
            return
        if args.command == "trial-report":
            _show(trial.report(
                trial.load_record(args.before), trial.load_record(args.after),
                control=trial.load_record(args.control) if args.control else None,
                restored=trial.load_record(args.restored) if args.restored else None,
                include_device_profile=args.include_device_profile, profile_checks=profile_checks,
            ), args)
            return
        if args.command == "setup-adb":
            ensure_adb(cache_dir(), source=args.source)
            print(json.dumps({"adb": "ready"}))
            return
        directory = cleanup_state_dir()
        choice = latest_choice(directory, args.choice) if hasattr(args, "choice") else None
        adb = partial(run_adb, executable=ensure_adb(cache_dir()))
        if args.command == "inspect":
            result = inspect_choice(adb, choice, purpose=args.purpose, device_type=args.device_type)
        elif args.command == "guide":
            from . import guide as workflow

            result = workflow.run(adb, connect_choice(adb, choice, ready_only=True), directory, args)
        elif args.command == "retention-record":
            from . import retention

            device = cleanup.Device(adb, connect_choice(adb, choice, ready_only=True))
            result = retention.capture(device, directory, args)
        elif args.command == "trial-decision":
            from . import decisions

            target = connect_choice(adb, choice, ready_only=True)
            device = cleanup.Device(adb, target)
            result = decisions.review(device, directory, trial.load_record(args.before), trial.load_record(args.after),
                                      args.history, profile_checks=reuse.review_checks(device_type=args.device_type,
                                                                                     purpose=args.purpose))
        elif args.command.startswith("avd-"):
            from .avd_benchmark import run as benchmark

            target = connect_choice(adb, choice, ready_only=True)
            result = benchmark(adb, target, args.avd, directory, args.command[4:], getattr(args, "confirm", None),
                               confirm_uncertain=getattr(args, "confirm_uncertain", False))
        elif args.command in ("art-assess", "art-plan", "art-apply", "art-status", "art-rollback"):
            from . import art_trial

            target = connect_choice(adb, choice, ready_only=True)
            device = cleanup.Device(adb, target, receipt_lookup=args.command == "art-assess", allow_disposable_art=True)
            if args.command == "art-assess":
                result = art_trial.assess(device.shell, device.api, args.package)
            else:
                directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                if args.command in ("art-plan", "art-apply"):
                    cleanup.require_no_active(device, directory)
                workflow = art_trial.EmulatorTrial(device, args.avd, directory / "art.sqlite3")
                if args.command == "art-plan":
                    result = workflow.plan(args.package, args.filter)
                elif args.command == "art-apply":
                    result = workflow.apply(args.package, args.filter, args.confirm)
                elif args.command == "art-status":
                    result = workflow.active() or {"status": "idle"}
                else:
                    result = workflow.rollback(args.receipt, args.confirm)
        elif args.command in ("group-plan", "group-apply", "group-status", "group-rollback", "group-archive"):
            from . import device_batch

            target = connect_choice(adb, choice, ready_only=True)
            device = cleanup.Device(adb, target, receipt_lookup=args.command in ("group-status", "group-archive"))
            result = device_batch.run(device, directory, args)
        elif args.command in ("quarantine-plan", "quarantine", "quarantine-rollback", "quarantine-status", "quarantine-archive"):
            from . import quarantine_cli

            target = connect_choice(adb, choice, ready_only=True)
            device = cleanup.Device(adb, target, receipt_lookup=args.command in (
                "quarantine-status", "quarantine-archive",
            ))
            result = quarantine_cli.run(device, directory, args)
        elif args.command in ("performance", "observe", "kernel-profile", "runtime-profile",
                              "storage-scan", "storage-backup", "firmware-review"):
            target = connect_choice(adb, choice, ready_only=True)
            serial, transport, _ = batch.listed_target(adb, target)

            def shell(*command):
                return adb("-s", serial, "shell", *command, transport_id=transport).strip()

            if args.command == "storage-scan":
                from .storage_inventory import scan

                if shell("am", "get-current-user") != "0":
                    raise CheckupError("Downloads inventory requires Android user 0 in the foreground.")
                result = scan(shell, minimum_mib=args.minimum_mib, limit=args.limit)
            elif args.command == "storage-backup":
                from .storage_backup import backup

                result = backup(shell, args.name, args.output)
            elif args.command == "kernel-profile":
                from .performance import kernel_profile

                result = kernel_profile(shell)
            else:
                api = shell("getprop", "ro.build.version.sdk")
                if not re.fullmatch(r"[1-9][0-9]{0,2}", api):
                    raise CheckupError("Could not read the Android API level.")
                if args.command == "performance":
                    from .performance import diagnose

                    result = diagnose(shell, int(api), args.symptom)
                elif args.command == "observe":
                    from . import observation
                    watch = cleanup.Device(adb, target) if args.watch_package is not None else None
                    sample = observation.measure(shell, args.seconds, device=watch, package=args.watch_package)
                    batch.listed_target(adb, target)
                    result = {"api_level": int(api), "interval": observation.public(sample),
                              "live_writes": False, "scope": "device", "energy_saving_measured": False}
                elif args.command == "runtime-profile":
                    from .runtime_profile import profile

                    result = profile(shell, int(api), args.package)
                else:
                    from .firmware_profiles import evaluate_library, evaluate_profile

                    identity = {
                        "manufacturer": shell("getprop", "ro.product.manufacturer"),
                        "device": shell("getprop", "ro.product.device"),
                        "fingerprint": shell("getprop", "ro.build.fingerprint"),
                        "sdk": int(api),
                        "kernel": shell("uname", "-r"),
                    }
                    if args.library:
                        result = evaluate_library(args.library, identity, args.package, args.keep_function)
                    else:
                        result = evaluate_profile(args.profile, identity, args.package, args.keep_function)
        elif args.command in ("resource-scan", "cleanup-plan", "cleanup", "rollback", "trial-record", "trial-recheck",
                              "archive-receipt", "rollback-check",
                              "tune-plan", "tune", "background-plan", "background", "governor-plan", "governor",
                              "dns-plan", "dns", "resource-plan", "resource", "freezer-plan", "freezer"):
            target = connect_choice(adb, choice, ready_only=args.command in (
                "resource-scan", "trial-record", "trial-recheck", "rollback-check", "archive-receipt", "tune-plan", "tune",
                "background-plan", "background",
                "governor-plan", "governor", "dns-plan", "dns", "resource-plan", "resource",
                "freezer-plan", "freezer",
            ))
            receipt_lookup = args.command == "archive-receipt" or (args.command == "cleanup-plan" and args.package is None)
            device = cleanup.Device(adb, target, receipt_lookup=receipt_lookup, user=getattr(args, "user", "0"))
            trial_path = getattr(args, "trial", None)
            if device.user != "0" and trial_path:
                raise CheckupError("Measurement trials require foreground user 0.")
            trial_id = None
            if trial_path:
                app_action = args.command in ("cleanup-plan", "cleanup", "background-plan", "background")
                initial = trial.baseline_for(device, trial_path, starting_in=directory,
                                             keep_packages=getattr(args, "keep_package", ()),
                                             retention_checks=args.keep_function if app_action else None)
                trial_id = cleanup.digest(initial)
            if args.command == "resource-scan":
                from . import resource_scan
                result = resource_scan.scan(device, directory, args.keep_package, args.keep_function,
                                            args.unused_package, system=args.system)
            elif args.command == "cleanup-plan":
                result = cleanup.cleanup_plan(device, directory, args.package, args.keep_package, args.keep_function,
                                              trial_id)
            elif args.command == "cleanup":
                result = cleanup.apply(device, directory, args.package, args.confirm,
                                       args.keep_package, args.keep_function, trial_id)
            elif args.command == "tune-plan":
                result = cleanup.tune_plan(device, directory, args.keep_function, trial_id, action=args.action)
            elif args.command == "tune":
                result = cleanup.tune(device, directory, args.confirm, args.keep_function, trial_id, action=args.action)
            elif args.command == "background-plan":
                result = cleanup.background_plan(device, directory, args.package, args.keep_package,
                                                 args.keep_function, trial_id)
            elif args.command == "background":
                result = cleanup.apply_background(device, directory, args.package, args.confirm,
                                                   args.keep_package, args.keep_function, trial_id)
            elif args.command == "governor-plan":
                result = cleanup.governor_plan(device, directory, args.policy, args.governor,
                                               args.keep_function, trial_id)
            elif args.command == "governor":
                result = cleanup.apply_governor(device, directory, args.policy, args.governor,
                                                args.confirm, args.keep_function, trial_id)
            elif args.command in ("dns-plan", "dns", "resource-plan", "resource", "freezer-plan", "freezer"):
                if args.command.startswith("dns"):
                    kind, values = "private_dns", (args.hostname,)
                elif args.command.startswith("freezer"):
                    kind, values = "freezer", (args.setting,)
                else:
                    value = args.value
                    if args.action == "swappiness":
                        if not re.fullmatch(r"[0-9]{1,3}", value):
                            raise CheckupError("Swappiness must be a whole number from 0 to 100.")
                        value = int(value)
                    kind, values = "kernel_resource", (args.action, args.selector, value)
                if args.command.endswith("-plan"):
                    result = cleanup.specialized_plan(device, directory, kind, values, args.keep_function, trial_id)
                else:
                    result = cleanup.apply_specialized(device, directory, kind, values, args.confirm,
                                                       args.keep_function, trial_id)
            elif args.command == "archive-receipt":
                result = cleanup.archive_receipt(device, directory, args.receipt)
            elif args.command == "rollback-check":
                result = trial.check_restore(device, directory, args.receipt, args.check_function, group=args.group,
                                             profile_checks=profile_checks)
            elif args.command == "trial-recheck":
                result = trial.recheck(device, directory, trial.load_record(args.before),
                                       trial.load_record(args.restored), args.check_function,
                                       profile_checks=profile_checks)
            elif args.command == "trial-record":
                baseline = trial.baseline_for(device, args.baseline) if args.baseline else None
                result = trial.capture(device, directory, args.phase, args.task, args.output, args.samples_ms,
                                       mode=args.mode, checks=args.check_function, ad_events=args.ad_events,
                                       baseline=baseline, scenario=args.scenario, confirm_reboot=args.confirm_reboot,
                                       work_ms=args.work_ms, switch_ms=args.switch_ms,
                                       reload_ms=args.reload_ms, reload_work_ms=args.reload_work_ms,
                                       keep_packages=args.keep_package,
                                       group_receipt=args.group, resources=args.resources, system=args.system,
                                       observe_seconds=args.observe_seconds, watch_package=args.watch_package,
                                       min_gain_ms=args.min_gain_ms, timing_error_ms=args.timing_error_ms,
                                       min_gain_percent=args.min_gain_percent,
                                       conditions=args.conditions, same_conditions=args.same_conditions)
            else:
                result = cleanup.rollback(device, directory, args.receipt, args.confirm_uncertain)
            if device.user != "0":
                result["user"] = device.user
        else:
            notes = set()

            def scan_devices():
                notes.clear()
                return discover(adb, notes)

            wait = getattr(args, "wait", 8)
            found = poll(scan_devices, wait, stop_on_result=False)
            result = {"devices": publish_choices(directory, found), "notes": sorted(notes)}
        _show(result, args)
    except (CheckupError, TransportError, EOFError, OSError, sqlite3.Error) as error:
        parser.exit(1, f"Androbolic: {error}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Androbolic: cancelled.\n")


if __name__ == "__main__":
    main()
