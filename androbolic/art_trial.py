"""Read-only stock ART assessment and snapshot-backed disposable AVD trials."""

import json
import re
import socket
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from .adb_tools import CheckupError, TransportError
from .debloat import PACKAGE_LINE
from .runtime_profile import _art


FILTERS = ("verify", "speed-profile", "speed")
_AVD = re.compile(r"androbolic-art-[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}")
_SERIAL = re.compile(r"emulator-([0-9]{4,5})")
_ID = re.compile(r"[0-9a-f]{32}")
_APK = re.compile(r"package:/data/app/[a-zA-Z0-9_=.~/+-]{1,2048}/base\.apk")
_CONSOLE_TIMEOUT = 60
_GUARD = (
    'reject() { printf rejected; exit 0; }\n'
    '[ "$(getprop ro.kernel.qemu)" = 1 ] && '
    '[ "$(getprop ro.serialno)" = "$1" ] && '
    '[ "$(settings --user 0 get secure android_id)" = "$2" ] && '
    '[ "$(getprop ro.build.fingerprint)" = "$3" ] && '
    '[ "$(am get-current-user)" = 0 ] || reject\n'
    'avd="$(getprop ro.boot.qemu.avd_name)"\n'
    '[ -n "$avd" ] || avd="$(getprop ro.kernel.qemu.avd_name)"\n'
    '[ "$avd" = "$4" ] || reject\n'
)
_MARK = _GUARD + (
    'case "$5" in\n'
    'present) if [ -e "$6" ] || [ -L "$6" ]; then printf present; else printf absent; fi ;;\n'
    'create) mkdir -- "$6" && printf created ;;\n'
    '*) reject ;; esac'
)
_COMPILE = _GUARD + (
    'case "$7" in speed|speed-profile|verify) ;; *) reject ;; esac\n'
    'apps="$(pm list packages --user 0 -3)" || reject\n'
    'printf "%s\n" "$apps" | grep -Fxq "package:$5" || reject\n'
    '[ "$(pm path --user 0 "$5")" = "$6" ] || reject\n'
    'exec pm compile --primary-dex -m "$7" -f "$5"'
)


def _package_name(package):
    if not isinstance(package, str) or not 1 <= len(package) <= 255 or not PACKAGE_LINE.fullmatch(
        f"package:{package}"
    ):
        raise CheckupError("Choose exactly one Android package for ART inspection.")


def assess(shell, api, package):
    """Report observable compilation without presenting stock ADB as a recovery tool."""
    _package_name(package)
    if type(api) is not int or not 1 <= api <= 999:
        raise CheckupError("A valid Android API level is required for ART inspection.")
    return {
        "schema_version": 1, "kind": "android_art_assessment", "api_level": api,
        "live_writes": False, "art": _art(shell, api, package),
        "rollback": "unavailable_on_stock_adb",
        "reason": "Android's shell can report and regenerate artifacts but cannot restore their original bytes and profiles.",
    }


def _read_console(stream):
    lines = []
    for _ in range(32):
        line = stream.readline(4097)
        if not line.endswith(b"\n") or len(line) > 4096:
            raise TransportError("The emulator console returned an incomplete response.")
        line = line.rstrip(b"\r\n")
        if line == b"OK":
            return lines
        if line.startswith(b"KO"):
            raise CheckupError("The emulator console rejected the request.")
        lines.append(line)
    raise CheckupError("The emulator console response exceeded the supported size.")


@contextmanager
def emulator_console(port, avd):
    """Keep AVD authentication, identity and snapshot requests on one local socket."""
    token_file = Path.home() / ".emulator_console_auth_token"
    try:
        with token_file.open("rb") as file:
            token = file.read(257).strip()
    except OSError:
        raise CheckupError("The Android Emulator console token is unavailable.") from None
    if not re.fullmatch(rb"[A-Za-z0-9+/=_-]{1,256}", token):
        raise CheckupError("The Android Emulator console token could not be verified.")
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=_CONSOLE_TIMEOUT) as connection:
            with connection.makefile("rb") as stream:
                greeting = _read_console(stream)
                if not any(line.startswith(b"Android Console: Authentication required") for line in greeting):
                    raise CheckupError("Use an authenticated local Android Emulator console.")
                connection.sendall(b"auth " + token + b"\n")
                _read_console(stream)
                connection.sendall(b"avd name\n")
                if _read_console(stream) != [avd.encode("ascii")]:
                    raise CheckupError("The console does not belong to the selected disposable AVD.")

                def snapshot(action, name):
                    if action not in ("save", "load") or not re.fullmatch(r"androbolic_art_[0-9a-f]{32}", name):
                        raise CheckupError("Invalid Androbolic snapshot operation.")
                    connection.sendall(f"avd snapshot {action} {name}\n".encode("ascii"))
                    _read_console(stream)

                yield snapshot
    except TransportError:
        raise
    except OSError:
        raise TransportError("The authenticated Android Emulator console disconnected.") from None


class EmulatorTrial:
    """One-package ART experiment with its own persistent whole-AVD restore receipt."""

    def __init__(self, device, avd, journal_path, *, console=emulator_console):
        serial = _SERIAL.fullmatch(device.serial)
        if not serial or not 5554 <= int(serial[1]) <= 5682 or int(serial[1]) % 2:
            raise CheckupError("ART trials require a local Android Emulator console.")
        if not isinstance(avd, str) or not _AVD.fullmatch(avd) or not 34 <= device.api <= 36:
            raise CheckupError("Choose a dedicated androbolic-art-* AVD running Android 14–16.")
        self.avd, self.port, self.device = avd, int(serial[1]), device
        self.path, self.console = Path(journal_path), console
        self._check_guest()
        with self._journal() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS art_trial (
                    avd TEXT PRIMARY KEY, target TEXT NOT NULL, approval TEXT NOT NULL,
                    package TEXT NOT NULL, filter TEXT NOT NULL, baseline TEXT NOT NULL,
                    stage TEXT NOT NULL
                )
            """)

    @contextmanager
    def _journal(self):
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            try:
                db.execute("BEGIN IMMEDIATE")
            except sqlite3.Error:
                raise CheckupError("Another process may be working with the ART recovery journal.") from None
            yield db

    def _check_guest(self):
        shell = self.device.shell
        name = shell("getprop", "ro.boot.qemu.avd_name") or shell("getprop", "ro.kernel.qemu.avd_name")
        if (name != self.avd or shell("getprop", "ro.kernel.qemu") != "1"
                or shell("getprop", "sys.boot_completed") != "1"):
            raise CheckupError("The selected Android does not match the booted disposable AVD.")

    def _baseline(self, package):
        shell = self.device.shell
        apps = shell("pm", "list", "packages", "--user", "0", "-3").splitlines()
        if f"package:{package}" not in apps:
            raise CheckupError("Choose a test app installed by the owner on the disposable AVD.")
        path = shell("pm", "path", "--user", "0", package)
        if not _APK.fullmatch(path):
            raise CheckupError("ART trials require one primary APK and no splits.")
        entries = assess(shell, self.device.api, package)["art"]["entries"]
        if not entries:
            raise CheckupError("ART Service could not verify the package's current compiler state.")
        return {"path": path, "entries": entries}

    def _marker(self, approval, action):
        if not _ID.fullmatch(approval):
            raise CheckupError("Invalid ART recovery receipt.")
        return self.device.shell("sh", "-c", _MARK, "androbolic-art", *self.device.identity, self.avd,
                                 action, f"/data/local/tmp/.androbolic-art-{approval}")

    def _compile(self, package, path, compiler_filter):
        response = self.device.shell("sh", "-c", _COMPILE, "androbolic-art", *self.device.identity,
                                     self.avd, package, path, compiler_filter)
        if response == "rejected":
            raise CheckupError("The AVD or selected APK changed before ART compilation.")

    def _target(self):
        return json.dumps([self.device.key, self.device.build, self.device.api])

    def _row(self, db):
        return db.execute("SELECT * FROM art_trial WHERE avd=?", (self.avd,)).fetchone()

    def _stage(self, db, stage):
        db.execute("UPDATE art_trial SET stage=? WHERE avd=?", (stage, self.avd))

    @staticmethod
    def _result(row, stage=None):
        return {"receipt_id": row["approval"], "status": stage or row["stage"], "recovery": "whole_avd_snapshot"}

    def active(self):
        with self._journal() as db:
            row = self._row(db)
            if row is not None and row["stage"] not in ("planned", "restored"):
                return self._result(row)
        return None

    def plan(self, package, compiler_filter):
        _package_name(package)
        if compiler_filter not in FILTERS:
            raise CheckupError("Choose a documented ART compiler filter.")
        with self._journal() as db:
            row = self._row(db)
            if row is not None and row["stage"] not in ("planned", "restored"):
                return self._result(row)
            with self.console(self.port, self.avd):
                baseline = self._baseline(package)
            if {entry["compiler_filter"] for entry in baseline["entries"]} == {compiler_filter}:
                raise CheckupError("The requested compiler filter is already present.")
            approval = uuid4().hex
            db.execute("REPLACE INTO art_trial VALUES (?, ?, ?, ?, ?, ?, 'planned')",
                       (self.avd, self._target(), approval, package, compiler_filter, json.dumps(baseline)))
        return {"plan_id": approval, "package": package, "before": baseline["entries"], "target": compiler_filter,
                "recovery": "whole_avd_snapshot", "scope": "disposable_avd_only",
                "notice": "Restore will discard every change made inside the disposable AVD after snapshot save."}

    def apply(self, package, compiler_filter, confirmation):
        _package_name(package)
        with self._journal() as db:
            row = self._row(db)
            if (row is None or row["stage"] != "planned" or
                    (row["target"], row["approval"], row["package"], row["filter"]) !=
                    (self._target(), confirmation, package, compiler_filter)):
                raise CheckupError("Prepare and confirm the current disposable AVD ART plan.")
            baseline = json.loads(row["baseline"])
            with self.console(self.port, self.avd) as snapshot:
                if self._baseline(package) != baseline or self._marker(confirmation, "present") != "absent":
                    raise CheckupError("The ART baseline changed. Prepare a new plan.")
                snapshot("save", f"androbolic_art_{confirmation}")
            self._stage(db, "snapshot_saved")

        with self._journal() as db:
            current = self._row(db)
            if current["approval"] != confirmation or current["stage"] != "snapshot_saved":
                raise CheckupError("The ART receipt changed before compilation.")
            if self._baseline(package) != baseline or self._marker(confirmation, "create") != "created":
                raise CheckupError("The ART trial could not establish its recovery baseline.")
            self._compile(package, baseline["path"], compiler_filter)
            after = self._baseline(package)
            if (after["path"] != baseline["path"]
                    or {entry["compiler_filter"] for entry in after["entries"]} != {compiler_filter}):
                raise CheckupError("The requested compiler filter could not be verified. Restore the saved snapshot.")
            self._stage(db, "applied")
            return self._result(row, "applied")

    def rollback(self, receipt, confirmation):
        if not isinstance(receipt, str) or not _ID.fullmatch(receipt) or confirmation != receipt:
            raise CheckupError("Confirm that restoring the whole disposable AVD may discard every later change.")
        with self._journal() as db:
            row = self._row(db)
            if (row is None or row["approval"] != receipt or row["target"] != self._target()
                    or row["stage"] not in ("snapshot_saved", "applied", "loading", "loading_unmarked", "restored")):
                raise CheckupError("No matching ART recovery receipt for this disposable AVD.")
            if row["stage"] == "restored":
                return self._result(row)
            baseline = json.loads(row["baseline"])
            marker = self._marker(receipt, "present")
            if marker not in ("absent", "present"):
                raise CheckupError("Could not verify the ART recovery marker.")
            if row["stage"] == "loading" and marker == "absent" and self._baseline(row["package"]) == baseline:
                self._stage(db, "restored")
                return self._result(row, "restored")
            # A load can disconnect ADB. Persist the attempt before sending it.
            self._stage(db, "loading" if marker == "present" else "loading_unmarked")

        with self._journal() as db:
            current = self._row(db)
            if current["approval"] != receipt or current["stage"] not in ("loading", "loading_unmarked"):
                raise CheckupError("The ART receipt changed before snapshot restore.")
            with self.console(self.port, self.avd) as snapshot:
                snapshot("load", f"androbolic_art_{receipt}")
            self._check_guest()
            if self._marker(receipt, "present") != "absent" or self._baseline(row["package"]) != baseline:
                raise CheckupError("The original ART observation was not restored. The receipt remains active.")
            self._stage(db, "restored")
            return self._result(row, "restored")
