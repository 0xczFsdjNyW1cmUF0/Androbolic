"""Verify a private local copy of one user-selected Downloads file."""

import base64
import binascii
import hashlib
import os
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from .adb_tools import CheckupError
from .storage_inventory import supported_name


DOWNLOADS = "/storage/emulated/0/Download"
MIB = 1024 * 1024
MAX_BACKUP_BYTES = 256 * MIB
OPEN_FILE = (
    '[ "$(am get-current-user)" = 0 ] && cd -P /storage/emulated/0/Download && '
    '[ "$(pwd -P)" = /storage/emulated/0/Download ] || exit 1\n'
    'file="./${1##*/}"\n'
    '[ -f "$file" ] && [ ! -L "$file" ] || exit 1\n'
    'exec 3<"$file"\n'
    # Android mksh may close fd 3 for external commands. The builtin test
    # can compare the open inode, regardless of its mount alias.
    '[ -f /proc/self/fd/3 ] && [ "$file" -ef /proc/self/fd/3 ] && [ ! -L "$file" ] || exit 1\n'
)
FILE_STAMP = OPEN_FILE + (
    # Older stat implementations cannot dereference /proc/self/fd.
    # Retain the shell's same-inode and no-symlink checks on both sides.
    'metadata() { stat -Lc "%i %Y %s" /proc/self/fd/0 <&3 2>/dev/null || '
    'stat -c "%i %Y %s" "$file"; }\n'
    'stamp="$(metadata)" || exit 1\n'
    'set -- "$@" $stamp\n'
    '[ "$#" = 4 ] && [ "$4" -le 268435456 ] || exit 1\n'
    'if command -v sha256sum >/dev/null; then digest="$(sha256sum <&3)" || exit 1; else digest=local; fi\n'
    '[ "$(metadata)" = "$stamp" ] && '
    '[ "$(stat -c "%i %Y %s" "$file")" = "$stamp" ] && '
    '[ "$file" -ef /proc/self/fd/3 ] && [ ! -L "$file" ] || exit 1\n'
    'printf "%s %s\\n" "$stamp" "${digest%% *}"'
)
READ_BLOCK = OPEN_FILE + (
    'if command -v base64 >/dev/null; then dd bs=1048576 skip="$2" count=1 <&3 2>/dev/null | base64; '
    'else printf "hex:"; dd bs=1048576 skip="$2" count=1 <&3 2>/dev/null | od -An -v -tx1; fi'
)


def source_file(name):
    if not supported_name(name):
        raise CheckupError("Choose one visible file name from the Downloads inventory.")
    return f"{DOWNLOADS}/{name}"


def _metadata(shell, source):
    data = shell("sh", "-c", FILE_STAMP, "androbolic-storage-stamp", source)
    m = re.fullmatch(r"([0-9]{1,20}) (-?[0-9]{1,20}) ([0-9]{1,12}) ([a-f0-9]{64}|local)", data.strip())
    if m is None or int(m[3]) > MAX_BACKUP_BYTES:
        raise CheckupError("Could not verify a regular Downloads file within the 256 MiB backup limit.")
    return int(m[1]), int(m[2]), int(m[3]), m[4]


def _blocks(shell, source, size):
    for offset in range(0, size, MIB):
        reply = shell("sh", "-c", READ_BLOCK, "androbolic-storage-read", source, str(offset // MIB))
        try:
            block = (bytes.fromhex(reply[4:]) if reply.startswith("hex:") else
                     base64.b64decode("".join(reply.split()), validate=True))
        except (ValueError, binascii.Error) as error:
            raise CheckupError("Android returned an invalid file block.") from error
        if len(block) != min(size - offset, MIB):
            raise CheckupError("Android returned an incomplete file block.")
        yield block


def file_stamp(shell, source):
    snapshot = _metadata(shell, source)
    if snapshot[3] != "local":
        return snapshot
    # Some Nougat images lack sha256sum. Independently hash the source
    # before and after the actual transfer, checking the same file each time.
    digest = hashlib.sha256()
    for block in _blocks(shell, source, snapshot[2]):
        digest.update(block)
    if _metadata(shell, source) != snapshot:
        raise CheckupError("The Android file changed during verification.")
    return (*snapshot[:3], digest.hexdigest())


def stream_file(shell, source, output, size):
    with output.open("r+b") as dest:
        for block in _blocks(shell, source, size):
            dest.write(block)


def backup(shell, name, output):
    """Publish the complete verified file without replacing an existing path."""
    source = source_file(name)
    snapshot = file_stamp(shell, source)
    _, _, size, expected_hash = snapshot
    if os.path.lexists(output):
        raise FileExistsError("Choose a new backup destination.")
    if shutil.disk_usage(output.parent).free < size:
        raise CheckupError("Not enough free space for this local copy.")
    with TemporaryDirectory(prefix=".androbolic-", dir=output.parent) as directory:
        staging = Path(directory) / "data"
        with os.fdopen(os.open(staging, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"):
            pass
        stream_file(shell, source, staging, size)
        if file_stamp(shell, source) != snapshot:
            raise CheckupError("The Android file changed during backup.")
        digest = hashlib.sha256()
        with staging.open("r+b") as copied:
            initial = os.fstat(copied.fileno())
            for block in iter(lambda: copied.read(MIB), b""):
                digest.update(block)
            os.fsync(copied.fileno())
            verified = os.fstat(copied.fileno())
        if (initial.st_mtime_ns != verified.st_mtime_ns or initial.st_size != verified.st_size
                or verified.st_size != size or digest.hexdigest() != expected_hash
                or not os.path.samestat(verified, staging.lstat())):
            raise CheckupError("The Android file changed or the local copy did not match.")
        if os.name == "nt":
            # Windows rename fails when the destination exists.
            staging.rename(output)
        else:
            os.link(staging, output)
        with output.open("rb") as final:
            if not os.path.samestat(verified, os.fstat(final.fileno())):
                raise CheckupError("The published backup was replaced.")
            final_digest = hashlib.sha256()
            for block in iter(lambda: final.read(MIB), b""):
                final_digest.update(block)
        published = output.lstat()
        if (final_digest.hexdigest() != expected_hash or not os.path.samestat(verified, published)
                or published.st_size != size
                or published.st_mtime_ns != verified.st_mtime_ns):
            raise CheckupError("The published file changed. Verify the destination before using it.")
    return {"status": "verified_copy", "bytes": size, "sha256": expected_hash,
            "reclaimed_bytes": 0, "device_writes": False}
