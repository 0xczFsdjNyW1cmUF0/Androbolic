"""Reversible, firmware-specific cleanup of optional factory packages."""

import re
from pathlib import PurePosixPath

from . import cleanup
from . import debloat
from .adb_tools import CheckupError, TransportError
from .android_roles import role_holders
from .background_trial import _dedicated_uid
from .batch_journal import ChangeRejected
from .firmware_profiles import _valid_identity, evaluate_profile


_KEY_PREFIX = "firmware:"
_FACTORY_PARTITIONS = frozenset({"system", "system_ext", "product", "vendor", "odm"})
_CHANGE_ACTION = {(0, 3): "disable-user", (1, 3): "disable-user",
                  (3, 0): "default-state", (3, 1): "enable"}
_PROTECTED_OEM_DETAILS = re.compile(
    r"\b(?:coreApp=true|sharedUserId=|sharedUserLabel=|UPDATED_SYSTEM_APP|STATIC_SHARED_LIBRARY|"
    r"SDK_LIBRARY|overlayTarget=(?!null\b)\S+)", re.IGNORECASE,
)

# Reuse the primary-user, package stamp and installed-state checks from
# single-package cleanup, with a factory-package inventory requirement.
_GUARDED_FACTORY = cleanup.GUARDED_APP.replace(
    'pm list packages --user 0 -3 | grep -Fxq "package:$5" || reject\n',
    'system_packages="$(pm list packages --user 0 -s)" || reject\n'
    'printf "%s\\n" "$system_packages" | grep -Fxq "package:$5" || reject\n',
) + (
    '[ "$(getprop ro.product.manufacturer)" = "${10}" ] && '
    '[ "$(getprop ro.product.device)" = "${11}" ] && '
    '[ "$(getprop ro.build.version.sdk)" = "${12}" ] && '
    '[ "$(uname -r)" = "${13}" ] || reject\n'
    'entries="$(pm list packages --user 0 -U)" || reject\n'
    'owners="$(printf "%s\\n" "$entries" | grep -E " uid:${9}$")" || reject\n'
    '[ "$owners" = "package:$5 uid:${9}" ] || reject\n'
    'case "$4:$8" in disable-user:0|disable-user:1|default-state:3|enable:3) ;; *) reject ;; esac\n'
    'role_hash="${14}"\n'
) + cleanup.GUARDED_ROLES + (
    'exec pm "$4" --user 0 "$5"'
)


def _package(key):
    if (not isinstance(key, str) or not key.startswith(_KEY_PREFIX) or len(key) > 120
            or not debloat.PACKAGE_LINE.fullmatch("package:" + key[len(_KEY_PREFIX):])):
        raise CheckupError("Choose one exact firmware package name.")
    return key[len(_KEY_PREFIX):]


def _factory_path(path):
    parts = PurePosixPath(path).parts
    return (len(parts) >= 4 and parts[0] == "/" and parts[1] in _FACTORY_PARTITIONS
            and parts[2] == "app" and ".." not in parts)


def _firmware(device):
    device.require_supported()
    fingerprint = device.shell("getprop", "ro.build.fingerprint")
    current_api = device.shell("getprop", "ro.build.version.sdk")
    if (fingerprint != device.build or current_api != str(device.api)
            or device.shell("am", "get-current-user") != "0"
            or device.shell("getprop", "ro.serialno") != device.identity[0]
            or device.shell(*cleanup.ANDROID_ID) != device.identity[1]):
        raise CheckupError("The Android device, user or firmware changed.")
    identity = {
        "manufacturer": device.shell("getprop", "ro.product.manufacturer"),
        "device": device.shell("getprop", "ro.product.device"),
        "fingerprint": fingerprint,
        "sdk": device.api,
        "kernel": device.shell("uname", "-r"),
    }
    if not _valid_identity(identity):
        raise CheckupError("Could not verify the exact firmware identity.")
    return identity


def _snapshot(device, package):
    identity = _firmware(device)
    stamp, state, details = cleanup.app_state(device, package)
    if (not _factory_path(stamp[1]) or package not in cleanup.inventory(device, "-s")
            or package in cleanup.inventory(device, "-3")):
        raise CheckupError("This operation requires an installed, non-privileged factory package.")
    try:
        uid = _dedicated_uid(device.shell, package)
    except CheckupError as error:
        raise CheckupError("This factory package must have a dedicated application UID.") from error
    if (state in (0, 1)) != (package in cleanup.inventory(device, "-e")):
        raise CheckupError("Could not verify the factory package's effective enabled state.")
    return {"firmware": identity, "stamp": stamp, "uid": uid, "enabled": state}, details


def _preflight(device, package, details):
    # The ad-name heuristics for ordinary third-party cleanup are evidence
    # hints only. Factory-package enabling always requires the exact profile.
    tokens = set(re.split(r"[._-]", package.lower()))
    if (tokens & debloat.PROTECTED_NAMES or package.lower().startswith(debloat.PROTECTED_PREFIXES)
            or package in (debloat.TRIAL_PACKAGE, "com.google.android.tvrecommendations")
            or cleanup.has_protected_components(details) or _PROTECTED_OEM_DETAILS.search(details)):
        raise CheckupError("This factory package is protected.")
    if device.api >= 29 and package in role_holders(device.shell("dumpsys", "role")):
        raise CheckupError("This factory package holds an Android system role.")
    if package in cleanup.protected_handlers(device, package):
        raise CheckupError("This factory package handles a protected camera or navigation action.")
    home, providers = debloat.home_activities(device.shell)
    if any(provider.split("/", 1)[0] == package for provider in providers):
        raise CheckupError("This factory package provides Home.")
    return home


def plan(device, package, profile, *, kind="preinstalled", keep_packages=(), keep_functions=(), approval_scope=None):
    if not isinstance(package, str):
        raise CheckupError("Choose one exact firmware package name.")
    key = _KEY_PREFIX + package
    _package(key)
    if kind not in ("preinstalled", "ads"):
        raise CheckupError("Choose a preinstalled or ads cleanup operation.")
    if package in keep_packages:
        raise CheckupError("The owner marked this package as required.")
    if set(keep_functions) - set(cleanup.OWNER_FUNCTIONS):
        raise CheckupError("Unknown required function.")
    before, details = _snapshot(device, package)
    evidence = evaluate_profile(profile, before["firmware"], package, keep_functions, bind_review=True)
    if evidence["status"] != "evidence_matched":
        raise CheckupError("The local firmware evidence does not match the device, package and required functions.")
    if kind == "ads" and evidence["benefit"]["kind"] != "ads":
        raise CheckupError("Ad cleanup requires measured ad impressions in the reviewed firmware evidence.")
    _preflight(device, package, details)
    if before["enabled"] not in (0, 1):
        raise CheckupError("This factory package must be enabled before planning cleanup.")
    if approval_scope is not None:
        approval_scope.append([key, evidence["review_digest"]])
    return {"id": key, "before": before, "after": {**before, "enabled": 3}}


def stale_reason(device, step):
    before = step["before"]
    if _firmware(device) != before["firmware"]:
        return None
    package = _package(step["id"])
    details = cleanup.package_details(device, package)
    # An updated system app can have a second, hidden factory copy. Only
    # classify the active package. Never use this reduced dump for a write.
    active, hidden, _ = details.partition("\nHidden system packages:")
    if hidden:
        blocks = re.findall(r"^Packages:\s*\n", active, re.M)
        names = re.findall(r"^[ \t]*Package \[([^\]]+)\] \(", active, re.M)
        if len(blocks) != 1 or names != [package]:
            return None
    stamp, state, _ = cleanup.parse_app_state(active, device.user)
    if stamp != before["stamp"]:
        return "app_changed"
    if _dedicated_uid(device.shell, package) != before["uid"]:
        return "app_uid_changed"
    if state not in (before["enabled"], step["after"]["enabled"]):
        return "app_enabled_state_changed"
    return None


def read(device, key):
    return _snapshot(device, _package(key))[0]


def change(device, key, expected, target):
    package = _package(key)
    original, requested = expected.get("enabled"), target.get("enabled")
    if (type(original) is not int or type(requested) is not int
            or (original, requested) not in _CHANGE_ACTION
            or {**expected, "enabled": requested} != target):
        raise ChangeRejected("The factory package change is outside the approved plan.")
    try:
        current, details = _snapshot(device, package)
        if current != expected:
            raise CheckupError("The factory package or firmware changed.")
        home = _preflight(device, package, details) if requested == 3 else None
        role_hash = cleanup.role_guard(device, package, requested == 3)
    except (CheckupError, TransportError) as error:
        raise ChangeRejected(str(error)) from error

    identity = expected["firmware"]
    response = device.shell(
        "sh", "-c", _GUARDED_FACTORY, "androbolic-firmware", *device.identity,
        _CHANGE_ACTION[(original, requested)], package, *expected["stamp"], str(original),
        str(expected["uid"]), identity["manufacturer"], identity["device"], str(identity["sdk"]), identity["kernel"], role_hash,
    )
    if response == "androbolic_precondition_failed":
        raise ChangeRejected("The device or factory package changed before the write.")
    if read(device, key) != target:
        raise CheckupError("Android did not verify the requested factory package state.")
    if home is not None and debloat.launcher(device.shell) != home:
        raise CheckupError("The launcher changed after disabling the factory package.")
