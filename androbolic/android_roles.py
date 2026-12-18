"""Read the user-scoped text format of Android's RoleManager dumpsys service."""

import re

from .adb_tools import CheckupError
from .debloat import INVENTORY_LINE


def _read_container(lines, opening, depth=0):
    """DualDumpOutputStream emits one field, array element or delimiter per line."""
    if depth > 8:
        raise ValueError
    result = {} if opening == "{" else []
    closing = "}" if opening == "{" else "]"
    for line in lines:
        if line == closing:
            return result
        if isinstance(result, dict):
            key, separator, value = line.partition("=")
            if not separator or not re.fullmatch(r"[a-z_]+", key) or key in result:
                raise ValueError
        else:
            value = line
        if value in ("{", "["):
            value = _read_container(lines, value, depth + 1)
        elif value in ("}", "]"):
            raise ValueError
        if isinstance(result, dict):
            result[key] = value
        else:
            result.append(value)
    raise ValueError  # An incomplete object cannot establish which roles are protected.


def _repeated(record, key):
    value = record.get(key, [])
    return value if isinstance(value, list) else [value]


def role_holders(output, user_id="0"):
    error = f"Could not verify the Android role holders for user {user_id}."
    lines = iter(line.strip() for line in output.splitlines() if line.strip())
    if next(lines, None) not in ("ROLE STATE (dumpsys role):", "ROLE MANAGER STATE (dumpsys role):"):
        raise CheckupError(error)
    if next(lines, None) != "{":
        raise CheckupError(error)
    try:
        root = _read_container(lines, "{")
    except ValueError as exc:
        raise CheckupError(error) from exc
    if next(lines, None) is not None or set(root) != {"user_states"}:
        raise CheckupError(error)
    users = _repeated(root, "user_states")
    if any(not isinstance(user, dict) for user in users):
        raise CheckupError(error)
    primary = [user for user in users if user.get("user_id") == user_id]
    if len(primary) != 1 or set(primary[0]) - {"user_id", "version", "packages_hash", "roles"}:
        raise CheckupError(error)
    roles = _repeated(primary[0], "roles")
    if not roles:
        raise CheckupError(error)
    holders = set()
    for role in roles:
        if (not isinstance(role, dict) or set(role) - {"name", "holders", "fallback_enabled", "active_user_id"}
                or not isinstance(role.get("name"), str) or not role["name"]):
            raise CheckupError(error)
        # Android 16 can name the active profile for a cross-profile role.
        # A different active user must never exempt a local holder from protection.
        if "active_user_id" in role:
            active = role["active_user_id"]
            if not isinstance(active, str) or not re.fullmatch(r"0|[1-9][0-9]{0,4}", active) or int(active) > 21473:
                raise CheckupError(error)
        for package in _repeated(role, "holders"):
            if not isinstance(package, str) or not INVENTORY_LINE.fullmatch(f"package:{package}"):
                raise CheckupError(error)
            holders.add(package)
    return holders
