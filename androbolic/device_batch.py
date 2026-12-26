"""Use the Android cleanup adapters through the ordered recovery journal."""

import json
from pathlib import Path

from . import cleanup
from . import debloat
from . import trial
from .adb_tools import CheckupError
from .batch_journal import BatchJournal, ChangeRejected


_FIELDS = {
    "animation": ("action",),
    "package": ("package",),
    "private_dns": ("hostname",),
    "freezer": ("value",),
    "kernel_resource": ("action", "selector", "value"),
    "governor": ("policy", "value"),
    "background": ("package",),
    "preinstalled": ("package", "profile"),
    "ads": ("package", "profile"),
}


def load_manifest(path):
    with path.open("rb") as stream:
        contents = stream.read(32769)
    if len(contents) > 32768:
        raise CheckupError("The group manifest is too large.")
    try:
        actions = json.loads(contents)
    except (ValueError, RecursionError) as error:
        raise CheckupError("The group manifest must be a JSON list of actions.") from error
    if not isinstance(actions, list) or not 1 <= len(actions) <= 16:
        raise CheckupError("The group manifest needs one to sixteen actions.")
    for action in actions:
        if not isinstance(action, dict) or not isinstance(action.get("kind"), str):
            raise CheckupError("Invalid group manifest action.")
        fields = _FIELDS.get(action["kind"])
        if (fields is None or set(action) != {"kind", *fields}
                or any(not isinstance(action[key], str) or not action[key] for key in fields)):
            raise CheckupError("Invalid fields for the selected group action.")
    # App actions share package identity even if they write different settings.
    packages = [action["package"] for action in actions if "package" in action]
    if len(set(packages)) != len(packages):
        raise CheckupError("Use at most one action per package in a group.")
    return actions


class DeviceBatch:
    def __init__(self, device, directory, choice):
        self.device = device
        self.identity = device.key
        self.steps = {}
        self.kept = set()
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with cleanup.journal(directory):
            pass
        self.journal = BatchJournal(directory / "cleanup.sqlite3", self, scope=[choice, device.transport],
                                    exclusive=self._no_single_change, on_start=cleanup.record_change)

    def _no_single_change(self, db):
        cleanup.require_fresh_baseline(db, self.device)
        if cleanup.active(db, self.device):
            raise CheckupError("Resolve the active single-operation receipt before starting a group.")

    def prepare(self, actions, *, keep_packages, keep_functions, trial_id, base):
        self.kept = set(keep_packages)
        self._check_kept()
        steps = []
        for action in actions:
            kind = action["kind"]
            if kind in ("ads", "preinstalled"):
                from . import firmware_cleanup

                profile_path = base / Path(action["profile"])
                steps.append(firmware_cleanup.plan(
                    self.device, action["package"], profile_path, kind=kind,
                    keep_packages=keep_packages, keep_functions=keep_functions, approval_scope=self.journal.scope,
                ))
                continue
            arguments = [action[field] for field in _FIELDS[kind]]
            if kind == "kernel_resource" and action["action"] == "swappiness":
                value = action["value"]
                if not value.isascii() or not value.isdecimal() or len(value) > 3:
                    raise CheckupError("Swappiness must be an integer from 0 to 100.")
                arguments[2] = int(value)
            if kind == "animation":
                plan = cleanup.animation_plan(self.device, keep_functions, trial_id, action=arguments[0])
                key = "animation:" + plan["setting"]
            elif kind in ("package", "background"):
                prepare = cleanup.prepare if kind == "package" else cleanup.prepare_background
                plan = prepare(self.device, arguments[0], keep_packages, keep_functions, trial_id)
                key = kind + ":" + plan["package"]
            elif kind == "governor":
                plan = cleanup.prepare_governor(self.device, *arguments, keep_functions, trial_id)
                key = "governor:" + action["policy"]
            else:
                plan = cleanup.prepare_specialized(self.device, kind, arguments, keep_functions, trial_id)
                key = f"resource:{action['action']}:{action['selector']}" if kind == "kernel_resource" else kind
            steps.append({"id": key, "before": {"plan": plan, "applied": False},
                          "after": {"plan": plan, "applied": True}})
        self.bind(steps)
        return steps

    def bind(self, steps):
        self.steps = {step["id"]: step for step in steps}

    def firmware_changed(self, steps):
        originals = set()
        for step in steps:
            before = step["before"]
            original = (before["firmware"]["fingerprint"] if step["id"].startswith("firmware:")
                        else before["plan"]["build"])
            originals.add(original)
        current = self.device.shell("getprop", "ro.build.fingerprint")
        return len(originals) == 1 and current == self.device.build and current not in originals

    def stale_reason(self, step):
        # Only positive evidence can release independent, earlier actions.
        # Ordinary drift, transport loss and an unreadable package remain blocking.
        if step["id"].startswith("firmware:"):
            from . import firmware_cleanup
            return firmware_cleanup.stale_reason(self.device, step)
        plan = step["before"].get("plan")
        if not plan or self.device.build != plan["build"]:
            return None
        if step["id"].startswith("animation:"):
            current = debloat.animation_value(self.device.shell, plan["setting"])
            if (current is not None and current != plan["value"] and float(current) == float(plan["value"])
                    and cleanup.window_scale_matches(self.device, plan["setting"], current, require_enabled=False)):
                return "setting_reformatted"
        if plan.get("kind") in ("kernel_resource", "governor") or "package" in plan:
            reason = cleanup.stale_reason(self.device, plan)
            if reason in ("app_removed", "app_changed", "app_enabled_state_changed", "app_uid_changed",
                          "boot_changed", "boot_unbound", "kernel_changed", "resource_changed"):
                return reason
        return None

    def archive_reason(self, steps):
        if self.firmware_changed(steps):
            return "build_changed"
        self.bind(steps)
        stale = False
        for step in steps:
            if step["status"] == "stale":
                if self.stale_reason(step) != step["reason"]:
                    return None
                stale = True
            elif (step["status"] not in ("restored", "ready", "skipped")
                  or self.read(step["id"]) != step["before"]):
                return None
        return "stale_steps" if stale else None

    def _legacy_protections(self, steps):
        """Untimed beta 5/6 groups duplicated all owner protections in each app step."""
        error = "Cannot prove the original protections from these group steps."
        if not isinstance(steps, list) or not 1 <= len(steps) <= 16:
            raise CheckupError(error)
        animations = {v: k for k, v in cleanup.ANIMATION_SETTINGS.items()}
        actions, targets, apps, background = [], set(), set(), set()
        sample = None
        for step in steps:
            key = step.get("id") if isinstance(step, dict) else None
            if (not isinstance(key, str) or key in targets or step.get("status") != "restored"
                    or not isinstance(step.get("before"), dict)):
                raise CheckupError(error)
            targets.add(key)
            kind, _, target = key.partition(":")
            if kind == "animation" and target in animations:
                actions.append({"kind": kind, "action": animations[target]})
            elif (kind in ("package", "background") and target not in apps
                  and debloat.PACKAGE_LINE.fullmatch("package:" + target)):
                sample = step["before"].get("plan")
                apps.add(target)
                if kind == "background":
                    background.add(target)
                actions.append({"kind": "package", "package": target})
            else:
                raise CheckupError(error)
        if not isinstance(sample, dict):
            raise CheckupError(error)
        kept, functions = sample.get("keep_packages", []), sample.get("keep_functions", [])
        if (not isinstance(kept, list) or not isinstance(functions, list)
                or not all(isinstance(item, str) for item in kept + functions)):
            raise CheckupError(error)
        # Rebuild both sides without a trial or profile. Any different owner check,
        # installation, Home, missing field or timed step invalidates this fallback.
        fresh = self.prepare(actions, keep_packages=kept, keep_functions=functions, trial_id=None, base=None)
        # AOSP may prune an explicit allow after restoring AppOps. Rebuild the
        # app identity using the enabled package, then require the exact saved
        # restriction and let the normal recovery reader verify its UID and mode.
        for step in fresh:
            plan = step["before"]["plan"]
            if plan.get("package") in background:
                step["id"] = "background:" + plan["package"]
                restored = {**plan, "kind": "background", "enabled": plan["previous"],
                            "uid": int(plan["installation"][0]), "previous": "allow", "value": "ignore"}
                step["before"]["plan"] = step["after"]["plan"] = restored
        if cleanup.digest(steps) != cleanup.digest([{**step, "status": "restored"} for step in fresh]):
            raise CheckupError(error)
        return {"functions": functions, "packages": kept, "home": sample["home"]}

    def measurement_checkpoint(self, receipt, phase, baseline):
        def prepare(db, steps, checks):
            cleanup.require_latest_change(db, self.identity, receipt, require_marker=phase == "recheck")
            self.bind(steps)
            self.original_home = checks.get("home")
            self.kept = set(checks["packages"])
            self._check_kept()

        return self.journal.measurement_checkpoint(receipt, phase, baseline, prepare,
                                                   legacy_checks=self._legacy_protections)

    def _check_kept(self):
        if self.kept and self.kept - cleanup.inventory(self.device, "-e"):
            raise ChangeRejected("At least one required package could not be verified as enabled.")

    def read_for_recovery(self, key):
        try:
            current = self.read(key, recovering=True)
            step = self.steps[key]
            if key.startswith("firmware:") and current not in (step["before"], step["after"]):
                return None
            return current
        except CheckupError:
            if key.startswith(("package:", "background:", "firmware:", "governor:", "resource:")) and self.stale_reason(self.steps[key]):
                return None
            raise

    def read(self, key, *, recovering=False):
        if key.startswith("firmware:"):
            from . import firmware_cleanup
            return firmware_cleanup.read(self.device, key)
        step = self.steps[key]
        plan = step["before"]["plan"]
        if self.device.build != plan["build"]:
            raise CheckupError("Android build changed since the group was planned.")
        for applied in (False, True):
            if cleanup.change_matches(self.device, plan, applied, recovering=recovering):
                if key.startswith("package:"):
                    enabled = plan["package"] in cleanup.inventory(self.device, "-e")
                    if enabled == applied:
                        continue
                return step["after" if applied else "before"]
        return None

    def change(self, key, expected, target):
        if key.startswith("firmware:"):
            from . import firmware_cleanup
            forward = target["enabled"] == 3
            if forward:
                self._check_kept()
            firmware_cleanup.change(self.device, key, expected, target)
            if forward:
                self._verify_forward_packages()
            return
        device = self.device
        plan, forward = target["plan"], target["applied"]
        if self.read(key, recovering=not forward) != expected:
            raise ChangeRejected("The group action changed before the write.")
        adapter = cleanup.SETTING_BACKENDS.get(plan.get("kind"))
        try:
            if not forward:
                cleanup.restore_change(device, plan)
                return
            self._check_kept()
            if "package" in plan:
                prepare = cleanup.prepare_background if plan.get("kind") == "background" else cleanup.prepare
                try:
                    refreshed = prepare(device, plan["package"], plan.get("keep_packages", ()),
                                        plan.get("keep_functions", ()), plan.get("trial_id"))
                except CheckupError as error:
                    raise ChangeRejected(str(error)) from error
                if refreshed != plan:
                    raise ChangeRejected("The application no longer matches the approved action.")
            if debloat.launcher(device.shell) != plan["home"]:
                raise ChangeRejected("Home resolution changed before the write.")
            if adapter:
                adapter.write(device, plan)
            elif plan.get("kind") == "background":
                cleanup.background_trial.apply(device.shell, cleanup.background_writer(device, plan),
                                                 device.api, plan["package"], plan)
            elif "setting" in plan:
                if not cleanup.window_scale_matches(device, plan["setting"], plan["previous"]):
                    raise ChangeRejected("Animation settings are unavailable or disabled.")
                cleanup.change_animation(device, plan["setting"], plan["previous"], plan["value"])
            else:
                device.change("disable-user", plan["package"], plan["version"], plan["previous"],
                              plan["installation"])
        except (cleanup.WriteRejected, cleanup.background_trial.PreconditionChanged) as error:
            raise ChangeRejected(str(error)) from error
        except CheckupError as error:
            if adapter and isinstance(error, adapter.PreconditionChanged):
                raise ChangeRejected(str(error)) from error
            raise
        if debloat.launcher(device.shell) != plan["home"]:
            raise CheckupError("Home resolution changed after applying a group action.")
        self._verify_forward_packages()

    def _verify_forward_packages(self):
        try:
            self._check_kept()
        except ChangeRejected as error:
            raise CheckupError("A required package is no longer enabled.") from error


def run(device, directory, args):
    group = DeviceBatch(device, directory, args.choice)
    journal = group.journal
    if args.command == "group-status":
        return journal.active() or {"status": "idle"}
    if args.command == "group-archive":
        if args.confirm != args.receipt:
            raise CheckupError("Confirm the exact group receipt to archive a stale group.")
        return journal.archive(args.receipt, group.archive_reason)
    if args.command == "group-rollback":
        group.bind(journal.recovery_steps(args.receipt))
        return journal.rollback(args.receipt, confirm_uncertain=args.confirm_uncertain)
    if journal.active():
        raise CheckupError("Resolve the active group receipt first. Use group-status to find it.")
    trial_id = None
    if args.trial:
        baseline = trial.baseline_for(device, args.trial, starting_in=directory, keep_packages=args.keep_package)
        trial_id = cleanup.digest(baseline)
    actions = load_manifest(args.manifest)
    journal.scope.extend((actions, sorted(set(args.keep_package)), sorted(set(args.keep_function)), trial_id))
    steps = group.prepare(actions, keep_packages=args.keep_package, keep_functions=args.keep_function,
                          trial_id=trial_id, base=args.manifest.parent)
    checks = set(args.keep_function)
    for step in steps:
        if step["id"].startswith("firmware:"):
            checks.add("home")
        else:
            checks.update(step["before"]["plan"].get("keep_functions", ()))
    checks = dict.fromkeys(sorted(checks), "unchecked")
    # Firmware-only steps carry an identity but no Home component. Pin Home
    # to the approved plan as well, so reconnect checks need no profile file.
    homes = {step["before"]["plan"]["home"] for step in steps if "plan" in step["before"]}
    if not homes:
        homes.add(debloat.launcher(device.shell))
        journal.scope.append(next(iter(homes)))
    if len(homes) != 1:
        raise CheckupError("Home changed while planning the group.")
    # An empty baseline can identify protections but cannot qualify a timing measurement.
    protection = {"functions": list(checks), "packages": sorted(group.kept), "home": next(iter(homes))}
    measurement = (trial_id or "", protection)
    if args.command == "group-apply":
        return {**journal.apply(steps, args.confirm, measurement=measurement),
                "owner_checks": checks, "speedup_measured": False}
    plan = journal.plan(steps, measurement=measurement)
    review = []
    for action, step in zip(actions, steps):
        before, after = step["before"], step["after"]
        if action["kind"] in ("ads", "preinstalled"):
            original, wanted = before["enabled"], after["enabled"]
        else:
            snapshot = before["plan"]
            original = snapshot["previous"]
            wanted = snapshot.get("value", 3 if action["kind"] == "package" else snapshot.get("target"))
        review.append({"id": step["id"], "kind": action["kind"], "before": original, "after": wanted})
    return {**plan, "actions": review, "owner_checks": checks, "speedup_measured": False}
