import importlib.util
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from androbolic.adb_tools import CheckupError
from androbolic.storage_backup import source_file


class QuarantineTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("androbolic.quarantine"), "Downloads quarantine is missing")
        from androbolic.quarantine import Identity, Quarantine, SyntheticBackend

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        local = temporary.name
        self.journal = Path(local) / "quarantine.sqlite3"
        self.backup = Path(local) / "local-copy.bin"
        self.backup.write_bytes(b"original sample")
        self.name = "Sample.bin"
        self.source = source_file(self.name)
        self.backend = SyntheticBackend(Identity("synthetic-device", "synthetic-build"))
        self.backend.put(self.source, b"original sample")
        self.workflow = Quarantine(self.backend, self.journal)
        self.workflow.inventory([self.name])

    def apply(self):
        plan = self.workflow.plan(self.name, self.backup)
        return self.workflow.apply(plan["plan_id"])

    def test_journal_is_committed_before_rename_and_rollback_restores_exact_bytes(self):
        from androbolic.quarantine import Quarantine

        def verify_receipt(source, destination):
            self.assertEqual(source, self.source)
            self.assertIsNone(self.backend.stamp(destination))
            with closing(sqlite3.connect(self.journal)) as connection:
                self.assertEqual(connection.execute("SELECT state FROM quarantine").fetchone(), ("pending",))

        self.backend.before_rename = verify_receipt
        result = self.apply()
        self.assertEqual(result["status"], "quarantined")
        self.assertEqual(result["reclaimed_bytes"], 0)
        self.assertIsNone(self.backend.stamp(self.source))
        self.backend.before_rename = None
        restored = Quarantine(self.backend, self.journal).rollback(result["receipt_id"])
        self.assertEqual(restored["status"], "restored")
        self.assertEqual(self.backend.read(self.source), b"original sample")
        self.assertIsNone(self.workflow.active())

    def test_copy_fallback_records_new_inode_before_removal_and_restores_bytes(self):
        from dataclasses import replace
        from androbolic.quarantine import Quarantine

        # The real Android adapter will raise the same typed error for AQ1 UNSUPPORTED.
        from androbolic.quarantine import UnsupportedRename

        def unsupported(*_):
            raise UnsupportedRename("emulated filesystem")

        def copy(source, destination, expected):
            self.assertEqual(self.backend.stamp(source), expected)
            self.backend.put(destination, self.backend.read(source))
            observed, contents = self.backend._files[destination]
            observed = replace(observed, mtime=expected.mtime)
            self.backend._files[destination] = observed, contents
            return observed

        def remove(source, destination, expected, survivor):
            self.assertEqual(self.backend.stamp(source), expected)
            self.assertEqual(self.backend.stamp(destination), survivor)
            with closing(sqlite3.connect(self.journal)) as connection:
                column = "restored_stamp" if destination == self.source else "quarantine_stamp"
                self.assertIsNotNone(connection.execute(f"SELECT {column} FROM quarantine_copy").fetchone()[0])
            del self.backend._files[source]

        self.backend.rename_noreplace = unsupported
        self.backend.copy_noreplace = copy
        self.backend.remove_verified_copy = remove
        before = self.backend.stamp(self.source)
        result = self.apply()
        self.assertEqual(result["status"], "quarantined")
        self.assertIsNone(self.backend.stamp(self.source))
        self.assertEqual(Quarantine(self.backend, self.journal).rollback(result["receipt_id"])["status"], "restored")
        self.assertEqual(self.backend.read(self.source), b"original sample")
        self.assertNotEqual(self.backend.stamp(self.source).inode, before.inode)
        self.assertEqual(self.backend.stamp(self.source).mtime, before.mtime)

    def _resumable_backend(self, cut):
        from dataclasses import replace
        from androbolic.quarantine import UnsupportedRename

        backend = self.backend
        backend.supports_recovery = lambda: True
        held = {}
        reservations = {}

        def unsupported(*_):
            raise UnsupportedRename("emulated filesystem")

        def reserve(source, destination, expected):
            self.assertEqual(backend.stamp(source), expected)
            backend.put(destination, b"")
            inode = backend.stamp(destination).inode
            reservations[destination] = inode
            if cut == ["reserve"]:
                cut.clear()
                raise OSError("reservation reply lost")
            return inode

        def fill(source, destination, expected, inode):
            self.assertEqual(backend.stamp(source), expected)
            self.assertEqual(backend.stamp(destination).inode, inode)
            backend._files[destination] = replace(expected, inode=inode), backend.read(source)
            reservations.pop(destination, None)
            if cut == ["copy"]:
                cut.clear()
                raise OSError("copy reply lost")
            return backend.stamp(destination)

        def finish(source, destination, expected, survivor):
            if source not in held:
                return
            self.assertEqual(held[source][0], expected)
            self.assertEqual(backend.stamp(destination), survivor)
            del held[source]

        def remove(source, destination, expected, survivor):
            if cut == ["before-retire"]:
                cut.clear()
                raise OSError("disconnected before retirement")
            held[source] = backend._files.pop(source)
            if cut == ["retire"]:
                cut.clear()
                raise OSError("retirement reply lost")
            finish(source, destination, expected, survivor)

        backend.rename_noreplace = unsupported
        backend.reserve_copy = reserve
        backend.probe_reservation = lambda _source, destination, _expected: reservations[destination]
        backend.fill_copy = fill
        backend.copy_noreplace = lambda source, destination, expected: fill(
            source, destination, expected, reserve(source, destination, expected),
        )
        backend.remove_verified_copy = remove
        backend.finish_retirement = finish
        backend.recovery_clean = lambda _receipt: not held
        return held

    def test_rollback_recovers_a_completed_copy_after_lost_reply(self):
        from androbolic.quarantine import Quarantine

        self._resumable_backend(["copy"])
        moved = self.apply()
        self.assertEqual(moved["status"], "uncertain")
        self.assertEqual(len(self.backend.paths()), 2)
        restored = Quarantine(self.backend, self.journal).rollback(moved["receipt_id"])
        self.assertEqual(restored["status"], "restored")
        self.assertEqual(self.backend.paths(), (self.source,))
        self.assertEqual(self.backend.read(self.source), b"original sample")
        self.assertIsNone(self.workflow.active())

    def test_rollback_recovers_a_reserved_copy_after_lost_reply(self):
        from androbolic.quarantine import Quarantine

        self._resumable_backend(["reserve"])
        moved = self.apply()
        self.assertEqual(moved["status"], "uncertain")
        self.assertEqual(len(self.backend.paths()), 2)
        self.assertEqual(Quarantine(self.backend, self.journal).rollback(moved["receipt_id"])["status"],
                         "restored")
        self.assertEqual(self.backend.paths(), (self.source,))

    def test_second_disconnection_during_resumed_copy_keeps_the_recovered_inode(self):
        cut = ["reserve"]
        self._resumable_backend(cut)
        moved = self.apply()
        self.assertEqual(moved["status"], "uncertain")
        cut.append("copy")
        self.assertEqual(self.workflow.rollback(moved["receipt_id"])["status"], "uncertain")
        self.assertEqual(self.workflow.rollback(moved["receipt_id"])["status"], "restored")
        self.assertEqual(self.backend.paths(), (self.source,))

    def test_recovery_preserves_replacement_of_the_receipt_destination(self):
        self._resumable_backend(["copy"])
        moved = self.apply()
        destination = next(path for path in self.backend.paths() if path != self.source)
        self.backend.put(destination, b"independent replacement")
        self.assertEqual(self.workflow.rollback(moved["receipt_id"])["status"], "uncertain")
        self.assertEqual(self.backend.read(destination), b"independent replacement")
        self.assertEqual(self.backend.read(self.source), b"original sample")

    def test_retry_rechecks_downloads_after_finishing_retirement(self):
        cut = []
        self._resumable_backend(cut)
        receipt = self.apply()["receipt_id"]
        cut.append("retire")
        self.assertEqual(self.workflow.rollback(receipt)["status"], "uncertain")
        finish = self.backend.finish_retirement

        def concurrent(*args):
            finish(*args)
            self.backend.put(self.source, b"independent replacement")

        self.backend.finish_retirement = concurrent
        self.assertEqual(self.workflow.rollback(receipt)["status"], "uncertain")
        self.assertIsNotNone(self.workflow.active())
        self.assertEqual(self.backend.read(self.source), b"independent replacement")

    def test_rollback_cancels_only_its_partial_copy_without_more_space(self):
        from dataclasses import replace
        from hashlib import sha256
        from errno import ENOSPC

        self._resumable_backend([])
        backend = self.backend
        attempts = []

        def no_space(source, destination, expected, inode):
            attempts.append(inode)
            part = backend.read(source)[:8]
            backend._files[destination] = (replace(expected, inode=inode, size=len(part),
                                                   sha256=sha256(part).hexdigest()), part)
            raise OSError(ENOSPC, "disk full")

        def cancel(source, destination, expected, inode):
            self.assertEqual(backend.stamp(source), expected)
            self.assertEqual(backend.stamp(destination).inode, inode)
            self.assertEqual(backend.read(destination), backend.read(source)[:8])
            del backend._files[destination]

        backend.fill_copy = no_space
        backend.cancel_copy = cancel
        moved = self.apply()
        self.assertEqual(moved["status"], "uncertain")
        self.assertEqual(self.workflow.rollback(moved["receipt_id"])["status"], "restored")
        self.assertEqual(len(attempts), 1)
        self.assertEqual(backend.paths(), (self.source,))
        self.assertEqual(backend.read(self.source), self.backup.read_bytes())

    def test_retry_clears_the_interrupted_retirement_before_closing_receipt(self):
        from androbolic.quarantine import Quarantine

        cut = []
        held = self._resumable_backend(cut)
        moved = self.apply()
        self.assertEqual(moved["status"], "quarantined")
        cut.append("retire")
        self.assertEqual(self.workflow.rollback(moved["receipt_id"])["status"], "uncertain")
        self.assertTrue(held)
        restored = Quarantine(self.backend, self.journal).rollback(moved["receipt_id"])
        self.assertEqual(restored["status"], "restored")
        self.assertFalse(held)
        self.assertEqual(self.backend.paths(), (self.source,))
        self.assertEqual(self.backend.read(self.source), b"original sample")
        self.assertIsNone(self.workflow.active())

    def test_retry_can_reserve_again_if_the_interrupted_restore_destination_disappeared(self):
        cut = []
        self._resumable_backend(cut)
        moved = self.apply()
        self.assertEqual(moved["status"], "quarantined")
        cut.append("copy")
        self.assertEqual(self.workflow.rollback(moved["receipt_id"])["status"], "uncertain")
        del self.backend._files[self.source]
        cut.append("reserve")
        self.assertEqual(self.workflow.rollback(moved["receipt_id"])["status"], "uncertain")
        self.assertEqual(self.workflow.rollback(moved["receipt_id"])["status"], "restored")
        self.assertEqual(self.backend.paths(), (self.source,))

    def test_retry_replaces_stale_stamp_if_the_restored_copy_disappeared(self):
        cut = []
        self._resumable_backend(cut)
        moved = self.apply()
        self.assertEqual(moved["status"], "quarantined")
        cut.append("before-retire")
        self.assertEqual(self.workflow.rollback(moved["receipt_id"])["status"], "uncertain")
        del self.backend._files[self.source]
        cut.append("reserve")
        self.assertEqual(self.workflow.rollback(moved["receipt_id"])["status"], "uncertain")
        self.assertEqual(self.workflow.rollback(moved["receipt_id"])["status"], "restored")
        self.assertEqual(self.backend.paths(), (self.source,))

    def test_requires_exact_latest_inventory_same_device_and_valid_local_copy(self):
        from androbolic.quarantine import Identity

        with self.assertRaises(CheckupError):
            self.workflow.plan("sample.bin", self.backup)
        self.workflow.inventory([])
        with self.assertRaises(CheckupError):
            self.workflow.plan(self.name, self.backup)
        self.workflow.inventory([self.name])
        plan = self.workflow.plan(self.name, self.backup)
        self.backend.current_identity = Identity("synthetic-device", "different-build")
        with self.assertRaises(CheckupError):
            self.workflow.apply(plan["plan_id"])
        self.backend.current_identity = Identity("synthetic-device", "synthetic-build")
        plan = self.workflow.plan(self.name, self.backup)
        self.backup.write_bytes(b"different bytes")
        with self.assertRaises(CheckupError):
            self.workflow.apply(plan["plan_id"])
        self.assertEqual(self.backend.read(self.source), b"original sample")
        self.assertIsNone(self.workflow.active())

    def test_rollback_collision_preserves_quarantined_bytes_and_replacement(self):
        result = self.apply()
        receipt = result["receipt_id"]
        destination = next(iter(self.backend.paths()))
        self.backend.put(self.source, b"independent replacement")
        failed = self.workflow.rollback(receipt)

        self.assertEqual(failed["status"], "uncertain")
        self.assertEqual(self.workflow.active()["receipt_id"], receipt)
        self.assertEqual(self.backend.read(self.source), b"independent replacement")
        self.assertEqual(self.backend.read(destination), b"original sample")

    def test_collision_at_rename_boundary_does_not_replace_destination(self):
        def collide(_source, destination):
            self.backend.put(destination, b"independent destination")

        self.backend.before_rename = collide
        result = self.apply()
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(self.backend.read(self.source), b"original sample")
        self.assertIn(b"independent destination", [self.backend.read(path) for path in self.backend.paths()])
        self.assertEqual(self.workflow.active()["receipt_id"], result["receipt_id"])

    def test_source_can_change_between_check_and_rename_and_wrong_file_is_never_restored(self):
        def replace(source, _destination):
            self.backend.move_for_test(source, "/synthetic-independent-location")
            self.backend.put(source, b"independent replacement")

        self.backend.before_rename = replace
        result = self.apply()
        self.backend.before_rename = None
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(self.workflow.rollback(result["receipt_id"])["status"], "uncertain")
        self.assertIsNone(self.backend.stamp(self.source))
        self.assertEqual(self.backend.read("/synthetic-independent-location"), b"original sample")
        self.assertIn(b"independent replacement", [self.backend.read(path) for path in self.backend.paths()])
        self.assertEqual(self.backup.read_bytes(), b"original sample")

    def test_transport_loss_after_rename_leaves_receipt_and_reconnect_can_restore(self):
        from androbolic.quarantine import Quarantine

        def disconnect(_source, _destination):
            raise OSError("synthetic lost acknowledgement")

        self.backend.after_rename = disconnect
        result = self.apply()
        self.assertEqual(result["status"], "uncertain")
        self.backend.after_rename = None
        recovered = Quarantine(self.backend, self.journal)
        self.assertEqual(recovered.rollback(result["receipt_id"])["status"], "restored")
        self.assertEqual(self.backend.read(self.source), b"original sample")
