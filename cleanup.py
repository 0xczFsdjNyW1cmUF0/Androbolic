"""Reversible cleanup of an optional, user-installed Android app."""

import hashlib
import json
import os
import platform
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import batch
import debloat
from adb_tools import CheckupError, TransportError


ANDROID_ID = ("settings", "--user", "0", "get", "secure", "android_id")
OWNER_FUNCTIONS = (
    "home", "alarm", "notifications", "calls", "payments", "media", "bluetooth-audio",
    "hdmi-input", "remote-buttons", "casting", "navigation", "camera", "steering-controls",
)
HOME_QUERY = ("--components", "--user", "0", "-a", "android.intent.action.MAIN",
              "-c", "android.intent.category.HOME")
PROTECTED_COMPONENTS = re.compile(
    r"sharedUser\s*=|android\.permission\.(?:BIND_[A-Z_]+|WRITE_SECURE_SETTINGS|"
    r"MANAGE_DEVICE_ADMINS|MODIFY_PHONE_STATE|INSTALL_PACKAGES)|"
    r"android\.(?:intent\.action\.(?:DEVICE_ADMIN_ENABLED|CALL_BUTTON|DIAL|CALL|MAIN_CAR_MODE|"
    r"SMS_DELIVER|WAP_PUSH_DELIVER)|telephony\.action\.(?:SMS|WAP_PUSH)_DELIVER)|"
    r"android\.app\.role\.|android\.service\.|android\.accessibilityservice\.|android\.intent\.category\.APP_MAPS|"
    r"android\.view\.InputMethod|android\.net\.VpnService|PRIVILEGED|PERSISTENT",
    re.IGNORECASE,
)

# The ADB socket is bound to the selected transport. Check physical identity, build
# and foreground user again inside the same shell invocation as the mutation.
GUARDED_CHANGE = (
    'reject() { printf "androbolic_precondition_failed"; exit 0; }\n'
    '[ "$(getprop ro.serialno)" = "$1" ] && '
    '[ "$(settings --user 0 get secure android_id)" = "$2" ] && '
    '[ "$(getprop ro.build.fingerprint)" = "$3" ] && '
    '[ "$(am get-current-user)" = 0 ] || reject\n'
    'details="$(dumpsys package "$5")" || reject\n'
    'printf "%s\\n" "$details" | grep -Eq "^[[:blank:]]*versionCode=$6([[:blank:]]|$)" || reject\n'
    'printf "%s\\n" "$details" | sed "s/^[[:blank:]]*//" | grep -Fxq "codePath=$7" || reject\n'
    'state="$(printf "%s\\n" "$details" | grep -E "^[[:blank:]]*User 0:.*[[:blank:]]installed=true([[:blank:]]|$)")" || reject\n'
    'for flag in installed=true hidden=false suspended=false "enabled=$8"; do\n'
    '  printf "%s\\n" "$state" | grep -Eq "(^|[[:blank:]])$flag([[:blank:]]|$)" || reject\n'
    'done\n'
    'pm list packages --user 0 -3 | grep -Fxq "package:$5" || reject\n'
    'exec pm "$4" --user 0 "$5"'
)


def state_dir():
    if platform.system() == "Windows":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Androbolic" / "Recovery"
    if platform.system() == "Darwin":
        return Path.home() / "Library" / "Application Support" / "Androbolic"
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "androbolic"


def digest(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


class WriteRejected(CheckupError):
    """The device rejected the preflight before running Package Manager."""


class Device:
    def __init__(self, adb, target):
        serial, transport, _ = batch.listed_target(adb, target)
        self.adb, self.serial, self.transport = adb, serial, transport
        hardware = self.shell("getprop", "ro.serialno")
        android_id = self.shell(*ANDROID_ID)
        self.build = self.shell("getprop", "ro.build.fingerprint")
        api = self.shell("getprop", "ro.build.version.sdk")
        if (
            self.shell("am", "get-current-user") != "0"
            or api not in {str(level) for level in range(24, 37)}
            or not re.fullmatch(r"[a-zA-Z0-9._-]{4,128}", hardware)
            or hardware.lower() == "unknown"
            or not re.fullmatch(r"[a-fA-F0-9]{16}", android_id)
            or int(android_id, 16) == 0
            or not self.build or not self.build.isascii() or not self.build.isprintable()
        ):
            raise CheckupError("Cleanup requires supported Android, foreground user 0 and a verifiable physical device.")
        self.identity = hardware, android_id, self.build
        self.key = digest(hardware, android_id)
        self.api = int(api)

    def shell(self, *args):
        return self.adb("-s", self.serial, "shell", *args, transport_id=self.transport).strip()

    def change(self, action, package, stamp, expected):
        response = self.shell("sh", "-c", GUARDED_CHANGE, "androbolic", *self.identity,
                              action, package, *stamp, str(expected))
        if response == "androbolic_precondition_failed":
            raise WriteRejected("The device or app changed during preflight. No change was sent.")


def inventory(device, *flags):
    lines = device.shell("pm", "list", "packages", "--user", "0", *flags).splitlines()
    matches = [debloat.PACKAGE_LINE.fullmatch(line) for line in lines]
    if not all(matches):
        raise CheckupError("Android returned an unrecognised package inventory.")
    return {match[1] for match in matches}


def protected_name(package):
    return (package in debloat.KNOWN_ADS or package == debloat.TRIAL_PACKAGE
            or bool(set(re.split(r"[._-]", package.lower())) & (debloat.PROTECTED_NAMES | debloat.NAME_SIGNALS))
            or package.lower().startswith(debloat.PROTECTED_PREFIXES))


def app_state(device, package):
    if not debloat.PACKAGE_LINE.fullmatch(f"package:{package}"):
        raise CheckupError("Choose one exact Android package name.")
    output = device.shell("dumpsys", "package", package)
    if not re.search(r"^\s*Package \[" + re.escape(package) + r"\] \(", output, re.M):
        raise CheckupError("Could not verify the installed package.")
    users = re.findall(r"^[ \t]*User 0:[^\r\n]*[ \t]installed=true\b[^\r\n]*$", output, re.M)
    version = re.findall(r"^[ \t]*versionCode=(\d+)\b", output, re.M)
    paths = re.findall(r"^[ \t]*codePath=(/[a-zA-Z0-9._~=/+-]+)[ \t]*$", output, re.M)
    if len(users) == len(version) == len(paths) == 1:
        state = re.search(r"\benabled=([0-4])\b", users[0])
        if state and "hidden=false" in users[0] and "suspended=false" in users[0]:
            return [version[0], paths[0]], int(state[1]), output
    raise CheckupError("Could not verify the package's version, enabled state and user flags.")


def role_holders(output):
    if not output.startswith(("ROLE STATE (dumpsys role):", "ROLE MANAGER STATE (dumpsys role):")):
        raise CheckupError("Could not verify the Android role holders.")
    holders = set()
    pattern = r"^[ \t]*holders=[ \t]*(\[[^\]]*\]|[^\s]+)[ \t]*$"
    fields = re.findall(pattern, output, re.M)
    if len(re.findall(r"^[ \t]*holders=", output, re.M)) != len(fields):
        raise CheckupError("Could not verify the Android role holders.")
    for field in fields:
        names = field[1:-1].split() if field.startswith("[") else [field]
        if not all(name == "android" or debloat.PACKAGE_LINE.fullmatch(f"package:{name}") for name in names):
            raise CheckupError("Could not verify the Android role holders.")
        holders.update(names)
    return holders


def has_activity(device, package, *intent):
    output = device.shell("cmd", "package", "query-activities", "--components", "--user", "0",
                          *intent, "-p", package)
    return any(item.split("/", 1)[0] == package for item in debloat.HOME_COMPONENT.findall(output))


def prepare(device, package, keep_packages=(), keep_functions=(), trial_id=None):
    kept = sorted(set(keep_packages))
    checks = sorted(set(keep_functions))
    if package in kept:
        raise CheckupError("The owner marked this app as required.")
    if set(checks) - set(OWNER_FUNCTIONS):
        raise CheckupError("Unknown required function.")
    version, previous, details = app_state(device, package)
    if (protected_name(package) or PROTECTED_COMPONENTS.search(details)
            or package not in inventory(device, "-3") or package in inventory(device, "-s")):
        raise CheckupError("Cleanup supports optional user-installed apps without protected roles.")
    if device.api >= 29 and package in role_holders(device.shell("dumpsys", "role")):
        raise CheckupError("The app holds an Android system role.")
    if any(has_activity(device, package, "-a", "android.intent.action.VIEW", "-d", uri)
           for uri in ("geo:0,0", "google.navigation:q=0,0")):
        raise CheckupError("The app provides navigation.")
    home = debloat.launcher(device.shell)
    homes = debloat.HOME_COMPONENT.findall(device.shell("cmd", "package", "query-activities", *HOME_QUERY))
    if (home not in homes or any(item.split("/", 1)[0] == package for item in homes)
            or not any(has_activity(device, package, "-a", "android.intent.action.MAIN", "-c",
                                    f"android.intent.category.{category}")
                       for category in ("LAUNCHER", "LEANBACK_LAUNCHER"))):
        raise CheckupError("Choose an optional app with a launcher icon that does not provide a Home screen.")
    enabled = inventory(device, "-e")
    if previous not in (0, 1) or package not in enabled:
        raise CheckupError("Cleanup requires a currently enabled app.")
    if set(kept) - enabled:
        raise CheckupError("At least one required app could not be verified as enabled.")
    plan = {"package": package, "version": version, "previous": previous, "home": home, "build": device.build}
    if kept:
        plan["keep_packages"] = kept
    if checks:
        plan["keep_functions"] = checks
    if trial_id:
        plan["trial_id"] = trial_id
    return plan


@contextmanager
def journal(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    database = sqlite3.connect(directory / "cleanup.sqlite3")
    try:
        database.execute("PRAGMA synchronous=FULL")
        database.execute(
            "CREATE TABLE IF NOT EXISTS active_cleanup "
            "(device TEXT PRIMARY KEY, receipt TEXT UNIQUE NOT NULL, plan TEXT NOT NULL)"
        )
        database.execute(
            "CREATE TABLE IF NOT EXISTS restored_cleanup "
            "(device TEXT PRIMARY KEY, receipt TEXT UNIQUE NOT NULL, plan TEXT NOT NULL)"
        )
        yield database
    finally:
        database.close()


def active(database, device):
    return database.execute("SELECT receipt, plan FROM active_cleanup WHERE device=?", (device.key,)).fetchone()


def mark_restored(database, device):
    # Keep the latest original values for investigation after a sudden Android
    # power loss. A closed receipt is never eligible for an automatic write.
    database.execute(
        "REPLACE INTO restored_cleanup SELECT device, receipt, plan FROM active_cleanup WHERE device=?",
        (device.key,),
    )
    database.execute("DELETE FROM active_cleanup WHERE device=?", (device.key,))


def cleanup_plan(device, directory, package=None, keep_packages=(), keep_functions=(), trial_id=None):
    with journal(directory) as database:
        row = active(database, device)
        last_restored = database.execute(
            "SELECT plan FROM restored_cleanup WHERE device=?", (device.key,)
        ).fetchone()
    if row:
        if package is not None:
            raise CheckupError(f"Roll back the active cleanup first using receipt {row[0]}.")
        plan = json.loads(row[1])
        return {"active_receipt": row[0], "package": plan["package"],
                "outcome": "verified" if plan.get("verified") else "unverified"}
    if package is None:
        if trial_id:
            raise CheckupError("Select the package to include in this cleanup trial.")
        candidates = (inventory(device, "-3") & inventory(device, "-e")) - set(keep_packages)
        result = {"apps_to_review": sorted(app for app in candidates if not protected_name(app))}
        if last_restored:
            plan = json.loads(last_restored[0])
            result["last_restore"] = {"package": plan["package"], "previous_state": plan["previous"]}
        return result
    plan = prepare(device, package, keep_packages, keep_functions, trial_id)
    return {
        "package": package,
        "action": "disable-user",
        "previous_state": "default" if plan["previous"] == 0 else "enabled",
        "plan_id": digest(device.key, device.transport, plan),
        "protected_packages": plan.get("keep_packages", []),
        "owner_checks": dict.fromkeys(plan.get("keep_functions", []), "unchecked"),
    }


def restore_app(device, plan, *, allow_disabled_restore=True):
    package = plan["package"]
    if device.build != plan["build"]:
        raise CheckupError("Android build changed since cleanup.")
    version, current, _ = app_state(device, package)
    if version != plan["version"] or package not in inventory(device, "-3") or package in inventory(device, "-s"):
        raise CheckupError("The installed app changed since cleanup.")
    original = plan["previous"]
    if current == original:
        return
    if current != 3:
        raise CheckupError("The app was changed outside Androbolic.")
    if not allow_disabled_restore:
        raise CheckupError("The cleanup outcome was unverified. Confirm that nobody changed the app independently "
                           "before using --confirm-uncertain.")
    device.change({0: "default-state", 1: "enable"}[original], package, version, current)
    if app_state(device, package)[:2] != (version, original) or package not in inventory(device, "-e"):
        raise CheckupError("Android did not restore the app's original enabled state.")


def apply(device, directory, package, approval, keep_packages=(), keep_functions=(), trial_id=None):
    plan = prepare(device, package, keep_packages, keep_functions, trial_id)
    if approval != digest(device.key, device.transport, plan):
        raise CheckupError("The cleanup plan changed. Generate a new plan and confirm it with the owner.")
    receipt = uuid4().hex
    with journal(directory) as database:
        with database:
            database.execute("BEGIN IMMEDIATE")
            row = active(database, device)
            if row:
                raise CheckupError(f"Roll back the active cleanup first using receipt {row[0]}.")
            database.execute("INSERT INTO active_cleanup VALUES (?, ?, ?)", (device.key, receipt, json.dumps(plan)))
        # A committed receipt survives a crash or a lost transport. A second
        # transaction serialises the device change with all rollback attempts.
        with database:
            database.execute("BEGIN IMMEDIATE")
            row = active(database, device)
            if not row or row[0] != receipt:
                raise CheckupError("The cleanup receipt was closed before applying the plan.")
            try:
                if prepare(device, package, keep_packages, keep_functions, trial_id) != plan:
                    raise CheckupError("The app changed before cleanup. Generate a new plan.")
            except (CheckupError, TransportError, KeyboardInterrupt):
                database.execute("DELETE FROM active_cleanup WHERE receipt=?", (receipt,))
                database.commit()
                raise
            try:
                device.change("disable-user", package, plan["version"], plan["previous"])
                if (app_state(device, package)[:2] != (plan["version"], 3)
                        or debloat.launcher(device.shell) != plan["home"]):
                    raise CheckupError("Could not verify that the app was disabled and Home still resolves.")
                if keep_packages and set(keep_packages) - inventory(device, "-e"):
                    raise CheckupError("A required app is no longer enabled.")
            except WriteRejected:
                database.execute("DELETE FROM active_cleanup WHERE receipt=?", (receipt,))
                database.commit()
                raise
            except (TransportError, KeyboardInterrupt) as error:
                raise CheckupError(f"Cleanup outcome is unknown. Reconnect and roll back using receipt {receipt}.") from error
            except CheckupError as error:
                try:
                    restore_app(device, plan)
                except (CheckupError, TransportError) as recovery_error:
                    raise CheckupError(f"Rollback could not finish. Use receipt {receipt} to retry.") from recovery_error
                mark_restored(database, device)
                database.commit()
                raise CheckupError("Cleanup verification failed. The original app state was restored.") from error
            database.execute("UPDATE active_cleanup SET plan=? WHERE receipt=?",
                             (json.dumps({**plan, "verified": True}), receipt))
    return {"package": package, "status": "disabled", "receipt": receipt, "speedup_measured": False,
            "owner_checks": dict.fromkeys(plan.get("keep_functions", []), "unchecked")}


def trial_checkpoint(device, directory, phase, trial_id):
    with journal(directory) as database:
        row = active(database, device)
        if phase in ("before", "control"):
            if row:
                raise CheckupError("Record the baseline before applying cleanup.")
            return None, ()
        if phase == "restored":
            if row:
                raise CheckupError("Finish rollback before measuring the restored state.")
            row = database.execute("SELECT receipt, plan FROM restored_cleanup WHERE device=?", (device.key,)).fetchone()
        if not row:
            raise CheckupError("There is no cleanup receipt for this measurement phase.")
        receipt, raw_plan = row
        plan = json.loads(raw_plan)
        if plan.get("trial_id") != trial_id:
            raise CheckupError("The cleanup receipt belongs to a different baseline.")
        if phase == "after" and not plan.get("verified"):
            raise CheckupError("The applied cleanup has not been verified.")
        expected = 3 if phase == "after" else plan["previous"]
        if plan["build"] != device.build or app_state(device, plan["package"])[:2] != (plan["version"], expected):
            raise CheckupError("The build or package state no longer matches the cleanup receipt.")
        if plan.get("keep_packages") and set(plan["keep_packages"]) - inventory(device, "-e"):
            raise CheckupError("A required app is no longer enabled. Check it before recording a measurement.")
        return receipt, plan.get("keep_functions", [])


def rollback(device, directory, receipt, confirm_uncertain=False):
    with journal(directory) as database, database:
        database.execute("BEGIN IMMEDIATE")
        row = active(database, device)
        if not row or row[0] != receipt:
            raise CheckupError("No matching active receipt for this physical device.")
        plan = json.loads(row[1])
        restore_app(device, plan, allow_disabled_restore=plan.get("verified", False) or confirm_uncertain)
        mark_restored(database, device)
    return {"package": plan["package"], "status": "restored"}
