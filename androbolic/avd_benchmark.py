"""Guarded Settings-launch experiment for a dedicated legacy Android Emulator."""

from contextlib import closing
import json
import re
import sqlite3
import time
from uuid import uuid4

from . import batch, cleanup, trial
from .adb_tools import CheckupError
from .art_trial import emulator_console

SCALE = "window_animation_scale"
TARGET = "0.5"
COMPONENT = "com.android.settings/.Settings"
# Early toolbox shells may lack both test and [. Quote the case patterns so
# identity fields are compared literally even if a guest supplies wildcards.
GUARD = """
name=$(getprop ro.boot.qemu.avd_name) || exit 1
case "$name" in "") name=$(getprop ro.kernel.qemu.avd_name) || exit 1 ;; esac
case "$name" in "$4") ;; *) exit 1 ;; esac
value=$(getprop ro.kernel.qemu) || exit 1
case "$value" in 1) ;; *) exit 1 ;; esac
value=$(getprop ro.build.version.sdk) || exit 1
case "$value" in "$1") ;; *) exit 1 ;; esac
value=$(getprop ro.build.fingerprint) || exit 1
case "$value" in "$2") ;; *) exit 1 ;; esac
value=$(cat /proc/sys/kernel/random/boot_id) || exit 1
case "$value" in "$3") ;; *) exit 1 ;; esac
"""
CHANGE = GUARD + """
value=$(settings get global window_animation_scale) || exit 1
case "$value" in "$5") ;; *) exit 1 ;; esac
settings put global window_animation_scale "$6" && echo applied
"""
LAUNCH = GUARD + """
shift 4
exec am start -S -W "$@" -n com.android.settings/.Settings 2>&1
"""
REOPEN = GUARD + """
shift 4
input keyevent 4 || exit 1
sleep 1
exec am start -W "$@" -n com.android.settings/.Settings 2>&1
"""
BACK = GUARD + """
exec input keyevent 4
"""
OPEN = GUARD + """
shift 4
exec am start -W "$@" -n com.android.settings/.Settings 2>&1
"""


def _scale(shell):
    value = shell("settings", "get", "global", SCALE)
    if not re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,4})?", value):
        return None
    text = shell("dumpsys", "window", "-a", "windows")
    if "DUMP TIMEOUT" in text:
        return None
    scales = re.findall(r"^[ \t]*(?:Animation settings: disabled=false window=|mWindowAnimationScale=)"
                        r"([0-9]{1,2}(?:\.[0-9]{1,4})?)[ \t]+(?:transition|mTransitionWindowAnimationScale)=",
                        text, re.M)
    return value if len(scales) == 1 and float(scales[0]) == float(value) else None


def _identity(shell):
    api = shell("getprop", "ro.build.version.sdk")
    build = shell("getprop", "ro.build.fingerprint")
    boot = shell("cat", "/proc/sys/kernel/random/boot_id")
    if (shell("getprop", "ro.kernel.qemu") != "1" or not re.fullmatch(r"[1-9][0-9]?", api)
            or not 9 <= int(api) <= 23 or not re.fullmatch(r"[a-zA-Z0-9_./:+-]{1,200}", build)
            or not re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", boot)):
        raise CheckupError("A verified disposable Android API 9–23 emulator and boot marker are required.")
    return [api, build, boot, shell("getprop", "ro.boot.qemu.avd_name") or shell("getprop", "ro.kernel.qemu.avd_name")]


def _plan(shell, identity):
    original = None
    if int(identity[0]) >= 17:
        try:
            original = _scale(shell)
        except CheckupError:
            pass
    if original is not None and float(original) <= float(TARGET):
        original = None
    return {"identity": identity, "previous": original,
            "action": "window_scale" if original else "single_launch_no_animation"}


def _change(shell, identity, expected, target):
    if shell("sh", "-c", CHANGE, "androbolic", *identity, expected, target) != "applied":
        raise CheckupError("The AVD rejected the guarded scale change. Check avd-status.")
    for attempt in range(12):
        if attempt:
            time.sleep(0.25)
        if _scale(shell) == target:
            return True
    if target == TARGET and shell("settings", "get", "global", SCALE) == TARGET:
        # Older WindowManager releases read the scale at boot but do not observe
        # subsequent writes to Settings. Undo the database change before timing.
        return False
    raise CheckupError("Settings and WindowManager did not verify the scale. Check avd-status.")


def _launch_mode(identity):
    # On ICS a timed force-stop can return the launcher instead of Settings.
    return "force_stop" if int(identity[0]) >= 16 else "reopen"


def _gingerbread_focus(shell):
    dump = shell("dumpsys", "window")
    focus = re.findall(r"^\s*mCurrentFocus=([^\r\n]+)", dump, re.M)
    if "DUMP TIMEOUT" in dump or len(focus) != 1:
        return None
    window = re.fullmatch(r"Window\{[0-9a-f]{1,8} ([a-zA-Z0-9./]+) paused=false\}", focus[0])
    if not window:
        return None
    if window[1] in (COMPONENT, "com.android.settings/com.android.settings.Settings"):
        return "Settings"
    if re.fullmatch(r"com\.android\.launcher[23]?/(?:com\.android\.launcher[23]?)?\.Launcher", window[1]):
        return "Home"
    return None


def _wait_for_focus(shell, expected):
    # On Gingerbread the key event returns while the launcher is still drawing.
    # Keep settling time outside ActivityManager's measured launch.
    for _ in range(12):
        time.sleep(0.5)
        if _gingerbread_focus(shell) == expected:
            time.sleep(0.75)
            if _gingerbread_focus(shell) == expected:
                return
    raise CheckupError(f"The emulator did not settle on {expected}. No timing was accepted.")


def _launch(shell, identity, skip_animation=False):
    flags = ("--activity-no-animation",) if skip_animation else ()
    script = LAUNCH if _launch_mode(identity) == "force_stop" else REOPEN
    if int(identity[0]) <= 10:
        focus = _gingerbread_focus(shell)
        if focus is None:
            raise CheckupError("Unexpected foreground window on Gingerbread. Open Home or Settings.")
        if focus == "Settings":
            shell("sh", "-c", BACK, "androbolic-back", *identity)
        _wait_for_focus(shell, "Home")
        script = OPEN
    text = shell("sh", "-c", script, "androbolic-launch", *identity, *flags)
    times = re.findall(r"^TotalTime: ([0-9]{1,6})$", text, re.M)
    if (len(times) != 1 or not 0 < int(times[0]) <= 600000
            or re.findall(r"^Status: (.*)$", text, re.M) != ["ok"]
            or re.findall(r"^Activity: (.*)$", text, re.M) not in ([COMPONENT], ["com.android.settings/com.android.settings.Settings"])
            or "Warning:" in text or "Error:" in text):
        reason = ("timeout" if "Status: timeout" in text else
                  "warning" if "Warning:" in text else "invalid time" if not times else "unexpected activity or status")
        raise CheckupError(f"ActivityManager did not time a fresh Settings launch ({reason}).")
    if script == OPEN:
        _wait_for_focus(shell, "Settings")
    return int(times[0])


def _measure(shell, plan, phase):
    expected = TARGET if phase == "after" else plan["previous"]
    values = []
    for index in range(6):
        if index in (0, 5) and (_identity(shell) != plan["identity"]
                                or plan["previous"] and _scale(shell) != expected):
            raise CheckupError("The guest, boot or measured scale changed during the experiment.")
        value = _launch(shell, plan["identity"], phase == "after" and not plan["previous"])
        if index:
            values.append(value)
    if _identity(shell) != plan["identity"] or plan["previous"] and _scale(shell) != expected:
        raise CheckupError("The guest changed before the measurement finished.")
    return trial.stats({"samples_ms": trial.samples(values)})


def _restore(db, avd, shell, plan, confirmed):
    if _identity(shell) != plan["identity"]:
        raise CheckupError("Guest or boot changed. Preserve the AVD record for review.")
    current = shell("settings", "get", "global", SCALE)
    if current != plan["previous"]:
        if current != TARGET or not confirmed:
            raise CheckupError("Conflicting or uncertain AVD scale. Preserve the record and review avd-status.")
        _change(shell, plan["identity"], TARGET, plan["previous"])
    if _scale(shell) != plan["previous"]:
        raise CheckupError("The original scale has not been verified by WindowManager.")
    db.execute("DELETE FROM experiments WHERE avd=?", (avd,))


def _experiment(db, avd, shell, plan):
    before = _measure(shell, plan, "before")
    scale_trial = "not_attempted"
    # Keep a durable recovery record before the only persistent guest mutation.
    if plan["previous"]:
        token = uuid4().hex
        db.execute("UPDATE experiments SET stage='pending', token=?, binding=? WHERE avd=?",
                   (token, cleanup.digest(avd, token, plan), avd))
        db.commit()
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT stage, token, plan FROM experiments WHERE avd=?", (avd,)).fetchone()
        if not row or row[:2] != ("pending", token) or row[2] != json.dumps(plan):
            raise CheckupError("The recovery record changed before the experiment.")
        if _change(shell, plan["identity"], plan["previous"], TARGET):
            scale_trial = "runtime_verified"
        else:
            _restore(db, avd, shell, plan, True)
            scale_trial = "inactive_restored"
            plan = dict(plan, previous=None, action="single_launch_no_animation")
    else:
        db.execute("DELETE FROM experiments WHERE avd=?", (avd,))
    try:
        try:
            after = _measure(shell, plan, "after")
        finally:
            if plan["previous"]:
                _restore(db, avd, shell, plan, True)
        restored = _measure(shell, plan, "restored")
    finally:
        # A failed restore leaves the pending record. Do not unlock between phases.
        db.commit()
    result = "unclear"
    if after["max_ms"] < before["min_ms"]:
        result = "faster"
    elif after["min_ms"] > before["max_ms"]:
        result = "slower"
    return {"api_level": int(plan["identity"][0]), "emulator_only": True, "action": plan["action"],
            "metric": "settings_activity_total_time_ms", "functions": "unchecked",
            "scale_trial": scale_trial,
            "launch_mode": _launch_mode(plan["identity"]),
            "rollback": "restored" if scale_trial != "not_attempted" else "no_persistent_change",
            "timing": {"before": before, "after": after, "restored": restored, "result": result,
                       "change_ms": after["median_ms"] - before["median_ms"],
                       "rollback_comparison": trial.compare_restored_timing(before, restored, "same_boot")}}


def run(adb, target, avd, directory, action, confirm=None, *, confirm_uncertain=False, console=emulator_console):
    serial, transport, _ = batch.listed_target(adb, target)
    match = re.fullmatch(r"emulator-([0-9]{4})", serial)
    if (not match or not 5554 <= int(match[1]) <= 5682 or int(match[1]) % 2
            or not re.fullmatch(r"androbolic-legacy-[a-zA-Z0-9_-]{1,48}", avd)):
        raise CheckupError("Select a dedicated local androbolic-legacy-* emulator.")

    old_pty = False

    def shell(*args):
        # A single am start -W can take longer than the ordinary ADB deadline.
        # Never retry a launch or extend the timeout for a settings write.
        options = {"transport_timeout": 60} if len(args) > 2 and args[2] in (LAUNCH, REOPEN, OPEN) else {}
        return adb("-s", serial, "shell", *args, transport_id=transport, legacy_pty=old_pty, **options).strip()

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with console(int(match[1]), avd), closing(sqlite3.connect(directory / "legacy-avd.sqlite3")) as db:
        identity = _identity(shell)
        if identity[3] and identity[3] != avd:
            raise CheckupError("The Android guest name differs from the authenticated AVD.")
        old_pty = int(identity[0]) <= 21
        db.execute("PRAGMA synchronous=FULL")
        db.execute("CREATE TABLE IF NOT EXISTS experiments "
                   "(avd TEXT PRIMARY KEY, stage TEXT, token TEXT, binding TEXT, plan TEXT)")
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT stage, token, binding, plan FROM experiments WHERE avd=?", (avd,)).fetchone()
        if row and row[0] == "pending":
            try:
                plan = json.loads(row[3])
                if (not isinstance(plan, dict) or set(plan) != {"action", "previous", "identity"}
                        or plan["action"] != "window_scale"
                        or not re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,4})?", plan["previous"])
                        or float(plan["previous"]) <= float(TARGET)
                        or row[2] != cleanup.digest(avd, row[1], plan)):
                    raise ValueError
            except (TypeError, ValueError, RecursionError):
                raise CheckupError("Invalid AVD recovery record. Keep it for review.") from None
            if action == "status":
                return {"status": "pending", "receipt": row[1], "same_guest": plan["identity"] == identity}
            if action != "rollback" or row[1] != confirm:
                raise CheckupError("Use avd-status and resolve the pending experiment first.")
            _restore(db, avd, shell, plan, confirm_uncertain)
            db.commit()
            return {"status": "restored"}
        if action == "status":
            return {"status": "idle"}
        plan = _plan(shell, identity)
        binding = cleanup.digest(serial, transport, avd, _launch_mode(identity), plan)
        if action == "plan":
            token = uuid4().hex
            db.execute("REPLACE INTO experiments VALUES (?, 'preview', ?, ?, ?)",
                       (avd, token, binding, json.dumps(plan)))
            db.commit()
            return {"plan_id": token, "api_level": int(identity[0]), "action": plan["action"],
                    "previous": plan["previous"], "target": TARGET if plan["previous"] else None,
                    "fallback": "single_launch_no_animation" if plan["previous"] else None,
                    "launch_mode": _launch_mode(identity),
                    "effect": "Open Settings 18 times on this disposable AVD. Stop it first on API 16+, use Back on older guests."}
        if action != "run" or not row or row[:3] != ("preview", confirm, binding):
            raise CheckupError("Confirm the latest avd-plan on the same connection.")
        db.execute("UPDATE experiments SET stage='consumed' WHERE avd=?", (avd,))
        db.commit()
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT stage, token FROM experiments WHERE avd=?", (avd,)).fetchone() != ("consumed", confirm):
            raise CheckupError("Another preview replaced this experiment before the first launch.")
        return _experiment(db, avd, shell, plan)
