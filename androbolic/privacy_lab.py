"""Prepare reversible privacy operations for the offline Android simulator."""

import re

from .adb_tools import CheckupError
from .debloat import PACKAGE_LINE, PROTECTED_NAMES, PROTECTED_PREFIXES


_REQUEST_FIELDS = {
    "private-dns": {"kind", "hostname"},
    "oem-disable": {"kind", "package"},
    "vendor-ads": {"kind", "setting", "enabled"},
}
_VENDOR_SETTINGS = {"recommendations", "personalized-ads"}
_PROTECTED_PACKAGES = {
    "android", "com.android.launcher3", "com.android.shell", "com.google.android.gms", "com.google.android.gsf",
}
_HOST_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_BUILD = re.compile(r"[0-9A-Za-z][0-9A-Za-z._/+:-]{0,255}")


def _hostname(value):
    if not isinstance(value, str) or len(value) > 253:
        return False
    labels = value.split(".")
    return (len(labels) > 1 and any(char.isalpha() for char in labels[-1])
            and all(_HOST_LABEL.fullmatch(label) for label in labels))


def _approved(capabilities, kind, value):
    approved = capabilities.get(kind)
    if not isinstance(approved, (list, tuple)) or value not in approved:
        raise CheckupError(f"This simulator profile has no approval for the selected {kind} target.")


def _observed(read, capabilities, key, fields):
    current = read(key)
    if not isinstance(current, dict) or set(current) != fields:
        raise CheckupError(f"The simulator could not verify the original {key} state.")
    if "build" in fields:
        build = capabilities.get("build")
        if not isinstance(build, str) or not _BUILD.fullmatch(build) or current["build"] != build:
            raise CheckupError("The reviewed simulator profile does not match the observed build.")
    return current


def _dns_step(api, request, capabilities, read):
    if api < 28 or capabilities.get("private-dns") is not True:
        raise CheckupError("This simulator profile does not provide strict Private DNS.")
    hostname = request["hostname"]
    if not _hostname(hostname):
        raise CheckupError("Enter a DNS provider hostname without a port, path or IP address.")
    key = "private-dns"
    current = _observed(read, capabilities, key, {"mode", "hostname"})
    if current["mode"] != "hostname" or not _hostname(current["hostname"]):
        raise CheckupError("The simulator must expose an existing strict Private DNS provider.")
    if current["hostname"].lower() == hostname.lower():
        raise CheckupError("The requested DNS provider is already selected.")
    return {"id": key, "before": current.copy(), "after": {**current, "hostname": hostname.lower()}}


def _package_step(api, request, capabilities, read):
    package = request["package"]
    if not isinstance(package, str) or not PACKAGE_LINE.fullmatch(f"package:{package}"):
        raise CheckupError("Select exactly one Android package.")
    name = package.lower()
    if (name in _PROTECTED_PACKAGES or name.startswith(PROTECTED_PREFIXES)
            or set(re.split(r"[._-]", name)) & PROTECTED_NAMES):
        raise CheckupError("The selected package serves a protected subsystem.")
    _approved(capabilities, "oem-disable", package)
    key = f"oem-disable:{package}"
    current = _observed(read, capabilities, key, {"build", "enabled", "system", "roles", "protected"})
    if (current["system"] is not True or current["protected"] is not False or current["roles"] != []
            or type(current["enabled"]) is not int or current["enabled"] not in (0, 1)):
        raise CheckupError("The simulator cannot verify this package as optional and currently enabled.")
    return {"id": key, "before": {**current, "roles": []}, "after": {**current, "roles": [], "enabled": 3}}


def _vendor_step(api, request, capabilities, read):
    setting, enabled = request["setting"], request["enabled"]
    if not isinstance(setting, str) or setting not in _VENDOR_SETTINGS or enabled is not False:
        raise CheckupError("Select a supported advertising surface to turn off.")
    _approved(capabilities, "vendor-ads", setting)
    key = f"vendor-ads:{setting}"
    current = _observed(read, capabilities, key, {"build", "enabled"})
    if current["enabled"] is not True:
        raise CheckupError("The simulator could not verify an enabled advertising surface.")
    return {"id": key, "before": current.copy(), "after": {**current, "enabled": False}}


_PLANNERS = {"private-dns": _dns_step, "oem-disable": _package_step, "vendor-ads": _vendor_step}


def plan(api, requests, capabilities, read):
    """Return exact before and after values for each approved simulator operation."""
    if type(api) is not int or not 24 <= api <= 36:
        raise CheckupError("The simulator supports Android API levels 24–36.")
    if not isinstance(requests, (list, tuple)) or not isinstance(capabilities, dict):
        raise CheckupError("Provide simulator requests and a simulator capability profile.")
    steps = []
    seen = set()
    for request in requests:
        kind = request.get("kind") if isinstance(request, dict) else None
        if not isinstance(kind, str) or kind not in _PLANNERS or set(request) != _REQUEST_FIELDS[kind]:
            raise CheckupError("Invalid simulator privacy request.")
        step = _PLANNERS[kind](api, request, capabilities, read)
        if step["id"] in seen:
            raise CheckupError("The simulator plan contains a duplicate target.")
        seen.add(step["id"])
        steps.append(step)
    return steps
