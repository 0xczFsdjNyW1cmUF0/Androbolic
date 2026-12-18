"""Android quarantine adapter for a caller-supplied verified native helper.

The caller supplies a transport-pinned identity reader and a runner that executes
the verified helper binary with literal argv on that same selected transport.
This module does not locate, transfer, or invoke an unverified executable.
"""

import re

from .adb_tools import CheckupError
from .quarantine import Identity, QUARANTINE_ROOT, Stamp, UnsupportedRename
from .storage_backup import DOWNLOADS, MAX_BACKUP_BYTES
from .storage_inventory import supported_name


_STAMP = re.compile(r"AQ1 STAMP ([0-9]{1,20}) (-?[0-9]{1,20}) ([0-9]{1,9}) ([0-9]{1,9}) ([a-f0-9]{64})")
_RECEIPT = re.compile(r"[a-f0-9]{32}")
HELPER_PATH = "/data/local/tmp/androbolic-quarantine"
_CHECKSUM = re.compile(r"[a-f0-9]{64}")
_ERRORS = {
    "AQ1 ERROR UNSAFE": "The fixed Downloads or quarantine path could not be verified.",
    "AQ1 ERROR UNAVAILABLE": "The required Android storage directories or files are unavailable.",
    "AQ1 ERROR CHANGED": "The selected Android file or directory changed during the operation.",
    "AQ1 ERROR RETAINED": "A changed file was retained in the quarantine recovery directory.",
    "AQ1 ERROR FAILED": "The Android quarantine helper could not complete its operation.",
    "AQ1 ERROR UNVERIFIED_HELPER": "The installed quarantine helper did not match the approved binary or device.",
}

_RUN_HELPER = (
    'reject() { printf "AQ1 ERROR UNVERIFIED_HELPER"; exit 0; }\n'
    '[ "$(getprop ro.serialno)" = "$1" ] && '
    '[ "$(settings --user 0 get secure android_id)" = "$2" ] && '
    '[ "$(getprop ro.build.fingerprint)" = "$3" ] && '
    '[ "$(am get-current-user)" = 0 ] || reject\n'
    f'helper={HELPER_PATH}\n'
    '[ -f "$helper" ] && [ -x "$helper" ] && [ ! -L "$helper" ] || reject\n'
    'exec 3<"$helper"\n'
    '[ -f /proc/self/fd/3 ] && [ "$helper" -ef /proc/self/fd/3 ] && [ ! -L "$helper" ] || reject\n'
    'checksum="$(sha256sum <&3)" || reject\n'
    '[ "${checksum%% *}" = "$4" ] || reject\n'
    'shift 4\n'
    # Explicitly inherit the checked descriptor via stdin. The native
    # helper takes its input from argv and never reads the inherited stdin.
    'exec /proc/self/fd/0 "$@" <&3'
)


def run_helper(device, checksum, *args, provisioned=False):
    if not isinstance(checksum, str) or not _CHECKSUM.fullmatch(checksum):
        raise CheckupError("Use the SHA-256 of the reviewed quarantine helper.")
    script = _RUN_HELPER
    if provisioned:
        script = script.replace(
            f"helper={HELPER_PATH}\n",
            f"helper={HELPER_PATH}-{checksum}\n"
            '[ -e "$helper" ] || [ -L "$helper" ] || { printf "AQ1 HELPER MISSING"; exit 0; }\n'
            '[ ! -w "$helper" ] || reject\n',
            1,
        )
    return device.shell("sh", "-c", script, "androbolic-quarantine", *device.identity, checksum, *args)


def pinned_backend(device, checksum, *, provisioned=False):
    if not isinstance(checksum, str) or not _CHECKSUM.fullmatch(checksum):
        raise CheckupError("Use the SHA-256 of the reviewed quarantine helper.")

    def identity():
        return Identity(device.key, device.build)

    def invoke(*args):
        return run_helper(device, checksum, *args, provisioned=provisioned)

    return AndroidQuarantineBackend(read_identity=identity, verified_helper=invoke)


def _location(path):
    if isinstance(path, str):
        root, _, name = path.rpartition("/")
        if root == DOWNLOADS and supported_name(name):
            return "downloads", name
        if root == QUARANTINE_ROOT and _RECEIPT.fullmatch(name):
            return "quarantine", name
    raise CheckupError("Choose an exact Downloads basename or a quarantine receipt path.")


class AndroidQuarantineBackend:
    def __init__(self, *, read_identity, verified_helper):
        self._read_identity = read_identity
        self._helper = verified_helper
        self._binding = self._current_identity()

    def _current_identity(self):
        identity = self._read_identity()
        if not isinstance(identity, Identity) or not identity.device or not identity.build or identity.user != 0:
            raise CheckupError("Could not bind Android quarantine to the primary user and exact build.")
        return identity

    def identity(self):
        current = self._current_identity()
        if current != self._binding:
            raise CheckupError("The selected quarantine device or build changed.")
        return current

    def _call(self, *args):
        self.identity()
        output = self._helper(*args)
        self.identity()
        if not isinstance(output, str) or len(output) > 160 or not re.fullmatch(r"[^\r\n]+(?:\r?\n)?", output):
            raise CheckupError("Android quarantine helper returned an invalid response.")
        output = output.removesuffix("\n").removesuffix("\r")
        if output in _ERRORS:
            raise CheckupError(_ERRORS[output])
        return output

    @staticmethod
    def _stamp(output):
        stamp = _STAMP.fullmatch(output)
        if stamp:
            inode, seconds, nanos, size = (int(stamp[index]) for index in range(1, 5))
            if 0 < inode < 2**64 and -(2**63) <= seconds < 2**63 and nanos < 10**9 and size <= MAX_BACKUP_BYTES:
                return Stamp(inode, seconds * 10**9 + nanos, size, stamp[5])
        raise CheckupError("Could not verify the selected Android file stamp.")

    def stamp(self, path):
        output = self._call("stamp", *_location(path))
        return None if output == "AQ1 MISSING" else self._stamp(output)

    @staticmethod
    def _stamp_args(stamp):
        seconds, nanos = divmod(stamp.mtime, 1_000_000_000)
        return str(stamp.inode), str(seconds), str(nanos), str(stamp.size), stamp.sha256

    def supports_recovery(self):
        return self._supports("recovery-version", "AQ1 RECOVERY")

    def supports_cancellation(self):
        return self._supports("cancel-version", "AQ1 CANCEL")

    def _supports(self, command, expected):
        try:
            return self._call(command) == expected
        except CheckupError as error:
            if str(error) == _ERRORS["AQ1 ERROR UNSAFE"]:
                return False
            raise

    def _reservation(self, action, source, destination, expected):
        before, after = _location(source), _location(destination)
        if before[0] == after[0]:
            raise CheckupError("A reservation must cross the fixed quarantine and Downloads directories.")
        response = self._call(action, *before, *after, *self._stamp_args(expected))
        match = re.fullmatch(r"AQ1 RESERVED ([1-9][0-9]{0,19})", response)
        if not match or int(match[1]) >= 2**64:
            raise CheckupError("Could not verify ownership of the new quarantine copy.")
        return int(match[1])

    def reserve_copy(self, source, destination, expected):
        return self._reservation("reserve-copy", source, destination, expected)

    def probe_reservation(self, source, destination, expected):
        return self._reservation("probe-reservation", source, destination, expected)

    def fill_copy(self, source, destination, expected, inode):
        before, after = _location(source), _location(destination)
        if before[0] == after[0] or not isinstance(inode, int) or not 0 < inode < 2**64:
            raise CheckupError("Invalid quarantine copy reservation.")
        return self._stamp(self._call("fill-copy", *before, *after, *self._stamp_args(expected), str(inode)))

    def cancel_copy(self, source, destination, expected, inode):
        before, after = _location(source), _location(destination)
        if (before[0], after[0]) != ("downloads", "quarantine") or type(inode) is not int or not 0 < inode < 2**64:
            raise CheckupError("Only a recorded partial quarantine copy may be cancelled.")
        response = self._call("cancel-copy", *before, *after, *self._stamp_args(expected), str(inode))
        if response != "AQ1 REMOVED":
            raise CheckupError("Could not verify cancellation of the partial copy.")

    def finish_retirement(self, source, destination, expected, survivor):
        before, after = _location(source), _location(destination)
        if before[0] == after[0]:
            raise CheckupError("Quarantine retirement requires a verified file in the other directory.")
        output = self._call("finish-retirement", *before, *after, *self._stamp_args(expected),
                            *self._stamp_args(survivor))
        if output != "AQ1 REMOVED":
            raise CheckupError("Android quarantine could not confirm cleanup of the temporary file.")

    def recovery_clean(self, receipt):
        if not _RECEIPT.fullmatch(receipt):
            raise CheckupError("Invalid quarantine receipt.")
        return self._call("recovery-clean", receipt) == "AQ1 CLEAN"

    def copy_noreplace(self, source, destination, expected):
        before, after = _location(source), _location(destination)
        if before[0] == after[0]:
            raise CheckupError("A quarantine copy must cross the fixed Downloads and quarantine directories.")
        output = self._call("copy", *before, *after, *self._stamp_args(expected))
        if output == "AQ1 ERROR COLLISION":
            raise FileExistsError("The destination already exists.")
        return self._stamp(output)

    def remove_verified_copy(self, source, destination, expected, survivor):
        before, after = _location(source), _location(destination)
        if before[0] == after[0]:
            raise CheckupError("Quarantine removal requires a verified copy in the other directory.")
        args = (*before, *after, *self._stamp_args(expected), *self._stamp_args(survivor))
        if self.supports_recovery():
            if self._call("retire-copy", *args) != "AQ1 RETIRED":
                raise CheckupError("Android quarantine could not verify the retired file.")
            self.finish_retirement(source, destination, expected, survivor)
            return
        output = self._call("remove-copy", *args)
        if output != "AQ1 REMOVED":
            raise CheckupError("Android quarantine could not confirm removal of the duplicate.")

    def rename_noreplace(self, source, destination):
        before, after = _location(source), _location(destination)
        if before[0] == after[0]:
            raise CheckupError("A quarantine move must cross the fixed Downloads and quarantine directories.")
        output = self._call("rename", *before, *after)
        if output == "AQ1 ERROR COLLISION":
            raise FileExistsError("The destination already exists.")
        if output == "AQ1 ERROR UNSUPPORTED":
            raise UnsupportedRename("This Android filesystem does not support no-replace rename.")
        if output != "AQ1 MOVED":
            raise CheckupError("Android quarantine could not establish the move outcome.")
