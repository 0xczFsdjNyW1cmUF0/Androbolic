"""Reversible change of the explicitly configured provider in strict Private DNS."""

from .adb_tools import CheckupError
from .privacy_lab import _hostname


SETTING = "private_dns_specifier"
_MODE = "private_dns_mode"
_STRICT_MODE = "hostname"
_REJECTED = "androbolic_precondition_failed"
_COMPLETED = "androbolic_private_dns_changed"


class PreconditionChanged(CheckupError):
    """A verified precondition failure stopped this operation before writing."""


_WRITE = rf"""
reject() {{ printf '%s' '{_REJECTED}'; exit 0; }}
serial="$(getprop ro.serialno)" && [ "$serial" = "$1" ] &&
android_id="$(settings --user 0 get secure android_id)" && [ "$android_id" = "$2" ] &&
build="$(getprop ro.build.fingerprint)" && [ "$build" = "$3" ] &&
user="$(am get-current-user)" && [ "$user" = 0 ] &&
api="$(getprop ro.build.version.sdk)" && [ "$api" = "$4" ] &&
mode="$(settings get global {_MODE})" && [ "$mode" = '{_STRICT_MODE}' ] &&
previous="$(settings get global {SETTING})" && [ "$previous" = "$5" ] || reject
settings put global {SETTING} "$6" || exit 1
printf '%s' '{_COMPLETED}'
"""


def _supported(device):
    device.require_supported()
    if type(device.api) is not int or device.api < 28:
        raise CheckupError("The Private DNS trial requires Android 9 or later.")


def _observed(device):
    mode = device.shell("settings", "get", "global", _MODE)
    hostname = device.shell("settings", "get", "global", SETTING)
    if device.shell("settings", "get", "global", _MODE) != mode:
        raise CheckupError("Private DNS mode changed while settings were being read.")
    return mode, hostname


def _check_plan(plan):
    if (not isinstance(plan, dict) or plan.get("setting") != SETTING
            or not isinstance(plan.get("build"), str)
            or not _hostname(plan.get("previous")) or not _hostname(plan.get("value"))
            or plan["previous"].lower() == plan["value"].lower()):
        raise CheckupError("Invalid Private DNS trial plan.")


def prepare(device, hostname):
    """Capture the exact prior value for an owner-supplied provider hostname."""
    _supported(device)
    if not _hostname(hostname):
        raise CheckupError("Enter a provider hostname without a port, path or IP address.")
    mode, original = _observed(device)
    if mode != _STRICT_MODE or not _hostname(original):
        raise CheckupError("An explicit provider in strict Private DNS mode must already be configured.")
    hostname = hostname.lower()
    if original.lower() == hostname:
        raise CheckupError("The requested Private DNS provider is already selected.")
    return {"setting": SETTING, "previous": original, "value": hostname, "build": device.build}


def matches(device, plan, *, applied):
    """Check persisted Settings only. This does not check network or TLS validity."""
    _check_plan(plan)
    _supported(device)
    desired = plan["value" if applied else "previous"]
    return device.build == plan["build"] and _observed(device) == (_STRICT_MODE, desired)


def write(device, plan, *, restore=False):
    """Change one setting after guarding its exact previous value over the selected transport."""
    try:
        _check_plan(plan)
        _supported(device)
        if device.build != plan["build"]:
            raise CheckupError("Firmware changed.")
        expected, target = (plan["value"], plan["previous"]) if restore else (plan["previous"], plan["value"])
        observed = _observed(device)
        if restore and observed == (_STRICT_MODE, target):
            return
        if observed != (_STRICT_MODE, expected):
            raise CheckupError("Private DNS was changed independently.")
    except CheckupError as error:
        raise PreconditionChanged("Could not verify the Private DNS state before writing.") from error

    outcome = device.shell("sh", "-c", _WRITE, "androbolic-private-dns", *device.identity,
                           str(device.api), expected, target)
    if outcome == _REJECTED:
        raise PreconditionChanged("The device or Private DNS setting changed before writing.")
    if outcome != _COMPLETED or not matches(device, plan, applied=not restore):
        raise CheckupError("Could not verify the Private DNS settings after the write.")


def archive_reason(device, plan):
    """Identify a verified independent change without rewriting the user's settings."""
    _check_plan(plan)
    _supported(device)
    if device.build != plan["build"]:
        return "build_changed"
    mode, hostname = _observed(device)
    if mode in ("off", "opportunistic") or (
        mode == _STRICT_MODE and _hostname(hostname) and hostname not in (plan["previous"], plan["value"])
    ):
        return "private_dns_changed"
    return None
