"""Checks for the private ADB server and two disposable load fixtures."""

import re
import xml.etree.ElementTree as ET


INPUT_MIB = 128
INPUT_PARTS = 128
INPUT_PAUSE_MS = 25
PACE_TAG = "paced-2m25-h4-local"
MAX_PEAK_AGE_MS = 1500  # Five nominal 300 ms pulse intervals.
INPUT_CRC32 = 1116822187
WORKER = "org.androbolic.acceptance"
PARTNER = "org.androbolic.turn"
TARGET = "com.android.documentsui"
FILES = TARGET + "/com.android.documentsui.files.FilesActivity"
APPS = {"files": FILES, "clock": "com.android.deskclock/.DeskClock"}


# All allocations in MiB. Keep a fixed working set and repeat the same warm-up
# sequence in each phase, including after package restoration.
PROFILES = {
    1536: (448, 436, (110, 164, 203, 225, 244, 258, 270, 280, 290, 300, 308, 316, 324, 332, 340,
                      348, 356, 364, 372, 380, 388, 396, 404, 412, 420, 428)),
    1280: (320, 308, (110, 164, 184, 203, 218, 228, 238, 248, 258, 268, 278, 288, 296, 304)),
}


STARTUP_ANR = re.compile(r"=Window\{[a-f0-9]+ u0 Application Not Responding: "
                         r"(com\.android\.(?:systemui|launcher3|phone)|android|system)\}")


def profile(ram, peak_mib):
    """Keep the original workload and the higher 1280 MiB guest peak as separate experiments."""
    if ram in PROFILES:
        steady, burst, warmups = PROFILES[ram]
        if peak_mib is None or peak_mib == burst:
            return PROFILES[ram]
        if ram == 1280 and peak_mib == 326:
            return steady, peak_mib, (*warmups, 312, 320)
    raise RuntimeError("No matching fixed RAM and foreground buffer profile.")


def boot_wait(window, xml):
    """Only during cold boot, before fixtures or observations. Never select Close."""
    if not STARTUP_ANR.fullmatch(window) or len(xml) > 1024 * 1024 or "<!" in xml:
        return None
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    buttons = [node for node in root.iter("node") if node.get("text") == "Wait" and node.get("package") == "android"
               and node.get("clickable") == node.get("enabled") == "true"]
    if root.tag != "hierarchy" or len(buttons) != 1:
        return None
    if (STARTUP_ANR.fullmatch(window)[1] != "com.android.systemui"
            and buttons[0].get("resource-id") != "android:id/aerr_wait"):
        return None
    bounds = re.fullmatch(r"\[(\d{1,3}),(\d{1,3})\]\[(\d{1,3}),(\d{1,3})\]", buttons[0].get("bounds", ""))
    if bounds:
        x, y, right, bottom = map(int, bounds.groups())
        if x < right <= 432 and y < bottom <= 768:
            return (x + right) // 2, (y + bottom) // 2
    return None


def endpoints(identifier):
    """Choose from the emulator console range and a separate ADB server range."""
    if not re.fullmatch("[0-9a-f]{32}", identifier):
        raise RuntimeError("Missing or invalid labtest ID.")
    return 5554 + 2 * (int(identifier[:4], 16) % 56), 20000 + int(identifier[4:8], 16) % 10000


def authorize(name, qemu, api, user, console, devices, *, serial):
    lines = devices.strip().splitlines()
    if (not re.fullmatch("and12-[a-f0-9]{10}", name) or (qemu, api, user) != ("1", "34", "0")
            or console.splitlines() != [name, "OK"] or len(lines) != 2 or lines[0] != "List of devices attached"):
        raise RuntimeError("Not the isolated API 34 guest.")
    parts = lines[1].split()
    ids = [p.split(":", 1)[1] for p in parts if p.startswith("transport_id:")]
    if (not re.fullmatch("emulator-[0-9]{4}", serial) or parts[:2] != [serial, "device"]
            or len(ids) != 1 or not re.fullmatch("[1-9][0-9]{0,15}", ids[0])):
        raise RuntimeError("Not the expected emulator transport.")
    return ids[0]


def _input_interval(ready_ms, input_window):
    if ready_ms is None or input_window is None:
        raise RuntimeError("Missing foreground input interval.")
    begin, end = input_window
    if not (0 < begin < end <= ready_ms and end - begin >= (INPUT_PARTS - 1) * INPUT_PAUSE_MS):
        raise RuntimeError("Short or inconsistent foreground input interval.")
    return begin, end


def heartbeat(log, token, pid, mib, elapsed_ms, *, ready_ms=None, input_window=None):
    """Match the worker's own pulses on the same guest clock as the foreground allocation."""
    def parse(row):
        hit = re.fullmatch(r"([a-f0-9]{32}) ([1-9][0-9]*) ([0-9]+) ([0-9]{1,14}) ([0-9]{1,14})"
                           rf" {PACE_TAG} ([1-9][0-9]{{0,13}})", row)
        if not hit or hit.groups()[:3] != (token, pid, str(mib)) or not -1000 <= elapsed_ms - int(hit[4]) <= 14000:
            raise RuntimeError("Lost or stale service heartbeat.")
        return int(hit[4]), int(hit[5]), int(hit[6])

    lines = [row for row in log.splitlines() if row.startswith(token + " ")]
    last = parse(lines[-1] if lines else "")
    if ready_ms is not None or input_window is not None:
        begin, end = _input_interval(ready_ms, input_window)
        # Guest uptime has centisecond precision. Older pulses are historical evidence only.
        if not -10 <= elapsed_ms - last[0] <= MAX_PEAK_AGE_MS:
            raise RuntimeError("Stale final reader pulse before return.")
        if len(lines) < 4:
            raise RuntimeError("Missing second reader pulse at peak load.")
        previous = parse(lines[-2])
        if previous[0] <= ready_ms:
            raise RuntimeError("The paced reader did not report twice at peak load.")
        read_mib(previous, last)
        # Match the same reader while the foreground task is processing the file.
        later = previous
        during = 0
        for line in reversed(lines[:-2]):
            point = parse(line)
            if point[0] <= begin:
                break
            read_mib(point, later)
            later = point
            if point[0] < end:
                during += 1
                if during == 2:
                    return last
        raise RuntimeError("Missing reader progress during foreground input.")
    return last


def read_mib(first, last, *, minimum=0):
    """One block is one complete 64 KiB MemoryFile read. The CRC loop does not count."""
    mib = (last[2] - first[2]) / 16
    if last[0] <= first[0]:
        raise RuntimeError("The paced reader timestamp did not advance.")
    if last[1] <= first[1]:
        raise RuntimeError("The paced reader CPU time did not advance.")
    if mib <= 0:
        raise RuntimeError("The paced reader block count did not advance.")
    if mib < minimum:
        raise RuntimeError("The paced reader did not cover the full buffer.")
    return mib


def cpu_percent(first, last):
    elapsed, cpu = last[0] - first[0], last[1] - first[1]
    if min(elapsed, cpu) <= 0:
        raise RuntimeError("The service stopped doing CPU work.")
    return round(100 * cpu / elapsed, 2)


def _worker_reason(log, pid, uid):
    start = f"Kill '{WORKER}' ({pid}), uid {uid}, "
    rows = [line[len(start):] for line in log.splitlines() if line.startswith(start)]
    if len(rows) != 1:
        return None
    hit = re.fullmatch(r"oom_score_adj -?[0-9]{1,4} to free [0-9]+kB rss, [0-9]+kB swap; reason: (.+)", rows[0])
    return hit[1] if hit else None


def low_swap_detail(log, pid, uid):
    """Report only a fixed watermark category and the two guest KiB counts."""
    reason = _worker_reason(log, pid, uid)
    m = re.fullmatch(r"(min|low|high) watermark is breached and swap is low "
                     r"\(([0-9]{1,10})kB < ([0-9]{1,10})kB\)", reason or "")
    if m and int(m[2]) < int(m[3]):
        return m[1], int(m[2]), int(m[3])
    return None


def worker_signal(log, pid, uid):
    """Optional AOSP context for a verified service loss. Never return raw log fields."""
    detail = _worker_reason(log, pid, uid)
    if detail is None:
        return None
    level = r"(?:min|low|high) watermark is breached and "
    categories = {
        "device is not responding": "critical_stall",
        "min watermark is breached even after kill": "pressure_after_kill",
        level + r"thrashing \([0-9]+%\)": "cache_thrashing",
        r"device is in direct reclaim and thrashing \([0-9]+%\)": "direct_reclaim",
        level + r"swap is low \([0-9]+kB < [0-9]+kB\)": "low_swap",
        level + r"swap utilization is high \([0-9]+% > [0-9]+%\)": "high_swap_use",
        r"device is low on swap \([0-9]+kB < [0-9]+kB\) and thrashing \([0-9]+%\)": "swap_thrashing",
        r"filecache is low \([0-9]+kB < [0-9]+kB\) after thrashing": "low_filecache",
    }
    return next((reason for pattern, reason in categories.items() if re.fullmatch(pattern, detail)), None)


def paging_delta(first, last):
    """Optional guest-wide /proc/vmstat counters over a phase. Never classify an app exit from them."""
    names = ("pgmajfault", "workingset_refault_file", "pswpin", "pswpout")
    snapshots = []
    for text in (first, last):
        values = {}
        for line in text.splitlines():
            fields = line.split()
            if not fields or fields[0] not in names:
                continue
            if (len(fields) != 2 or fields[0] in values or not re.fullmatch(r"[0-9]{1,20}", fields[1])
                    or int(fields[1]) >= 2**64):
                return None
            values[fields[0]] = int(fields[1])
        if len(values) != len(names):
            return None
        snapshots.append(values)
    start, end = snapshots
    changes = {name: end[name] - start[name] for name in names}
    return changes if min(changes.values()) >= 0 else None


def check_burst(log, token, mib, ready_ms, input_window):
    begin, end = _input_interval(ready_ms, input_window)
    events = [row for row in log.splitlines() if row.startswith(token + " ")]
    expected = [f"{token} input {INPUT_MIB << 20} {INPUT_CRC32} parts {INPUT_PARTS} pause {INPUT_PAUSE_MS}",
                f"{token} ready {mib} {ready_ms} from {begin} until {end}", f"{token} released"]
    if events != expected:
        raise RuntimeError("Incomplete, expired or repeated foreground allocation or file read.")
