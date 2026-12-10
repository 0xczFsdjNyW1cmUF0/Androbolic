"""Synthetic device used by the public simulation. No subprocesses or ADB."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from checkup import CheckupError


class DemoDevice:
    def __init__(self, fail_home, initial_animation="1.0"):
        self.fail_home = fail_home
        self.launcher_failure_triggered = False
        self.package_reverted_after_fault = False
        self.package_state = 0
        self.animation = initial_animation
        self.original_home = "com.demo.launcher/.Home"
        self.home = self.original_home

    def __call__(self, *args):
        if args == ("devices",):
            return "List of devices attached\nvirtual-demo\tdevice\n"
        if args[:3] != ("-s", "virtual-demo", "shell"):
            raise CheckupError("Unexpected virtual-device command.")
        cmd = args[3:]
        if cmd == ("am", "get-current-user"):
            return "0"
        if cmd == ("getprop", "ro.build.fingerprint"):
            return "demo/android/release"
        if cmd[:3] == ("pm", "list", "packages"):
            return "package:com.android.egg\npackage:com.miui.msa.global\n"
        if cmd[:3] == ("cmd", "package", "resolve-activity"):
            return self.home
        if cmd[:3] == ("cmd", "package", "query-activities"):
            return self.original_home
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
        if len(cmd) == 5 and cmd[:4] == ("settings", "put", "global", "window_animation_scale"):
            self.animation = cmd[4]
            return ""
        if cmd == ("settings", "delete", "global", "window_animation_scale"):
            self.animation = "null"
            return ""
        raise CheckupError("Unexpected virtual-device operation.")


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
