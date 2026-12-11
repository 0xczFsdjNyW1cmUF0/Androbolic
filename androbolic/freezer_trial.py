"""Reversible experimental cached-app freezer override through Android Settings."""

from .adb_tools import CheckupError
from .runtime_profile import _freezer_observation, _read


SETTING = "cached_apps_freezer"
TARGETS = ("enabled", "disabled")
_ORIGINAL_VALUES = (*TARGETS, "device_default")
_CONFIG = ("device_config", "get", "activity_manager_native_boot", "use_freezer")
_CONFIG_VALUES = ("true", "false", "null")
_REJECTED = "androbolic_precondition_failed"
_COMPLETED = "androbolic_freezer_changed"


class PreconditionChanged(CheckupError):
    """A verified precondition failure stopped this operation before writing."""


_WRITE = rf"""
reject() {{ printf '%s' '{_REJECTED}'; exit 0; }}
serial="$(getprop ro.serialno)" && [ "$serial" = "$1" ] &&
android_id="$(settings --user 0 get secure android_id)" && [ "$android_id" = "$2" ] &&
build="$(getprop ro.build.fingerprint)" && [ "$build" = "$3" ] &&
user="$(am get-current-user)" && [ "$user" = 0 ] &&
api="$(getprop ro.build.version.sdk)" && [ "$api" = "$4" ] &&
config="$({' '.join(_CONFIG)})" && [ "$config" = "$6" ] &&
previous="$(settings get global {SETTING})" && [ "$previous" = "$5" ] || reject
settings put global {SETTING} "$7" || exit 1
printf '%s' '{_COMPLETED}'
"""


def _supported(device):
    device.require_supported()
    if type(device.api) is not int or not 30 <= device.api <= 36:
        raise CheckupError("The freezer trial supports Android API levels 30–36.")


def _observed(device):
    override = device.shell("settings", "get", "global", SETTING)
    config = device.shell(*_CONFIG)
    if override not in _ORIGINAL_VALUES or config not in _CONFIG_VALUES:
        raise CheckupError("Could not verify an explicit freezer override and its DeviceConfig flag.")
    return override, config


def observe_runtime(device):
    """Report ActivityManager evidence separately from persisted settings."""
    state = _read(device.shell, "dumpsys", "activity", "settings")
    enabled, frozen_count = _freezer_observation(state)
    return {"activity_manager_enabled": enabled, "frozen_process_count": frozen_count}


def _check_plan(plan):
    if (not isinstance(plan, dict) or plan.get("setting") != SETTING
            or not isinstance(plan.get("build"), str) or type(plan.get("runtime_before")) is not bool
            or plan.get("previous") not in _ORIGINAL_VALUES or plan.get("value") not in TARGETS
            or plan.get("device_config") not in _CONFIG_VALUES or plan["previous"] == plan["value"]):
        raise CheckupError("Invalid cached-app freezer trial plan.")


def prepare(device, value):
    """Capture the exact override and stable evidence needed for a reversible trial."""
    _supported(device)
    if value not in TARGETS:
        raise CheckupError("Select an enabled or disabled freezer override.")
    previous, config = _observed(device)
    if previous == value:
        raise CheckupError("The requested freezer override is already selected.")
    enabled = observe_runtime(device)["activity_manager_enabled"]
    if enabled is None:
        raise CheckupError("ActivityManager does not expose a recognized cached-app freezer state.")
    return {"setting": SETTING, "previous": previous, "value": value, "build": device.build,
            "device_config": config, "runtime_before": enabled}


def matches(device, plan, *, applied):
    """Verify Settings and the unchanged DeviceConfig value without inferring activation."""
    _check_plan(plan)
    _supported(device)
    desired = plan["value" if applied else "previous"]
    return device.build == plan["build"] and _observed(device) == (desired, plan["device_config"])


def write(device, plan, *, restore=False):
    """Guard, write and verify only the global override. Reboot stays manual."""
    try:
        _check_plan(plan)
        _supported(device)
        if device.build != plan["build"]:
            raise CheckupError("Firmware changed.")
        expected, target = (plan["value"], plan["previous"]) if restore else (plan["previous"], plan["value"])
        observed = _observed(device)
        if restore and observed == (target, plan["device_config"]):
            return
        if observed != (expected, plan["device_config"]):
            raise CheckupError("The freezer override or DeviceConfig was changed independently.")
    except CheckupError as error:
        raise PreconditionChanged("Could not verify the cached-app freezer before writing.") from error

    outcome = device.shell("sh", "-c", _WRITE, "androbolic-freezer", *device.identity,
                           str(device.api), expected, plan["device_config"], target)
    if outcome == _REJECTED:
        raise PreconditionChanged("The device or freezer settings changed before writing.")
    if outcome != _COMPLETED or not matches(device, plan, applied=not restore):
        raise CheckupError("Could not verify the cached-app freezer settings after the write.")


def archive_reason(device, plan):
    """Identify a verified independent change without rewriting system settings."""
    _check_plan(plan)
    _supported(device)
    if device.build != plan["build"]:
        return "build_changed"
    override, config = _observed(device)
    if config != plan["device_config"]:
        return "freezer_device_config_changed"
    if override not in (plan["previous"], plan["value"]):
        return "freezer_setting_changed"
    return None
