"""Two fixed-load A/B/A cycles on the explicitly named one-guest CI runner only."""
import json
import os
import re
from pathlib import Path
from statistics import median

import pressure_trial as lab
import rc_avd as rc


def runner_transport(host, api):
    if (os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("MULTITASK_TRIAL") != "yes"
            or any(os.environ.get(key) == "yes" for key in ("CANDIDATE_TRIAL", "RC_TRIAL", "RESOURCE_TRIAL"))
            or host.SERIAL != "emulator-5554" or api not in (25, 34)):
        raise ValueError("use only the dedicated mixed-pressure runner")
    return rc.single_transport(host.invoke("adb", "devices", "-l").stdout)


def joint_evidence(result, api, total, *, symptom="multitasking"):
    """Distinguish a missing joint finding from an unsafe or contradictory recommendation."""
    tasks = (["resident", "work", "reload", "reload_work"] if symptom == "reload" else ["cold", "work", "switch"])
    review = "review_reload_pressure" if symptom == "reload" else "review_joint_pressure"
    if (result["api_level"] != api or result["live_writes"] is not False or result["speedup_measured"] is not False
            or result["hardware_qualified"] is not False or result["requires_owner_approval"] is not True
            or "plan_id" in result or result["recovery"] != [] or result["home_resolution"] != "verified"
            or result["symptom"] != symptom or result["measurement_tasks"] != tasks
            or "home" not in result["keep_functions"]):
        raise ValueError("unexpected guided action or unverified protections")
    row = result["recommendation"]
    probe = result["recovery_check"]
    if row is None and probe is None and result["next_step"] == review:
        return False
    steps = ["record_baseline", "cleanup-plan", "owner_approval", "cleanup", "trial-report", "rollback",
             "rollback-check"]
    if symptom == "reload":
        # Validate both advertised routes independently of the product that emits them.
        # Only the timing route may be used for this controlled return trial.
        steps = ["record_baseline", "guide --trial BEFORE"]
        start = ["guide --trial BEFORE", "cleanup-plan", "owner_approval", "cleanup"]
        count = ["retention-record before"]
        if api >= 30:
            count.extend([*start, "retention-record after", "rollback", "rollback-check",
                          "retention-record restored", "retention-report"])
        timing = ["trial-record before", *start, "trial-record after", "trial-report",
                  "rollback", "rollback-check", "trial-record restored", "trial-report --restored"]
        protocol = dict(returns=20, cycles=2, minimum_reduction_percent=30, exit_history_supported=api >= 30)
        if (result.get("measurement_routes") != dict(retention=count, timing=timing)
                or result.get("retention_protocol") != protocol
                or api >= 30 and not {"notifications", "sync"} <= set(result["keep_functions"])):
            raise ValueError("unexpected restart or timing route")
    if (result["next_step"] != "record_baseline" or result["steps"] != steps or not isinstance(row, dict)
            or "plan_id" in row or row.get("requires_baseline") is not True or row.get("rollback") != "rollback"
            or row.get("decision") != "confirm_unused_app" or row.get("expected_effect") != "stop_optional_work"
            or row.get("risks") != ["app_unavailable", "delayed_notifications"] or not isinstance(probe, dict)
            or probe.get("original_readable") is not True or probe.get("home_resolved") is not True
            or probe.get("journal_roundtrip") is not True or probe.get("device_writes") is not False
            or probe.get("rollback_verified") is not False):
        raise ValueError("unexpected guidance, risk or rollback rehearsal")
    lab.verify_suggestion({"findings": [row], "live_writes": result["live_writes"]})
    data = result["resource_snapshots"]
    sizes, sources = row["pss_kib"], row["pss_sources"]
    estimate = result["memory_signal"] == "estimated_low"
    reason = "large_pss_low_file_headroom" if estimate else "large_pss_under_pressure"
    if (len(data) != 2 or len(sizes) != 2 or len(sources) != 2 or reason not in row["reasons"]
            or result["memory_signal"] not in ("estimated_low", "observed") or estimate and api != 25
            or data[0]["total_kib"] != data[1]["total_kib"]):
        raise ValueError("missing or inconsistent memory evidence")
    for reading, size, source in zip(data, sizes, sources):
        ram, available, psi = reading["total_kib"], reading["available_kib"], reading["memory_some_avg10_percent"]
        if (ram // 1024 != total or type(size) is not int or not ram <= 10 * size <= 10 * ram
                or source not in (("compact",) if api == 25 else ("compact", "local_summary"))):
            raise ValueError("unexpected PSS sample")
        if estimate:
            if available is not None or psi is not None or not 0 < reading.get("free_plus_file_kib", 0) * 5 <= ram:
                raise ValueError("inconsistent legacy memory estimate")
        elif not (available is not None and 0 <= 5 * available <= ram or psi is not None and 1 <= psi <= 100):
            raise ValueError("unverified memory pressure")
    return True


def _frames(text, package, component, pid, *, visible):
    """Extract one HWUI window. Never log dumps, titles, process or window identities."""
    if (not text or "Permission Denial" in text or "DUMP TIMEOUT" in text
            or text.count("Graphics info for pid") != 1
            or f"** Graphics info for pid {pid} [{package}] **" not in text):
        raise ValueError("unverified graphics process")
    windows = []
    for line in text.splitlines():
        match = re.fullmatch(re.escape(package) + r"/([\w.$]+)/(android\.view\.ViewRootImpl@[0-9a-f]+)"
                             r" \(visibility=(\d+)\)", line.strip())
        if match and lab.canonical(package, match[1]) == lab.canonical(package, component):
            if match[3] not in (("0",) if visible else ("4", "8")):
                raise ValueError("unverified window visibility")
            windows.append((line, match[2]))
    if len(windows) != 1:
        raise ValueError("ambiguous window")
    label, identity = windows[0]
    body = text.partition(label)[2].strip().split("---PROFILEDATA---")
    if len(body) < 3 or body[0].strip():
        raise ValueError("missing window profile")
    lines = body[1].strip().splitlines()
    if len(lines) < 2:
        raise ValueError("empty frame history")
    fields = lines[0].strip().rstrip(",").split(",")
    if fields[0] != "Flags" or len(set(fields)) != len(fields):
        raise ValueError("unverified frame header")
    indices = [fields.index(key) for key in ("Flags", "IntendedVsync", "Vsync", "DrawStart", "FrameCompleted")]
    frames = {}
    last = 0
    for line in lines[1:]:
        data = line.strip().rstrip(",").split(",")
        if len(data) != len(fields) or any(not re.fullmatch(r"[0-9]{1,19}", data[i]) for i in indices):
            raise ValueError("invalid frame data")
        flags, intended, vsync, draw, done = (int(data[i]) for i in indices)
        if intended <= last:
            raise ValueError("ambiguous frame order")
        frames[intended] = flags, vsync, draw, done
        last = intended
    return identity, frames


def first_draw(before, after, package, component, pid):
    """Supplementary duration from intended vsync to frame completion, not end-to-end input."""
    try:
        old_window, previous = _frames(before, package, component, pid, visible=False)
        new_window, current = _frames(after, package, component, pid, visible=True)
    except ValueError:
        return None
    last = max(previous)
    if old_window != new_window or current.get(last) != previous[last]:
        return None
    for intended, (flags, vsync, draw, done) in current.items():
        if intended > last:
            if flags or not intended <= vsync <= draw <= done < 2**63 - 1 or not 0 < done - intended <= 60*10**9:
                return None
            return round((done - intended) / 10**6, 3)
    return None


def assess(cycles, task, total):
    """Keep AVD timing criteria separate from user-visible readiness and functional checks."""
    if len(cycles) != 2 or any(len(cycle) != 3 for cycle in cycles):
        raise ValueError("two complete cycles required")
    metrics = {}
    pressure = {}
    for kind, fields in (("apps", ("cold_ms", "screen_ms")), ("switches", ("switch_ms",))):
        rows = [[phase[kind][task] for phase in cycle] for cycle in cycles]
        pressure[kind] = lab.pressure_verified(rows, total)
        for field in fields:
            samples = [[r[field] for r in cycle] for cycle in rows]
            metric = lab.timing_targets(samples)
            refs = [row for cycle in samples for row in (cycle[0], cycle[2])]
            metric["medians_ms"] = [[median(values) for values in cycle] for cycle in samples]
            metric["references_comparable"] = max(map(min, refs)) <= min(map(max, refs)) + 20
            metric["independent_samples"] = samples[0] != samples[1]
            metrics[field] = metric
    independent = len({
        tuple(tuple(phase[kind][task][field]) for phase in cycle)
        for cycle in cycles
        for kind, field in (("apps", "cold_ms"), ("apps", "screen_ms"), ("switches", "switch_ms"))
    }) == 6
    target = independent and all(pressure.values()) and all(
        m["target_20_percent"] and min(m["conservative_gain_ms"]) >= 10 and m["references_comparable"]
        and m["independent_samples"] for m in metrics.values())
    return dict(metrics=metrics, pressure_verified=pressure, joint_target_20=target,
                owner_checks="unchecked", input_readiness_verified=False, hardware_qualified=False)


class JointTrial(lab.Trial):
    label = "MIXED"
    symptom = "multitasking"
    scenario = "Files launch, open picker and hot return from Settings"
    task, mode = "app-start", "cold"
    activities = {"work", "switch"}

    def __init__(self, host, api, avd):
        self.transport = runner_transport(host, api)
        super().__init__(host, api, avd)
        if set(self.tasks) != {"files", "settings"}:
            raise ValueError("two named system apps required")
        self.protections = tuple(arg for package, _, _ in self.tasks.values()
                                 for arg in ("--keep-package", package))

    def guard(self):
        if runner_transport(self.host, self.api) != self.transport:
            raise ValueError("disposable transport changed")
        super().guard()

    def diagnose(self, choice):
        self.guard()
        result = self.host.cli("guide", choice, "--device-type", "unknown", "--symptom", self.symptom,
                               "--keep-function", "home", "--unused-package", lab.PACKAGE, *self.protections)
        self.check_state(False)
        self.heartbeat()
        if result["keep_packages"] != sorted(self.protections[1::2]):
            raise ValueError("switch targets not protected")
        found = joint_evidence(result, self.api, self.total, symptom=self.symptom)
        functions = tuple(result["keep_functions"])
        expected = {"home", "calls", "notifications", "alarm", "network", "media"}
        if self.symptom == "reload" and self.api >= 30:
            expected.add("sync")
        if not set(functions) <= expected:
            raise ValueError("unexpected fixture profile")
        # A missing joint recommendation stays missing. The separate, pre-authorised
        # lab experiment may still measure the known synthetic CPU competitor.
        row = result["recommendation"] if found else self.scan(
            choice, "unused", "--unused-package", lab.PACKAGE, "--keep-function", "home", *self.protections)
        print(self.label + "_GUIDE", self.api, json.dumps(dict(
            joint=found, signal=result["memory_signal"], readings=result["resource_snapshots"],
            cpu_percent=row["cpu_percent"], pss_kib=row["pss_kib"], sources=row["pss_sources"])))
        if self.symptom == "reload":
            observations = result["target_observations"]
            if [r["package"] for r in observations] != result["keep_packages"]:
                raise ValueError("unverified protected observations")
            print("RETURN_OBSERVATIONS", self.api,
                  json.dumps([[r["processes"], r["new_low_memory_reports"]] for r in observations]))
        return functions, found

    def _frame_history(self, package):
        try:
            return self.read("dumpsys", "gfxinfo", package, "framestats")
        except RuntimeError:
            return None

    def _switch(self, task, seed):
        if seed:
            return super()._switch(task, True)
        package, initial, _ = self.tasks[task]
        component = ".Settings" if task == "settings" else initial[-1].split("/")[1]
        previous = self._frame_history(package)
        identity, elapsed = super()._switch(task, False)
        current = self._frame_history(package)
        self.draws[task].append(first_draw(previous, current, package, component, identity[0]))
        return identity, elapsed

    def measure(self, tasks, name):
        loaded = name != "disabled"
        if self.api == 34:
            rc.ready_home(self)
        apps = self.phase(tasks, name, loaded)
        self.draws = {"files": [], "settings": []}
        self.switch_phase(name, loaded)
        label, switches = self.switches[-1]
        if label != name or switches is None:
            raise ValueError("unverified hot switch, no joint measurement")
        # The first pair is an unmeasured warm-up, as in the main switch trial.
        print("MIXED_DRAW_MS", self.api, name, json.dumps({k: v[1:] for k, v in self.draws.items()}))
        return {"apps": apps, "switches": switches}

    def tracks(self, row):
        target, switch = row["apps"]["files"], row["switches"]["files"]
        return (target, switch), {"--samples-ms": target["cold_ms"], "--work-ms": target["screen_ms"],
                                  "--switch-ms": switch["switch_ms"]}

    def review_measurements(self, result):
        return set(result["activities"]) == self.activities

    def cycle(self, choice, tasks, folder, number):
        cli = self.host.cli
        paths = [str(folder / f"joint-{number}-{phase}.trial.json") for phase in ("before", "after", "restored")]
        samples = []
        comparable = []

        def verify_receipt(path):
            self.guard()
            receipt = json.loads(Path(path).read_text(encoding="utf-8"))["receipt"]
            rc.verify_recovery(cli("rollback-check", choice, receipt), "unknown", functions)
            if "active_receipt" in cli("cleanup-plan", choice):
                raise ValueError("cleanup journal still active")

        def record(phase, index):
            row = self.measure(tasks, "disabled" if phase == "after" else phase)
            samples.append(row)
            windows, tracks = self.tracks(row)
            comparable.append(all(lab.phase_evidence(item, self.total, loaded=index != 1) for item in windows))
            if index:
                flags = ("--baseline", paths[0])
                if all(comparable):
                    flags += ("--same-conditions",)
            else:
                flags = ("--scenario", self.scenario, "--mode", self.mode,
                         "--min-gain-ms", "10", "--min-gain-percent", "20", "--timing-error-ms", "10",
                         "--conditions", f"API {self.api}, fixed AVD, four readers, {self.mb} MiB in references")
                if self.symptom == "reload":
                    flags += self.protections
            values = [arg for option, series in tracks.items() for arg in (option, *map(str, series))]
            cli("trial-record", choice, phase, self.task, paths[index], *flags, *checks, *values)

        rc.require_headroom(self, mixed=True)
        try:
            self.start_worker(stream=True)
            functions, found = self.diagnose(choice)
            checks = tuple(arg for key in functions for arg in ("--check-function", key + "=unchecked"))
            options = tuple(arg for key in functions for arg in ("--keep-function", key))
            record("before", 0)
            with lab.disabled(cli, choice, self.guard, ("--trial", paths[0], *options, *self.protections)):
                record("after", 1)
                decision = cli("trial-decision", choice, paths[0], paths[1], "--history", str(folder))
                rc.validate_decision(decision)
                if not self.review_measurements(decision):
                    raise ValueError("active review omitted a measured task")
            self.check_state(False)
            try:
                rc.require_headroom(self, mixed=True)
                self.start_worker(stream=True)
                record("restored", 2)
            except (ValueError, RuntimeError, KeyboardInterrupt):
                # The package rollback precedes replay. Prove what was restored
                # even if the remaining measurements cannot be completed.
                verify_receipt(paths[1])
                raise
            result = cli("trial-report", paths[0], paths[1], "--restored", paths[2])
            lab.verify_snapshots(result["resource_snapshots"], self.total, self.source)
            if ("checks_incomplete" not in result["criterion"]["issues"]
                    or result["optimization_review"] == "benefit_observed_in_one_trial"
                    or not self.review_measurements(result)):
                raise ValueError("missing checks lost or timing evidence changed")
            rc.verify_recovery(cli("trial-recheck", choice, paths[0], paths[2]), "same_boot", functions)
            verify_receipt(paths[2])
            print(self.label + "_ROLLBACK", self.api, number, json.dumps(dict(
                state=True, home=True, replay=True, snapshots=result["resource_snapshots"],
                comparable=result["system"]["conditions_comparable"], issues=result["criterion"]["issues"])))
            return paths, samples, found
        finally:
            rc.stop_worker(self)

    def ready_tasks(self):
        return rc.ready_tasks(self) if self.api == 34 else self.preflight()

    def run(self, choice, lab_dir):
        self.guard()
        self.original = self.host.package_state()
        if self.original not in (0, 1) or self.pid(lab.PACKAGE):
            raise ValueError("unexpected initial fixture state")
        self.check_state(False)
        tasks = self.ready_tasks()
        if "files" not in tasks:
            raise ValueError("the primary Files task was unavailable")
        self.scan(choice, "idle")

        def protected_scan():
            self.scan(choice, "required", "--keep-package", lab.PACKAGE)

        # The file page estimate can rise during a protected scan on Nougat too.
        # Sample on both sides before fixing one allocation for the return cycles.
        if self.api == 34 or self.symptom == "reload":
            self.mb = rc.calibrate(self, mixed=True, check_loaded=protected_scan)
        else:
            self.mb = rc.calibrate(self, mixed=True)
            try:
                rc.require_headroom(self, mixed=True)
                self.start_worker(stream=True)
                protected_scan()
            finally:
                rc.stop_worker(self)
        print(self.label + "_LAB", self.api, self.total, self.mb, self.source, tasks)
        first, a, found_a = self.cycle(choice, tasks, lab_dir, 1)
        second, b, found_b = self.cycle(choice, tasks, lab_dir, 2)
        cli = self.host.cli
        series = cli("trial-series", "--cycle", *first, "--cycle", *second)
        history = cli("trial-history", str(lab_dir))
        if (series["verdict"] not in ("inconclusive", "regression") or len(series["cycles"]) != 2
                or series["live_writes"] or series["hardware_qualified"] or history["preferred_variant"] is not None
                or history["live_writes"] or history["hardware_qualified"] or len(history["timeline"]) != 2
                or any("checks_incomplete" not in row["issues"] for row in series["cycles"])
                or any(current["activities"] != archived["activities"] or current["timing"] != archived["timing"]
                       for current, archived in zip(series["cycles"], history["timeline"]))):
            raise ValueError("series or history overstated the evidence")
        print(self.label + "_SERIES", self.api, series["verdict"], history["decision"], [found_a, found_b])
        self.results(tasks, [a, b])
        self.check_state(False)

    def results(self, tasks, cycles):
        for task in tasks:
            print("MIXED_RESULT", self.api, task, json.dumps(assess(cycles, task, self.total)))
        self.switch_results()
