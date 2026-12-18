"""Reversible writes to one existing kernel resource on compatible lab devices."""

import re

from .adb_tools import CheckupError, service_payload, shell_service


SCHEDULERS = ("none", "mq-deadline", "bfq")
_DISK = re.compile(r"(?:mmcblk[0-9]{1,2}|sd[a-z]{1,2}|vd[a-z]{1,2}|nvme[0-9]{1,2}n[0-9]{1,2})")
_COMPONENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._:+-]{0,127}")
_TOKEN = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
_RELEASE = re.compile(r"[0-9]{1,5}\.[0-9]{1,5}[A-Za-z0-9._+~-]{0,116}")
_BOOT = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_DEVICE_NUMBER = re.compile(r"[1-9][0-9]{0,5}:(?:0|[1-9][0-9]{0,6})")
_SWAPPINESS_PATH = "/proc/sys/vm/swappiness"
_REJECTED = "androbolic_resource_precondition_failed"
_COMPLETED = "androbolic_resource_write_complete"
_PINNED = ("kernel_release", "boot_id", "resource", "device_number", "available")


class PreconditionChanged(CheckupError):
    """The write was rejected before opening the kernel attribute."""


_MOUNTS = r"""
LC_ALL=C
export LC_ALL

flat_mount() {
    awk -v root="$1" -v type="$2" -v attr="$3" -v alias="$4" '
      function covers(parent, path) { return path == parent || index(path, parent "/") == 1 }
      $5 == root {
          roots++
          if ($4 != "/") { bad = 1 }
          for (i = 7; i <= NF && $i != "-"; i++) {}
          if ($(i + 1) != type) { bad = 1 }
      }
      $5 != root && $5 != "/" && (covers($5, attr) || covers($5, alias)) { bad = 1 }
      END { exit !(roots == 1 && !bad) }
    ' /proc/self/mountinfo
}
"""
_BLOCKS = r"""
unused_block() {
    [ ! -L "$1/dev" ] && [ -d "$1/holders" ] && [ ! -L "$1/holders" ] || return 1
    for holder in "$1/holders/"*; do
        [ ! -e "$holder" ] && [ ! -L "$holder" ] || return 1
    done
    block_number="$(cat "$1/dev")" || return 1
    match_unused="$(awk -v dev="$block_number" '
        BEGIN { if (dev !~ /^[0-9]+:[0-9]+$/) { bad = 1 } }
        $3 == dev { bad = 1 }
        END { if (!bad && NR) { print "unused" } }
    ' /proc/self/mountinfo)" || return 1
    [ "$match_unused" = unused ] || return 1
    # A running swap partition can hold a direct reference without a mount.
    swap_sources="$(awk 'NR > 1 && $2 == "partition" { print $1 }' /proc/swaps)" || return 1
    if [ -n "$swap_sources" ]; then
        major=${block_number%:*}
        minor=${block_number#*:}
        for swap in $swap_sources; do
            [ -b "$swap" ] || return 1
            swap_number="$(stat -L -c %t:%T "$swap")" || return 1
            [ "$swap_number" != "$(printf '%x:%x' "$major" "$minor")" ] || return 1
        done
    fi
}
"""
_RESOURCE = r"""
read_resource() {
    release="$(uname -r)" || return 1
    [ ! -L /proc/sys/kernel/random/boot_id ] &&
        [ "$(stat -f -c %t /proc/sys/kernel/random/boot_id)" = 9fa0 ] || return 1
    boot="$(cat /proc/sys/kernel/random/boot_id)" || return 1
    number=
"""
_VM = r"""
        [ "$1" = swappiness ] || return 1
        [ "$2" = vm ] && cd -P /proc/sys/vm && [ "$(pwd -P)" = /proc/sys/vm ] || return 1
        resource=/proc/sys/vm/swappiness
        attr=swappiness
        magic=9fa0
        flat_mount /proc proc "$resource" "" || return 1
"""
_QUEUE = r"""
        [ "$1" = io-scheduler ] || return 1
        case "$2" in ''|*[!a-z0-9]*) return 1;; esac
        entry="/sys/block/$2"
        cd -P "$entry" || return 1
        resource="$(pwd -P)" || return 1
        case "$resource" in
            /sys/devices/virtual/*) return 1;;
            /sys/devices/*/"$2") ;;
            *) return 1;;
        esac
        [ "$(stat -f -c %t .)" = 62656572 ] && [ ! -e partition ] && [ ! -L partition ] || return 1
        flat_mount /sys sysfs "$resource/queue/scheduler" "$entry" || return 1
        unused_block "$resource" || return 1
        number="$block_number"
        for partition in "$resource/"*/partition; do
            if [ -e "$partition" ] || [ -L "$partition" ]; then
                [ ! -L "$partition" ] && [ ! -L "${partition%/partition}" ] || return 1
                unused_block "${partition%/partition}" || return 1
            fi
        done
        [ ! -L queue ] && cd -P queue && [ "$(pwd -P)" = "$resource/queue" ] || return 1
        attr=scheduler
        magic=62656572
"""
_VALUE = r"""
    [ -f "$attr" ] && [ ! -L "$attr" ] && [ "$(stat -f -c %t "$attr")" = "$magic" ] || return 1
    if [ "$3" = writable ]; then
        [ -w "$attr" ] || return 1
    fi
    value="$(cat "$attr")" || return 1
    if [ "$1" = io-scheduler ]; then
        set -f
        set -- $value
        value="$*"
        set +f
    fi
    return 0
}
"""
_READ = r"""
read_resource "$1" "$2" "$3" || exit 1
printf '%s\000' "$release" "$boot" "$resource" "$number" "$value"
"""
_WRITE = rf"""
reject() {{ printf '%s' '{_REJECTED}'; exit 0; }}
[ "$(getprop ro.serialno)" = "$1" ] &&
[ "$(settings --user 0 get secure android_id)" = "$2" ] &&
[ "$(getprop ro.build.fingerprint)" = "$3" ] &&
[ "$(am get-current-user)" = 0 ] || reject
read_resource "$4" "$5" writable || reject
[ "$release" = "$6" ] && [ "$boot" = "$7" ] && [ "$resource" = "$8" ] &&
[ "$number" = "$9" ] && [ "$value" = "${{10}}" ] || reject
printf '%s\n' "${{11}}" > "$attr" || exit 1
printf '%s' '{_COMPLETED}'
"""


def _script(action, command):
    # The exec: service has a 4096-byte budget including quoting and device data.
    # Compose only the selected guard. Keep newlines in the shell and awk programs.
    queue = action == "io-scheduler"
    script = (_MOUNTS + (_BLOCKS if queue else "") + _RESOURCE
              + (_QUEUE if queue else _VM) + _VALUE + command)
    return "\n".join(line.strip() for line in script.splitlines()
                     if line.strip() and not line.lstrip().startswith("#"))


def _validate_target(action, selector, target):
    if action == "swappiness" and selector == "vm" and type(target) is int and 0 <= target <= 100:
        return
    if (action == "io-scheduler" and isinstance(selector, str) and _DISK.fullmatch(selector)
            and target in SCHEDULERS):
        return
    raise CheckupError("Choose swappiness 0–100 or one supported scheduler on a whole lab block device.")


def _read(device, action, selector, *, writable=False):
    raw = device.shell("sh", "-c", _script(action, _READ), "androbolic-resource-read", action, selector,
                       "writable" if writable else "read-only")
    fields = raw.split("\0") if isinstance(raw, str) and len(raw) <= 8192 else []
    if len(fields) != 6 or fields[-1]:
        raise CheckupError("The kernel resource did not return a complete record.")
    release, boot, resource, number, value = fields[:-1]
    if not _RELEASE.fullmatch(release) or not _BOOT.fullmatch(boot):
        raise CheckupError("Kernel release or boot identity could not be verified.")
    if action == "swappiness":
        if resource != _SWAPPINESS_PATH or number or not re.fullmatch(r"0|[1-9][0-9]?|100", value):
            raise CheckupError("The current swappiness is outside the trial range 0–100.")
        current, available = int(value), []
    else:
        segments = resource.split("/")
        if (segments[:3] != ["", "sys", "devices"] or len(segments) < 5
                or segments[3] == "virtual" or segments[-1] != selector
                or not all(_COMPONENT.fullmatch(item) for item in segments[3:])
                or not _DEVICE_NUMBER.fullmatch(number)):
            raise CheckupError("This is not a supported physical block queue.")
        entries = value.split(" ")
        choices = [item.removeprefix("[").removesuffix("]") for item in entries]
        selected = [name for item, name in zip(entries, choices) if item == f"[{name}]"]
        if (not 1 <= len(choices) <= 16 or len(choices) != len(set(choices)) or len(selected) != 1
                or not all(_TOKEN.fullmatch(name) and item in (name, f"[{name}]")
                           for item, name in zip(entries, choices))):
            raise CheckupError("The block queue did not return a valid scheduler list.")
        current, available = selected[0], sorted(choices)
    return dict(zip(_PINNED, (release, boot, resource, number, available))), current, value


def _write_args(device, action, selector, pinned, raw, target):
    return ("sh", "-c", _script(action, _WRITE), "androbolic-resource-write", *device.identity,
            action, selector, pinned["kernel_release"], pinned["boot_id"], pinned["resource"],
            pinned["device_number"], raw, str(target))


def prepare(device, action, selector, target):
    """Snapshot one supported writable kernel attribute."""
    _validate_target(action, selector, target)
    device.require_supported()
    pinned, previous, raw = _read(device, action, selector, writable=True)
    if target == previous or (action == "io-scheduler" and target not in pinned["available"]):
        raise CheckupError("That kernel value is already active or unavailable.")
    # Reordering scheduler tokens does not affect their escaped byte count.
    after = str(target) if action == "swappiness" else " ".join(
        f"[{name}]" if name == target else name for name in pinned["available"])
    for current, desired in ((raw, target), (after, previous)):
        service_payload(shell_service(_write_args(device, action, selector, pinned, current, desired)))
    return {"action": action, "selector": selector, "previous": previous, "value": target,
            "build": device.build, **pinned}


def _same_resource(pinned, plan):
    return all(pinned[field] == plan[field] for field in _PINNED)


def matches(device, plan, *, applied):
    """Read back the same resource and its expected value."""
    if device.build != plan["build"]:
        return False
    pinned, current, _ = _read(device, plan["action"], plan["selector"])
    return _same_resource(pinned, plan) and current == plan["value" if applied else "previous"]


def archive_reason(device, plan):
    """Classify a verified outside change without writing."""
    if device.build != plan["build"]:
        return "build_changed"
    pinned, current, _ = _read(device, plan["action"], plan["selector"])
    if pinned["kernel_release"] != plan["kernel_release"]:
        return "kernel_changed"
    if pinned["boot_id"] != plan["boot_id"]:
        return "boot_changed"
    if not _same_resource(pinned, plan):
        return "resource_changed"
    if current not in (plan["previous"], plan["value"]):
        return "value_changed"
    return None


def write(device, plan, *, restore=False):
    """Guard, write and verify the planned value or the original value."""
    action, selector = plan["action"], plan["selector"]
    previous, target = plan["previous"], plan["value"]
    try:
        _validate_target(action, selector, target)
        device.require_supported()
        if device.build != plan["build"]:
            raise CheckupError("Firmware changed.")
        pinned, current, raw = _read(device, action, selector)
        if not _same_resource(pinned, plan):
            raise CheckupError("Kernel resource changed.")
        if restore and current == previous:
            return
        if current != (target if restore else previous):
            raise CheckupError("Kernel resource value changed.")
        if action == "io-scheduler":
            if target not in pinned["available"] or previous not in pinned["available"]:
                raise CheckupError("The trial or original scheduler is unavailable.")
        else:
            _validate_target(action, selector, previous)
    except CheckupError as error:
        raise PreconditionChanged("The kernel resource no longer matches the plan.") from error
    result = device.shell(*_write_args(device, action, selector, pinned, raw, previous if restore else target))
    if result == _REJECTED:
        raise PreconditionChanged("The kernel resource changed or is no longer writable.")
    if result != _COMPLETED or not matches(device, plan, applied=not restore):
        raise CheckupError("Could not verify the kernel resource after the write.")
