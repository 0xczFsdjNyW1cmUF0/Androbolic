"""Reversible cleanup of an optional, user-installed Android app."""

import hashlib
import json
import os
import platform
import re
import sqlite3
import time
from contextlib import contextmanager
from .batch_journal import active_on, invalidate_approval, readiness, recovery_probe
from pathlib import Path
from uuid import uuid4

from . import batch
from . import background_trial
from . import debloat
from . import freezer_trial
from . import kernel_resources
from . import kernel_trial
from . import private_dns_trial
from .adb_tools import CheckupError, TransportError
from .android_roles import role_holders


ANDROID_ID = ("settings", "--user", "0", "get", "secure", "android_id")
ANIMATION_SETTINGS = {
    "window-animation": debloat.ANIMATION_KEY,
    "transition-animation": "transition_animation_scale",
    "animator-duration": "animator_duration_scale",
}
WINDOW_SCALE_INDEX = {setting: index for index, setting in enumerate(ANIMATION_SETTINGS.values())}
CAMERA_ACTIONS = (
    "android.media.action.STILL_IMAGE_CAMERA", "android.media.action.STILL_IMAGE_CAMERA_SECURE",
    "android.media.action.IMAGE_CAPTURE", "android.media.action.IMAGE_CAPTURE_SECURE",
    "android.media.action.VIDEO_CAMERA", "android.media.action.VIDEO_CAPTURE",
    "android.provider.action.MOTION_PHOTO_CAPTURE", "android.provider.action.MOTION_PHOTO_CAPTURE_SECURE",
)
CAMERA_BUTTON = "android.intent.action.CAMERA_BUTTON"
OWNER_FUNCTIONS = (
    "home", "alarm", "notifications", "sync", "calls", "payments", "media", "bluetooth-audio",
    "hdmi-input", "hdmi-output", "remote-buttons", "casting", "navigation", "camera", "steering-controls", "network",
)
SETTING_BACKENDS = {
    "governor": kernel_trial, "private_dns": private_dns_trial, "kernel_resource": kernel_resources,
    "freezer": freezer_trial,
}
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
GUARDED_IDENTITY = (
    'reject() { printf "androbolic_precondition_failed"; exit 0; }\n'
    '[ "$(getprop ro.serialno)" = "$1" ] && '
    '[ "$(settings --user 0 get secure android_id)" = "$2" ] && '
    '[ "$(getprop ro.build.fingerprint)" = "$3" ] && '
    '[ "$(am get-current-user)" = 0 ] || reject\n'
)
GUARDED_APP = GUARDED_IDENTITY + (
    'details="$(dumpsys package "$5")" || reject\n'
    'printf "%s\\n" "$details" | grep -Eq "^[[:blank:]]*versionCode=$6([[:blank:]]|$)" || reject\n'
    'printf "%s\\n" "$details" | sed "s/^[[:blank:]]*//" | grep -Fxq "codePath=$7" || reject\n'
    'state="$(printf "%s\\n" "$details" | grep -E "^[[:blank:]]*User 0:.*[[:blank:]]installed=true([[:blank:]]|$)")" || reject\n'
    'for flag in installed=true hidden=false suspended=false "enabled=$8"; do\n'
    '  printf "%s\\n" "$state" | grep -Eq "(^|[[:blank:]])$flag([[:blank:]]|$)" || reject\n'
    'done\n'
    'pm list packages --user 0 -3 | grep -Fxq "package:$5" || reject\n'
)
# Appended arguments pin the installation and the role dump read immediately
# before dispatch. Undo checks the installation even when a role has changed.
_INSTALL_AND_ROLES = r"""
uid="$(printf '%s\n' "$details" | sed -nE 's/^[[:blank:]]*(userId|appId)=([0-9]+)([[:blank:]].*)?$/\2/p')" || reject
updated="$(printf '%s\n' "$details" | sed -nE 's/^[[:blank:]]*lastUpdateTime=(.*)$/\1/p')" || reject
case "$install_time" in
    ms:*)
        checkin="$(dumpsys package --checkin "$5")" || reject
        row="$(printf '%s\n' "$checkin" | grep -F "pkg,$5,$uid,$6,")" || reject
        case "$install_time" in
            ms:u:*) installed="$(printf '%s\n' "$checkin" | grep '^pkg-usr,0,' | cut -d, -f6)"
                    updated="ms:u:$(echo "$row" | cut -d, -f5),$installed" ;;
            *) updated="ms:$(echo "$row" | cut -d, -f5,6)" ;;
        esac ;;
esac
[ "$uid" = "$install_uid" ] && [ "$updated" = "$install_time" ] || reject
"""
GUARDED_ROLES = r"""
if [ "$role_hash" != - ]; then
    roles="$(dumpsys role)" || reject
    roles="$(printf '%s' "$roles" | sed '/^[[:blank:]]*packages_hash=/d')" || reject
    actual="$(printf '%s' "$roles" | sha256sum)" || reject
    [ "${actual%% *}" = "$role_hash" ] || reject
fi
"""
_INSTALL_AND_ROLES += GUARDED_ROLES
GUARDED_CHANGE = GUARDED_APP + 'install_uid="$9" install_time="${10}" role_hash="${11}"\n' + _INSTALL_AND_ROLES + (
    'exec pm "$4" --user 0 "$5"'
)
GUARDED_BACKGROUND = GUARDED_APP + (
    'entries="$(pm list packages --user 0 -U)" || reject\n'
    'owners="$(printf "%s\\n" "$entries" | grep -E " uid:${9}$")" || reject\n'
    '[ "$owners" = "package:$5 uid:${9}" ] || reject\n'
    'uid_mode="$(cmd appops get --user 0 "${9}" RUN_ANY_IN_BACKGROUND)" || reject\n'
    '[ "$uid_mode" = "$(printf "No operations.\\nDefault mode: allow")" ] || reject\n'
    'mode="$(cmd appops get --user 0 "$5" RUN_ANY_IN_BACKGROUND)" || reject\n'
    'case "${10}:${11}" in allow:ignore|ignore:allow) ;; *) reject ;; esac\n'
    '[ "$(printf "%s\\n" "$mode" | wc -l)" -eq 1 ] || reject\n'
    'printf "%s\\n" "$mode" | grep -Exq "RUN_ANY_IN_BACKGROUND: ${10}'
    '(; time=[+0-9dhms-]+ ago)?(; rejectTime=[+0-9dhms-]+ ago)?'
    '(; duration=[+0-9dhms-]+| [(]running[)])?" || reject\n'
    'install_uid="${12}" install_time="${13}" role_hash="${14}"\n'
) + _INSTALL_AND_ROLES + (
    'exec cmd appops set --user 0 "$5" RUN_ANY_IN_BACKGROUND "${11}"'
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


GUARDED_ANIMATION = GUARDED_IDENTITY + (
    'case "$4" in window_animation_scale|transition_animation_scale|animator_duration_scale) ;; *) reject ;; esac\n'
    '[ "$(settings get global "$4")" = "$5" ] || reject\n'
    'exec settings put global "$4" "$6"'
)


class Device:
    def __init__(self, adb, target, *, receipt_lookup=False, allow_disposable_art=False, user="0"):
        serial, transport, _ = batch.listed_target(adb, target)
        self.adb, self.serial, self.transport = adb, serial, transport
        # Reject legacy guests before asking for a modern foreground user or
        # reading persistent device identifiers. These commands can be absent.
        api = self.shell("getprop", "ro.build.version.sdk")
        if not re.fullmatch(r"[1-9][0-9]{1,2}", api) or int(api) < 24:
            raise CheckupError("Cleanup requires supported Android and a verifiable physical device.")
        if (not re.fullmatch(r"0|[1-9][0-9]{0,4}", user) or int(user) > 21473
                or self.shell("am", "get-current-user") != user):
            raise CheckupError("Select the current foreground Android user explicitly for app cleanup.")
        self.user = user
        hardware = self.shell("getprop", "ro.serialno")
        android_id = self.shell(*ANDROID_ID)
        self.build = self.shell("getprop", "ro.build.fingerprint")
        if (
            not re.fullmatch(r"[a-zA-Z0-9._-]{4,128}", hardware)
            or hardware.lower() == "unknown"
            or not self.build or not self.build.isascii() or not self.build.isprintable()
        ):
            raise CheckupError("Cleanup requires supported Android and a verifiable physical device.")
        # Android can omit leading zeroes when formatting a random 64-bit ID.
        if not re.fullmatch(r"[a-fA-F0-9]{12,16}", android_id) or int(android_id, 16) == 0:
            raise CheckupError("Could not verify the Android ID for the foreground user.")
        self.identity = hardware, android_id, self.build
        self.key = digest(hardware, android_id) if user == "0" else digest(hardware, android_id, user)
        self.api = int(api)
        if not allow_disposable_art and self.shell("getprop", "ro.kernel.qemu") == "1":
            name = self.shell("getprop", "ro.boot.qemu.avd_name") or self.shell("getprop", "ro.kernel.qemu.avd_name")
            if name.startswith("androbolic-art-"):
                raise CheckupError("Use only ART trial commands on a dedicated androbolic-art-* emulator.")
        if not receipt_lookup:
            self.require_supported()

    def require_supported(self):
        if self.api > 36:
            raise CheckupError("Live cleanup supports Android API 24–36.")

    def shell(self, *args):
        if "--user" in args and self.user != "0":
            pos = args.index("--user") + 1
            if args[pos] == "0":
                args = (*args[:pos], self.user, *args[pos + 1:])
        return self.adb("-s", self.serial, "shell", *args, transport_id=self.transport).strip()

    def change(self, action, package, stamp, expected, installation):
        self.require_supported()
        guard = (GUARDED_CHANGE.replace("--user 0", f"--user {self.user}")
                 .replace("User 0:", f"User {self.user}:")
                 .replace("pkg-usr,0,", f"pkg-usr,{self.user},")
                 .replace('get-current-user)" = 0', f'get-current-user)" = {self.user}'))
        response = self.shell("sh", "-c", guard, "androbolic", *self.identity,
                              action, package, *stamp, str(expected), *installation,
                              role_guard(self, package, action == "disable-user"))
        if response == "androbolic_precondition_failed":
            raise WriteRejected("The device or app changed during preflight. No change was sent.")


def inventory(device, *flags):
    lines = device.shell("pm", "list", "packages", "--user", "0", *flags).splitlines()
    matches = [debloat.INVENTORY_LINE.fullmatch(line) for line in lines]
    if not all(matches):
        raise CheckupError("Android returned an unrecognised package inventory.")
    return {match[1] for match in matches}


def protected_name(package):
    return (package in debloat.KNOWN_ADS or package == debloat.TRIAL_PACKAGE
            or bool(set(re.split(r"[._-]", package.lower())) & (debloat.PROTECTED_NAMES | debloat.NAME_SIGNALS))
            or package.lower().startswith(debloat.PROTECTED_PREFIXES))


def package_details(device, package):
    if not debloat.PACKAGE_LINE.fullmatch(f"package:{package}"):
        raise CheckupError("Choose one exact Android package name.")
    output = device.shell("dumpsys", "package", package)
    if "DUMP TIMEOUT" in output or not re.search(r"^\s*Package \[" + re.escape(package) + r"\] \(", output, re.M):
        raise CheckupError("Could not verify the installed package.")
    return output


def has_protected_components(details):
    if PROTECTED_COMPONENTS.search(details):
        return True
    actions = re.findall(r'^[ \t]*(?:([\w.]+):|Action: "([\w.]+)")[ \t]*$', details, re.M)
    return any((table or intent_filter) in (*CAMERA_ACTIONS, CAMERA_BUTTON) for table, intent_filter in actions)


def installation_stamp(device, package, details, *, legacy=False):
    ids = re.findall(r"^[ \t]*(?:userId|appId)=(\d+)(?:[ \t].*)?$", details, re.M)
    times = re.findall(r"^[ \t]*lastUpdateTime=(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)$", details, re.M)
    if len(ids) != 1 or len(times) != 1:
        raise CheckupError("Could not verify the package UID and installation time.")
    if not legacy:
        try:
            raw = device.shell("dumpsys", "package", "--checkin", package)
        except CheckupError:
            raw = ""
        rows = [line.split(",") for line in raw.splitlines() if line.startswith(f"pkg,{package},")]
        if rows:
            error = "Could not verify the package installation timestamps."
            if len(rows) != 1 or len(rows[0]) < 6 or rows[0][2] != ids[0]:
                raise CheckupError(error)
            # Through Android 12L, pkg carries firstInstallTime,lastUpdateTime.
            # From Android 13 the install time belongs to the individual user.
            prefix = "ms:"
            values = rows[0][4:6]
            if device.api >= 33:
                users = [line.split(",") for line in raw.splitlines()
                         if line.startswith(f"pkg-usr,{device.user},")]
                if len(users) != 1 or len(users[0]) < 6:
                    raise CheckupError(error)
                prefix = "ms:u:"
                values[1] = users[0][5]
            if not all(re.fullmatch(r"[1-9][0-9]{10,15}", value) for value in values):
                raise CheckupError(error)
            return [ids[0], prefix + ",".join(values)]
    return [ids[0], times[0]]


def same_installation(device, plan, details):
    stamp = plan.get("installation")
    if stamp is None:
        return True  # Legacy recovery requires owner confirmation before writing.
    current = installation_stamp(device, plan["package"], details, legacy=not stamp[1].startswith("ms:"))
    if stamp[1].startswith("ms:") and not current[1].startswith("ms:"):
        raise CheckupError("Could not verify the original installation timestamp.")
    return current == stamp


def role_guard(device, package, forward):
    if not forward or device.api < 29:
        return "-"
    try:
        roles = device.shell("dumpsys", "role")
        if package in role_holders(roles, device.user):
            raise WriteRejected("The app now holds a protected Android role.")
    except (CheckupError, TransportError) as error:
        raise WriteRejected("Could not confirm an optional app at dispatch.") from error
    stable = re.sub(r"(?m)^[ \t]*packages_hash=[^\n]*\n", "", roles)
    return hashlib.sha256(stable.encode()).hexdigest()


def app_state(device, package):
    return parse_app_state(package_details(device, package), device.user)


def parse_app_state(output, user_id="0"):
    users = re.findall(rf"^[ \t]*User {user_id}:[^\r\n]*[ \t]installed=true\b[^\r\n]*$", output, re.M)
    version = re.findall(r"^[ \t]*versionCode=(\d+)\b", output, re.M)
    paths = re.findall(r"^[ \t]*codePath=(/[a-zA-Z0-9._~=/+-]+)[ \t]*$", output, re.M)
    if len(users) == len(version) == len(paths) == 1:
        state = re.search(r"\benabled=([0-4])\b", users[0])
        if state and "hidden=false" in users[0] and "suspended=false" in users[0]:
            return [version[0], paths[0]], int(state[1]), output
    raise CheckupError("Could not verify the package's version, enabled state and user flags.")


def handler_packages(device, *intent, receivers=False):
    query = "query-receivers" if receivers else "query-activities"
    output = device.shell("cmd", "package", query, "--components", "--user", "0", *intent)
    if output == ("No receivers found" if receivers else "No activities found"):
        return set()
    lines = output.splitlines()
    if not lines or not all(debloat.HOME_COMPONENT.fullmatch(line) for line in lines):
        raise CheckupError("Could not verify Android intent handlers.")
    return {component.split("/", 1)[0] for component in lines}


def has_activity(device, package, *intent):
    return package in handler_packages(device, *intent, "-p", package)


def protected_handlers(device, package=None):
    scope = ("-p", package) if package else ()
    for uri in ("geo:0,0", "google.navigation:q=0,0"):
        yield from handler_packages(device, "-a", "android.intent.action.VIEW", "-d", uri, *scope)
    for action in CAMERA_ACTIONS:
        yield from handler_packages(device, "-a", action, *scope)
    yield from handler_packages(device, "-a", CAMERA_BUTTON, *scope, receivers=True)


def apps_to_review(device, keep_packages):
    candidates = (inventory(device, "-3") & inventory(device, "-e")) - set(keep_packages)
    candidates = {package for package in candidates if not protected_name(package)}
    if not candidates:
        return []
    launcher_apps = set()
    for category in ("LAUNCHER", "LEANBACK_LAUNCHER"):
        launcher_apps.update(handler_packages(device, "-a", "android.intent.action.MAIN",
                                               "-c", f"android.intent.category.{category}"))
    candidates &= launcher_apps
    if not candidates:
        return []
    _, homes = debloat.home_activities(device.shell)
    blocked = inventory(device, "-s") | {component.split("/", 1)[0] for component in homes}
    if device.api >= 29:
        blocked |= role_holders(device.shell("dumpsys", "role"), device.user)
    blocked.update(protected_handlers(device))
    return [package for package in sorted(candidates - blocked)
            if not has_protected_components(package_details(device, package))]


def prepare(device, package, keep_packages=(), keep_functions=(), trial_id=None):
    kept = sorted(set(keep_packages))
    checks = sorted(set(keep_functions))
    if package in kept:
        raise CheckupError("The owner marked this app as required.")
    if set(checks) - set(OWNER_FUNCTIONS):
        raise CheckupError("Unknown required function.")
    version, previous, details = app_state(device, package)
    if (protected_name(package) or has_protected_components(details)
            or package not in inventory(device, "-3") or package in inventory(device, "-s")):
        raise CheckupError("Cleanup supports optional user-installed apps without protected roles.")
    if device.api >= 29 and package in role_holders(device.shell("dumpsys", "role"), device.user):
        raise CheckupError("The app holds an Android system role.")
    if package in protected_handlers(device, package):
        raise CheckupError("The app handles a protected camera or navigation action.")
    home, homes = debloat.home_activities(device.shell)
    if (any(item.split("/", 1)[0] == package for item in homes)
            or not any(has_activity(device, package, "-a", "android.intent.action.MAIN", "-c",
                                    f"android.intent.category.{category}")
                       for category in ("LAUNCHER", "LEANBACK_LAUNCHER"))):
        raise CheckupError("Choose an optional app with a launcher icon that does not provide a Home screen.")
    enabled = inventory(device, "-e")
    if previous not in (0, 1) or package not in enabled:
        raise CheckupError("Cleanup requires a currently enabled app.")
    if set(kept) - enabled:
        raise CheckupError("At least one required app could not be verified as enabled.")
    plan = {"package": package, "version": version, "installation": installation_stamp(device, package, details),
            "previous": previous, "home": home, "build": device.build}
    if device.user != "0":
        plan["user"] = device.user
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
        database.execute(
            "CREATE TABLE IF NOT EXISTS archived_cleanup "
            "(receipt TEXT PRIMARY KEY, device TEXT NOT NULL, plan TEXT NOT NULL, reason TEXT NOT NULL)"
        )
        database.execute("CREATE TABLE IF NOT EXISTS latest_change "
                         "(device TEXT PRIMARY KEY, receipt TEXT NOT NULL)")
        database.execute("CREATE TABLE IF NOT EXISTS single_approval "
                         "(device TEXT PRIMARY KEY, digest TEXT NOT NULL, token TEXT NOT NULL)")
        yield database
    finally:
        database.close()


def change_marker(db, device_key):
    row = db.execute("SELECT receipt FROM latest_change WHERE device=?", (device_key,)).fetchone()
    return digest(device_key, row[0]) if row else None


def require_fresh_baseline(db, device):
    if hasattr(device, "baseline_marker") and change_marker(db, device.key) != device.baseline_marker:
        raise CheckupError("An operation intervened. Record a fresh baseline.")


def record_change(db, device_key, receipt):
    # Mark the start inside the transaction that creates the receipt. Keep
    # historical evidence, even when a later experiment makes it incomparable.
    changed = db.execute("REPLACE INTO latest_change VALUES (?, ?)", (device_key, receipt))
    if changed.rowcount != 1 or change_marker(db, device_key) != digest(device_key, receipt):
        raise CheckupError("The journal cannot identify this operation. No change was started.")
    db.execute("DELETE FROM single_approval WHERE device=?", (device_key,))
    invalidate_approval(db, device_key)


def require_latest_change(db, device_key, receipt, *, require_marker=False):
    row = db.execute("SELECT receipt FROM latest_change WHERE device=?", (device_key,)).fetchone()
    if not row and require_marker:
        raise CheckupError("The journal cannot identify the latest change for this device.")
    if row and row != (receipt,):
        raise CheckupError("A newer operation was started after this measurement trial.")


def _insert_active(database, device, receipt, plan):
    payload = json.dumps(plan, allow_nan=False)
    record_change(database, device.key, receipt)
    database.execute("INSERT INTO active_cleanup VALUES (?, ?, ?)", (device.key, receipt, payload))
    if active(database, device) != (receipt, payload):
        raise CheckupError("The journal cannot store the recovery record.")


def _confirm_active(database, device, receipt, plan):
    confirmed = json.dumps({**plan, "verified": True}, allow_nan=False)
    changed = database.execute("UPDATE active_cleanup SET plan=? WHERE receipt=?", (confirmed, receipt))
    if changed.rowcount != 1 or active(database, device) != (receipt, confirmed):
        raise CheckupError("Cannot verify the journal update. Check the active receipt before continuing.")


def _check_recovery(database, device, plan):
    if active(database, device) or active_on(database, device.key):
        raise CheckupError("Finish the active change before planning another operation.")
    require_fresh_baseline(database, device)
    if not change_matches(device, plan, applied=False) or debloat.launcher(device.shell) != plan["home"]:
        raise CheckupError("Cannot confirm the original state and Home for recovery.")
    receipt = uuid4().hex
    with recovery_probe(database):
        _insert_active(database, device, receipt, plan)
        _confirm_active(database, device, receipt, plan)
        mark_restored(database, device)
    return readiness(home=True)


def recovery_readiness(device, directory, plan):
    """Check original values and journal handling without creating a real receipt or approval."""
    with journal(directory) as database, database:
        database.execute("BEGIN IMMEDIATE")
        return _check_recovery(database, device, plan)


def issue_approval(device, directory, plan):
    token = uuid4().hex
    with journal(directory) as database, database:
        database.execute("BEGIN IMMEDIATE")
        _check_recovery(database, device, plan)
        database.execute("REPLACE INTO single_approval VALUES (?, ?, ?)",
                         (device.key, digest(device.key, device.transport, plan), token))
    return token


def active(database, device):
    return database.execute("SELECT receipt, plan FROM active_cleanup WHERE device=?", (device.key,)).fetchone()


def mark_restored(database, device):
    # Keep the latest original values for investigation after a sudden Android
    # power loss. A closed receipt is never eligible for an automatic write.
    expected = active(database, device)
    copied = database.execute(
        "REPLACE INTO restored_cleanup SELECT device, receipt, plan FROM active_cleanup WHERE device=?",
        (device.key,),
    )
    saved = database.execute("SELECT receipt, plan FROM restored_cleanup WHERE device=?", (device.key,)).fetchone()
    if copied.rowcount != 1 or not expected or saved != expected:
        raise CheckupError("Cannot confirm the restored record. Keep the receipt and recheck recovery.")
    if database.execute("DELETE FROM active_cleanup WHERE device=?", (device.key,)).rowcount != 1:
        raise CheckupError("Cannot close the recovery record. Keep the receipt.")


def describe_change(plan):
    if plan.get("kind") == "governor":
        return {"policy": plan["policy"], "setting": "scaling_governor"}
    if plan.get("kind") == "background":
        return {"package": plan["package"], "operation": background_trial.OPERATION}
    if plan.get("kind") == "kernel_resource":
        return {"action": plan["action"], "selector": plan["selector"]}
    if plan.get("kind") == "freezer":
        return {"setting": plan["setting"], "runtime_effect": "unchecked"}
    if "setting" in plan:
        return {"setting": plan["setting"]}
    return {"package": plan["package"]}


def animation_plan(device, keep_functions=(), trial_id=None, *, action="window-animation"):
    device.require_supported()
    if action not in ANIMATION_SETTINGS:
        raise CheckupError("Choose a supported animation action.")
    setting = ANIMATION_SETTINGS[action]
    previous = debloat.animation_value(device.shell, setting)
    if previous is None:
        raise CheckupError("An explicit original animation scale is required for a verifiable rollback.")
    if float(previous) <= float(debloat.ANIMATION_TRIAL):
        raise CheckupError("The selected animation scale is already at or below 0.5.")
    if not window_scale_matches(device, setting, previous):
        raise CheckupError("WindowManager did not confirm the original animation scale.")
    if set(keep_functions) - set(OWNER_FUNCTIONS):
        raise CheckupError("Unknown required function.")
    return {"setting": setting, "previous": previous, "value": debloat.ANIMATION_TRIAL,
            "build": device.build, "home": debloat.launcher(device.shell),
            "keep_functions": sorted(set(keep_functions)), "trial_id": trial_id}


def tune_plan(device, directory, keep_functions=(), trial_id=None, *, action="window-animation"):
    require_no_active(device, directory)
    plan = animation_plan(device, keep_functions, trial_id, action=action)
    return {**describe_change(plan), "previous_state": plan["previous"], "value": plan["value"],
            "effect": "shorter_" + plan["setting"].removesuffix("_scale"),
            "speedup_measured": False, "scope": "device_global",
            "recovery_check": readiness(home=True),
            "plan_id": issue_approval(device, directory, plan),
            "owner_checks": dict.fromkeys(plan["keep_functions"], "unchecked")}


def change_animation(device, setting, expected, target):
    device.require_supported()
    if setting not in WINDOW_SCALE_INDEX:
        raise CheckupError("Unknown animation setting.")
    result = device.shell("sh", "-c", GUARDED_ANIMATION, "androbolic-animation", *device.identity,
                          setting, expected, target)
    if result == "androbolic_precondition_failed":
        raise WriteRejected("The Android build, user or animation setting changed before the write.")


def window_scale_matches(device, setting, expected, *, require_enabled=True):
    if setting not in WINDOW_SCALE_INDEX:
        raise CheckupError("Unknown animation setting.")
    output = device.shell("dumpsys", "window", "-a", "windows")
    values = re.findall(r"^[ \t]*Animation settings: disabled=(true|false) "
                        r"window=([0-9.]+) transition=([0-9.]+) animator=([0-9.]+)[ \t]*$",
                        output, re.M)
    if "DUMP TIMEOUT" in output or len(values) != 1:
        return False
    disabled, *scales = values[0]
    scale = scales[WINDOW_SCALE_INDEX[setting]]
    return (re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,4})?", scale) is not None
            and (not require_enabled or disabled == "false") and float(scale) == float(expected))


def verify_animation(device, setting, expected, *, require_enabled, original=False):
    for attempt in range(4):
        if attempt:
            time.sleep(0.25)
        value = debloat.animation_value(device.shell, setting)
        if ((value == expected or (original and value is not None and float(value) == float(expected)))
                and window_scale_matches(device, setting, expected, require_enabled=require_enabled)):
            return True
    return False


def cleanup_plan(device, directory, package=None, keep_packages=(), keep_functions=(), trial_id=None):
    with journal(directory) as database:
        row = active(database, device)
        group = active_on(database, device.key)
        last_restored = database.execute(
            "SELECT plan FROM restored_cleanup WHERE device=?", (device.key,)
        ).fetchone()
    if group:
        if package is not None:
            raise CheckupError("Resolve the active group first. Use group-status to find its receipt.")
        return {"active_group_receipt": group[0], "outcome": group[1]}
    if row:
        if package is not None:
            raise CheckupError(f"Roll back the active cleanup first using receipt {row[0]}.")
        plan = json.loads(row[1])
        result = {"active_receipt": row[0], **describe_change(plan),
                  "outcome": "verified" if plan.get("verified") else "unverified"}
        if plan["build"] != device.build:
            result["recovery_blocked"] = "build_changed"
        return result
    device.require_supported()
    if package is None:
        if trial_id:
            raise CheckupError("Select the package to include in this cleanup trial.")
        result = {"apps_to_review": apps_to_review(device, keep_packages)}
        if last_restored:
            plan = json.loads(last_restored[0])
            result["last_restore"] = {**describe_change(plan), "previous_state": plan["previous"]}
        return result
    plan = prepare(device, package, keep_packages, keep_functions, trial_id)
    return {
        "package": package,
        "action": "disable-user",
        "previous_state": "default" if plan["previous"] == 0 else "enabled",
        "recovery_check": readiness(home=True),
        "plan_id": issue_approval(device, directory, plan),
        "protected_packages": plan.get("keep_packages", []),
        "owner_checks": dict.fromkeys(plan.get("keep_functions", []), "unchecked"),
    }


def restore_app(device, plan, *, allow_disabled_restore=True):
    package = plan["package"]
    if device.build != plan["build"]:
        raise CheckupError("Android build changed since cleanup.")
    version, current, details = app_state(device, package)
    if (version != plan["version"] or not same_installation(device, plan, details)
            or package not in inventory(device, "-3") or package in inventory(device, "-s")):
        raise CheckupError("The installed app changed since cleanup.")
    original = plan["previous"]
    if current != original:
        if current != 3:
            raise CheckupError("The app was changed outside Androbolic.")
        if not allow_disabled_restore:
            raise CheckupError("The cleanup outcome was unverified. Confirm that nobody changed the app independently "
                               "before using --confirm-uncertain.")
        device.change({0: "default-state", 1: "enable"}[original], package, version, current,
                      plan.get("installation") or installation_stamp(device, package, details))
        if not change_matches(device, plan, applied=False):
            raise CheckupError("Android did not restore the app's original enabled state.")
    if package not in inventory(device, "-e"):
        raise CheckupError("Android did not restore the app's original enabled state.")


def apply(device, directory, package, approval, keep_packages=(), keep_functions=(), trial_id=None):
    return apply_change(device, directory, approval,
                        lambda: prepare(device, package, keep_packages, keep_functions, trial_id))


def tune(device, directory, approval, keep_functions=(), trial_id=None, *, action="window-animation"):
    return apply_change(device, directory, approval,
                        lambda: animation_plan(device, keep_functions, trial_id, action=action))


def require_no_active(device, directory):
    with journal(directory) as database:
        if active(database, device) or active_on(database, device.key):
            raise CheckupError("Finish the active change before planning another operation.")


def prepare_background(device, package, keep_packages, keep_functions, trial_id):
    app = prepare(device, package, keep_packages, keep_functions, trial_id)
    modes = background_trial.prepare(device.shell, device.api, package)
    return {**app, "kind": "background", "enabled": app["previous"], **modes}


def background_plan(device, directory, package, keep_packages=(), keep_functions=(), trial_id=None):
    require_no_active(device, directory)
    plan = prepare_background(device, package, keep_packages, keep_functions, trial_id)
    return {**describe_change(plan), "previous_state": plan["previous"], "value": plan["value"],
            "recovery_check": readiness(home=True),
            "plan_id": issue_approval(device, directory, plan),
            "owner_checks": dict.fromkeys(plan.get("keep_functions", []), "unchecked"),
            "speedup_measured": False}


def apply_background(device, directory, package, approval, keep_packages=(), keep_functions=(), trial_id=None):
    return apply_change(device, directory, approval,
                        lambda: prepare_background(device, package, keep_packages, keep_functions, trial_id))


def background_writer(device, plan):
    def write(package, uid, expected, target):
        installation = plan.get("installation") or installation_stamp(device, package, package_details(device, package))
        response = device.shell("sh", "-c", GUARDED_BACKGROUND, "androbolic-background", *device.identity,
                                "background", package, *plan["version"], str(plan["enabled"]),
                                str(uid), expected, target, *installation,
                                role_guard(device, package, target == plan["value"]))
        if response == "androbolic_precondition_failed":
            raise WriteRejected("The Android device, app or AppOps state changed before the write.")

    return write


def background_app_matches(device, plan):
    package = plan["package"]
    version, enabled, details = app_state(device, package)
    return (device.build == plan["build"] and same_installation(device, plan, details)
            and (version, enabled) == (plan["version"], plan["enabled"])
            and package in inventory(device, "-3") and package not in inventory(device, "-s")
            and package in inventory(device, "-e"))


def prepare_governor(device, policy, governor, keep_functions, trial_id):
    if not trial_id:
        raise CheckupError("A CPUFreq trial requires a baseline measurement.")
    if set(keep_functions) - set(OWNER_FUNCTIONS):
        raise CheckupError("Unknown required function.")
    plan = kernel_trial.prepare(device, policy, governor)
    return {**plan, "kind": "governor", "trial_id": trial_id, "home": debloat.launcher(device.shell),
            "keep_functions": sorted({"home", *keep_functions})}


def governor_plan(device, directory, policy, governor, keep_functions, trial_id):
    require_no_active(device, directory)
    plan = prepare_governor(device, policy, governor, keep_functions, trial_id)
    return {**describe_change(plan), "previous_state": plan["previous"], "value": plan["value"],
            "kernel_release": plan["kernel_release"], "plan_id": issue_approval(device, directory, plan),
            "recovery_check": readiness(home=True),
            "owner_checks": dict.fromkeys(plan["keep_functions"], "unchecked"), "speedup_measured": False}


def apply_governor(device, directory, policy, governor, approval, keep_functions, trial_id):
    return apply_change(device, directory, approval,
                        lambda: prepare_governor(device, policy, governor, keep_functions, trial_id))


def prepare_specialized(device, kind, arguments, keep_functions, trial_id):
    if kind == "kernel_resource" and not trial_id:
        raise CheckupError("A kernel trial requires a baseline measurement.")
    if kind not in ("private_dns", "kernel_resource", "freezer") or set(keep_functions) - set(OWNER_FUNCTIONS):
        raise CheckupError("Unsupported action or owner check.")
    snapshot = SETTING_BACKENDS[kind].prepare(device, *arguments)
    required = {"network"} if kind == "private_dns" else {"home"}
    return {**snapshot, "kind": kind, "trial_id": trial_id, "home": debloat.launcher(device.shell),
            "keep_functions": sorted(required | set(keep_functions))}


def specialized_plan(device, directory, kind, arguments, keep_functions, trial_id):
    require_no_active(device, directory)
    plan = prepare_specialized(device, kind, arguments, keep_functions, trial_id)
    return {**describe_change(plan), "previous_state": plan["previous"], "value": plan["value"],
            "recovery_check": readiness(home=True),
            "plan_id": issue_approval(device, directory, plan),
            "owner_checks": dict.fromkeys(plan["keep_functions"], "unchecked"), "speedup_measured": False}


def apply_specialized(device, directory, kind, arguments, approval, keep_functions, trial_id):
    return apply_change(device, directory, approval,
                        lambda: prepare_specialized(device, kind, arguments, keep_functions, trial_id))


def change_matches(device, plan, applied, *, recovering=False):
    adapter = SETTING_BACKENDS.get(plan.get("kind"))
    if adapter:
        return adapter.matches(device, plan, applied=applied)
    if plan.get("kind") == "background":
        return background_app_matches(device, plan) and background_trial.matches(
            device.shell, device.api, plan["package"], plan, applied=applied,
        )
    if "setting" in plan:
        expected = plan["value"] if applied else plan["previous"]
        return verify_animation(device, plan["setting"], expected, require_enabled=applied and not recovering,
                                original=not applied)
    expected = 3 if applied else plan["previous"]
    version, current, details = app_state(device, plan["package"])
    return (version, current) == (plan["version"], expected) and same_installation(device, plan, details)


def restore_change(device, plan, *, allow_disabled_restore=True):
    adapter = SETTING_BACKENDS.get(plan.get("kind"))
    if adapter:
        if not allow_disabled_restore and not adapter.matches(device, plan, applied=False):
            raise CheckupError("Confirm no independent change with --confirm-uncertain before restoring the setting.")
        adapter.write(device, plan, restore=True)
        return
    if plan.get("kind") == "background":
        if not background_app_matches(device, plan):
            raise CheckupError("The Android build or app changed since the background trial.")
        background_trial.restore(device.shell, background_writer(device, plan), device.api, plan["package"], plan,
                                 allow_restore=allow_disabled_restore)
        return
    if "setting" not in plan:
        restore_app(device, plan, allow_disabled_restore=allow_disabled_restore)
        return
    if device.build != plan["build"]:
        raise CheckupError("Android build changed since tuning.")
    current = debloat.animation_value(device.shell, plan["setting"])
    if (current is not None and float(current) == float(plan["previous"])
            and window_scale_matches(device, plan["setting"], current, require_enabled=False)):
        return
    if current != plan["previous"]:
        if current != plan["value"]:
            raise CheckupError("The animation setting was changed outside Androbolic.")
        if not allow_disabled_restore:
            raise CheckupError("The tuning outcome was unverified. Confirm no independent change with --confirm-uncertain.")
        change_animation(device, plan["setting"], current, plan["previous"])
    if not change_matches(device, plan, applied=False):
        raise CheckupError("Could not verify the restored animation setting.")


def apply_change(device, directory, approval, prepare_change):
    plan = prepare_change()
    binding = digest(device.key, device.transport, plan)
    receipt = uuid4().hex
    with journal(directory) as database:
        with database:
            database.execute("BEGIN IMMEDIATE")
            if active_on(database, device.key):
                raise CheckupError("Resolve the active group first. Use group-status to find its receipt.")
            row = active(database, device)
            if row:
                raise CheckupError(f"Roll back the active cleanup first using receipt {row[0]}.")
            require_fresh_baseline(database, device)
            consumed = database.execute("DELETE FROM single_approval WHERE device=? AND digest=? AND token=?",
                                        (device.key, binding, approval))
            if consumed.rowcount != 1:
                raise CheckupError("Generate and confirm a fresh plan. The previous approval is stale or already used.")
            _check_recovery(database, device, plan)
            _insert_active(database, device, receipt, plan)
        # A committed receipt survives a crash or a lost transport. A second
        # transaction serialises the device change with all rollback attempts.
        with database:
            database.execute("BEGIN IMMEDIATE")
            row = active(database, device)
            if not row or row != (receipt, json.dumps(plan)):
                raise CheckupError("The cleanup receipt was closed before applying the plan.")
            try:
                if prepare_change() != plan:
                    raise CheckupError("The device state changed. Generate a new plan.")
            except (CheckupError, TransportError, KeyboardInterrupt):
                database.execute("DELETE FROM active_cleanup WHERE receipt=?", (receipt,))
                database.commit()
                raise
            try:
                adapter = SETTING_BACKENDS.get(plan.get("kind"))
                if adapter:
                    try:
                        adapter.write(device, plan)
                    except adapter.PreconditionChanged as error:
                        raise WriteRejected(str(error)) from error
                elif plan.get("kind") == "background":
                    background_trial.apply(device.shell, background_writer(device, plan), device.api,
                                           plan["package"], plan)
                elif "setting" in plan:
                    change_animation(device, plan["setting"], plan["previous"], plan["value"])
                else:
                    device.change("disable-user", plan["package"], plan["version"], plan["previous"],
                                  plan["installation"])
                if not change_matches(device, plan, applied=True) or debloat.launcher(device.shell) != plan["home"]:
                    raise CheckupError("Could not verify the change and Home resolution.")
                if plan.get("keep_packages") and set(plan["keep_packages"]) - inventory(device, "-e"):
                    raise CheckupError("A required app is no longer enabled.")
            except (WriteRejected, background_trial.PreconditionChanged):
                database.execute("DELETE FROM active_cleanup WHERE receipt=?", (receipt,))
                database.commit()
                raise
            except (TransportError, KeyboardInterrupt) as error:
                raise CheckupError(f"Cleanup outcome is unknown. Reconnect and roll back using receipt {receipt}.") from error
            except CheckupError as error:
                try:
                    restore_change(device, plan)
                except (CheckupError, TransportError) as recovery_error:
                    raise CheckupError(f"Rollback could not finish. Use receipt {receipt} to retry.") from recovery_error
                mark_restored(database, device)
                database.commit()
                raise CheckupError("Change verification failed. The original state was restored.") from error
            _confirm_active(database, device, receipt, plan)
    return {**describe_change(plan), "status": "changed" if "setting" in plan or "kind" in plan else "disabled",
            "receipt": receipt, "speedup_measured": False,
            "owner_checks": dict.fromkeys(plan.get("keep_functions", []), "unchecked")}


def trial_checkpoint(device, directory, phase, trial_id):
    with journal(directory) as database:
        row = active(database, device)
        if phase in ("before", "control"):
            if row or active_on(database, device.key):
                raise CheckupError("Record the baseline before applying cleanup or a group.")
            return None, (), None
        restored = phase in ("restored", "recheck")
        if restored:
            if row or active_on(database, device.key):
                raise CheckupError("Finish rollback before measuring the restored state.")
            row = database.execute("SELECT receipt, plan FROM restored_cleanup WHERE device=?", (device.key,)).fetchone()
        if not row:
            raise CheckupError("There is no cleanup receipt for this measurement phase.")
        receipt, raw_plan = row
        require_latest_change(database, device.key, receipt, require_marker=phase == "recheck")
        plan = json.loads(raw_plan)
        if phase != "recheck" and plan.get("trial_id") != trial_id:
            raise CheckupError("The cleanup receipt belongs to a different baseline.")
        if phase == "after" and not plan.get("verified"):
            raise CheckupError("The applied cleanup has not been verified.")
        if plan["build"] != device.build or not change_matches(device, plan, applied=phase == "after"):
            raise CheckupError("The build or device state no longer matches the recovery receipt.")
        if ("package" in plan and "kind" not in plan
                and (plan["package"] in inventory(device, "-e")) != restored):
            raise CheckupError("Package Manager disagrees with the recorded app state.")
        if plan.get("keep_packages") and set(plan["keep_packages"]) - inventory(device, "-e"):
            raise CheckupError("A required app is no longer enabled. Check it before recording a measurement.")
        return receipt, plan.get("keep_functions", []), plan


def rollback(device, directory, receipt, confirm_uncertain=False):
    with journal(directory) as database, database:
        database.execute("BEGIN IMMEDIATE")
        row = active(database, device)
        if not row or row[0] != receipt:
            raise CheckupError("No matching active receipt for this physical device.")
        plan = json.loads(row[1])
        if "package" in plan and "installation" not in plan and not confirm_uncertain:
            raise CheckupError("Legacy receipt without installation identity. Verify the app and use --confirm-uncertain.")
        restore_change(device, plan, allow_disabled_restore=plan.get("verified", False) or confirm_uncertain)
        try:
            home_check = "matches" if debloat.launcher(device.shell) == plan["home"] else "changed"
        except (CheckupError, TransportError):
            home_check = "unverified"
        mark_restored(database, device)
    return {
        **describe_change(plan),
        "status": "restored",
        "restored_state": (plan["previous"] if "setting" in plan or "kind" in plan else
                           {0: "default", 1: "enabled"}[plan["previous"]]),
        "home_check": home_check,
        "owner_checks": dict.fromkeys(plan.get("keep_functions", []), "unchecked"),
    }


def stale_reason(device, plan):
    if device.build != plan["build"]:
        return "build_changed"
    adapter = SETTING_BACKENDS.get(plan.get("kind"))
    if adapter:
        if plan.get("kind") in ("kernel_resource", "governor") and plan.get("boot_id"):
            # A removable disk or CPU policy can disappear across a reboot.
            boot = device.shell("cat", "/proc/sys/kernel/random/boot_id")
            if (re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", boot)
                    and boot.lower() != plan["boot_id"].lower()):
                return "boot_changed"
        reason = adapter.archive_reason(device, plan)
        if reason is not None:
            return reason
        raise CheckupError("Could not verify an independent change. Use rollback if the setting still matches.")
    if "setting" in plan:
        current = debloat.animation_value(device.shell, plan["setting"])
        if (current is not None and current not in (plan["previous"], plan["value"])
                and window_scale_matches(device, plan["setting"], current, require_enabled=False)):
            return "setting_changed"
        raise CheckupError("Could not verify an independent setting change. Use rollback if the value still matches.")
    # Include hidden packages, retained data and apps still installed for another user.
    known = inventory(device, "-u")
    if "android" not in known:
        raise CheckupError("Could not verify the installed package inventory.")
    if plan["package"] not in known:
        return "app_removed"
    details = package_details(device, plan["package"])
    user_rows = [line for line in details.splitlines() if re.match(rf"^[ \t]*User {device.user}:", line)
                 and re.search(r"(?<!\S)installed=(true|false)(?!\S)", line)]
    installed = [re.search(r"(?<!\S)installed=(true|false)(?!\S)", line)[1] for line in user_rows]
    if installed == ["false"]:
        return "app_removed"
    if plan.get("kind") == "background" and installed == ["true"]:
        user, = user_rows
        hidden = re.findall(r"(?<!\S)hidden=(true|false)(?!\S)", user)
        suspended = re.findall(r"(?<!\S)suspended=(true|false)(?!\S)", user)
        if len(hidden) == len(suspended) == 1 and (hidden == ["true"] or suspended == ["true"]):
            return "app_policy_changed"
    version, enabled, _ = parse_app_state(details, device.user)
    if version != plan["version"] or not same_installation(device, plan, details):
        return "app_changed"
    if plan.get("kind") != "background" and enabled not in (plan["previous"], 3):
        return "app_enabled_state_changed"
    if plan.get("kind") == "background":
        if enabled != plan["enabled"]:
            return "app_enabled_state_changed"
        reason = background_trial.archive_reason(device.shell, device.api, plan["package"], plan)
        if reason is not None:
            return reason
    raise CheckupError("The recorded build and app still match. Use rollback to restore the app.")


def archive_receipt(device, directory, receipt):
    """Close a stale recovery record locally, keeping it distinct from a verified restore."""
    with journal(directory) as database, database:
        database.execute("BEGIN IMMEDIATE")
        row = active(database, device)
        if not row or row[0] != receipt:
            raise CheckupError("No matching active receipt for this physical device.")
        plan = json.loads(row[1])
        reason = stale_reason(device, plan)
        database.execute("INSERT INTO archived_cleanup VALUES (?, ?, ?, ?)", (receipt, device.key, row[1], reason))
        database.execute("DELETE FROM active_cleanup WHERE receipt=?", (receipt,))
    return {**describe_change(plan), "status": "archived", "reason": reason, "device_writes": False}
