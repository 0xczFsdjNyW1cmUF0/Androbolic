"""Verify a reversible package-scoped background restriction through supplied callbacks."""

import re

from .adb_tools import CheckupError


OPERATION = "RUN_ANY_IN_BACKGROUND"
PACKAGE_NAME = r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*"
INVENTORY_ROW = re.compile(rf"package:({PACKAGE_NAME}) uid:([0-9]{{1,5}})")
PACKAGE_MODE = re.compile(
    rf"{OPERATION}: (allow|ignore|deny|default|foreground)"
    r"(?:; time=[+\-0-9dhms]+ ago)?(?:; rejectTime=[+\-0-9dhms]+ ago)?"
    r"(?:; duration=[+\-0-9dhms]+| \(running\))?"
)
DEFAULT_ALLOW = ["No operations.", "Default mode: allow"]


class PreconditionChanged(CheckupError):
    """The apply path stopped before calling its write callback."""


def _app_uid(uid):
    return type(uid) is int and 10_000 <= uid <= 19_999


def _dedicated_uid(read, package):
    packages = {}
    for row in read("pm", "list", "packages", "--user", "0", "-U").splitlines():
        match = INVENTORY_ROW.fullmatch(row)
        if not match or match[1] in packages:
            raise CheckupError("Could not verify the package UID inventory.")
        packages[match[1]] = int(match[2])
    uid = packages.get(package)
    if not _app_uid(uid) or list(packages.values()).count(uid) != 1:
        raise CheckupError("Background restriction requires an installed package with a dedicated application UID.")
    return uid


def _appops_get(read, subject):
    return read("cmd", "appops", "get", "--user", "0", subject, OPERATION).strip()


def _snapshot(read, api, package, *, allow_restored_default=False):
    if type(api) is not int or not 28 <= api <= 36:
        raise CheckupError("This background restriction trial supports Android API 28–36.")
    if (not isinstance(package, str) or not 1 <= len(package) <= 255 or "." not in package
            or not re.fullmatch(PACKAGE_NAME, package)):
        raise CheckupError("Choose one exact installed Android package.")
    uid = _dedicated_uid(read, package)
    if _appops_get(read, str(uid)).splitlines() != DEFAULT_ALLOW:
        raise CheckupError("Could not verify the absence of an overriding UID AppOps mode.")
    response = _appops_get(read, package)
    # AOSP can prune an empty operation entry when it returns to its default mode.
    if allow_restored_default and response.splitlines() == DEFAULT_ALLOW:
        return uid, "allow"
    found = PACKAGE_MODE.fullmatch(response)
    if not found:
        raise CheckupError("Could not verify a package-scoped background AppOps mode.")
    return uid, found[1]


def _check_plan(plan):
    if (not isinstance(plan, dict) or not _app_uid(plan.get("uid"))
            or plan.get("previous") != "allow" or plan.get("value") != "ignore"):
        raise CheckupError("Invalid background restriction plan or recovery receipt.")


def prepare(read, api, package):
    """Collect AppOps evidence after the caller has approved the package as suitable for review."""
    uid, mode = _snapshot(read, api, package)
    if mode != "allow":
        raise CheckupError("The package must have a verified allow mode before a background restriction trial.")
    return {"uid": uid, "previous": "allow", "value": "ignore"}


def matches(read, api, package, plan, *, applied):
    """Compare a receipt with the observed package setting and UID."""
    _check_plan(plan)
    return _snapshot(read, api, package, allow_restored_default=not applied) == (
        plan["uid"], plan["value" if applied else "previous"]
    )


def archive_reason(read, api, package, plan):
    """Report a verified external change without moving any AppOps modes."""
    _check_plan(plan)
    uid = _dedicated_uid(read, package)
    if uid != plan["uid"]:
        return "app_uid_changed"
    response = _appops_get(read, str(uid))
    if response.splitlines() != DEFAULT_ALLOW:
        if PACKAGE_MODE.fullmatch(response.removeprefix("Uid mode: ")):
            return "background_uid_mode_changed"
        raise CheckupError("Could not verify the current UID AppOps mode.")
    _, current = _snapshot(read, api, package, allow_restored_default=True)
    if current not in (plan["previous"], plan["value"]):
        return "background_mode_changed"
    return None


def apply(read, write, api, package, plan):
    """Use write(package, uid, expected, target) after the caller commits its recovery receipt.

    The write callback must guard transport, device identity, package identity and expected state
    at the remote write boundary. It must change only the package-scoped operation.
    """
    try:
        _check_plan(plan)
        if _snapshot(read, api, package) != (plan["uid"], plan["previous"]):
            raise CheckupError("The background restriction preflight changed.")
    except CheckupError as error:
        raise PreconditionChanged(str(error)) from error
    write(package, plan["uid"], plan["previous"], plan["value"])
    if not matches(read, api, package, plan, applied=True):
        raise CheckupError("Could not verify the applied background restriction.")


def restore(read, write, api, package, plan, *, allow_restore=True):
    """Restore the recorded package mode only while the recorded trial mode still applies."""
    _check_plan(plan)
    uid, current = _snapshot(read, api, package, allow_restored_default=True)
    if uid != plan["uid"] or current not in (plan["previous"], plan["value"]):
        raise CheckupError("The package UID or background mode changed outside Androbolic.")
    if current == plan["previous"]:
        return
    if not allow_restore:
        raise CheckupError("Confirm no independent change with --confirm-uncertain before restoring the app mode.")
    write(package, uid, current, plan["previous"])
    if not matches(read, api, package, plan, applied=False):
        raise CheckupError("Could not verify the restored background AppOps mode.")
