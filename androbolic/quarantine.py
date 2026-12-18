"""Receipt-driven Downloads quarantine for a non-clobber backend.

Backends pin the primary user and prefer a same-filesystem no-replace rename.
When Android cannot rename without clobbering, journal each verified copy before removal.
"""

import hashlib
import json
import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .adb_tools import CheckupError
from .storage_backup import DOWNLOADS, MAX_BACKUP_BYTES, source_file


QUARANTINE_ROOT = f"{DOWNLOADS.rsplit('/', 1)[0]}/.androbolic-quarantine"


class UnsupportedRename(CheckupError):
    """The device rejected the no-replace rename without moving the file."""


@dataclass(frozen=True)
class Identity:
    device: str
    build: str
    user: int = 0


@dataclass(frozen=True)
class Stamp:
    inode: int
    mtime: int
    size: int
    sha256: str


@dataclass(frozen=True)
class _Plan:
    id: str
    identity: Identity
    name: str
    stamp: Stamp
    backup: Path


def _file_identity(info):
    # Atime can change during the read. Windows can report different ctime
    # values through the path and descriptor APIs, so compare those separately.
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns


def _backup_matches(path, stamp):
    if not 0 <= stamp.size <= MAX_BACKUP_BYTES:
        return False
    try:
        initial = path.lstat()
        if not stat.S_ISREG(initial.st_mode) or initial.st_size != stamp.size:
            return False
        with path.open("rb") as file:
            opened = os.fstat(file.fileno())
            if _file_identity(opened) != _file_identity(initial):
                return False
            digest = hashlib.sha256()
            remaining = stamp.size
            while remaining:
                block = file.read(min(remaining, 1024 * 1024))
                if not block:
                    return False
                remaining -= len(block)
                digest.update(block)
            after = os.fstat(file.fileno())
            final = path.lstat()
            return (
                _file_identity(opened) == _file_identity(after) == _file_identity(final)
                and opened.st_ctime_ns == after.st_ctime_ns
                and initial.st_ctime_ns == final.st_ctime_ns
                and digest.hexdigest() == stamp.sha256
            )
    except OSError:
        return False


def _destination(receipt):
    return f"{QUARANTINE_ROOT}/{receipt}"


def _result(receipt, state):
    return {"status": state, "receipt_id": receipt, "reclaimed_bytes": 0}


class Quarantine:
    """Workflow over identity(), stamp(path) and rename_noreplace(source, destination).

    The backend must distinguish an absent entry (None) from an inaccessible or
    non-regular entry (error). A rename either preserves the prior destination or
    moves one path on the same filesystem, and may report an indeterminate error.
    """

    def __init__(self, backend, journal_path):
        self.backend = backend
        self.journal_path = journal_path
        self._selection = None
        self._plan = None
        with self._journal() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS quarantine (
                    receipt TEXT PRIMARY KEY, device TEXT NOT NULL, build TEXT NOT NULL,
                    name TEXT NOT NULL, stamp TEXT NOT NULL, backup TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('pending', 'quarantined', 'uncertain', 'restored'))
                )
            """)
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS active_quarantine ON quarantine(device) "
                       "WHERE state != 'restored'")
            db.execute("""
                CREATE TABLE IF NOT EXISTS quarantine_approval (
                    device TEXT PRIMARY KEY, binding TEXT NOT NULL, token TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS quarantine_helper (
                    receipt TEXT PRIMARY KEY, checksum TEXT NOT NULL, provisioned INTEGER NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS quarantine_copy (
                    receipt TEXT PRIMARY KEY, quarantine_stamp TEXT, restored_stamp TEXT
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS quarantine_reservation (
                    receipt TEXT NOT NULL, restoring INTEGER NOT NULL, inode TEXT NOT NULL,
                    PRIMARY KEY (receipt, restoring)
                )
            """)

    @contextmanager
    def _journal(self, write=False):
        with closing(sqlite3.connect(self.journal_path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def _identity(self):
        identity = self.backend.identity()
        if not isinstance(identity, Identity) or not identity.device or not identity.build or identity.user != 0:
            raise CheckupError("Could not bind the primary Android user and its device build.")
        return identity

    def _check_identity(self, expected):
        if self._identity() != expected:
            raise CheckupError("The selected device or build changed.")

    def inventory(self, names):
        """Bind the exact reviewed names to a fresh device and content snapshot."""
        self._selection = self._plan = None
        identity = self._identity()
        stamps = {}
        for name in names:
            path = source_file(name)
            stamp = self.backend.stamp(path)
            if stamp is not None:
                stamps[name] = stamp
        self._check_identity(identity)
        self._selection = (identity, stamps)
        return tuple(stamps)

    def _check_plan(self, plan):
        self._check_identity(plan.identity)
        if not _backup_matches(plan.backup, plan.stamp):
            raise CheckupError("The verified local copy is missing or no longer matches.")
        if self.backend.stamp(source_file(plan.name)) != plan.stamp:
            raise CheckupError("The selected Downloads file changed.")
        self._check_identity(plan.identity)

    def plan(self, name, backup_path):
        self._plan = None
        source_file(name)
        if self._selection is None or name not in self._selection[1]:
            raise CheckupError("Choose an exact filename from the latest inventory.")
        identity, stamps = self._selection
        backup = Path(backup_path).absolute()
        stamp = stamps[name]
        payload = json.dumps([asdict(identity), name, asdict(stamp), str(backup)], sort_keys=True).encode()
        plan = _Plan(hashlib.sha256(payload).hexdigest(), identity, name, stamp, backup)
        self._check_plan(plan)
        self._plan = plan
        return {"plan_id": plan.id, "name": name, "bytes": plan.stamp.size, "reclaimed_bytes": 0}

    def _active(self, db, device):
        return db.execute("SELECT * FROM quarantine WHERE device=? AND state != 'restored'", (device,)).fetchone()

    def active(self):
        with self._journal() as db:
            identity = self._identity()
            row = self._active(db, identity.device)
            if not row:
                return None
            result = _result(row["receipt"], row["state"])
            if row["build"] != identity.build:
                result["recovery_blocked"] = "build_changed"
            return result

    def archive(self, receipt, backup):
        """Keep the original record and helper binding without writing to a new firmware."""
        identity = self._identity()
        with self._journal(write=True) as db:
            row = self._active(db, identity.device)
            if not row or row["receipt"] != receipt or row["build"] == identity.build:
                raise CheckupError("Only a receipt for this device on an older firmware can be archived.")
            if not _backup_matches(Path(backup), Stamp(**json.loads(row["stamp"]))):
                raise CheckupError("Verify a complete local copy before archiving the quarantine receipt.")
            self._check_identity(identity)
            db.execute("CREATE TABLE IF NOT EXISTS archived_quarantine "
                       "(receipt TEXT PRIMARY KEY, device TEXT NOT NULL, build TEXT NOT NULL, name TEXT NOT NULL, "
                       "stamp TEXT NOT NULL, backup TEXT NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL)")
            db.execute("INSERT INTO archived_quarantine SELECT *, 'build_changed' FROM quarantine WHERE receipt=?",
                       (receipt,))
            db.execute("DELETE FROM quarantine WHERE receipt=?", (receipt,))
            db.execute("DELETE FROM quarantine_approval WHERE device=?", (identity.device,))
        return {**_result(receipt, "archived"), "reason": "build_changed", "device_writes": False}

    def recovery_helper(self, receipt):
        with self._journal() as db:
            row = self._active(db, self._identity().device)
            if not row or row["receipt"] != receipt or row["build"] != self._identity().build:
                raise CheckupError("No matching active quarantine receipt for this device and build.")
            helper = db.execute("SELECT checksum, provisioned FROM quarantine_helper WHERE receipt=?",
                                (receipt,)).fetchone()
        return (helper["checksum"], bool(helper["provisioned"])) if helper else None

    def _record(self, db, receipt, state):
        db.execute("UPDATE quarantine SET state=? WHERE receipt=?", (state, receipt))
        return _result(receipt, state)

    def publish(self, binding):
        plan = self._plan
        if plan is None:
            raise CheckupError("Prepare a quarantine plan before requesting approval.")
        token = uuid4().hex
        with self._journal(write=True) as db:
            row = self._active(db, plan.identity.device)
            if row:
                return _result(row["receipt"], row["state"])
            db.execute("""
                INSERT INTO quarantine_approval VALUES (?, ?, ?)
                ON CONFLICT(device) DO UPDATE SET binding=excluded.binding, token=excluded.token
            """, (plan.identity.device, binding, token))
        return {"plan_id": token, "name": plan.name, "bytes": plan.stamp.size, "reclaimed_bytes": 0}

    def apply(self, plan_id, *, approval=None, helper=None):
        plan = self._plan
        if plan is None or plan.id != plan_id:
            raise CheckupError("Confirm the latest quarantine plan before moving a file.")
        self._plan = None
        self._check_plan(plan)
        receipt = uuid4().hex
        source, destination = source_file(plan.name), _destination(receipt)
        with self._journal(write=True) as db:
            if self._active(db, plan.identity.device):
                raise CheckupError("Resolve the active quarantine receipt first.")
            if approval is not None:
                consumed = db.execute(
                    "DELETE FROM quarantine_approval WHERE device=? AND binding=? AND token=?",
                    (plan.identity.device, *approval),
                )
                if consumed.rowcount != 1:
                    raise CheckupError("The quarantine approval changed or was already used. Prepare a new plan.")
            db.execute("INSERT INTO quarantine VALUES (?, ?, ?, ?, ?, ?, 'pending')", (
                receipt, plan.identity.device, plan.identity.build, plan.name, json.dumps(asdict(plan.stamp)),
                str(plan.backup),
            ))
            if helper is not None:
                db.execute("INSERT INTO quarantine_helper VALUES (?, ?, ?)", (receipt, *helper))

        # Commit before the rename. Hold the next transaction over the checks and
        # operation so another instance cannot apply or roll back this receipt concurrently.
        with self._journal(write=True) as db:
            current = self._active(db, plan.identity.device)
            if current is None or current["receipt"] != receipt or current["state"] != "pending":
                raise CheckupError("The quarantine receipt changed before the move.")
            state = "uncertain"
            try:
                self._check_plan(plan)
                if self.backend.stamp(destination) is None:
                    self._check_identity(plan.identity)
                    self.backend.rename_noreplace(source, destination)
                    if self._at_location(plan.identity, plan.stamp, present=destination, empty=source):
                        state = "quarantined"
            except UnsupportedRename:
                db.execute("INSERT INTO quarantine_copy (receipt) VALUES (?)", (receipt,))
            except (CheckupError, OSError):
                return self._record(db, receipt, "uncertain")
            else:
                return self._record(db, receipt, state)

        return self._copy_move(receipt, plan.identity, source, destination, plan.stamp)

    def _copy_stamp(self, db, receipt, column):
        row = db.execute("SELECT quarantine_stamp, restored_stamp FROM quarantine_copy WHERE receipt=?",
                         (receipt,)).fetchone()
        return Stamp(**json.loads(row[column])) if row and row[column] else None

    def _require_active(self, db, identity, receipt):
        self._check_identity(identity)
        current = self._active(db, identity.device)
        if current is None or current["receipt"] != receipt or current["build"] != identity.build:
            raise CheckupError("The quarantine receipt changed before the operation.")
        return current

    @staticmethod
    def _reservation(db, receipt, restoring):
        row = db.execute("SELECT inode FROM quarantine_reservation WHERE receipt=? AND restoring=?",
                         (receipt, restoring)).fetchone()
        return int(row["inode"]) if row and row["inode"] else None

    @staticmethod
    def _reservation_started(db, receipt, restoring):
        return db.execute("SELECT 1 FROM quarantine_reservation WHERE receipt=? AND restoring=?",
                          (receipt, restoring)).fetchone() is not None

    @staticmethod
    def _same_contents(first, second):
        return (first.mtime, first.size, first.sha256) == (second.mtime, second.size, second.sha256)

    @staticmethod
    def _save_copy(db, receipt, copied, *, restoring):
        column = "restored_stamp" if restoring else "quarantine_stamp"
        db.execute(f"UPDATE quarantine_copy SET {column}=? WHERE receipt=?",
                   (json.dumps(asdict(copied)) if copied is not None else None, receipt))

    def _reserve_copy(self, receipt, identity, source, destination, expected, restoring):
        with self._journal(write=True) as db:
            self._require_active(db, identity, receipt)
            try:
                if self.backend.stamp(source) != expected or self.backend.stamp(destination) is not None:
                    raise CheckupError("The quarantine source or destination changed.")
                db.execute("""INSERT INTO quarantine_reservation VALUES (?, ?, '')
                              ON CONFLICT(receipt, restoring) DO UPDATE SET inode=''""",
                           (receipt, restoring))
                self._save_copy(db, receipt, None, restoring=restoring)
            except (CheckupError, OSError):
                self._record(db, receipt, "uncertain")
                return None
        with self._journal(write=True) as db:
            current = self._require_active(db, identity, receipt)
            try:
                if not restoring and not _backup_matches(Path(current["backup"]), expected):
                    raise CheckupError("The verified local copy is missing or no longer matches.")
                if self.backend.stamp(source) != expected or self.backend.stamp(destination) is not None:
                    raise CheckupError("The quarantine source or destination changed.")
                inode = self.backend.reserve_copy(source, destination, expected)
                self._save_reservation(db, receipt, restoring, inode)
            except (CheckupError, OSError):
                self._record(db, receipt, "uncertain")
                return None
        return inode

    @staticmethod
    def _save_reservation(db, receipt, restoring, inode):
        db.execute("""INSERT INTO quarantine_reservation VALUES (?, ?, ?)
                      ON CONFLICT(receipt, restoring) DO UPDATE SET inode=excluded.inode""",
                   (receipt, restoring, str(inode)))

    def _recover_copy_stamps(self, receipt, identity):
        for restoring, column in ((False, "quarantine_stamp"), (True, "restored_stamp")):
            with self._journal(write=True) as db:
                current = self._require_active(db, identity, receipt)
                if (not self._reservation_started(db, receipt, restoring)
                        or self._copy_stamp(db, receipt, column) is not None):
                    continue
                source, destination = source_file(current["name"]), _destination(receipt)
                start, end = (destination, source) if restoring else (source, destination)
                expected = (self._copy_stamp(db, receipt, "quarantine_stamp") if restoring
                            else Stamp(**json.loads(current["stamp"])))
                observed = self.backend.stamp(end)
                inode = self._reservation(db, receipt, restoring)
                cancel = getattr(self.backend, "cancel_copy", None)
                if observed is None:
                    if not restoring and inode and cancel and not self._holds_clear(db, receipt):
                        cancel(start, end, expected, inode)
                    continue
                if expected is None or self.backend.stamp(start) != expected:
                    raise CheckupError("The original file of the interrupted copy changed.")
                if inode is None:
                    try:
                        inode = self.backend.probe_reservation(start, end, expected)
                    except CheckupError as exc:
                        raise ReservationUnverified("Cannot identify the interrupted reservation.") from exc
                    self._save_reservation(db, receipt, restoring, inode)
                if observed.inode != inode:
                    raise CheckupError("The receiving file of the interrupted copy changed.")

            # Commit a recovered inode before fill can replace the reservation marker.
            with self._journal(write=True) as db:
                self._require_active(db, identity, receipt)
                if self._copy_stamp(db, receipt, column) is not None:
                    continue
                if self._reservation(db, receipt, restoring) != inode:
                    raise CheckupError("The quarantine reservation changed before resuming the copy.")
                if (not restoring and cancel and observed.size < expected.size
                        and getattr(self.backend, "supports_cancellation", lambda: True)()):
                    # No free space is needed for file contents. The native helper
                    # must confirm both the exact original and the reserved prefix.
                    cancel(start, end, expected, inode)
                    if not self._at_location(identity, expected, present=start, empty=end):
                        raise CheckupError("Could not verify the cancelled copy.")
                    continue
                copied = self.backend.fill_copy(start, end, expected, inode)
                if (copied.inode != inode or not self._same_contents(copied, expected)
                        or self.backend.stamp(end) != copied or self.backend.stamp(start) != expected):
                    raise CheckupError("Could not verify the resumed quarantine copy.")
                self._save_copy(db, receipt, copied, restoring=restoring)

    def _holds_clear(self, db, receipt):
        return (not any(self._reservation_started(db, receipt, direction) for direction in (False, True))
                or self.backend.recovery_clean(receipt))

    def _copy_move(self, receipt, identity, source, destination, expected, *, restoring=False):
        column = "restored_stamp" if restoring else "quarantine_stamp"
        finished = "restored" if restoring else "quarantined"
        inode = None
        if getattr(self.backend, "supports_recovery", lambda: False)():
            inode = self._reserve_copy(receipt, identity, source, destination, expected, restoring)
            if inode is None:
                return _result(receipt, "uncertain")
        with self._journal(write=True) as db:
            current = self._require_active(db, identity, receipt)
            try:
                if not restoring and not _backup_matches(Path(current["backup"]), expected):
                    return self._record(db, receipt, "uncertain")
                if self.backend.stamp(source) != expected:
                    return self._record(db, receipt, "uncertain")
                observed = self.backend.stamp(destination)
                if inode is None:
                    if observed is not None:
                        return self._record(db, receipt, "uncertain")
                    copied = self.backend.copy_noreplace(source, destination, expected)
                else:
                    if observed is None or observed.inode != inode:
                        return self._record(db, receipt, "uncertain")
                    copied = self.backend.fill_copy(source, destination, expected, inode)
                    if copied.inode != inode:
                        return self._record(db, receipt, "uncertain")
                if not self._same_contents(copied, expected):
                    return self._record(db, receipt, "uncertain")
                if self.backend.stamp(source) != expected or self.backend.stamp(destination) != copied:
                    return self._record(db, receipt, "uncertain")
            except (CheckupError, OSError):
                return self._record(db, receipt, "uncertain")
            self._save_copy(db, receipt, copied, restoring=restoring)

        # Keep the new inode on disk before asking Android to remove its verified duplicate.
        with self._journal(write=True) as db:
            current = self._require_active(db, identity, receipt)
            try:
                if not restoring and not _backup_matches(Path(current["backup"]), expected):
                    return self._record(db, receipt, "uncertain")
                if self._copy_stamp(db, receipt, column) == copied:
                    self.backend.remove_verified_copy(source, destination, expected, copied)
                    if ((not restoring or self._holds_clear(db, receipt))
                            and self._at_location(identity, copied, present=destination, empty=source)):
                        return self._record(db, receipt, finished)
            except (CheckupError, OSError):
                pass
            return self._record(db, receipt, "uncertain")

    def _at_location(self, identity, stamp, *, present, empty):
        self._check_identity(identity)
        present_stamp, empty_stamp = self.backend.stamp(present), self.backend.stamp(empty)
        self._check_identity(identity)
        return present_stamp == stamp and empty_stamp is None

    def rollback(self, receipt_id):
        identity = self._identity()
        # Commit intent before Android can move or retire a file, even on a retry.
        with self._journal(write=True) as db:
            self._require_active(db, identity, receipt_id)
            self._record(db, receipt_id, "uncertain")
        try:
            self._recover_copy_stamps(receipt_id, identity)
        except ReservationUnverified:
            return {**_result(receipt_id, "uncertain"), "recovery_blocked": "reservation_unverified"}
        except (CheckupError, OSError):
            with self._journal(write=True) as db:
                self._require_active(db, identity, receipt_id)
                return self._record(db, receipt_id, "uncertain")
        with self._journal(write=True) as db:
            current = self._active(db, identity.device)
            if current is None or current["receipt"] != receipt_id or current["build"] != identity.build:
                raise CheckupError("No matching active quarantine receipt for this device and build.")
            source, destination = source_file(current["name"]), _destination(receipt_id)
            stamp = Stamp(**json.loads(current["stamp"]))
            if db.execute("SELECT 1 FROM quarantine_copy WHERE receipt=?", (receipt_id,)).fetchone():
                copied = self._copy_stamp(db, receipt_id, "quarantine_stamp")
                restored = self._copy_stamp(db, receipt_id, "restored_stamp")
                try:
                    self._check_identity(identity)
                    observed_source = self.backend.stamp(source)
                    observed_destination = self.backend.stamp(destination)
                    if self._reservation(db, receipt_id, False) is not None and copied is not None:
                        if observed_destination == copied:
                            self.backend.finish_retirement(source, destination, stamp, copied)
                        if observed_source is not None and observed_source in (stamp, restored):
                            self.backend.finish_retirement(destination, source, copied, observed_source)
                    if observed_source is not None and observed_source in (stamp, restored):
                        if (observed_destination is None and self._holds_clear(db, receipt_id)
                                and self._at_location(identity, observed_source, present=source, empty=destination)):
                            return self._record(db, receipt_id, "restored")
                        if copied is not None and observed_destination == copied:
                            self.backend.remove_verified_copy(destination, source, copied, observed_source)
                            if (self._holds_clear(db, receipt_id)
                                    and self._at_location(identity, observed_source, present=source, empty=destination)):
                                return self._record(db, receipt_id, "restored")
                    if observed_source is not None or copied is None or observed_destination != copied:
                        return self._record(db, receipt_id, "uncertain")
                except (CheckupError, OSError):
                    return self._record(db, receipt_id, "uncertain")
            else:
                state = "uncertain"
                try:
                    if self._at_location(identity, stamp, present=source, empty=destination):
                        state = "restored"
                    elif self._at_location(identity, stamp, present=destination, empty=source):
                        self.backend.rename_noreplace(destination, source)
                        if self._at_location(identity, stamp, present=source, empty=destination):
                            state = "restored"
                except (CheckupError, OSError):
                    pass
                return self._record(db, receipt_id, state)
        return self._copy_move(receipt_id, identity, destination, source, copied, restoring=True)


class ReservationUnverified(CheckupError):
    """The device has a destination but cannot prove who reserved it."""


class SyntheticBackend:
    """Deterministic in-memory Android paths with a no-replace rename boundary."""

    def __init__(self, identity):
        self.current_identity = identity
        self.before_rename = None
        self.after_rename = None
        self._next_inode = 0
        self._files = {}

    def identity(self):
        return self.current_identity

    def put(self, path, data):
        self._next_inode += 1
        stamp = Stamp(self._next_inode, self._next_inode, len(data), hashlib.sha256(data).hexdigest())
        self._files[path] = (stamp, data)

    def stamp(self, path):
        entry = self._files.get(path)
        return entry[0] if entry else None

    def read(self, path):
        return self._files[path][1]

    def paths(self):
        return tuple(sorted(self._files))

    def move_for_test(self, source, destination):
        if destination in self._files:
            raise FileExistsError
        if source not in self._files:
            raise FileNotFoundError
        self._files[destination] = self._files.pop(source)

    def rename_noreplace(self, source, destination):
        if self.before_rename is not None:
            self.before_rename(source, destination)
        self.move_for_test(source, destination)
        if self.after_rename is not None:
            self.after_rename(source, destination)


def demo():
    """Run the quarantine and verified restore on a synthetic Android filesystem."""
    name, data = "Sample.bin", b"synthetic Android file"
    source = source_file(name)
    backend = SyntheticBackend(Identity("synthetic-device", "synthetic-build"))
    backend.put(source, data)
    with TemporaryDirectory() as local:
        local = Path(local)
        backup = local / "local-copy.bin"
        backup.write_bytes(data)
        workflow = Quarantine(backend, local / "quarantine.sqlite3")
        workflow.inventory([name])
        plan = workflow.plan(name, backup)
        moved = workflow.apply(plan["plan_id"])
        restored = workflow.rollback(moved["receipt_id"])
        return {
            "mode": "synthetic", "quarantine_status": moved["status"], "rollback_status": restored["status"],
            "restored_original": backend.stamp(source) is not None and backend.read(source) == data,
            "reclaimed_bytes": 0, "device_writes": False,
        }
