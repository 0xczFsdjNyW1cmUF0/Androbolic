"""Build reversible experiment plans for an in-memory Android model."""

import hashlib
import json
import re
from copy import deepcopy

from .adb_tools import CheckupError


_REQUEST_FIELDS = {
    "art": {"kind", "package", "filter"},
    "freezer": {"kind", "enabled"},
    "swappiness": {"kind", "value"},
    "io-scheduler": {"kind", "device", "scheduler"},
}
_PACKAGE = re.compile(r"[a-zA-Z][a-zA-Z0-9_]*(?:\.[a-zA-Z][a-zA-Z0-9_]*)+")
_BLOCK = re.compile(r"(?:mmcblk[0-9]{1,2}|sd[a-z]{1,2}|vd[a-z]{1,2}|nvme[0-9]{1,2}n[0-9]{1,2})")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_COMPILE_SLOTS = {
    "verify": ("vdex",),
    "speed": ("oat", "vdex"),
    "speed-profile": ("oat", "vdex", "art"),
}
_ART_FILTERS = frozenset(_COMPILE_SLOTS) | {
    "run-from-apk", "run-from-apk-fallback", "run-from-vdex-fallback",
    "assume-verified", "extract", "interpret-only", "quicken", "space-profile",
    "space", "everything-profile", "everything",
}
_ARTIFACTS = {"oat", "vdex", "art", "profile"}
_FREEZER_SETTINGS = {"enabled", "disabled", "device_default"}
_SCHEDULERS = {"none", "mq-deadline", "bfq", "kyber", "noop", "deadline", "cfq"}


def _known(value, allowed):
    return isinstance(value, str) and value in allowed


def _swappiness(value):
    return type(value) is int and 0 <= value <= 100


def _request(api, request, capabilities):
    kind = request.get("kind") if isinstance(request, dict) else None
    if not _known(kind, _REQUEST_FIELDS) or request.keys() != _REQUEST_FIELDS[kind]:
        raise CheckupError("An optimization request has an unknown operation or invalid fields.")
    if (kind == "freezer" and api < 30) or capabilities.get(kind) is not True:
        raise CheckupError(f"The model does not support the {kind} operation.")
    if kind == "art":
        package = request["package"]
        if (not isinstance(package, str) or len(package) > 255 or not _PACKAGE.fullmatch(package)
                or not _known(request["filter"], _COMPILE_SLOTS)):
            raise CheckupError("ART requires a single package name and a supported compiler filter.")
        return f"art:{package}"
    if kind == "freezer" and type(request["enabled"]) is not bool:
        raise CheckupError("Freezer requires a boolean enabled value.")
    if kind == "swappiness" and not _swappiness(request["value"]):
        raise CheckupError("Swappiness must be an integer from 0 to 100.")
    if kind == "io-scheduler":
        device = request["device"]
        if (not isinstance(device, str) or len(device) > 10 or not _BLOCK.fullmatch(device)
                or not _known(request["scheduler"], _SCHEDULERS)):
            raise CheckupError("An I/O scheduler change requires a supported whole block device and scheduler.")
        return f"io-scheduler:{device}"
    return kind


def _record(value, *fields):
    return isinstance(value, dict) and value.keys() == set(fields)


def _art_change(key, before, target):
    if not _record(before, "filter", "artifacts") or not _known(before["filter"], _ART_FILTERS):
        raise CheckupError("The model lacks a valid ART snapshot.")
    artifacts = before["artifacts"]
    if (not isinstance(artifacts, dict) or not artifacts.keys() <= _ARTIFACTS
            or any(not isinstance(digest, str) or not _DIGEST.fullmatch(digest)
                   for digest in artifacts.values())):
        raise CheckupError("The ART snapshot contains invalid artifact fingerprints.")
    if target == before["filter"]:
        return before
    profile = artifacts.get("profile")
    if target == "speed-profile" and profile is None:
        raise CheckupError("Profile-guided ART compilation requires a profile in the model.")
    # Public Android shell APIs provide no artifact backup. These fingerprints
    # model a replacement artifact set and can only be restored inside the lab.
    provenance = json.dumps([key, before, target], sort_keys=True, separators=(",", ":"))
    compiled = {
        slot: hashlib.sha256(f"{provenance}/{slot}".encode("ascii")).hexdigest()
        for slot in _COMPILE_SLOTS[target]
    }
    if profile is not None:
        compiled["profile"] = profile
    return {"filter": target, "artifacts": compiled}


def _after(key, before, request):
    kind = request["kind"]
    if kind == "art":
        return _art_change(key, before, request["filter"])
    if kind == "freezer":
        if (not _record(before, "global_setting", "device_config")
                or (before["global_setting"] is not None
                    and not _known(before["global_setting"], _FREEZER_SETTINGS))
                or (before["device_config"] is not None and type(before["device_config"]) is not bool)):
            raise CheckupError("The model lacks a valid freezer snapshot.")
        setting = "enabled" if request["enabled"] else "disabled"
        return {"global_setting": setting, "device_config": before["device_config"]}
    if kind == "swappiness":
        if not _swappiness(before):
            raise CheckupError("The model lacks a valid swappiness snapshot.")
        return request["value"]
    if not _record(before, "scheduler", "available"):
        raise CheckupError("The model lacks a valid I/O scheduler snapshot.")
    available = before["available"]
    if (not isinstance(available, list) or not 1 <= len(available) <= len(_SCHEDULERS)
            or not all(_known(item, _SCHEDULERS) for item in available)
            or len(set(available)) != len(available)
            or not _known(before["scheduler"], available)
            or request["scheduler"] not in available):
        raise CheckupError("The I/O scheduler snapshot is invalid or does not support the requested scheduler.")
    return {"scheduler": request["scheduler"], "available": available.copy()}


def plan(api, requests, capabilities, read):
    """Validate modeled device capabilities and return independent before/after snapshots."""
    if type(api) is not int or not 24 <= api <= 36:
        raise CheckupError("The optimization model supports Android API levels 24 through 36.")
    if not isinstance(requests, (list, tuple)) or not 1 <= len(requests) <= len(_REQUEST_FIELDS):
        raise CheckupError("The plan requires one to four optimization requests.")
    if not isinstance(capabilities, dict):
        raise CheckupError("The optimization model requires an explicit capability map.")
    keys = [_request(api, request, capabilities) for request in requests]
    if len({request["kind"] for request in requests}) != len(requests):
        raise CheckupError("Choose one request per optimization operation.")
    steps = []
    for key, request in zip(keys, requests):
        try:
            before = read(key)
        except KeyError:
            raise CheckupError(f"The model lacks a snapshot for {request['kind']}.") from None
        after = _after(key, before, request)
        if before == after:
            raise CheckupError(f"The requested {request['kind']} state is already present in the model.")
        steps.append({"id": key, "before": deepcopy(before), "after": after})
    return steps
