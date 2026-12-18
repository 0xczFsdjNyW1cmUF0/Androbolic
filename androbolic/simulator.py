"""Synthetic device used by the public simulation. No subprocesses or ADB."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .checkup import CheckupError


class DemoDevice:
    optional_app = "org.example.puzzle"

    def __init__(self, fail_home, initial_animation="1.0"):
        self.fail_home = fail_home
        self.launcher_failure_triggered = False
        self.package_reverted_after_fault = False
        self.package_state = 0
        self.optional_state = 0
        self.animation = initial_animation
        self.original_home = "com.demo.launcher/.Home"
        self.home = self.original_home

    def __call__(self, *args, transport_id=None):
        if args == ("devices", "-l"):
            return "List of devices attached\nvirtual-demo device transport_id:1\n"
        if args == ("devices",):
            return "List of devices attached\nvirtual-demo\tdevice\n"
        if args[:3] != ("-s", "virtual-demo", "shell") or transport_id not in (None, "1"):
            raise CheckupError("Unexpected virtual-device command.")
        cmd = args[3:]
        if cmd == ("am", "get-current-user"):
            return "0"
        if cmd == ("getprop", "ro.build.fingerprint"):
            return "demo/android/release"
        if cmd == ("getprop", "ro.build.version.sdk"):
            return "24"
        if cmd == ("getprop", "ro.serialno"):
            return "virtual-demo"
        if cmd == ("getprop", "ro.kernel.qemu"):
            return ""
        if cmd == ("settings", "--user", "0", "get", "secure", "android_id"):
            return "1234567890abcdef"
        if cmd[:3] == ("pm", "list", "packages"):
            system = ["android", "com.android.egg", "com.miui.msa.global"]
            apps = [] if "-3" in cmd else system
            if "-s" not in cmd and ("-e" not in cmd or self.optional_state != 3):
                apps.append(self.optional_app)
            return "\n".join(f"package:{app}" for app in apps)
        if cmd[:3] == ("cmd", "package", "resolve-activity"):
            return self.home
        if cmd[:3] == ("cmd", "package", "query-activities"):
            if "android.intent.category.HOME" in cmd:
                return self.original_home
            if "android.intent.category.LAUNCHER" in cmd:
                return self.optional_app + "/.Main"
            return "No activities found"
        if cmd[:3] == ("cmd", "package", "query-receivers"):
            return "No receivers found"
        if cmd == ("dumpsys", "package", "--checkin", self.optional_app):
            return ""
        if cmd == ("dumpsys", "package", self.optional_app):
            return (f"Packages:\n  Package [{self.optional_app}] (abc):\n"
                    "    codePath=/data/app/puzzle\n    versionCode=1\n"
                    "    userId=10123\n    lastUpdateTime=2026-01-01 01:02:03\n"
                    f"    User 0: installed=true hidden=false suspended=false enabled={self.optional_state}")
        if cmd[:2] == ("sh", "-c") and transport_id == "1":
            # Model the guarded Package Manager change entirely in memory.
            if cmd[3] == "androbolic-animation":
                if cmd[4:9] != ("virtual-demo", "1234567890abcdef", "demo/android/release",
                                "window_animation_scale", self.animation):
                    return "androbolic_precondition_failed"
                self.animation = cmd[9]
                return ""
            if cmd[4:7] != ("virtual-demo", "1234567890abcdef", "demo/android/release") or cmd[8:] != (
                self.optional_app, "1", "/data/app/puzzle", str(self.optional_state),
                "10123", "2026-01-01 01:02:03", "-"
            ):
                return "androbolic_precondition_failed"
            self.optional_state = {"disable-user": 3, "default-state": 0}[cmd[7]]
            return ""
        if cmd == ("dumpsys", "package", "com.android.egg"):
            return f"User 0: installed=true hidden=false enabled={self.package_state}"
        if cmd == ("pm", "disable-user", "--user", "0", "com.android.egg"):
            self.package_state = 3
            if self.fail_home:
                self.launcher_failure_triggered = True
                self.home = "No activity found"
            return "Success"
        if cmd == ("pm", "default-state", "--user", "0", "com.android.egg"):
            self.package_state = 0
            self.home = self.original_home
            self.package_reverted_after_fault = self.launcher_failure_triggered
            return "Success"
        if cmd == ("settings", "get", "global", "window_animation_scale"):
            return self.animation
        if cmd == ("dumpsys", "window", "-a", "windows"):
            return f"Animation settings: disabled=false window={self.animation} transition=1.0 animator=1.0"
        if len(cmd) == 5 and cmd[:4] == ("settings", "put", "global", "window_animation_scale"):
            self.animation = cmd[4]
            return ""
        if cmd == ("settings", "delete", "global", "window_animation_scale"):
            self.animation = "null"
            return ""
        raise CheckupError("Unexpected virtual-device operation.")


def simulate_app_cleanup():
    from . import cleanup

    android = DemoDevice(False)
    device = cleanup.Device(android, ("virtual-demo", "1"))
    package = android.optional_app
    with TemporaryDirectory(prefix="androbolic-app-") as directory:
        folder = Path(directory)
        shortlist = cleanup.cleanup_plan(device, folder)["apps_to_review"]
        if package not in shortlist:
            raise CheckupError("The example app was missing from the cleanup shortlist.")
        plan = cleanup.cleanup_plan(device, folder, package)
        change = cleanup.apply(device, folder, package, plan["plan_id"])
        restored = cleanup.rollback(device, folder, change["receipt"])
    return {"package": package, "apps_to_review": shortlist, "after_cleanup": change["status"], "rollback": restored}


def simulate_system_trial():
    from . import cleanup

    android = DemoDevice(False)
    device = cleanup.Device(android, ("virtual-demo", "1"))
    with TemporaryDirectory(prefix="androbolic-tuning-") as directory:
        folder = Path(directory)
        plan = cleanup.tune_plan(device, folder, keep_functions=("home",))
        change = cleanup.tune(device, folder, plan["plan_id"], keep_functions=("home",))
        applied = android.animation
        restored = cleanup.rollback(device, folder, change["receipt"])
    return {"setting": plan["setting"], "before": plan["previous_state"], "applied": applied,
            "restored": restored["restored_state"], "home_check": restored["home_check"],
            "speedup_measured": change["speedup_measured"]}


def rollback_all(restore, device, receipts):
    results = {}
    for name, receipt in reversed(receipts):
        try:
            results[name] = restore(device, receipt)
        except (CheckupError, OSError, ValueError) as error:
            results[name] = {"status": "failed", "error": str(error)}
    return results


def pending_receipts(receipts):
    for name, receipt in receipts:
        try:
            record = json.loads(receipt.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            yield name, receipt
            continue
        if not isinstance(record, dict) or record.get("restored") is not True:
            yield name, receipt


def simulate(disable, tune_animations, restore, fail_home, initial_animation="1.0"):
    device = DemoDevice(fail_home, initial_animation)
    original_state = (device.package_state, device.animation, device.home)
    result = {"synthetic": True}
    receipts = []
    with TemporaryDirectory(prefix="android-checkup-demo-") as directory:
        folder = Path(directory)
        try:
            animation_receipt = folder / "animation.receipt.json"
            receipts.append(("animation", animation_receipt))
            result["animation_change"] = tune_animations(device, "animations", animation_receipt)
            package_receipt = folder / "package.receipt.json"
            receipts.append(("package", package_receipt))
            try:
                result["package_change"] = disable(
                    device, "com.android.egg", "com.android.egg", package_receipt
                )
            except CheckupError as error:
                if (
                    not device.package_reverted_after_fault
                    or device.package_state != original_state[0]
                ):
                    raise
                result["launcher_failure"] = str(error)
            else:
                if fail_home:
                    raise CheckupError("Launcher failure did not trigger recovery.")
        finally:
            result["rollback"] = rollback_all(restore, device, list(pending_receipts(receipts)))
            failures = [name for name, row in result["rollback"].items() if row["status"] == "failed"]
            if failures:
                raise CheckupError(f"Recovery was incomplete: {', '.join(failures)}.")
    if (device.package_state, device.animation, device.home) != original_state:
        raise CheckupError("The simulation did not return to its initial state.")
    result["final_state"] = {
        "package_state": device.package_state,
        "window_animation_scale": device.animation,
        "launcher_restored": device.home == original_state[2],
    }
    return result
