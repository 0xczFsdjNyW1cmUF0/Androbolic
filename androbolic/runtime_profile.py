"""Read-only, sanitised observations of ART and the cached-app freezer."""

import re

from .adb_tools import CheckupError
from .debloat import PACKAGE_LINE


_MAX_DUMP = 512 * 1024
_MAX_ENTRIES = 256
_ISA = r"(?:arm64|arm|x86_64|x86|riscv64|mips64|mips)"
_COMPILER_FILTERS = frozenset({
    "assume-verified", "extract", "everything", "everything-profile", "interpret-only",
    "quicken", "run-from-apk", "run-from-apk-fallback", "run-from-vdex-fallback",
    "space", "space-profile", "speed", "speed-profile", "verify", "verify-at-runtime",
    "verify-none", "vfy-none", "vfy-opt", "vfy-only",
})
_REASONS = frozenset({
    "ab-ota", "bg-dexopt", "boot", "boot-after-mainline-update", "boot-after-ota", "cmdline",
    "cloud", "compiler-filter", "dex-metadata", "dm", "first-boot", "inactivity", "install",
    "install-bulk", "install-bulk-downgraded", "install-bulk-secondary",
    "install-bulk-secondary-downgraded", "install-dm", "install-fast", "install-fast-dm",
    "post-boot", "prebuilt", "shared", "unknown", "vdex",
})
_ARTIFACT_STATES = frozenset({
    "kOatUpToDate", "kOatCannotOpen", "kOatDexOutOfDate", "kOatBootImageOutOfDate", "kOatContextOutOfDate",
})
_ART_ROW = re.compile(
    rf"({_ISA}):[ \t]+\[status=([a-z0-9-]{{1,48}})\]"
    r"[ \t]+\[reason=([a-z0-9-]{1,48})\]([ \t]+\[primary-abi\])?"
)
_OLD_ROW = re.compile(rf"(status|{_ISA}):[ \t]*(/[^\[\r\n]+)\[([^\[\]\r\n]+)\]")


def _read(shell, *command):
    try:
        output = shell(*command)
    except CheckupError:
        return None
    if not isinstance(output, str) or not 1 <= len(output) <= _MAX_DUMP:
        return None
    if "\x00" in output or "DUMP TIMEOUT" in output:
        return None
    return output


def _indent(line):
    return len(line) - len(line.lstrip(" \t"))


def _section(lines, heading):
    headings = [index for index, line in enumerate(lines) if line.strip() == heading]
    if len(headings) != 1:
        return []
    start = headings[0] + 1
    indent = _indent(lines[start - 1])
    end = next((index for index in range(start, len(lines)) if _indent(lines[index]) <= indent), len(lines))
    return lines[start:end]


def _known_setting(shell, values, *command):
    output = _read(shell, *command)
    if output is None:
        return None
    value = output.strip()
    if value == "null":
        return "unset"
    return value if value in values else None


def _freezer_observation(output):
    if output is None:
        return None, None
    lines = _section([line for line in output.splitlines() if line.strip()], "CachedAppOptimizer settings")
    flags = [line.strip() for line in lines if line.lstrip().startswith("use_freezer=")]
    counts = [line.strip() for line in lines if line.lstrip().startswith("Apps frozen:")]
    enabled = None
    if len(flags) == 1 and flags[0] in ("use_freezer=true", "use_freezer=false"):
        enabled = flags[0] == "use_freezer=true"
    size = None
    if len(counts) == 1 and (count := re.fullmatch(r"Apps frozen: (0|[1-9][0-9]{0,5})", counts[0])):
        size = int(count[1])
    return enabled, size


def _freezer(shell, api):
    result = {"status": "unsupported", "global_setting": None, "device_config": None, "directive": "unknown",
              "activity_manager_enabled": None, "frozen_process_count": None}
    if api < 30:
        return result
    override = _known_setting(shell, {"enabled", "disabled", "device_default"},
                              "settings", "get", "global", "cached_apps_freezer")
    flag = _known_setting(shell, {"true", "false"}, "device_config", "get", "activity_manager_native_boot",
                          "use_freezer")
    directive = "unknown"
    if override == "enabled" or (override in ("device_default", "unset") and flag == "true"):
        directive = "enable"
    elif override == "disabled" or (override in ("device_default", "unset") and flag == "false"):
        directive = "disable"
    enabled, count = _freezer_observation(_read(shell, "dumpsys", "activity", "settings"))
    if enabled is not None or count is not None:
        status = "observed"
    else:
        status = "configured" if override is not None or flag is not None else "unavailable"
    return {"status": status, "global_setting": override, "device_config": flag, "directive": directive,
            "activity_manager_enabled": enabled, "frozen_process_count": count}


def _old_metadata(row):
    fields = {}
    for pair in row[3].split(","):
        key, separator, value = pair.strip().partition("=")
        if not separator or key not in ("status", "compilation_filter") or key in fields:
            return None
        fields[key] = value
    if fields.get("status") not in _ARTIFACT_STATES or fields.get("compilation_filter") not in _COMPILER_FILTERS:
        return None
    return fields


def _entries(output, package, legacy):
    if output is None:
        return []
    lines = [line for line in output.splitlines() if line.strip()]
    if legacy or (lines and lines[0].strip() == "Dexopt state:"):
        lines = _section(lines, "Dexopt state:")
    if not lines or lines[0].strip() != f"[{package}]":
        return []
    package_indent = _indent(lines[0])
    if any(_indent(line) <= package_indent for line in lines[1:]):
        return []

    entries = []
    path_indent = None
    secondary_indent = None
    last_isa = None
    for line in lines[1:]:
        level, value = _indent(line), line.strip()
        if value.startswith("[") and value.endswith("]") and PACKAGE_LINE.fullmatch(f"package:{value[1:-1]}"):
            return []
        if secondary_indent is not None and level > secondary_indent:
            continue
        secondary_indent = None
        if value == "known secondary dex files:":
            secondary_indent = level
            path_indent = None
            continue
        if legacy and (isa := re.fullmatch(rf"Instruction Set: ({_ISA})", value)):
            last_isa = isa[1]
            path_indent = None
            continue
        if value.startswith("path:"):
            path_indent = level if value.startswith("path: /") and len(value) <= 8192 else None
            continue
        if row := _ART_ROW.fullmatch(value):
            isa, compiler_filter, reason, primary = row.groups()
            if path_indent is None or level <= path_indent or compiler_filter not in _COMPILER_FILTERS:
                return []
            entries.append({"isa": isa, "compiler_filter": compiler_filter,
                            "reason": reason if reason in _REASONS else None,
                            "primary_abi": True if primary else None, "artifact_up_to_date": None})
        elif legacy and (row := _OLD_ROW.fullmatch(value)):
            isa = last_isa if row[1] == "status" else row[1]
            if path_indent is None or level < path_indent or isa is None or not (fields := _old_metadata(row)):
                return []
            entries.append({"isa": isa, "compiler_filter": fields["compilation_filter"], "reason": None,
                            "primary_abi": None, "artifact_up_to_date": fields["status"] == "kOatUpToDate"})
        elif "[status=" in value or "compilation_filter=" in value:
            return []
        if len(entries) > _MAX_ENTRIES:
            return []
    return entries


def _art(shell, api, package):
    legacy = api < 34
    backend = ("package_manager" if legacy else "art_service") if api >= 24 else None
    result = {"status": "not_requested", "backend": backend, "package": package, "entries": []}
    if package is None:
        return result
    if backend is None:
        return {**result, "status": "unsupported"}
    command = ("dumpsys", "package", package) if legacy else ("pm", "art", "dump", package)
    entries = _entries(_read(shell, *command), package, legacy)
    return {**result, "status": "observed" if entries else "unavailable", "entries": entries}


def launch_plan(api, art):
    """Choose a measurement path. An API number cannot identify the VM actually running."""
    generation = ("dalvik" if api < 19 else "kitkat_choice" if api <= 20 else
                  "art" if api <= 37 else "unknown")
    filters = {row["compiler_filter"] for row in art["entries"]}
    preview = (34 <= api <= 36 and art["status"] == "observed"
               and bool(filters) and filters <= {"verify", "extract", "quicken"})
    return {"runtime_generation": generation, "runtime_verified": False, "changes_authorised": False,
            "measure_separately": ["cold", "resume", "ready_for_input"],
            "pressure_check": "resource-scan" if 24 <= api <= 36 else "observe",
            "first_comparison": "resume_single_light_task" if api <= 23 else "compare_load_and_reload",
            "disposable_trial": "avd-plan" if 9 <= api <= 23 else "art-plan" if preview else None,
            "compiler_filter": "speed-profile" if preview else None,
            "recovery": "emulator_snapshot" if preview else
                        "verify_scale_or_next_launch" if 9 <= api <= 23 else "no_change"}


def profile(shell, api, package=None):
    """Report observable runtime state through the caller's pinned read-only shell."""
    if type(api) is not int or not 1 <= api <= 999:
        raise CheckupError("A valid Android API level is required for runtime diagnosis.")
    if package is not None and (
        not isinstance(package, str) or len(package) > 255 or not PACKAGE_LINE.fullmatch(f"package:{package}")
    ):
        raise CheckupError("Choose exactly one Android package for compilation inspection.")
    freezer = _freezer(shell, api)
    art = _art(shell, api, package)
    return {"schema_version": 1, "kind": "android_runtime_profile", "api_level": api, "live_writes": False,
            "freezer": freezer, "art": art, "launch_plan": launch_plan(api, art)}
