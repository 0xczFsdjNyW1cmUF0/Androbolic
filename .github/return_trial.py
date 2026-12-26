"""Two-app returns with and without process loss, exclusively on disposable KVM guests."""
import json
import os
import re
from statistics import median
import time

import multitasking_trial as mixed
import pressure_trial as lab
import rc_avd as rc


MODES = ("resident", "reloaded")


def returned(before, current, removed):
    """Android must resume the original ActivityRecord in its original task."""
    mismatch = []
    if not before[0] or not current[0] or (current[0] != before[0]) != removed:
        mismatch.append("process")
    if before[1] != current[1]:
        mismatch.append("activity")
    if before[2] != current[2]:
        mismatch.append("task")
    if mismatch:
        raise ValueError("return mismatch: " + ",".join(mismatch))


def background(activities, package, component, previous, partner):
    other, screen, identity = partner
    if (other != "com.android.settings" or identity[2] == previous[2]
            or lab.resumed(activities, other, screen, identity=True) != identity[1:]):
        raise ValueError("wrong foreground while verifying background task")
    # A last-paused reference can outlive its entry in the task stack.
    pattern = (r"^[ \t]*(?:\*[ \t]*)?Hist[ \t]+#[0-9]+:[ \t]+ActivityRecord\{([0-9a-f]+) u0 "
               + re.escape(package) + r"/([\w.$]+) t([0-9]+)\}[ \t]*\r?$")
    matches = [(token, task) for token, name, task in re.findall(pattern, activities, re.M)
               if lab.canonical(package, name) == component]
    if matches != [previous[1:]]:
        raise ValueError("background activity missing or ambiguous")


def assess(cycles, total):
    """No pooling between apps or between resident and recreated returns."""
    if len(cycles) != 2 or any(len(cycle) != 3 for cycle in cycles):
        raise ValueError("two complete return cycles required")
    result = dict(metrics={}, pressure_verified={}, hardware_qualified=False, owner_checks="unchecked",
                  natural_eviction_verified=False, input_readiness_verified=False)
    seen = set()
    for app, fields, memory in (("files", ("return_ms", "work_ms"), "available_mib"),
                                ("settings", ("settings_ms", "display_ms"), "settings_available_mib")):
        tracks = set()
        passed = True
        for mode in MODES:
            # Settings is always resident, before any controlled process removal.
            label = "files_" + mode if app == "files" else "settings_before_files_" + mode
            groups = [[row[mode] for row in cycle] for cycle in cycles]
            windows = [[dict(row, available_mib=row[memory]) for row in cycle] for cycle in groups]
            pressure = lab.pressure_verified(windows, total)
            result["pressure_verified"][label] = pressure
            passed = passed and pressure
            for key in fields:
                series = [[row[key] for row in cycle] for cycle in groups]
                metric = lab.timing_targets(series)
                tracks.update(tuple(map(tuple, cycle)) for cycle in series)
                refs = [row for cycle in series for row in (cycle[0], cycle[2])]
                metric["medians_ms"] = [[median(values) for values in cycle] for cycle in series]
                metric["references_comparable"] = max(map(min, refs)) <= min(map(max, refs)) + 20
                metric["independent_samples"] = series[0] != series[1]
                passed = (passed and metric["target_20_percent"] and min(metric["conservative_gain_ms"]) >= 10
                          and metric["references_comparable"] and metric["independent_samples"])
                result["metrics"][label + "_" + key] = metric
        result[app + "_target_20"] = passed and len(tracks) == 8
        if tracks & seen:
            result["files_target_20"] = result["settings_target_20"] = False
        seen.update(tracks)
    result["independent_tracks"] = len(seen) == 16
    return result


class ReturnTrial(mixed.JointTrial):
    label = "RETURN"
    symptom = "reload"
    scenario = "Settings to Files and text picker, resident and after controlled background process removal"
    task, mode = "app-switch", "controlled-pair"
    activities = {"work", "reload", "reload_work"}

    def guard(self):
        if os.environ.get("RETURN_TRIAL") != "yes":
            raise ValueError("return trial requires the dedicated disposable runner")
        super().guard()

    def prepare_return(self, previous, partner, *, removed):
        # Only the stock Files task on this dedicated guest may be removed.
        # Neither a force-stop nor a new task would exercise Android's restoration path.
        package, initial, action = self.tasks["files"]
        if (lab.tasks_for("package:" + package, self.api).get("files") != (package, initial, action)
                or not previous[0] or previous[0] == partner[2][0]):
            raise ValueError("invalid background target")
        component = initial[-1].split("/")[1]

        def verify(expected_pid):
            self.guard()
            background(self.read("dumpsys", "activity", "activities"), package, component, previous, partner)
            if self.pid(partner[0]) != partner[2][0] or self.pid(package) != expected_pid:
                raise ValueError("participant process changed while in background")

        verify(previous[0])
        if removed:
            if self.read("am", "kill", "--user", "0", package):
                raise ValueError("background removal not acknowledged")
            self.await_exit(package)
        time.sleep(.35)
        verify(None if removed else previous[0])

    def first_action(self, task, identity):
        package, initial, action = self.tasks[task]
        component = ".Settings" if task == "settings" else initial[-1].split("/")[1]
        output = self.read("am", "start", "-W", "--user", "0", *action)
        ms, screen = lab.measurement(output, package, inside=True)
        visible = self.visible(package, screen)
        pair = lab.canonical(package, component), lab.canonical(package, screen)
        lab.verify_screens((identity[0], visible[0]), pair, self.screens.setdefault(task, pair))
        return ms, (package, screen, visible)

    def visit(self, removed):
        # A fresh pair isolates picker state and Android's repeated-crash bookkeeping.
        # Seed times are never counted. Both subsequent switches use the existing tasks.
        switch = lab.Trial._switch
        settings, _ = switch(self, "settings", True, setup=True)
        files, _ = switch(self, "files", True, setup=True)
        if any(a == b for a, b in zip(settings, files)):
            raise ValueError("two independent apps and tasks required")
        headroom = self.available()
        current, to_settings = switch(self, "settings", False)
        returned(settings, current, False)
        display, partner = self.first_action("settings", current)
        self.prepare_return(files, partner, removed=removed)
        available = self.available()
        # On Nougat request reuse of the top Files instance on both paths.
        # A flag never proves reuse. Check process, activity and task independently.
        current, to_files = switch(self, "files", False, recreated=removed, single_top=self.api == 25)
        returned(files, current, removed)
        work, _ = self.first_action("files", current)
        return dict(return_ms=to_files, work_ms=work, settings_ms=to_settings, display_ms=display,
                    available_mib=available, settings_available_mib=headroom)

    def ready_tasks(self):
        # Only Home readiness can be retried. Never repeat a failed process removal.
        if self.api == 34:
            rc.ready_home(self)
        return self.preflight()

    def preflight(self):
        for removed in (False, True):
            self.visit(removed)
        print("RETURN_PREFLIGHT", self.api, "verified resident and recreated task, both screens")
        return ["files", "settings"]

    def measure(self, tasks, name):
        loaded = name != "disabled"
        self.check_state(not loaded)
        if self.api == 34:
            rc.ready_home(self)
        rows = {mode: {} for mode in MODES}
        start = self.heartbeat() if loaded else None
        for pair in range(6):
            for removed in ((True, False) if pair % 2 else (False, True)):
                mode = MODES[int(removed)]
                try:
                    values = self.visit(removed)
                except (RuntimeError, ValueError):
                    print("RETURN_INCOMPLETE", self.api, name, pair, mode, json.dumps(rows))
                    raise
                if pair:  # exactly one unmeasured warm-up per mode
                    for key, value in values.items():
                        rows[mode].setdefault(key, []).append(value)
        cpu = lab.cpu_percent(start, self.heartbeat()) if loaded else 0
        self.check_state(not loaded)
        for row in rows.values():
            row["cpu_percent"] = cpu
        print("RETURN_PHASE", self.api, name, json.dumps(rows))
        return rows

    def tracks(self, row):
        live, restored = (row[mode] for mode in MODES)
        return (live, restored), {"--samples-ms": live["return_ms"], "--work-ms": live["work_ms"],
                                  "--reload-ms": restored["return_ms"], "--reload-work-ms": restored["work_ms"]}

    def review_measurements(self, result):
        return (super().review_measurements(result) and result.get("mode") == self.mode
                and "controlled_reload" in result["criterion"]["issues"])

    def results(self, tasks, cycles):
        print("RETURN_RESULT", self.api, json.dumps(assess(cycles, self.total)))
