"""Repeat real task returns on an isolated guest. Never changes the app being measured."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
import io
import json
import re
import secrets
import shutil
import sys
import time
from unittest.mock import patch

from androbolic import adb_tools, observation, performance, resource_scan, retention, start, trial
from .avd import headroom
from .protocol import (APPS, INPUT_MIB, INPUT_PARTS, INPUT_PAUSE_MS, PACE_TAG, PARTNER, WORKER, check_burst,
                       cpu_percent, heartbeat, low_swap_detail, paging_delta, read_mib, worker_signal)


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def guest_time(shell):
    # ADB shell joins its arguments into a command. Keep the date format in a single word.
    return datetime.strptime(shell("date", "+%Y-%m-%dT%H:%M:%S"), "%Y-%m-%dT%H:%M:%S")


class Rehearsal:
    def __init__(self, guest, steady, burst, warmups, *, app="files"):
        require(app in APPS, "Select a supported stock application.")
        self.app = app
        self.component = APPS[app]
        self.target = self.component.split("/")[0]
        self.keep = ("--keep-package", self.target, "--keep-package", PARTNER)
        self.checks = ()
        functions = ("home", "notifications", "sync") + (("alarm",) if app == "clock" else ())
        for name in functions:
            self.keep += ("--keep-function", name)
            self.checks += ("--check-function", name + "=unchecked")
        self.guest = guest
        self.shell = guest.shell
        self.steady = steady
        self.swap_total = None
        self.api = 34  # PrivateAVD.guard accepts this guest API only.
        self.burst = burst
        self.warmups = warmups
        self.installed = []
        self.guest.guard()
        self.boot = self.shell("cat", "/proc/sys/kernel/random/boot_id")
        self.checked_guest()

    def checked_guest(self):
        self.guest.guard()
        require(self.boot and self.shell("cat", "/proc/sys/kernel/random/boot_id") == self.boot,
                "The Android guest rebooted.")

    def _adb(self, *args, transport_id=None, executable=None, **options):
        """Route production transport-bound commands only to our private server."""
        if transport_id is not None:
            require(args[:3] == ("-s", self.guest.serial, "shell") and transport_id == self.guest.transport, "Foreign transport.")
            return adb_tools.run_adb(*args, transport_id=transport_id, executable=executable, **options)
        require(args in (("devices", "-l"), ("mdns", "services"), ("-t", self.guest.transport, "get-state")),
                "Unexpected discovery command.")
        return adb_tools.run_adb("-P", str(self.guest.adb_port), *args, executable=executable, **options)

    def cli(self, *args):
        self.checked_guest()
        output, error = io.StringIO(), io.StringIO()
        # The only substitutions are the installed binary, private ADB endpoint and CLI arguments.
        # All Android I/O, approvals, journal writes and readbacks use the actual implementation.
        with patch.object(start, "ensure_adb", return_value=shutil.which("adb")), \
                patch.object(start, "run_adb", self._adb), \
                patch.object(adb_tools, "ADB_IPV4", ("127.0.0.1", self.guest.adb_port)), \
                patch.object(adb_tools, "ADB_IPV6", ("::1", self.guest.adb_port)), \
                patch.object(sys, "argv", ["start.py", *map(str, args)]), redirect_stdout(output), redirect_stderr(error):
            try:
                start.main()
            except SystemExit as exc:
                message = re.sub(r"[a-f0-9]{16,}|emulator-[0-9]+|/\S+|(?:[0-9]+\.){3}[0-9]+",
                                 "<local>", error.getvalue())
                raise RuntimeError(f"{args[0]} failed ({exc.code}). {message[-280:]}") from None
        return json.loads(output.getvalue())

    def install(self):
        inventory = self.shell("pm", "list", "packages").splitlines()
        require("package:" + self.target in inventory, "Missing the selected stock app.")
        for folder, package in (("load", WORKER), ("turn", PARTNER)):
            require("package:" + package not in inventory, "Refusing to replace an installed package.")
            self.checked_guest()
            apk = self.guest.root / folder / "fixture.apk"
            result = self.guest.run("install", "--no-streaming", "--no-incremental", str(apk), timeout=120)
            require(result.returncode == 0 and "Success" in result.stdout, "Fixture installation failed.")
            self.installed.append(package)
        selected = [d for d in self.cli("discover", "--wait", "0")["devices"]
                    if d["connection"] == "emulator" and d["status"] == "ready"]
        require(len(selected) == 1, "The private ADB server needs one ready emulator.")
        self.choice = selected[0]["id"]
        uids = resource_scan.package_uids(self)
        self.worker_uid = uids.get(WORKER)
        require(self.worker_uid and list(uids.values()).count(self.worker_uid) == 1, "Missing a private service UID.")

    def uninstall(self):
        for package in reversed(self.installed):
            self.checked_guest()
            result = self.guest.run("uninstall", package, timeout=90)
            require(result.returncode == 0 and "Success" in result.stdout, "Could not remove a test fixture.")
        if self.installed:
            inventory = self.shell("pm", "list", "packages").splitlines()
            require(all("package:" + pkg not in inventory for pkg in self.installed), "A fixture remains installed.")
            print("Test fixture removal verified.")

    def logs(self, tag, *, since=None):
        # The guest shell joins arguments. Only a locally formatted datetime goes inside the quotes.
        period = () if since is None else ("-T", since.strftime("'%Y-%m-%d %H:%M:%S.000'"))
        return self.shell("logcat", "-b", "main", "-d", *period, "-v", "raw", "-s", tag + ":I")

    def wait_event(self, tag, pattern, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            require(headroom() >= 345, "Host memory low.")
            matches = re.findall(pattern, self.logs(tag), re.M)
            if matches:
                return matches[-1]
            time.sleep(.65)
        raise RuntimeError("Missing or late fixture event.", tag)

    def pid(self, package):
        result = self.guest.run("shell", "pidof", package)
        if result.returncode == 1 and not result.stdout.strip():
            return ""
        require(result.returncode == 0 and re.fullmatch(r"[1-9][0-9]+", result.stdout.strip()),
                "Ambiguous process list.")
        return result.stdout.strip()

    def memory(self, *, initial=False):
        # The default AOSP image can report boot_completed before swap comes online.
        # Wait only before testing. Never turn swap on or alter its configuration.
        deadline = time.monotonic() + 360
        while True:
            self.checked_guest()
            info = self.shell("cat", "/proc/meminfo")
            values = performance._memory_fields(info, "MemAvailable", "SwapTotal", "SwapFree")
            total, free = values["SwapTotal"], values["SwapFree"]
            require(None not in values.values() and free <= total, "Inconsistent guest memory readings.")
            if not initial or total:
                if initial:
                    self.swap_total = total
                require(total == self.swap_total, "Guest swap capacity changed during testing.")
                print("Guest memory in KiB", values, flush=True)
                return
            require(time.monotonic() < deadline, "The image's swap did not become available.")
            print("Waiting for guest swap after cold boot.", flush=True)
            time.sleep(20)

    def paging(self):
        result = self.guest.run("shell", "cat", "/proc/vmstat")
        return result.stdout if result.returncode == 0 else ""

    def prime(self):
        # Exercise the cold activities without concurrent load before any measured returns.
        self.memory(initial=True)
        self.foreground(self.component)
        for amount in (*self.warmups[::6], self.burst):
            self.back(self.open(amount), amount)
            self.check_load(False)
        self.memory()

    def start_worker(self):
        self.checked_guest()
        require(not self.pid(WORKER), "A previous load is still present.")
        self.worker_exits = observation.app_exit_snapshot(self, WORKER, self.worker_uid, main_only=True)
        self.worker_since = guest_time(self.shell)
        self.token = secrets.token_hex(16)
        self.shell("am", "start", "--user", "0", "-n", WORKER + "/.Pressure", "--es", "run", self.token,
                   "--ei", "mb", str(self.steady), "--ez", "cpu", "true", "--ez", "paced", "true")
        pattern = rf"^{self.token} ([0-9]+) {self.steady} [0-9]+ [0-9]+ {PACE_TAG} [1-9][0-9]*$"
        self.process = self.wait_event("LabLoad", pattern, 110)
        self.check_load(True)

    def check_load(self, loaded, *, ready_ms=None, input_window=None):
        require(headroom() >= 345, "Host memory low.")
        if self.pid(WORKER) != (self.process if loaded else ""):
            if loaded:
                events = observation.app_exit_snapshot(self, WORKER, self.worker_uid, main_only=True)
                until = guest_time(self.shell)
                code = None
                before = self.worker_exits
                if before is not None and events is not None and before.items() <= events.items():
                    fresh = events.keys() - before.keys()
                    if len(fresh) == 1:
                        (stamp, pid), = fresh
                        if (pid == self.process and self.worker_since <= stamp.replace(microsecond=0) <= until
                                and all(old < stamp for old, _ in before)):
                            code = events[stamp, pid]
                context = None
                # The start time has only second precision. Skip its ambiguous first second.
                cutoff = self.worker_since + timedelta(seconds=1)
                if code == 3 and stamp >= cutoff:
                    log = self.logs("lowmemorykiller", since=cutoff)
                    context = worker_signal(log, self.process, self.worker_uid)
                    if context == "low_swap":
                        detail = low_swap_detail(log, self.process, self.worker_uid)
                        if detail:
                            level, free, threshold = detail
                            context += f" ({level}, effective {free} KiB below {threshold} KiB)"
                raise RuntimeError(f"Lost the pressure service. Matching Android exit code: {code}. "
                                   f"Daemon signal: {context}.")
            raise RuntimeError("The pressure service returned during the trial.")
        # Collect the same observations in all three phases, even when the worker is off.
        log = self.logs("LabLoad")
        elapsed_ms = int(float(self.shell("cat", "/proc/uptime").split()[0]) * 1000)
        if loaded:
            return heartbeat(log, self.token, self.process, self.steady, elapsed_ms,
                             ready_ms=ready_ms, input_window=input_window)

    def foreground(self, component, *extra):
        require(component in (self.component, PARTNER + "/.Turn"), "Unexpected foreground task.")
        response = self.shell("am", "start", "-W", "--user", "0", "--activity-reorder-to-front",
                              "-a", "android.intent.action.MAIN", "-n", component, *extra, timeout=100)
        require(re.search(r"^Status: ok$", response, re.M), "The foreground switch failed.")
        time.sleep(.55)

    def open(self, mib):
        self.shell("input", "keyevent", "KEYCODE_HOME")
        time.sleep(1)
        token = secrets.token_hex(16)
        self.foreground(PARTNER + "/.Turn", "--es", "run", token, "--ei", "mb", str(mib))
        stamp = r"([1-9][0-9]{0,13})"
        ready = rf"^{token} ready {mib} {stamp} from {stamp} until {stamp}$"
        self.ready_ms, begin, end = map(int, self.wait_event("LabTurn", ready, 40))
        self.input_window = begin, end
        time.sleep(1.2)
        return token

    def back(self, token, mib):
        require(token + " released" not in self.logs("LabTurn"), "The foreground load ended early.")
        self.foreground(self.component)
        self.wait_event("LabTurn", f"^{token} released$", 12)
        check_burst(self.logs("LabTurn"), token, mib, self.ready_ms, self.input_window)

    def wait_focus(self, package):
        """Like the owner, wait for a real screen before acknowledging an interactive prompt."""
        end = time.monotonic() + 15
        component = self.component.split("/")[1] if package == self.target else ".Turn"
        while True:
            dump = self.shell("dumpsys", "window", "displays")
            rows = re.findall(r"^[ \t]*mCurrentFocus\b([^\r\n]*)", dump, re.M)
            transition = len(rows) == 1 and (rows[0] == "=null" or re.fullmatch(
                r"=Window\{[a-f0-9]+ u0 Splash Screen " + re.escape(package) + r"\}", rows[0]))
            if not transition or "DUMP TIMEOUT" in dump or "Permission Denial" in dump:
                try:
                    retention.verify_focus(dump, package, component)
                except adb_tools.CheckupError:
                    reason = "ANR" if any("Not Responding" in row for row in rows) else "unexpected focus"
                    raise RuntimeError(f"Cannot confirm {package} before prompt: {reason}.") from None
                return
            require(time.monotonic() < end, "The expected screen did not finish opening.")
            time.sleep(.4)

    def turn(self, package, number):
        """Drive only the same app switches a human would perform at the terminal prompts."""
        if not number:
            require(package == self.target, "Wrong initial task.")
            self.foreground(self.component)
        elif package == PARTNER:
            self.event = self.open(self.burst)
        else:
            require(package == self.target, "Unexpected return target.")
            current = self.check_load(self.loaded, ready_ms=self.ready_ms, input_window=self.input_window)
            if self.loaded:
                read_mib(self.pulse, current)
            self.back(self.event, self.burst)
            self.pulse = self.check_load(self.loaded)
        self.wait_focus(package)
        if package == self.target and number and number % 5 == 0:
            print(self.phase, number, "returns", file=sys.__stdout__, flush=True)

    def record(self, cycle, phase, before=None):
        self.phase = phase
        self.loaded = phase != "after"
        print("Cycle", cycle, phase, "warming up.")
        self.foreground(self.component)
        for index, amount in enumerate(self.warmups, 1):
            self.back(self.open(amount), amount)
            self.check_load(self.loaded)
            if index % 8 == 0:
                print("Warm-up", index, "of", len(self.warmups), flush=True)
        self.memory()
        print("Starting", phase, "measurement.", flush=True)
        initial_vm = self.paging()
        first = self.pulse = self.check_load(self.loaded)
        dest = self.guest.root / f"{cycle}-{phase}.json"
        opts = ("--conditions", f"{self.app} - Home - turn {self.burst} MiB and {INPUT_MIB} MiB file"
                f" at peak {INPUT_PARTS} parts {INPUT_PAUSE_MS} ms + optional {PACE_TAG} {self.steady} MiB")
        if before is not None:
            opts = ("--baseline", before, "--same-conditions")
        with patch.object(retention, "_prompt", self.turn):
            stats = self.cli("retention-record", self.choice, phase, dest, "--target", self.target, "--partner", PARTNER,
                             *opts, *self.checks)
        last = self.check_load(self.loaded)
        paging = paging_delta(initial_vm, self.paging())
        cpu = cpu_percent(first, last) if self.loaded else 0
        # Only one in four completed blocks advances the full sweep.
        read = read_mib(first, last, minimum=4 * self.steady) if self.loaded else 0
        self.memory()
        print(cycle, phase, {k: stats[k] for k in ("low_memory", "resident", "other", "unknown",
                                                    "available_kib_median", "pressure_samples")}, "worker CPU", cpu, "read MiB", read)
        if before is None:
            checked = self.cli("guide", self.choice, "--symptom", "reload", "--unused-package", WORKER,
                               *self.keep, "--trial", dest)
            require(checked["recommendation"] is None and checked["next_step"] in
                    ("check_required_functions", "review_retention_cause", "review_storage"),
                    "An unchecked baseline must not produce an owner recommendation.")
            print("Guide with unverified owner functions", checked["next_step"])
        row = trial.load_record(dest)
        clean = {k: row[k] for k in ("outcomes", "available_kib", "cpu_psi", "memory_psi",
                                    "swap_used_kib", "cpu_busy_percent", "low_storage", "system_snapshot", "total_kib")}
        clean.update(cycle=cycle, phase=phase, worker_profile=PACE_TAG, worker_cpu=cpu, worker_read_mib=read,
                     input_mib=INPUT_MIB, input_parts=INPUT_PARTS, input_pause_ms=INPUT_PAUSE_MS, paging=paging)
        print("SAMPLES", json.dumps(clean, separators=(",", ":")), flush=True)
        return dest

    def scan(self):
        # Observe the disposable competitor while the transient load is present.
        # This is a separate check. Owner function checks must stay unverified in a lab.
        initial = self.open(self.warmups[0])
        observed = self.cli("guide", self.choice, "--symptom", "reload", *self.keep)
        review = observed.get("memory_review", {})
        detected = observed["next_step"] == "review_memory_app"
        require(observed["live_writes"] is False and observed["recommendation"] is None
                and detected == ("memory_review" in observed) and isinstance(review, dict),
                "Inconsistent initial guide result.")
        if detected:
            sizes = review.get("pss_kib")
            capacity = self.guest.total_kib
            snapshots = observed.get("resource_snapshots")
            require(review.get("package") == WORKER and review.get("decision") == "review_only"
                    and "next_plan" not in review and observed.get("memory_signal") == "observed"
                    and "large_pss_under_pressure" in review.get("reasons", ())
                    and isinstance(snapshots, list) and len(snapshots) == 2
                    and all(isinstance(s, dict) and s.get("total_kib") == capacity for s in snapshots)
                    and isinstance(sizes, list) and len(sizes) == 2
                    and all(type(v) is int and v <= capacity <= 10 * v for v in sizes),
                    "Unexpected measured competitor.")
        print("Unnamed scan", "detected" if detected else "abstained", observed["next_step"], observed.get("memory_signal"),
              review.get("pss_kib"), review.get("cpu_percent"), observed.get("scan_status"),
              observed.get("incomplete_memory_apps"))
        self.back(initial, self.warmups[0])
        self.check_load(True)
        amount = self.warmups[1]
        event = self.open(amount)
        scan = self.cli("guide", self.choice, "--symptom", "reload", "--unused-package", WORKER, *self.keep)
        choice = scan.get("recommendation") or {}
        print("Guide", scan["next_step"], scan.get("memory_signal"), choice.get("pss_kib"), choice.get("cpu_percent"),
              scan.get("scan_status"), scan.get("incomplete_memory_apps"))
        require(not choice or choice["next_plan"] == "cleanup-plan" and choice["package"] == WORKER,
                "Unexpected recommendation.")
        self.back(event, amount)
        self.check_load(True)

    def cycle(self, number):
        self.checked_guest()
        self.foreground(self.component)
        self.scan()
        before = self.record(number, "before")
        args = (self.choice, WORKER, *self.keep, "--trial", before)
        plan = self.cli("cleanup-plan", *args)
        require(plan["action"] == "disable-user" and plan["package"] == WORKER, "Unexpected change.")
        require(set(plan["protected_packages"]) == {self.target, PARTNER}, "Missing protections.")
        self.check_load(True)
        receipt = None
        try:
            changed = self.cli("cleanup", *args, "--confirm", plan["plan_id"])
            receipt = changed["receipt"]
            require(changed["status"] == "disabled" and not self.pid(WORKER), "Load not disabled.")
            after = self.record(number, "after", before)
        finally:
            # The journal is committed before the package write. A lost CLI response
            # is not evidence that the operation was never applied.
            if receipt is None:
                pending = self.cli("cleanup-plan", self.choice)
                require(not pending.get("active_group_receipt"), "Unexpected recovery group.")
                if "active_receipt" in pending:
                    require(pending.get("package") == WORKER and "operation" not in pending
                            and "recovery_blocked" not in pending, "Unexpected active operation.")
                    receipt = pending["active_receipt"]
            if receipt is not None:
                result = self.cli("rollback", self.choice, receipt)
                require(result["status"] == "restored" and result["home_check"] == "matches", "Restore failed.")
                checked = self.cli("rollback-check", self.choice, receipt)
                require(checked["state_verified"] and checked["home_resolution"] == "matches", "Readback failed.")
                print("Verified package restoration and Home resolution.")
        self.start_worker()
        time.sleep(20)
        restored = self.record(number, "restored", before)
        return ("--cycle", before, after, restored)

    def run(self):
        try:
            self.install()
            self.prime()
            self.start_worker()
            time.sleep(20)
            cycles = []
            for number in (1, 2):
                cycles.extend(self.cycle(number))
                report = self.cli("retention-report", *cycles)
                result = report["cycles"][-1]
                print("Cycle", number, result["reduction_percent"], result["issues"])
            self.checked_guest()
            print("Two-cycle result", report["goal_met"], report["series_issues"],
                  "reference pressure", report["all_reference_returns_under_pressure"], "unchecked", report["unchecked"])
            return report
        finally:
            self.uninstall()
