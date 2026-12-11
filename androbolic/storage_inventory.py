"""Read file sizes from the top level of the primary Android user's Downloads."""

import re
import stat

from .adb_tools import CheckupError, TransportError


MIB = 1024 * 1024
MAX_SIZE = 2**63 - 1
MAX_MINIMUM_MIB = MAX_SIZE // MIB
MAX_LIMIT = 100
MAX_ENTRIES = 512
MAX_OUTPUT = MAX_ENTRIES * 300 + 100
HEADER = "ANDROBOLIC-DOWNLOADS-1"

# Use relative operands after checking the physical directory. Toybox stat without
# -L reads the entry itself even if a symlink replaces a file during the scan.
# NULs frame the metadata and exact basename independently of shell metacharacters.
_SCAN = rf"""
printf '%s\000' '{HEADER}'
directory=/storage/emulated/0/Download
if [ -L "$directory" ] || ! cd -P "$directory" || [ "$(pwd -P)" != "$directory" ] ||
   [ ! -r . ] || [ ! -x . ] || ! toybox stat -c '%s %f' . >/dev/null; then
    printf 'UNAVAILABLE\000'
    exit 0
fi

entries=0
records=0
for entry in ./* ./.[!.]* ./..?*; do
    if [ ! -e "$entry" ] && [ ! -L "$entry" ]; then
        case "$entry" in
            './*'|'./.[!.]*'|'./..?*') continue ;;
        esac
        printf 'ENTRY_ERROR\000'
        exit 0
    fi
    entries=$((entries + 1))
    if [ "$entries" -gt {MAX_ENTRIES} ]; then
        printf 'ENTRY_LIMIT\000'
        exit 0
    fi
    [ ! -L "$entry" ] && [ -f "$entry" ] || continue
    if ! metadata=$(toybox stat -c '%s %f' "$entry"); then
        printf 'ENTRY_ERROR\000'
        exit 0
    fi
    printf '%s\000%s\000' "$metadata" "${{entry#./}}"
    records=$((records + 1))
done
printf 'END:%s\000' "$records"
"""


def _failure(status, reason):
    return {"status": status, "reason": reason, "files": [], "matching_count": None, "omitted_filename_count": None}


def supported_name(name):
    """Return whether the inventory and backup support this visible basename."""
    return (
        isinstance(name, str)
        and bool(name)
        and name.isprintable()
        and not name.startswith(".")
        and "/" not in name
        and "\\" not in name
        and "\ufffd" not in name
        and len(name.encode("utf-8")) <= 255
    )


def _inventory(output, minimum_bytes, limit):
    invalid = "The Downloads scan returned malformed or incomplete data."
    if not isinstance(output, str) or len(output) > MAX_OUTPUT:
        return _failure("incomplete", invalid)

    fields = output.split("\0")
    if len(fields) < 3 or fields[0] != HEADER or fields[-1]:
        return _failure("incomplete", invalid)
    records = fields[1:-2]
    footer = fields[-2]
    if footer == "UNAVAILABLE" and not records:
        return _failure("unavailable", "Primary Downloads or Toybox stat is unavailable.")
    if footer == "ENTRY_LIMIT":
        return _failure("incomplete", f"The Downloads scan exceeded {MAX_ENTRIES} directory entries.")
    if footer == "ENTRY_ERROR":
        return _failure("incomplete", "An entry could not be inspected during the Downloads scan.")
    if len(records) % 2 or len(records) > 2 * MAX_ENTRIES or footer != f"END:{len(records) // 2}":
        return _failure("incomplete", invalid)

    files = []
    names = set()
    omitted = 0
    for metadata, name in zip(records[::2], records[1::2]):
        match = re.fullmatch(r"(0|[1-9][0-9]{0,18}) ([a-fA-F0-9]{4})", metadata)
        if not match or name in ("", ".", "..") or "/" in name:
            return _failure("incomplete", invalid)
        size = int(match[1])
        if size > MAX_SIZE:
            return _failure("incomplete", invalid)
        mode = int(match[2], 16)
        if not supported_name(name):
            omitted += int(stat.S_ISREG(mode) and size >= minimum_bytes)
            continue
        if name in names:
            return _failure("incomplete", invalid)
        names.add(name)
        if stat.S_ISREG(mode) and size >= minimum_bytes:
            files.append({"name": name, "size_bytes": size})

    files.sort(key=lambda file: (-file["size_bytes"], file["name"]))
    return {"status": "ok", "files": files[:limit], "matching_count": len(files) + omitted,
            "omitted_filename_count": omitted}


def scan(shell, minimum_mib=1, limit=20):
    """List supported basenames and sizes locally using a transport-pinned shell.

    The match count includes files omitted because their names were unsafe to display.
    A failed or truncated scan returns no rows and has no match count.
    """
    if type(minimum_mib) is not int or not 1 <= minimum_mib <= MAX_MINIMUM_MIB:
        raise ValueError(f"minimum_mib must be an integer from 1 to {MAX_MINIMUM_MIB}.")
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be an integer from 1 to {MAX_LIMIT}.")
    try:
        output = shell("sh", "-c", _SCAN)
    except TransportError:
        raise
    except CheckupError:
        return _failure("unavailable", "The Downloads diagnostic read could not run.")
    return _inventory(output, minimum_mib * MIB, limit)
