"""Local ADB lookup and transport-bound diagnostic reads."""

import os
import platform
import re
import shlex
import shutil
import socket
import subprocess
import time
from contextlib import ExitStack
from functools import lru_cache
from pathlib import Path


ADB_SERIAL = r"(?:[a-zA-Z0-9][a-zA-Z0-9_.:\-\[\]]*|\[[0-9A-Fa-f:.]+\]:[0-9]+)"
TRANSPORT_ID = r"[1-9][0-9]{0,15}"
ADB_TIMEOUT = 15
ADB_IPV4 = ("127.0.0.1", 5037)
ADB_IPV6 = ("::1", 5037)
MAX_SHELL_OUTPUT = 8 * 1024 * 1024
EXIT_MARKER = "__androbolic_status__"


class CheckupError(Exception):
    """An expected connection, input or output problem."""


class TransportError(OSError):
    """The selected ADB transport could not be kept bound."""


def cache_dir():
    if platform.system() == "Windows":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Androbolic"
    if platform.system() == "Darwin":
        return Path.home() / "Library" / "Caches" / "Androbolic"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "androbolic"


def adb_candidates(cache, system, *, native_only=False):
    executable = "adb.exe" if system == "Windows" else "adb"
    sdk_roots = [Path(os.environ[key]) for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT")
                 if os.environ.get(key)]
    sdk_roots.append(Path.home() / ".local")
    if system == "Windows" and os.environ.get("LOCALAPPDATA"):
        sdk_roots.append(Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk")
    elif system == "Darwin":
        sdk_roots.append(Path.home() / "Library" / "Android" / "sdk")
    elif system == "Linux":
        sdk_roots.append(Path.home() / "Android" / "Sdk")
    path_command = shutil.which(executable)
    if path_command:
        yield Path(path_command)

    folders = [cache / "platform-tools", *sorted(cache.glob("platform-tools-*"))]
    folders.extend(root / "platform-tools" for root in sdk_roots)
    for folder in folders:
        candidate = folder / executable
        if candidate.is_file():
            yield candidate

    if system == "Windows" and not native_only:
        wrapper = shutil.which("adb")
        if wrapper and wrapper != path_command:
            yield Path(wrapper)


@lru_cache(maxsize=32)
def adb_supported(executable):
    try:
        version = run_adb("version", executable=executable)
    except CheckupError:
        return False
    revision = re.search(r"^Version (?:[0-9]+:)?([0-9]+)\.([0-9]+)\.([0-9]+)\b", version, re.M)
    return bool(revision and tuple(map(int, revision.groups())) >= (30, 0, 2))


def find_adb(cache, system, *, supported_only=False):
    from .open_adb import cached

    managed = cached(cache, system)
    if managed is not None:
        return managed
    first = None
    for candidate in adb_candidates(cache, system, native_only=supported_only):
        if first is None:
            first = candidate
        if adb_supported(candidate):
            return candidate
    # Keep older installations usable for standalone commands that do not need transport IDs.
    return None if supported_only else first


def time_left(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("ADB read timed out.")
    return remaining


def receive(sock, size, deadline):
    sock.settimeout(time_left(deadline))
    return sock.recv(size)


def receive_exact(sock, size, deadline):
    data = bytearray()
    while len(data) < size:
        chunk = receive(sock, size - len(data), deadline)
        if not chunk:
            raise TransportError("The ADB connection closed during inspection.")
        data.extend(chunk)
    return data


def service_payload(service):
    payload = service.encode("utf-8")
    if len(payload) > 4096:
        raise CheckupError("The ADB service request is too large.")
    return payload


def shell_service(args):
    # exec: supports legacy devices and returns a raw stream without an exit code.
    return f"exec:{shlex.join(args)} 2>/dev/null; printf '\\n{EXIT_MARKER}%s\\n' \"$?\""


def request(sock, service, deadline):
    payload = service_payload(service)
    sock.sendall(f"{len(payload):04x}".encode("ascii") + payload)
    return receive_exact(sock, 4, deadline) == b"OKAY"


def connect_local(deadline):
    try:
        return socket.create_connection(ADB_IPV4, time_left(deadline)), ADB_IPV4
    except OSError:
        if os.name == "nt":
            raise
        return socket.create_connection(ADB_IPV6, time_left(deadline)), ADB_IPV6


def check_serial(endpoint, transport_id, expected, deadline):
    # A serial-based ADB lookup can also match a device path, qualifier or network alias.
    with socket.create_connection(endpoint, time_left(deadline)) as query:
        if not request(query, f"host-transport-id:{transport_id}:get-serialno", deadline):
            raise TransportError("The selected ADB transport changed during inspection.")
        try:
            length = int(receive_exact(query, 4, deadline), 16)
        except ValueError as error:
            raise TransportError("ADB returned an invalid device identity response.") from error
        if not 1 <= length <= 4096 or receive_exact(query, length, deadline) != expected.encode("ascii"):
            raise TransportError("The selected ADB transport changed during inspection.")


def _legacy_read(args):
    # No PTY retries for mutations, scripts, arbitrary paths or binary streams.
    return (args in (("uname", "-r"), ("df", "-k", "/data"), ("df", "/data"),
                     ("pm", "list", "packages"), ("ps",), ("dumpsys", "battery"),
                     ("dumpsys", "window", "-a", "windows"))
            or len(args) == 2 and (
                args[0] == "getprop" and re.fullmatch(r"[a-z0-9._-]+", args[1])
                or args[0] == "cat" and re.fullmatch(r"/(?:proc|sys)/[a-zA-Z0-9_/-]+", args[1]))
            or args[:3] == ("settings", "get", "global") and len(args) == 4
            and args[3] in ("window_animation_scale", "transition_animation_scale", "animator_duration_scale"))


def pinned_shell(serial, transport_id, args):
    return _pinned_request(serial, transport_id, args, time.monotonic() + ADB_TIMEOUT)


def _pinned_request(serial, transport_id, args, deadline, *, legacy=False):
    if not re.fullmatch(ADB_SERIAL, serial) or not re.fullmatch(TRANSPORT_ID, transport_id):
        raise CheckupError("Invalid ADB transport selection.")
    try:
        sock, endpoint = connect_local(deadline)
        with ExitStack() as stack:
            stack.enter_context(sock)
            if request(sock, f"host:tport:serial:{serial}", deadline):
                actual_id = int.from_bytes(receive_exact(sock, 8, deadline), "little")
                if actual_id != int(transport_id):
                    raise TransportError("The selected ADB transport changed during inspection.")
            else:
                # Duplicate USB serials cannot be addressed by name. Pin a fresh
                # socket by transport ID and require the same reverse check.
                sock = stack.enter_context(socket.create_connection(endpoint, time_left(deadline)))
                if not request(sock, f"host:transport-id:{transport_id}", deadline):
                    raise TransportError("The selected ADB device is unavailable or ambiguous.")
            check_serial(endpoint, transport_id, serial, deadline)

            if legacy or _legacy_read(args):
                # Lollipop can accept exec: while lacking printf. Emit a complete
                # marker in the first request, without replaying partial reads.
                protocol = "shell" if legacy else "exec"
                service = f"{protocol}:{shlex.join(args)} 2>/dev/null; rc=$?; echo; echo {EXIT_MARKER}$rc"
            else:
                service = shell_service(args)
            if not request(sock, service, deadline):
                if not legacy and _legacy_read(args):
                    return _pinned_request(serial, transport_id, args, deadline, legacy=True)
                raise CheckupError("ADB could not run the diagnostic read.")
            data = bytearray()
            while chunk := receive(sock, 65536, deadline):
                data.extend(chunk)
                if len(data) > MAX_SHELL_OUTPUT:
                    raise CheckupError("ADB diagnostic output exceeded the supported size.")
    except TransportError:
        raise
    except OSError as error:
        raise TransportError("Lost the selected ADB connection during inspection.") from error
    if legacy:
        data = re.sub(rb"\r+\n", b"\n", data)
    elif not data and _legacy_read(args):
        return _pinned_request(serial, transport_id, args, deadline, legacy=True)
    marker = re.search(rb"\n" + EXIT_MARKER.encode() + rb"([0-9]{1,3})\n\Z", data)
    if marker is None:
        raise TransportError("The selected ADB connection closed before the diagnostic read finished.")
    if marker[1] != b"0":
        raise CheckupError("ADB could not run the diagnostic read.")
    return data[:marker.start()].decode("utf-8", errors="replace")


def run_adb(*args, executable=None, input_text=None, transport_id=None, legacy_pty=False,
            transport_timeout=ADB_TIMEOUT):
    if transport_id is not None:
        if len(args) < 4 or args[0] != "-s" or args[2] != "shell" or input_text is not None:
            raise CheckupError("ADB transport binding requires a serial-scoped shell command.")
        if legacy_pty or transport_timeout != ADB_TIMEOUT:
            return _pinned_request(args[1], transport_id, args[3:], time.monotonic() + transport_timeout,
                                   legacy=legacy_pty)
        return pinned_shell(args[1], transport_id, args[3:])

    if executable is None:
        executable = find_adb(cache_dir(), platform.system())
    if executable is None:
        raise CheckupError("Install Android Platform-Tools or run start.py discover to prepare ADB.")
    local_env = os.environ.copy()
    for key in ("ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT"):
        local_env.pop(key, None)
    try:
        completed = subprocess.run(
            [executable, *args], capture_output=True, check=True, text=True,
            encoding="utf-8", errors="replace", timeout=ADB_TIMEOUT, env=local_env, input=input_text,
        )
    except FileNotFoundError as error:
        raise CheckupError("Install Android Platform-Tools or run start.py discover to prepare ADB.") from error
    except (subprocess.SubprocessError, OSError) as error:
        raise CheckupError("ADB could not read from the selected connection.") from error
    return completed.stdout
