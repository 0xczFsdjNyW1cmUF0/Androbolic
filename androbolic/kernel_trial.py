"""Reversible experimental governor change for one existing CPUFreq policy."""

import re

from .adb_tools import CheckupError


GOVERNORS = ("schedutil", "ondemand", "powersave")
_POLICY = r"policy(?:0|[1-9][0-9]{0,3})"
_TOKEN = r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,47}"
_RELEASE = r"[0-9]{1,5}\.[0-9]{1,5}[A-Za-z0-9._+~-]{0,116}"
_FIELDS = ("kernel_release", "driver", "governor", "available_governors", "min_khz", "max_khz", "related_cpus", "boot_id")
_REJECTED = "androbolic_kernel_precondition_failed"
_COMPLETED = "androbolic_kernel_write_complete"


class PreconditionChanged(CheckupError):
    """The CPUFreq write was rejected before opening the sysfs attribute."""


# Both commands read fixed attributes from a single canonical policy directory.
# Normalise whitespace in sysfs lists while glob expansion is disabled.
_POLICY_FUNCTION = r"""
read_policy() {
    LC_ALL=C
    export LC_ALL
    set -f
    case "$1" in
        policy[0-9]*) number=${1#policy};;
        *) return 1;;
    esac
    case "$number" in ''|*[!0-9]*) return 1;; esac
    policy="/sys/devices/system/cpu/cpufreq/$1"
    [ ! -L "$policy" ] && cd -P "$policy" && [ "$(pwd -P)" = "$policy" ] || return 1
    [ "$(stat -f -c %t .)" = 62656572 ] && [ ! -L scaling_governor ] || return 1
    if [ "$2" = writable ]; then
        [ -w scaling_governor ] || return 1
    fi
    boot="$(cat /proc/sys/kernel/random/boot_id)" &&
    release="$(uname -r)" &&
    driver="$(cat scaling_driver)" &&
    current="$(cat scaling_governor)" &&
    available="$(cat scaling_available_governors)" &&
    lower="$(cat scaling_min_freq)" &&
    upper="$(cat scaling_max_freq)" &&
    cpus="$(cat related_cpus)" || return 1
    set -- $available
    available="$*"
    set -- $cpus
    cpus="$*"
}
"""
_READ = _POLICY_FUNCTION + r"""
read_policy "$1" "$2" || exit 1
printf '%s\000' "$release" "$driver" "$current" "$available" "$lower" "$upper" "$cpus" "$boot"
"""
_WRITE = _POLICY_FUNCTION + rf"""
reject() {{ printf '%s' '{_REJECTED}'; exit 0; }}
[ "$(getprop ro.serialno)" = "$1" ] &&
[ "$(settings --user 0 get secure android_id)" = "$2" ] &&
[ "$(getprop ro.build.fingerprint)" = "$3" ] &&
[ "$(am get-current-user)" = 0 ] || reject
read_policy "$4" writable || reject
[ "$release" = "$5" ] && [ "$driver" = "$6" ] &&
[ "$available" = "$7" ] && [ "$lower" = "$8" ] &&
[ "$upper" = "$9" ] && [ "$cpus" = "${{10}}" ] && [ "$current" = "${{11}}" ] &&
[ "$boot" = "${{13}}" ] || reject
printf '%s\n' "${{12}}" > scaling_governor || exit 1
printf '%s' '{_COMPLETED}'
"""


def _read(device, policy, *, writable=False):
    if not isinstance(policy, str) or not re.fullmatch(_POLICY, policy):
        raise CheckupError("Select exactly one CPUFreq policy such as policy0.")
    data = device.shell("sh", "-c", _READ, "androbolic-kernel-read", policy,
                        "writable" if writable else "read-only")
    fields = data.split("\0") if isinstance(data, str) and len(data) <= 8192 else []
    if len(fields) != 9 or fields[-1]:
        raise CheckupError("CPUFreq policy did not return a complete record.")
    release, driver, current, choices, lower, upper, cpus, boot = fields[:-1]
    governors = choices.split(" ")
    cpu_numbers = cpus.split(" ")
    if (
        not re.fullmatch(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", boot)
        or not re.fullmatch(_RELEASE, release) or not re.fullmatch(_TOKEN, driver)
        or not 1 <= len(governors) <= 32 or len(governors) != len(set(governors))
        or not all(re.fullmatch(_TOKEN, item) for item in governors) or current not in governors
        or not all(re.fullmatch(r"[1-9][0-9]{0,8}", freq) for freq in (lower, upper))
        or int(lower) > int(upper)
        or not 1 <= len(cpu_numbers) <= 256 or len(cpu_numbers) != len(set(cpu_numbers))
        or not all(re.fullmatch(r"(?:0|[1-9][0-9]{0,3})", number) for number in cpu_numbers)
    ):
        raise CheckupError("CPUFreq policy returned unsupported kernel or policy data.")
    return dict(zip(_FIELDS, (release, driver, current, governors, int(lower), int(upper),
                             [int(cpu) for cpu in cpu_numbers], boot)))


def prepare(device, policy, governor):
    """Capture the original reversible state of one writable CPUFreq policy."""
    device.require_supported()
    if governor not in GOVERNORS:
        raise CheckupError("Choose a supported trial governor: schedutil, ondemand or powersave.")
    current = _read(device, policy, writable=True)
    previous = current.pop("governor")
    if governor not in current["available_governors"] or governor == previous:
        raise CheckupError("The chosen governor is unavailable or is already active.")
    return {"policy": policy, "previous": previous, "value": governor, "build": device.build, **current}


def _expected(plan, *, applied):
    return {field: plan["value" if applied else "previous"] if field == "governor" else plan[field]
            for field in _FIELDS}


def matches(device, plan, *, applied):
    """Verify the same policy and governor without performing any write."""
    return (device.build == plan["build"] and "boot_id" in plan
            and _read(device, plan["policy"]) == _expected(plan, applied=applied))


def archive_reason(device, plan):
    """Classify a verified independent change without opening the attribute for writing."""
    state = _read(device, plan["policy"])
    if state["kernel_release"] != plan["kernel_release"]:
        return "kernel_changed"
    if not plan.get("boot_id"):
        return "boot_unbound"
    if state["boot_id"] != plan["boot_id"]:
        return "boot_changed"
    governor = state.pop("governor")
    if any(state[field] != plan[field] for field in state):
        return "policy_changed"
    if governor not in (plan["previous"], plan["value"]):
        return "governor_changed"
    return None


def write(device, plan, *, restore=False):
    """Guard, write and verify a single governor or its original value."""
    try:
        device.require_supported()
        if device.build != plan["build"]:
            raise CheckupError("Firmware changed.")
        if not plan.get("boot_id"):
            raise CheckupError("The original boot cannot be verified.")
        expected = _expected(plan, applied=restore)
        state = _read(device, plan["policy"])
        if restore and state == _expected(plan, applied=False):
            return
        if state != expected:
            raise CheckupError("Policy changed.")
    except CheckupError as error:
        raise PreconditionChanged("CPUFreq policy could not be verified before change.") from error
    policy, previous, target = plan["policy"], plan["previous"], plan["value"]
    if target not in GOVERNORS or target not in state["available_governors"] or previous not in state["available_governors"]:
        raise PreconditionChanged("The trial or original governor is no longer available.")
    original, requested = (target, previous) if restore else (previous, target)
    result = device.shell(
        "sh", "-c", _WRITE, "androbolic-kernel-write", *device.identity, policy,
        state["kernel_release"], state["driver"], " ".join(state["available_governors"]),
        str(state["min_khz"]), str(state["max_khz"]), " ".join(str(cpu) for cpu in state["related_cpus"]),
        original, requested, state["boot_id"],
    )
    if result == _REJECTED:
        raise PreconditionChanged("CPUFreq policy changed or is no longer writable.")
    if result != _COMPLETED or not matches(device, plan, applied=not restore):
        raise CheckupError("Could not verify the CPUFreq governor after the write.")
