"""System cleanup under reproducible load. Disposable, explicitly named AVDs only."""
from contextlib import contextmanager
import json
import math
import os
import re
from statistics import median
import time
from uuid import uuid4

PACKAGE = "org.androbolic.acceptance"
AVD = "androbolic-pressure-ci"


def evaluate(series):
    """Two independent A/B/A cycles. Never discard overlaps, outliers or recovery drift."""
    if len(series) != 2 or any(len(cycle) != 3 for cycle in series):
        raise ValueError("two complete cycles required")
    gain, separated, returned = [], [], []
    for before, after, restored in series:
        for phase in (before, after, restored):
            if len(phase) != 5 or any(type(n) is not int or not 0 < n <= 600000 for n in phase):
                raise ValueError("five valid samples required")
        gain.append(round(100 * (1 - median(after) / median(before)), 1))
        separated.append(max(after) < min(min(before), min(restored)))
        returned.append(min(before) <= median(restored) <= max(before))
    return dict(gain_percent=gain, separated=separated, returned=returned,
                repeatable=all(separated + returned))


def timing_targets(series):
    """Report timing alone. Do not infer use under pressure or working owner functions."""
    result = evaluate(series)
    gains = []
    for before, after, restored in series:
        fastest = min(min(before), min(restored)) - 10
        lower = fastest - max(after) - 10
        gains.append((fastest, lower))
    result["timing_error_ms"] = 10
    result["conservative_gain_ms"] = [lower for _, lower in gains]
    for target in (15, 20):
        result[f"target_{target}_percent"] = result["repeatable"] and all(
            fast > 0 and 100 * lower >= target * fast for fast, lower in gains)
    return result


def switch_wait(output, package, component, *, recreated=False):
    """am start -W wall time in the guest. The caller also checks foreground, task and PID."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    states = [line for line in lines if line.startswith("LaunchState:")]
    activities = [line for line in lines if line.startswith("Activity:")]
    waits = [line for line in lines if line.startswith("WaitTime:")]
    warning = "Warning: Activity not started, its current task has been brought to the front"
    expected = "LaunchState: COLD" if recreated else "LaunchState: HOT"
    if (not lines or lines[-1] != "Complete" or lines.count("Complete") != 1
            or [line for line in lines if line.startswith("Status:")] != ["Status: ok"]
            or any("Error:" in line or "Warning:" in line and line.rstrip(".") != warning for line in lines)
            or states not in ([], [expected], ["LaunchState: UNKNOWN (0)"])
            or len(activities) > 1 or len(waits) != 1):
        raise ValueError("unverified task switch result")
    if activities:
        value = re.fullmatch("Activity: " + re.escape(package) + r"/([\w.$]+)", activities[0])
        if not value or canonical(package, value[1]) != canonical(package, component):
            raise ValueError("task switch component changed")
    elapsed = re.fullmatch(r"WaitTime: ([1-9][0-9]{0,5})", waits[0])
    if not elapsed or int(elapsed[1]) > 600000:
        raise ValueError("invalid wait time")
    return int(elapsed[1])


def validate_window(row):
    # Only public, bounded aggregates may reach the job log.
    limit = 2 ** 64 - 1
    bounds = {k: (0, limit) for k in ("reads", "writes", "swap_in_pages", "swap_out_pages", "major_faults")}
    bounds.update(zram_change_kib=(-limit, limit), new_low_memory_reports=(0, 1024),
                  start_level=(0, 100), end_level=(0, 100), start_deci_c=(-500, 1000), end_deci_c=(-500, 1000))
    fields = {"seconds", "elapsed_ms", "charge_used_uah", "start_power", "end_power",
              "disk_source", "mean_read_ms", "mean_write_ms", *bounds}
    if (not isinstance(row, dict) or set(row) != fields
            or type(row["seconds"]) is not int or row["seconds"] != 5 or type(row["elapsed_ms"]) is not int
            or not 4980 <= row["elapsed_ms"] <= 6000 or row["charge_used_uah"] is not None
            or row["disk_source"] not in (None, "data_device", "single_block_device")
            or any(row[k] is not None and type(row[k]) is not bool for k in ("start_power", "end_power"))
            or any(row[k] is not None and (type(row[k]) is not int or not low <= row[k] <= high)
                   for k, (low, high) in bounds.items())):
        raise ValueError("unexpected short observation or identifying field")
    for op in ("read", "write"):
        count, mean = row[op+"s"], row["mean_"+op+"_ms"]
        if ((count is None) != (row["disk_source"] is None) or bool(count) != (mean is not None)
                or mean is not None and (type(mean) not in (float, int) or not 0 <= mean <= limit)):
            raise ValueError("invalid short I/O observation")


def measurement(output, package, inside=False, *, setup=False):
    lines = output.replace("\r", "").splitlines()

    def field(name):
        entries = [v[len(name) + 2:] for v in lines if v.startswith(name + ": ")]
        if len(entries) != 1:
            raise ValueError("missing or duplicate " + name)
        return entries[0]

    state = [v for v in lines if v.startswith("LaunchState:")]
    activity = re.fullmatch(re.escape(package) + r"/([a-zA-Z0-9_.$]+)", field("Activity"))
    value = field("TotalTime")
    if (field("Status") != "ok" or not activity or "Warning:" in output or "Error:" in output
            or (state and state not in (["LaunchState: WARM"], ["LaunchState: HOT"]) and inside)
            or (state and not inside and state != ["LaunchState: COLD"]
                and not (setup and state == ["LaunchState: WARM"]))
            or not re.fullmatch(r"[1-9]\d{0,5}", value) or int(value) > 600000):
        raise ValueError("Activity startup not verified")
    return int(value), activity[1]


def memory_source(text, api):
    source = "mem_available"
    if api == 25 and not re.search(r"^MemAvailable:", text, re.M):
        source = "free_plus_file_pages"
    memory(text, source)
    return source


def memory(text, source="mem_available"):
    def read(field):
        rows = [s for s in text.splitlines() if s.startswith(field + ":")]
        match = re.fullmatch(re.escape(field) + r":[ \t]+(\d{1,10}) kB", rows[0]) if len(rows) == 1 else None
        if not match:
            raise ValueError("invalid " + field)
        return int(match[1])
    total = read("MemTotal")
    if source == "free_plus_file_pages" and not re.search(r"^MemAvailable:", text, re.M):
        # A separate proxy for old kernels. Cached includes the worker's shared pages.
        available = read("MemFree") + read("Active(file)") + read("Inactive(file)")
    elif source == "mem_available":
        available = read("MemAvailable")
    else:
        raise ValueError("memory source changed")
    if not 0 < available <= total:
        raise ValueError("invalid available memory")
    return total // 1024, available // 1024


def verify_snapshots(readings, total, source):
    if set(readings) != {"before", "after", "restored"}:
        raise ValueError("missing trial phase")
    for snapshot in readings.values():
        if ((snapshot["total_kib"] or 0) // 1024 != total
                or source == "mem_available" and snapshot["available_kib"] is None):
            raise ValueError("resource snapshot does not match guest capabilities")


def verify_suggestion(result, *, unused=True):
    rows = [r for r in result["findings"] if r["package"] == PACKAGE]
    if result.get("live_writes") is not False or len(rows) != 1:
        raise ValueError("fixture not uniquely identified by a read-only scan")
    row = rows[0]
    expected = ("cleanup-plan",) if unused else (None, "background-plan")
    cpu = row.get("cpu_percent", [])
    if (row.get("next_plan") not in expected or "sustained_cpu" not in row.get("reasons", [])
            or len(cpu) != 3 or not all(type(v) in (float, int) and math.isfinite(v) and v >= 10 for v in cpu)):
        raise ValueError("no verified sustained CPU evidence or unexpected action")
    return row


def guided(guest, choice, *, unused):
    """Verify guide on this exact controlled competitor, before requesting a separate lab plan."""
    guest.guard()
    options = ("--keep-function", "home", "--keep-function", "notifications")
    extra = ("--unused-package", PACKAGE) if unused else ()
    result = guest.host.cli("guide", choice, "--symptom", "app", *options, *extra)
    guest.check_state(False)
    guest.heartbeat()
    row = result.get("recommendation")
    probe = result.get("recovery_check")
    risks = ["app_unavailable", "delayed_notifications"] if unused else ["delayed_notifications", "delayed_sync"]
    steps = ["record_baseline", "cleanup-plan" if unused else "background-plan", "owner_approval",
             "cleanup" if unused else "background", "trial-report", "rollback", "rollback-check"]
    if (not isinstance(probe, dict) or probe.get("original_readable") is not True
            or probe.get("home_resolved") is not True or probe.get("journal_roundtrip") is not True
            or probe.get("device_writes") is not False or probe.get("rollback_verified") is not False
            or not isinstance(row, dict) or row.get("risks") != risks or result.get("steps") != steps
            or row.get("expected_effect") != ("stop_optional_work" if unused else "reduce_background_cpu")):
        raise ValueError("incomplete recovery rehearsal, risk or approval information")
    if (result.get("live_writes") is not False or result.get("speedup_measured") is not False
            or result.get("hardware_qualified") is not False or result.get("requires_owner_approval") is not True
            or result.get("recovery") != [] or result.get("home_resolution") != "verified"
            or result.get("api_level") != guest.api or result.get("next_step") != "record_baseline"
            or not {"home", "notifications"} <= set(result.get("keep_functions", []))
            or "plan_id" in result or not isinstance(row, dict) or "plan_id" in row
            or row.get("rollback") != "rollback" or row.get("requires_baseline") is not True
            or row.get("decision") != ("confirm_unused_app" if unused else "check_notifications_and_sync")
            or row.get("next_plan") != ("cleanup-plan" if unused else "background-plan")):
        raise ValueError("unexpected guided action or missing evidence on the disposable guest")
    verify_suggestion({"findings": [row], "live_writes": result["live_writes"]}, unused=unused)
    sizes, sources = row.get("pss_kib"), row.get("pss_sources")
    allowed = ("compact",) if guest.api == 25 else ("compact", "local_summary")
    if (not isinstance(sizes, list) or not isinstance(sources, list) or len(sizes) != 2 or len(sources) != 2
            or any((source is not None or size is not None)
                   and (source not in allowed or type(size) is not int or size < 0)
                   for size, source in zip(sizes, sources))):
        raise ValueError("unverified memory source in the CPU recommendation")
    print("RC_GUIDE_MEMORY", guest.api, json.dumps(dict(kib=sizes, sources=sources)))
    print("PASS RC guided CPU attribution", guest.api, row["next_plan"], row["cpu_percent"])
    return tuple(value for name in result["keep_functions"] for value in ("--keep-function", name))


@contextmanager
def disabled(cli, choice, guard, options=()):
    guard()
    plan = cli("cleanup-plan", choice, PACKAGE, *options)
    if plan["action"] != "disable-user" or plan["previous_state"] not in ("enabled", "default"):
        raise ValueError("unexpected cleanup action")
    guard()
    def restore(receipt_id):
        guard()
        result = cli("rollback", choice, receipt_id)
        if result["status"] != "restored" or result["restored_state"] != plan["previous_state"]:
            raise ValueError("wrong restored package state")

    try:
        receipt = cli("cleanup", choice, PACKAGE, *options, "--confirm", plan["plan_id"])
        if (not isinstance(receipt, dict) or receipt.get("status") != "disabled"
                or not isinstance(receipt.get("receipt"), str) or not receipt["receipt"].strip()):
            raise ValueError("disable not verified")
    except (RuntimeError, ValueError, KeyboardInterrupt):
        guard()
        active = cli("cleanup-plan", choice)
        if isinstance(active, dict) and "active_receipt" in active:
            if (not isinstance(active["active_receipt"], str) or not active["active_receipt"].strip()
                    or active.get("outcome") != "verified" or active.get("package") != PACKAGE
                    or "operation" in active or "recovery_blocked" in active):
                raise RuntimeError("unverified cleanup outcome, discard disposable guest")
            restore(active["active_receipt"])
        raise
    try:
        yield
    finally:
        restore(receipt["receipt"])


def pulse(text, token, pid, mb, *, stream=False):
    entries = [v for v in text.splitlines() if v.startswith(token + " ")]
    suffix = " stream" + r" ([1-9]\d{0,12})" * 4 if stream else ""
    match = re.fullmatch(r"[a-f0-9]{32} ([1-9]\d*) (\d{1,4}) (\d{1,14}) (\d{1,14})" + suffix,
                         entries[-1]) if entries else None
    if not match or match[1] != pid or int(match[2]) != mb:
        raise ValueError("background process, mode or allocation changed")
    return tuple(map(int, match.groups()[2:]))


def cpu_percent(first, last):
    wall, cpu = last[0] - first[0], last[1] - first[1]
    if (wall <= 0 or cpu < 0 or len(first) != len(last) or len(first) not in (2, 6)
            or any(end <= start for start, end in zip(first[2:], last[2:]))):
        raise ValueError("missing or stale load heartbeat")
    return (1000 * cpu // wall) / 10


def phase_evidence(row, total, *, loaded):
    values, cpu = row.get("available_mib"), row.get("cpu_percent")
    return (isinstance(values, list) and len(values) == 5
            and all(type(value) is int and 0 < value <= total for value in values)
            and type(cpu) in (float, int) and math.isfinite(cpu)
            and (cpu >= 10 and 4 * (median(values) + 1) <= total if loaded else cpu == 0))


def pressure_verified(cycles, total):
    """Allow for rounding down to MiB on both sides of each comparison."""
    if not cycles or type(total) is not int or total <= 0:
        return False
    for cycle in cycles:
        if len(cycle) != 3 or not all(phase_evidence(row, total, loaded=i != 1)
                                     for i, row in enumerate(cycle)):
            return False
        before, disabled_row, restored = cycle
        free = median(disabled_row["available_mib"])
        if any(10 * (free - median(row["available_mib"]) - 1) < total + 1 for row in (before, restored)):
            return False
    return True

def canonical(package, name):
    name = package + name if name.startswith(".") else name
    if package == "com.android.settings" and name == "com.android.settings.homepage.SettingsHomepageActivity":
        return "com.android.settings.Settings"
    return name


def resumed(text, package, component, *, identity=False):
    if "Permission Denial" in text or "DUMP TIMEOUT" in text:
        raise ValueError("unavailable resumed activity")
    for label in (r"topResumedActivity=", r"mResumedActivity[:=] *", r"mFocusedActivity[:=] *"):
        rows = re.findall(r"^[ \t]*" + label + r"([^\r\n]*)", text, re.M)
        if rows:
            break
    record = re.fullmatch(r"ActivityRecord\{([0-9a-f]+) u0 " + re.escape(package) + r"/([\w.$]+) t([0-9]+)\}",
                          rows[0].rstrip()) if len(rows) == 1 else None
    if not record or canonical(package, record[2]) != canonical(package, component):
        raise ValueError("resumed activity differs from launch")
    return (record[1], record[3]) if identity else record[3]


def focus(text, package, component):
    if ("Permission Denial" in text or "DUMP TIMEOUT" in text
            or re.search(r"^[ \t]*ANR time:", text, re.M)
            or "WINDOW MANAGER LAST ANR" in text and "<no ANR has occurred since boot>" not in text):
        raise ValueError("unavailable window focus")
    rows = re.findall(r"^[ \t]*mCurrentFocus\b([^\r\n]*)", text, re.M)
    window = re.fullmatch(r"=Window\{[0-9a-f]+ u0 " + re.escape(package) + r"/([a-zA-Z0-9_.$]+)\}",
                          rows[0]) if len(rows) == 1 else None
    if not window or canonical(package, window[1]) != canonical(package, component):
        raise ValueError("target screen not in foreground")


def verify_screens(ids, activities, expected):
    if not ids[0] or ids[0] != ids[1] or activities[0] == activities[1] or activities != expected:
        raise ValueError("app restarted or screen pair changed")


def tasks_for(inventory, api):
    packages = set(inventory.splitlines())
    settings = "com.android.settings"
    tasks = {"settings": (settings, ("-a", "android.settings.SETTINGS", "-p", settings),
                          ("-a", "android.settings.DISPLAY_SETTINGS", "-p", settings))}
    for files in ("com.android.documentsui", "com.google.android.documentsui"):
        if "package:" + files in packages:
            activity = "com.android.documentsui." + ("files." if api >= 26 else "") + "FilesActivity"
            tasks["files"] = (files, ("-a", "android.intent.action.MAIN", "-n", files + "/" + activity),
                              ("-a", "android.intent.action.OPEN_DOCUMENT", "-t", "text/plain", "-c",
                               "android.intent.category.OPENABLE", "-p", files))
            break
    return tasks


class Trial:
    def __init__(self, host, api, avd):
        self.host = host
        self.api = api
        if avd != AVD or api not in (25, 34) or host.PACKAGE != PACKAGE:
            raise ValueError("unsupported disposable guest")
        self.boot = self.read("cat", "/proc/sys/kernel/random/boot_id")
        if not re.fullmatch(r"[a-f0-9-]{36}", self.boot):
            raise ValueError("missing boot identity")
        self.guard()
        self.home = host.home_component()
        raw = self.read("cat", "/proc/meminfo")
        self.source = memory_source(raw, api)
        self.total, _ = memory(raw, self.source)
        self.tasks = tasks_for(self.read("pm", "list", "packages"), api)
        print("Memory source:", self.source, "tasks:", list(self.tasks))
        self.screens = {}
        self.switches = []
        self.token = self.worker = None

    def read(self, *args):
        return self.host.shell(*args).stdout.strip()

    def guard(self):
        names = self.host.invoke("adb", "-s", self.host.SERIAL, "emu", "avd", "name").stdout.splitlines()
        if (not names or names[0] != AVD or self.read("getprop", "ro.kernel.qemu") != "1"
                or self.read("getprop", "ro.build.version.sdk") != str(self.api)
                or self.read("cat", "/proc/sys/kernel/random/boot_id") != self.boot
                or self.read("am", "get-current-user") != "0"):
            raise ValueError("guest changed")

    def available(self):
        total, available = memory(self.read("cat", "/proc/meminfo"), self.source)
        if self.total != total:
            raise ValueError("guest memory changed")
        return available

    def pid(self, package):
        result = self.host.shell("pidof", package, check=False)
        text = result.stdout.strip()
        if result.returncode == 1 and not text and not result.stderr.strip():
            return None
        if result.returncode or not re.fullmatch(r"[1-9]\d+", text):
            raise ValueError("process identity unavailable")
        return text

    def await_exit(self, package):
        # ActivityManager can return while the old process is being reaped.
        # Never launch a new timed Activity until the previous process is gone.
        for _ in range(20):
            if self.pid(package) is None:
                return
            time.sleep(.25)
        raise ValueError("process still running after stop")

    def heartbeat(self):
        pid = self.pid(PACKAGE)
        if not pid or pid != self.worker:
            raise ValueError("load process lost")
        return pulse(self.read("logcat", "-d", "-v", "raw", "-s", "LabLoad:I"),
                     self.token, pid, self.mb, stream=self.stream)

    def start_worker(self, *, cpu=True, note_op=False, stream=False):
        self.guard()
        if stream and (not cpu or self.mb < 64):
            raise ValueError("streaming requires CPU and four memory chunks")
        self.stream = stream
        if self.pid(PACKAGE):
            raise ValueError("load already active")
        self.token = uuid4().hex
        # This trampoline finishes without drawing. Wait for the worker's
        # matching run marker, not a window that Nougat may never draw.
        self.read("am", "start", "-n", PACKAGE + "/.Pressure", "--es", "run", self.token,
                  "--ei", "mb", str(self.mb), "--ez", "cpu", str(cpu).lower(),
                  "--ez", "note_op", str(note_op).lower(), "--ez", "stream", str(stream).lower())
        for _ in range(45):
            time.sleep(1)
            text = self.read("logcat", "-d", "-v", "raw", "-s", "LabLoad:I")
            if self.token + " " in text:
                self.worker = self.pid(PACKAGE)
                pulse(text, self.token, self.worker, self.mb, stream=stream)
                return
        raise ValueError("load did not become ready")

    def check_state(self, disabled_now):
        self.guard()
        expected = 3 if disabled_now else self.original
        if (self.host.package_state() != expected or self.host.is_disabled() != disabled_now
                or self.host.home_component() != self.home):
            raise ValueError("package state or Home changed")
        if disabled_now:
            self.await_exit(PACKAGE)

    def sample(self, task):
        package, initial, action = self.tasks[task]
        if self.api == 25:
            # Nougat can already have a process again by the first pidof after
            # force-stop. Ask ActivityManager to stop and launch together.
            if task == "settings":
                initial = ("-n", "com.android.settings/.Settings")
            initial = ("-S", *initial)
            previous = self.pid(package)
        else:
            self.read("am", "force-stop", "--user", "0", package)
            self.await_exit(package)
            previous = None
        times, screens, ids = [], [], []
        for inside, args in enumerate((initial, action)):
            output = self.read("am", "start", "-W", "--user", "0", *args)
            try:
                duration, component = measurement(output, package, inside)
            except ValueError:
                flags = {s: s in output for s in ("Status: ok", "TotalTime:", "Warning:", "Error:",
                                                   "COLD", "WARM", "HOT", "Activity: " + package + "/")}
                print("Unconfirmed launch:", task, "internal" if inside else "cold", flags)
                raise
            times.append(duration)
            screens.append(canonical(package, component))
            ids.append(self.pid(package))
            if not inside and (not ids[0] or ids[0] == previous):
                raise ValueError("old process retained or cold start not verified")
            time.sleep(.45)
            for attempt in range(5):
                try:
                    # The full Android 14 dump can also contain a past ANR snapshot.
                    windows = (self.read("dumpsys", "window", "displays") if self.api == 34
                               else self.read("dumpsys", "window"))
                    try:
                        focus(windows, package, component)
                    except ValueError:
                        # Only use the historical Nougat fallback for an absent field.
                        if (self.api != 25 or re.search(r"^[ \t]*mCurrentFocus\b", windows, re.M)
                                or "DUMP TIMEOUT" in windows or "Permission Denial" in windows):
                            raise
                        resumed(self.read("dumpsys", "activity", "activities"), package, component)
                    break
                except ValueError:
                    if attempt == 4:
                        print("Screen verification failed:", task, "internal" if inside else "cold",
                              "focus entries:", windows.count("mCurrentFocus="),
                              "matching package:", bool(re.search(r"mCurrentFocus=.*? u0 " +
                                                                  re.escape(package) + "/", windows)))
                        raise
                    time.sleep(.3)
        pair = tuple(screens)
        verify_screens(ids, pair, self.screens.setdefault(task, pair))
        return times

    def _nougat_seed(self, package, component, initial):
        # am -W may omit TotalTime on Nougat. No timing is used for preparation.
        # Launch exactly once, then require a fresh PID, resumed task and focused window.
        result = self.host.shell("am", "start", "--user", "0", "-S", *initial)
        lines = result.stdout.strip().splitlines()
        if (result.returncode or result.stderr.strip() or len(lines) != 2 or lines[0] != "Stopping: " + package
                or not lines[1].startswith("Starting: Intent {") or not lines[1].endswith(" }")):
            raise ValueError("unverified task preparation")
        targets = re.findall(r"\bcmp=([\w.]+)/([\w.$]+)", lines[1])
        if (len(targets) != 1 or targets[0][0] != package
                or canonical(package, targets[0][1]) != canonical(package, component)):
            raise ValueError("unexpected task seed")

    def _switch(self, task, seed, *, recreated=False, setup=False, single_top=False):
        package, initial, _ = self.tasks[task]
        if task == "settings":
            initial = ("-n", "com.android.settings/.Settings")
        component = initial[-1].split("/")[1]
        args = ("-S",) if seed else ("--activity-reorder-to-front",)
        if single_top:
            if seed or task != "files" or self.api != 25:
                raise ValueError("unexpected single-top target")
            args += ("--activity-single-top",)
        self.guard()
        previous = self.pid(package) if seed else None
        untimed = seed and setup and self.api == 25
        duration = None
        if untimed:
            self._nougat_seed(package, component, initial)
        else:
            output = self.read("am", "start", "-W", "--user", "0", *args, *initial)
            if seed:
                _, launched = measurement(output, package, setup=setup)
                if canonical(package, launched) != canonical(package, component):
                    raise ValueError("unexpected task seed")
            else:
                duration = switch_wait(output, package, component, recreated=recreated)
        identity = self.visible(package, component, preparing=untimed)
        if identity[0] == previous:
            raise ValueError("unverified task seed retained the old process")
        return identity, duration

    def visible(self, package, component, *, preparing=False):
        time.sleep(.45)
        attempts = 30 if preparing else 5
        for attempt in range(attempts):
            try:
                activities = self.read("dumpsys", "activity", "activities")
                token, number = resumed(activities, package, component, identity=True)
                if preparing:
                    windows = self.read("dumpsys", "window", "windows")
                elif self.api == 34:
                    windows = self.read("dumpsys", "window", "displays")
                else:
                    windows = self.read("dumpsys", "window")
                if (preparing or self.api != 25 or re.search(r"^[ \t]*mCurrentFocus\b", windows, re.M)
                        or "DUMP TIMEOUT" in windows or "Permission Denial" in windows
                        or "ANR time:" in windows):
                    focus(windows, package, component)
                break
            except ValueError:
                if attempt + 1 == attempts:
                    raise
                time.sleep(.3)
        pid = self.pid(package)
        if not pid:
            raise ValueError("task process unavailable")
        return pid, token, number

    def switch_phase(self, name, loaded):
        """Prime two separate tasks, exclude one return each, then keep all five pairs."""
        self.check_state(name == "disabled")
        tasks = ("settings", "files")
        rows = {task: dict(switch_ms=[], available_mib=[], cpu_percent=0) for task in tasks}
        try:
            if not all(task in self.tasks for task in tasks):
                raise ValueError("two ordinary tasks required")
            expected = {task: self._switch(task, True)[0] for task in tasks}
            if any(len({identity[i] for identity in expected.values()}) != 2 for i in range(3)):
                raise ValueError("two independent existing tasks required")
            start = self.heartbeat() if loaded else None
            for pair in range(6):
                for task in tasks:
                    available = self.available()
                    identity, elapsed = self._switch(task, False)
                    if expected[task] != identity:
                        raise ValueError("process, activity or task changed")
                    if pair:
                        rows[task]["available_mib"].append(available)
                        rows[task]["switch_ms"].append(elapsed)
            if loaded:
                cpu = cpu_percent(start, self.heartbeat())
                for row in rows.values():
                    row["cpu_percent"] = cpu
            elif self.pid(PACKAGE):
                raise ValueError("competitor active during task switches")
        except (ValueError, RuntimeError) as error:
            # Never rerun a measured pair or log device output. Finish the independent
            # rollback checks, then fail the candidate if a phase was unconfirmed.
            print("RC_SWITCH_INCOMPLETE", self.api, name, type(error).__name__,
                  "completed", [len(row["switch_ms"]) for row in rows.values()])
            rows = None
        self.switches.append((name, rows))
        self.check_state(name == "disabled")
        if loaded:
            self.heartbeat()
        print("RC_SWITCH_PHASE", self.api, name, json.dumps(rows))

    def switch_results(self, comparable=None):
        if ([name for name, _ in self.switches] != ["before", "disabled", "restored"] * 2
                or any(row is None for _, row in self.switches)):
            raise ValueError("incomplete task switching coverage")
        for task in ("settings", "files"):
            rows = [phase[task] for _, phase in self.switches]
            cycles = [rows[:3], rows[3:]]
            if comparable:
                pressure = all(comparable(row, self.total, loaded=i != 1)
                               for cycle in cycles for i, row in enumerate(cycle))
            else:
                pressure = pressure_verified(cycles, self.total)
            metrics = timing_targets([[r["switch_ms"] for r in cycle] for cycle in cycles])
            print("RC_SWITCH_RESULT", self.api, task, json.dumps(dict(
                wait_time=metrics, pressure_verified=pressure, input_readiness_verified=False,
                hardware_qualified=False, owner_checks="unchecked")))

    def phase(self, tasks, name, loaded):
        self.check_state(name == "disabled")
        if not loaded and self.pid(PACKAGE):
            raise ValueError("unexpected competitor")
        rows = {}
        for task in tasks:
            self.guard()
            self.sample(task)  # excluded warm-up
            first = self.heartbeat() if loaded else None
            row = dict(cold_ms=[], screen_ms=[], available_mib=[], cpu_percent=0)
            for _ in range(5):
                row["available_mib"].append(self.available())
                cold, screen = self.sample(task)
                row["cold_ms"].append(cold)
                row["screen_ms"].append(screen)
            if loaded:
                row["cpu_percent"] = cpu_percent(first, self.heartbeat())
            elif self.pid(PACKAGE):
                raise ValueError("unexpected competitor")
            self.check_state(name == "disabled")
            rows[task] = row
            print("PRESSURE_SAMPLE", task, name, json.dumps(row))
        if name != "idle" and os.environ.get("CANDIDATE_TRIAL") == "yes":
            self.switch_phase(name, loaded)
        return rows

    def cycle(self, choice, tasks):
        self.guard()
        if self.pid(PACKAGE):
            raise ValueError("unexpected competitor")
        try:
            self.start_worker()
            options = ()
            if os.environ.get("CANDIDATE_TRIAL") == "yes" and self.api == 25:
                options = guided(self, choice, unused=True)
            before = self.phase(tasks, "before", True)
            with disabled(self.host.cli, choice, self.guard, options):
                after = self.phase(tasks, "disabled", False)
            self.check_state(False)
            # Re-enabling a package does not resume its process. Replay the same workload.
            self.start_worker()
            restored = self.phase(tasks, "restored", True)
            return before, after, restored
        finally:
            self.guard()
            self.read("am", "force-stop", "--user", "0", PACKAGE)
            self.check_state(False)
            self.await_exit(PACKAGE)

    def preflight(self):
        tasks = []
        for task in self.tasks:
            self.guard()
            try:
                # The first start on a fresh guest alone cannot test a cold relaunch.
                self.sample(task)
                self.sample(task)
            except (ValueError, RuntimeError) as error:
                print("Unavailable task:", task, str(error))
            else:
                tasks.append(task)
                print("PASS ordinary app cold start and next screen:", task)
        if not tasks:
            raise ValueError("no verified ordinary application")
        return tasks

    def run(self, choice, lab):
        self.original = self.host.package_state()
        if self.original not in (0, 1):
            raise ValueError("invalid initial package state")
        self.check_state(False)
        tasks = self.preflight()
        if os.environ.get("CANDIDATE_TRIAL") == "yes":
            self.guard()
            result = self.host.cli("observe", choice, "--seconds", "5")
            if (result["scope"] != "device" or result["api_level"] != self.api or result["live_writes"] is not False
                    or result["energy_saving_measured"] is not False):
                raise ValueError("unverified guest observation")
            validate_window(result["interval"])
            print("RC_WINDOW", self.api, json.dumps(result["interval"]))
        idle = self.phase(tasks, "idle", False)
        self.guard()
        self.check_resources(choice, lab, idle)
        self.mb = min(768, self.total // 2, self.available() - self.total * 17 // 100)
        if self.mb < 64:
            raise ValueError("insufficient headroom for controlled load")
        print("PRESSURE_LAB", self.api, self.total, self.mb)
        cycles = [self.cycle(choice, tasks) for _ in range(2)]
        if "active_receipt" in self.host.cli("cleanup-plan", choice):
            raise ValueError("cleanup journal still active")
        for task in tasks:
            rows = [[phase[task] for phase in cycle] for cycle in cycles]
            pressure = pressure_verified(rows, self.total)
            metrics = {key: timing_targets([[row[key] for row in cycle] for cycle in rows])
                       for key in ("cold_ms", "screen_ms")}
            print("PRESSURE_RESULT", json.dumps(dict(api=self.api, task=task, total_mib=self.total,
                  allocated_mib=self.mb, memory_source=self.source, idle=idle[task], cycles=rows,
                  pressure_verified=pressure,
                  metrics=metrics, rollback=True, stable_under_pressure=pressure and
                  all(m["repeatable"] for m in metrics.values()))))
        if len(tasks) != 2:
            raise ValueError("ordinary app coverage incomplete")
        if os.environ.get("CANDIDATE_TRIAL") == "yes":
            self.switch_results()

    def scan_result(self, choice, label, *flags):
        self.guard()
        result = self.host.cli("resource-scan", choice, *flags)
        rows = [r for r in result["findings"] if r["package"] == PACKAGE]
        print("RESOURCE_SCAN", label, json.dumps(dict(
            status=result["status"], stable=result["stable_background_apps"], excluded=result["excluded_findings"],
            incomplete_memory_apps=result["incomplete_memory_apps"],
            elapsed=result["elapsed_seconds"], fixture=rows, snapshots=result["resource_snapshots"])))
        self.check_state(False)
        if result["live_writes"] is not False or result["speedup_measured"] is not False:
            raise ValueError("unexpected claim from resource scan")
        return result

    def scan(self, choice, label, *flags):
        result = self.scan_result(choice, label, *flags)
        rows = [r for r in result["findings"] if r["package"] == PACKAGE]
        if label in ("idle", "required"):
            if rows:
                raise ValueError("idle or required fixture was suggested")
            return
        self.heartbeat()
        return verify_suggestion(result, unused=label == "unused")

    def run_resources(self, choice, lab):
        self.original = self.host.package_state()
        if self.original not in (0, 1) or self.pid(PACKAGE):
            raise ValueError("invalid initial package state")
        self.check_state(False)
        tasks = self.preflight()
        task = "files" if "files" in tasks else tasks[0]
        self.scan(choice, "idle")
        self.mb = min(768, self.total // 2, self.available() - self.total * 17 // 100)
        if self.mb < 64:
            raise ValueError("insufficient headroom for controlled load")
        print("RESOURCE_LAB", self.api, self.total, self.mb, task)
        before, after, restored = (str(lab / (name + ".json")) for name in ("before", "after", "restored"))

        def record(phase, path, *flags):
            row = self.phase([task], "disabled" if phase == "after" else phase, phase != "after")[task]
            self.host.cli("trial-record", choice, phase, "app-start", path, "--check-function", "home=unchecked",
                          *flags, "--samples-ms", *map(str, row["cold_ms"]))
            return row

        try:
            self.start_worker()
            detected = self.scan(choice, "detected")
            self.scan(choice, "required", "--keep-package", PACKAGE)
            self.scan(choice, "unused", "--unused-package", PACKAGE, "--keep-function", "home")
            first = record("before", before, "--scenario", "Cold start of " + task + " on a disposable emulator",
                           "--mode", "cold", "--resources")
            with disabled(self.host.cli, choice, self.guard, ("--trial", before, "--keep-function", "home")):
                changed = record("after", after, "--baseline", before)
            self.check_state(False)
            self.start_worker()  # Rollback re-enables the package. Replay its actual workload separately.
            self.scan(choice, "replayed")
            last = record("restored", restored, "--baseline", before)
            report = self.host.cli("trial-report", before, after, "--restored", restored)
            verify_snapshots(report["resource_snapshots"], self.total, self.source)
            if ("active_receipt" in self.host.cli("cleanup-plan", choice)
                    or report["optimization_review"] == "benefit_observed_in_one_trial"):
                raise ValueError("incomplete recovery or unverified functional checks treated as passed")
            pressure = pressure_verified([(first, changed, last)], self.total)
            print("RESOURCE_RESULT", json.dumps(dict(api=self.api, task=task, rollback=True,
                  default_plan=detected["next_plan"], pressure_verified=pressure, memory_source=self.source,
                  snapshots=report["resource_snapshots"], timing=report["timing"], review=report["optimization_review"])))
        finally:
            self.guard()
            self.read("am", "force-stop", "--user", "0", PACKAGE)
            self.await_exit(PACKAGE)
            self.check_state(False)

    def check_resources(self, choice, lab, idle):
        baseline = lab / "idle.trial.json"
        task = next(iter(idle))
        values = idle[task]["cold_ms"]
        self.host.cli("trial-record", choice, "before", "app-start", str(baseline),
                      "--scenario", "Cold start of " + task + " on an idle emulator",
                      "--mode", "cold", "--resources", "--samples-ms", *map(str, values))
        saved = json.loads(baseline.read_text(encoding="utf-8"))
        snapshot = saved["resource_snapshot"]
        if (saved["samples_ms"] != values or snapshot["total_kib"] // 1024 != self.total
                or set(snapshot) != {"total_kib", "available_kib", "cpu_some_avg10_percent",
                                     "memory_some_avg10_percent"}):
            raise ValueError("resource snapshot not verified")
        print("PASS trial-record resource snapshot. Observed fields:",
              sorted(k for k, v in snapshot.items() if v is not None))
