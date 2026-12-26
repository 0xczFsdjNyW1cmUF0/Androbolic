"""Read-only hardware observations and workload-specific reuse plans."""

import re

from . import firmware_catalog, workload
from .adb_tools import CheckupError
from .debloat import INVENTORY_LINE
from .performance import _online_cpus, _read


DEVICE_CHECKS = {
    "unknown": (), "phone": ("calls", "notifications", "alarm"),
    "tablet": ("media", "network"), "tv": ("remote-buttons", "hdmi-input", "media", "casting"),
    "box": ("remote-buttons", "hdmi-output", "media", "casting", "network"),
    "head-unit": ("media", "bluetooth-audio", "camera", "navigation", "steering-controls"),
    "reader": ("remote-buttons",), "watch": ("notifications", "alarm"),
    "player": ("media", "bluetooth-audio"), "navigator": ("navigation",),
    "terminal": ("network", "camera", "payments"), "panel": ("network", "notifications"),
}
# The owner chooses the workload. A firmware hint can add checks, never authorise an action.
WORKLOADS = {
    "everyday": ((), "Repeat the same app switch until the target accepts input.",
                 "Compare a cold launch with a return to the same screen. Check for reloads."),
    "music": (("media", "bluetooth-audio"), "Measure time to the first audible sample of a local track.",
              "Compare local playback with streaming. Keep audio services and test screen-off playback."),
    "reading": ((), "Time the same page turn in a local book.",
                "Compare a text-only book with the same illustrated page. Check page keys and saved position."),
    "photo-frame": (("media",), "Measure time to display a full local image.",
                    "Try a display-sized copy. Keep originals and check image quality and heat."),
    "navigation": (("navigation", "media"), "Time the same offline route calculation while parked.",
                   "Compare cached maps and local guidance. Check GPS, spoken directions and audio focus."),
    "dashboard": (("network", "notifications"), "Time a refresh of the same panel and the next input.",
                  "Compare a single panel with the full layout. Check updates, alarms and touch controls."),
    "playback": (("media",), "Time playback of the same local video until the first frame.",
                 "Compare two resolutions of the same clip and check frame drops and audio sync."),
    "reference": ((), "Time a lookup until the same result can be read offline.",
                  "Try a local text index. Verify the same matches and keep the original collection."),
    "resume": ((), "Time returning to a saved document until it accepts input.",
               "Use Home to leave the app open and resume it. Record any reload separately."),
    "kiosk": (("network",), "Time one repeatable, non-production task in the approved application.",
              "Preserve device management and verify peripherals and offline recovery with the administrator."),
}
HINTS = {"tv": "tv", "tablet": "tablet", "automotive": "head-unit", "watch": "watch"}
ABIS = {"armeabi", "armeabi-v7a", "arm64-v8a", "x86", "x86_64", "mips", "mips64", "riscv64"}


def arguments(parser):
    parser.add_argument("--purpose", choices=WORKLOADS, help="task to preserve and measure")
    parser.add_argument("--device-type", choices=DEVICE_CHECKS, help="owner-selected device class")


def review_checks(*, device_type=None, purpose=None):
    """Augment an owner review with explicitly requested functions, without probing a device."""
    if device_type is None and purpose is None:
        return ()
    return tuple(plan({}, purpose, device_type)["keep_functions"])


def _number(text, pattern, maximum):
    values = re.findall(pattern, text, re.M)
    if len(values) == 1 and int(values[0]) <= maximum:
        return int(values[0])


def _storage(read):
    from .observation import data_disk

    direct = data_disk(read("cat", "/proc/mounts"))
    known = {"mmcblk0": "mmc_block", "mmcblk1": "mmc_block", "sda": "sd_block", "vda": "virtio",
             "nvme0n1": "nvme"}
    # Probe only fixed paths. Neither a partition path nor a scheduler from Android is a shell operand.
    kind = known.get(direct)
    if kind == "mmc_block":
        attr = ("/sys/block/mmcblk0/device/type" if direct == "mmcblk0" else "/sys/block/mmcblk1/device/type")
        kind = {"MMC": "mmc", "SD": "sd_card"}.get(read("cat", attr), kind)
    schedulers = {}
    for disk in known:
        if disk != direct and (schedulers or disk not in ("mmcblk0", "sda", "vda")):
            continue
        row = read("cat", f"/sys/block/{disk}/queue/scheduler")
        names = re.findall(r"\[([a-z0-9-]{1,24})\]", row)
        if len(names) == 1 and names[0] in ("none", "noop", "deadline", "mq-deadline", "bfq", "cfq", "kyber"):
            schedulers[disk] = names[0]
    return kind, schedulers.get(direct), next(iter(schedulers.values()), None)


def form_factors(characteristics):
    return sorted({HINTS[hint] for hint in characteristics.split(",") if hint in HINTS})


def observe(shell, api):
    def read(*args):
        return _read(shell, *args)

    def prop(name):
        return read("getprop", name)

    types = form_factors(prop("ro.build.characteristics"))
    abi = prop("ro.product.cpu.abi")
    if abi not in ABIS:
        abi = prop("ro.product.cpu.abilist").split(",")[0]
    processors = re.findall(r"^Processor[ \t]*:[ \t]*(.*)$", read("cat", "/proc/cpuinfo"), re.M)
    arch = re.match(r"ARMv([5678])(?:TEJ|TE|[lb])?\b", processors[0]) if len(set(processors)) == 1 else None
    online = _online_cpus(read("cat", "/sys/devices/system/cpu/online"))
    disk, data_scheduler, scheduler = _storage(read)
    processes = read("ps").splitlines()
    process_count = None
    if (len(processes) > 1 and processes[0].split()[:3] == ["USER", "PID", "PPID"]
            and all(re.match(r"^\s*\S+\s+\d+\s+\d+\s+", line) for line in processes[1:])):
        process_count = len(processes) - 1
    runtimes = {prop("persist.sys.dalvik.vm.lib.2"), prop("persist.sys.dalvik.vm.lib")} - {""}
    runtime = next(iter(runtimes)) if len(runtimes) == 1 else None
    mem = read("cat", "/proc/meminfo")
    free = _number(mem, r"^MemFree:[ \t]+([0-9]{1,14}) kB[ \t]*$", 2**48)
    total = None
    if sum(line.lstrip().startswith("MemTotal:") for line in mem.splitlines()) == 1:
        total = _number(mem, r"^MemTotal:[ \t]+([0-9]{1,14}) kB[ \t]*$", 2**48) or None
    gpu = re.fullmatch(r"([0-9]{1,16})\s+([0-9]{1,16})", read("cat", "/sys/class/kgsl/kgsl-3d0/gpubusy"))
    busy = None
    if gpu and 0 <= int(gpu[1]) <= int(gpu[2]) and int(gpu[2]):
        busy = round(100 * int(gpu[1]) / int(gpu[2]), 1)
    battery = read("dumpsys", "battery")
    temperature = _number(battery, r"^[ \t]*temperature: (-?[0-9]{1,4})[ \t]*$", 1000)
    count = None
    if api is not None and api < 24:
        # Legacy pm may not support user selection. Do not expose package names or infer roles.
        lines = read("pm", "list", "packages").splitlines()
        if lines and all(INVENTORY_LINE.fullmatch(line) for line in lines):
            count = len(set(lines))
    animation = None
    if api is not None and api >= 17:
        value = read("settings", "get", "global", "window_animation_scale")
        if re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,4})?", value):
            animation = float(value)
    return {
        "form_factors": types, "abi": abi if abi in ABIS else None,
        "cpu_arch": "armv" + arch[1] if arch else None,
        "online_cpus": online if online is not None and 1 <= online <= 4096 else None,
        "data_disk": disk, "data_scheduler": data_scheduler,
        "io_scheduler": scheduler, "process_count": process_count,
        "runtime": {"libdvm.so": "dalvik", "libart.so": "art", "libartd.so": "art"}.get(runtime),
        "free_ram_kib": free if total and free is not None and free <= total else None,
        "total_ram_kib": total,
        "gpu_busy_percent": busy, "package_count": count, "window_animation_scale": animation,
        "battery_temperature_c": temperature / 10 if temperature is not None and temperature >= -500 else None,
    }


def plan(profile, purpose=None, device_type=None, observations=None, *, ram_mib=None):
    purpose = purpose or "everyday"
    if purpose not in WORKLOADS or device_type is not None and device_type not in DEVICE_CHECKS:
        raise CheckupError("Choose a known device class and reuse task.")
    observed = observations or {}
    hints = observed.get("form_factors", [])
    selected = device_type or (hints[0] if len(hints) == 1 else "unknown")
    functions, task, experiment = WORKLOADS[purpose]
    preserve = {"home", *functions, *DEVICE_CHECKS[selected]}
    for hint in hints:
        preserve.update(DEVICE_CHECKS[hint])
    api = profile.get("api_level")
    capabilities = profile.get("capabilities", {})
    if profile.get("storage") is not None and not isinstance(profile["storage"], dict):
        raise CheckupError("Invalid storage evidence in device profile.")
    recommendations = []

    def suggest(action, reason, check):
        recommendations.append({"action": action, "reason": reason, "check": check})

    if (profile.get("storage") or {}).get("below_phone_guidance_percent") is True:
        suggest("review_storage", "Less than 10% of /data is free (phone guidance).",
                "Review large personal files locally and verify backups. Measure launch time separately.")
    if capabilities.get("zram_active") is True:
        suggest("performance", "An active zRAM swap device is visible.",
                "Compare memory pressure during app switches. Occupied swap alone is inconclusive.")
    if capabilities.get("cpu_policies_visible") is True:
        suggest("kernel-profile", "The kernel advertises CPU governors.",
                "Check available policies, permissions and temperature. Keep frequency and thermal limits.")
    if observed.get("gpu_busy_percent") is not None:
        suggest("compare_rendering", "A KGSL busy counter was readable.",
                "Repeat the same scroll at two content resolutions. A single interval cannot prove a GPU bottleneck.")
    if observed.get("io_scheduler"):
        suggest("compare_local_io", "A block scheduler was reported on a common disk.",
                "Compare opening the same local file twice. Verify the backing disk before attributing delays.")
    if observed.get("process_count"):
        suggest("review_background", "A process list was readable.",
                "Compare the same operation before and after closing an optional foreground app. Keep core services.")
    if observed.get("battery_temperature_c") is not None:
        suggest("compare_temperature", "The battery reports a temperature.",
                "Compare the same workload cool and warm. This is not a CPU temperature or a throttle reading.")
    if api is not None and 24 <= api <= 36:
        if (observed.get("window_animation_scale") or 0) > 0.5:
            suggest("tune-plan", "An explicit window scale exceeds 0.5.",
                    "Check WindowManager and exact rollback. Time transitions separately from readiness.")
        suggest("cleanup-plan", "This API permits a guarded shortlist.",
                "Protect all required handlers. Verify the app, user, build and active receipts first.")
    else:
        suggest("manual_review", "No approved live package backend for this release.",
                "Use offline content where practical. Review optional apps in Android settings with the owner.")
    return {
        "live_writes": False, "speedup_measured": False, "device_type": selected, "purpose": purpose,
        "keep_functions": sorted(preserve), "task": task, "experiment": experiment,
        "workload": workload.plan(api, purpose, selected, observed, ram_mib),
        "emulator_observations": firmware_catalog.catalogue(api)["observations"] if api else [],
        "observations": observed, "recommendations": recommendations,
        "unknown": ["app_dependencies", "device_functions", "hardware_performance", "firmware_safety"],
        "trial": ["before", "after", "restored"],
    }
