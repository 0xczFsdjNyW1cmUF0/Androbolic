"""Build and install the repository's quarantine helper on a pinned Android transport."""

import base64
import hashlib
import os
import platform
import re
import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .adb_tools import CheckupError, TransportError
from .android_quarantine import HELPER_PATH, run_helper


_ABIS = {
    "arm64-v8a": ("aarch64-linux-android", 2, 183),
    "armeabi-v7a": ("armv7a-linux-androideabi", 1, 40),
    "x86_64": ("x86_64-linux-android", 2, 62),
    "x86": ("i686-linux-android", 1, 3),
}
_HOSTS = {"Windows": "windows-x86_64", "Darwin": "darwin-x86_64", "Linux": "linux-x86_64"}
_SOURCE = Path(__file__).resolve().parents[1] / "native" / "android_quarantine.c"
_MIN_API = 26
_MAX_BINARY = 256 * 1024
# Allow space for base64 expansion, the installer script and ADB framing.
_CHUNK = 1024
_OK = "AQ1 PROVISION OK"
_MISSING = "AQ1 HELPER MISSING"
_PROBE_OK = "AQ1 READY"

_INSTALL = (
    'reject() { printf "AQ1 PROVISION FAILED"; exit 0; }\n'
    '[ "$(getprop ro.serialno)" = "$1" ] && '
    '[ "$(settings --user 0 get secure android_id)" = "$2" ] && '
    '[ "$(getprop ro.build.fingerprint)" = "$3" ] && '
    '[ "$(am get-current-user)" = 0 ] || reject\n'
    '[ -d /data/local/tmp ] && [ ! -L /data/local/tmp ] || reject\n'
    'stage=/data/local/tmp/.androbolic-quarantine-"$5"\n'
    f'candidate="$stage/{Path(HELPER_PATH).name}-$6"\n'
    'umask 077\n'
    'if [ "$4" = begin ]; then\n'
    '    mkdir "$stage" || reject\n'
    '    (set -C; : > "$candidate") || reject\n'
    'else\n'
    '    [ -d "$stage" ] && [ ! -L "$stage" ] || reject\n'
    '    case "$4" in\n'
    '      append)\n'
    '        [ -f "$candidate" ] && [ ! -L "$candidate" ] && '
    'printf "%s" "$7" | base64 -d >> "$candidate" || reject ;;\n'
    '      publish)\n'
    '        [ -f "$candidate" ] && [ ! -L "$candidate" ] || reject\n'
    '        exec 3<"$candidate"\n'
    '        [ "$candidate" -ef /proc/self/fd/3 ] && [ ! -L "$candidate" ] || reject\n'
    '        hash="$(sha256sum <&3)" || reject\n'
    '        [ "${hash%% *}" = "$6" ] && chmod 0500 /proc/self/fd/0 <&3 || reject\n'
    '        [ "$(/proc/self/fd/0 publish "$5" "$6" <&3)" = "AQ1 PUBLISHED" ] || reject ;;\n'
    '      discard)\n'
    '        rm -f "$candidate" && rmdir "$stage" || reject ;;\n'
    '      *) reject ;;\n'
    '    esac\n'
    'fi\n'
    'printf "AQ1 PROVISION OK"'
)


def _sdk_installations(host):
    configured = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    default = {
        "Windows": Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Android" / "Sdk",
        "Darwin": Path.home() / "Library" / "Android" / "sdk",
        "Linux": Path.home() / "Android" / "Sdk",
    }
    sdk = Path(configured).expanduser() if configured else default[host]
    root = sdk / "ndk"
    if root.is_dir():
        versions = [path for path in root.iterdir() if re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", path.name)]
        yield from sorted(versions, key=lambda path: tuple(int(part) for part in path.name.split(".")), reverse=True)


def _compiler(ndk):
    host = platform.system()
    if host not in _HOSTS:
        raise CheckupError("There is no Android NDK toolchain mapping for this host.")
    configured = ndk or os.environ.get("ANDROID_NDK_HOME") or os.environ.get("ANDROID_NDK_ROOT")
    roots = (Path(configured).expanduser(),) if configured else _sdk_installations(host)
    binary = "clang.exe" if host == "Windows" else "clang"
    for root in roots:
        path = root / "toolchains" / "llvm" / "prebuilt" / _HOSTS[host] / "bin" / binary
        if path.is_file():
            return path.absolute()
    raise CheckupError("Install a trusted Android NDK locally or specify its directory.")


def _abi(device):
    if not _MIN_API <= device.api <= 36:
        raise CheckupError("Automatic quarantine helper setup supports Android API 26–36.")
    reported = device.shell("getprop", "ro.product.cpu.abilist")
    if not reported:
        reported = device.shell("getprop", "ro.product.cpu.abi")
    if not re.fullmatch(r"[a-z0-9_-]+(?:,[a-z0-9_-]+)*", reported) or len(reported) > 160:
        raise CheckupError("Could not verify the selected Android device ABI.")
    for abi in reported.split(","):
        if abi in _ABIS:
            return _ABIS[abi]
    raise CheckupError("The Android device reports no supported quarantine helper ABI.")


def _build(compiler, abi):
    target, elf_class, machine = abi
    with TemporaryDirectory(prefix="androbolic-native-") as directory:
        output = Path(directory) / "androbolic-quarantine"
        try:
            env = dict(os.environ, SOURCE_DATE_EPOCH="0")
            subprocess.run(
                [str(compiler), f"--target={target}{_MIN_API}", "-std=c11", "-O2",
                 "-Wall", "-Wextra", "-Werror", "-fPIE", "-pie", "-Wl,--build-id=none",
                 "-Wl,-z,max-page-size=16384", "-s", _SOURCE.name, "-o", str(output)],
                cwd=_SOURCE.parent, env=env, check=True, capture_output=True, timeout=90,
            )
            with output.open("rb") as binary:
                payload = binary.read(_MAX_BINARY + 1)
        except (OSError, subprocess.SubprocessError) as error:
            raise CheckupError("Could not build the quarantine helper with the selected local Android NDK.") from error
    if (not 64 <= len(payload) <= _MAX_BINARY
            or payload[:7] != b"\x7fELF" + bytes((elf_class, 1, 1))
            or struct.unpack_from("<HHI", payload, 16) != (3, machine, 1)):
        raise CheckupError("The built quarantine helper is not the expected Android ELF executable.")
    return payload


def _install(device, payload, checksum):
    session = uuid4().hex

    def stage(operation, *args):
        response = device.shell("sh", "-c", _INSTALL, "androbolic-install-quarantine",
                                *device.identity, operation, session, checksum, *args)
        if response != _OK:
            raise CheckupError(f"Could not prepare the verified Android quarantine helper ({operation}).")

    probe = run_helper(device, checksum, "version", provisioned=True)
    if probe == _PROBE_OK:
        return
    if probe != _MISSING:
        raise CheckupError("An existing quarantine helper could not be verified and was left in place.")
    stage("begin")
    try:
        for offset in range(0, len(payload), _CHUNK):
            part = base64.b64encode(payload[offset:offset + _CHUNK]).decode("ascii")
            stage("append", part)
        try:
            stage("publish")
        except CheckupError:
            if run_helper(device, checksum, "version", provisioned=True) != _PROBE_OK:
                raise
    finally:
        try:
            stage("discard")
        except (CheckupError, TransportError):
            # A disconnected transport cannot clean its uniquely named staging directory.
            pass
    if run_helper(device, checksum, "version", provisioned=True) != _PROBE_OK:
        raise CheckupError("The quarantine helper was transferred but its execution could not be verified.")


def ensure_helper(device, ndk=None, *, install=True, expected_checksum=None):
    """Return a trusted helper digest, optionally preparing the matching executable on Android."""
    abi = _abi(device)
    payload = _build(_compiler(ndk), abi)
    checksum = hashlib.sha256(payload).hexdigest()
    if expected_checksum is not None and checksum != expected_checksum:
        raise CheckupError("The rebuilt helper does not match the saved quarantine receipt.")
    if install:
        _install(device, payload, checksum)
        response = run_helper(device, checksum, "prepare", provisioned=True)
        if response != "AQ1 PREPARED":
            reason = {"AQ1 ERROR UNSAFE": "path check", "AQ1 ERROR UNAVAILABLE": "directory creation",
                      "AQ1 ERROR UNSUPPORTED": "different mounts"}.get(response, "helper check")
            raise CheckupError(f"The installed helper could not verify Downloads and prepare quarantine storage ({reason}).")
    return checksum
