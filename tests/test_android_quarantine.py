import hashlib
import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from androbolic.adb_tools import CheckupError
from androbolic.quarantine import Identity, QUARANTINE_ROOT, Quarantine, Stamp, SyntheticBackend
from androbolic.storage_backup import DOWNLOADS, source_file


class HelperFixture:
    def __init__(self):
        self.fs = SyntheticBackend(Identity("synthetic-device", "synthetic-build"))
        self.calls = []

    @staticmethod
    def path(scope, name):
        return f"{dict(downloads=DOWNLOADS, quarantine=QUARANTINE_ROOT)[scope]}/{name}"

    def invoke(self, action, scope, name, *destination):
        self.calls.append((action, scope, name, *destination))
        path = self.path(scope, name)
        if action == "stamp" and not destination:
            stamp = self.fs.stamp(path)
            if stamp is None:
                return "AQ1 MISSING\n"
            return f"AQ1 STAMP {stamp.inode} {stamp.mtime} 987654321 {stamp.size} {stamp.sha256}\n"
        if action == "rename" and len(destination) == 2:
            try:
                self.fs.rename_noreplace(path, self.path(*destination))
            except FileExistsError:
                return "AQ1 ERROR COLLISION\n"
            return "AQ1 MOVED\n"
        raise AssertionError("Unexpected helper request")


class AndroidQuarantineTests(unittest.TestCase):
    def backend(self, identity, invoke):
        self.assertIsNotNone(importlib.util.find_spec("androbolic.android_quarantine"), "Android quarantine adapter is missing")
        from androbolic.android_quarantine import AndroidQuarantineBackend

        return AndroidQuarantineBackend(read_identity=identity, verified_helper=invoke)

    def test_cancel_capability_is_separate_from_legacy_recovery(self):
        identity = Identity("synthetic-device", "synthetic-build")
        for reply, supported in (("AQ1 ERROR UNSAFE", False), ("AQ1 CANCEL", True)):
            with self.subTest(reply=reply):
                backend = self.backend(lambda: identity, lambda action: reply if action == "cancel-version" else "")
                self.assertEqual(backend.supports_cancellation(), supported)
        backend = self.backend(lambda: identity, lambda action: "AQ1 ERROR CHANGED")
        with self.assertRaises(CheckupError):
            backend.supports_cancellation()

    def test_adapter_runs_existing_journal_workflow_with_exact_scoped_arguments(self):
        fixture = HelperFixture()
        backend = self.backend(fixture.fs.identity, fixture.invoke)
        filename, data = "-Запись 01.bin", b"sandbox fixture"
        source = source_file(filename)
        fixture.fs.put(source, data)

        with tempfile.TemporaryDirectory() as root:
            local = Path(root)
            backup = local / "fixture-copy.bin"
            backup.write_bytes(data)
            workflow = Quarantine(backend, local / "quarantine.sqlite3")
            self.assertEqual(workflow.inventory([filename]), (filename,))
            expected_stamp = Stamp(1, 1987654321, len(data), hashlib.sha256(data).hexdigest())
            self.assertEqual(backend.stamp(source), expected_stamp)
            result = workflow.apply(workflow.plan(filename, backup)["plan_id"])
            self.assertEqual(result["status"], "quarantined")
            receipt = result["receipt_id"]
            self.assertIn(("rename", "downloads", filename, "quarantine", receipt), fixture.calls)
            self.assertEqual(workflow.rollback(receipt)["status"], "restored")
            self.assertIn(("rename", "quarantine", receipt, "downloads", filename), fixture.calls)
        self.assertEqual(fixture.fs.read(source), data)

    def test_rejects_unsafe_paths_and_non_primary_or_changed_identity_before_helper(self):
        fixture = HelperFixture()
        backend = self.backend(fixture.fs.identity, fixture.invoke)
        for path in (f"{DOWNLOADS}/../fixture", f"{DOWNLOADS}/.hidden", f"{QUARANTINE_ROOT}/other", "/data/file"):
            with self.subTest(path=path), self.assertRaises(CheckupError):
                backend.stamp(path)
        with self.assertRaises(CheckupError):
            backend.rename_noreplace(source_file("a.bin"), source_file("b.bin"))
        fixture.fs.current_identity = Identity("synthetic-device", "synthetic-build", user=10)
        with self.assertRaises(CheckupError):
            backend.stamp(source_file("a.bin"))
        fixture.fs.current_identity = Identity("synthetic-device", "changed-build")
        with self.assertRaises(CheckupError):
            backend.stamp(source_file("a.bin"))
        self.assertEqual(fixture.calls, [])

    def test_only_exact_missing_reply_means_absence_and_unsupported_never_falls_back(self):
        identity = lambda: Identity("synthetic-device", "synthetic-build")
        source = source_file("fixture.bin")
        target = f"{QUARANTINE_ROOT}/{'a' * 32}"
        replies = iter(("AQ1 MISSING\n", "AQ1 MISSING\ntrailing", "AQ1 ERROR UNSUPPORTED\n"))
        calls = []

        def verify(*args):
            calls.append(args)
            return next(replies)

        backend = self.backend(identity, verify)
        self.assertIsNone(backend.stamp(source))
        with self.assertRaises(CheckupError):
            backend.stamp(source)
        with self.assertRaises(CheckupError):
            backend.rename_noreplace(source, target)
        self.assertEqual(len(calls), 3)

    def test_no_replace_collision_preserves_both_files(self):
        fixture = HelperFixture()
        backend = self.backend(fixture.fs.identity, fixture.invoke)
        source = source_file("fixture.bin")
        destination = f"{QUARANTINE_ROOT}/{'b' * 32}"
        fixture.fs.put(source, b"original bytes")
        fixture.fs.put(destination, b"name collision")
        with self.assertRaises(FileExistsError):
            backend.rename_noreplace(source, destination)
        self.assertEqual(fixture.fs.read(source), b"original bytes")
        self.assertEqual(fixture.fs.read(destination), b"name collision")


@unittest.skipUnless(sys.platform == "linux" and shutil.which("cc") and Path("/usr/bin/sha256sum").is_file(),
                     "native host fixture needs Linux cc and sha256sum")
class NativeQuarantineFixtureTests(unittest.TestCase):
    def test_native_helper_uses_fixed_roots_and_never_replaces(self):
        native_source = Path(__file__).resolve().parents[1] / "native" / "android_quarantine.c"
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            fixture = work / "emulated"
            downloads = fixture / "Download"
            quarantine = fixture / ".androbolic-quarantine"
            fixture.mkdir()
            helper = work / "native-quarantine"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", f'-DAQ_TEST_ROOT="{fixture}"',
                            str(native_source), "-o", str(helper)], check=True, timeout=30)

            def invoke(*args):
                return subprocess.check_output([helper, *args], text=True, timeout=5).strip()

            self.assertEqual(invoke("version"), "AQ1 READY")
            self.assertEqual(invoke("prepare"), "AQ1 ERROR UNSAFE")
            self.assertFalse(downloads.exists())
            self.assertFalse(quarantine.exists())
            downloads.mkdir()
            quarantine.symlink_to(downloads, target_is_directory=True)
            self.assertEqual(invoke("prepare"), "AQ1 ERROR UNSAFE")
            quarantine.unlink()
            self.assertEqual(invoke("prepare"), "AQ1 PREPARED")
            self.assertEqual(invoke("prepare"), "AQ1 PREPARED")
            self.assertTrue(quarantine.is_dir())

            receipt = "a" * 32
            data = b"synthetic Android native helper"
            document = downloads / "a file.bin"
            target = quarantine / receipt
            document.write_bytes(data)
            target.write_bytes(b"collision")
            before = invoke("stamp", "downloads", document.name)
            self.assertTrue(before.startswith("AQ1 STAMP "))
            self.assertTrue(before.endswith(hashlib.sha256(data).hexdigest()))
            self.assertEqual(invoke("rename", "downloads", document.name, "quarantine", receipt),
                             "AQ1 ERROR COLLISION")
            self.assertEqual((document.read_bytes(), target.read_bytes()), (data, b"collision"))
            target.rename(quarantine / "saved-collision")
            self.assertEqual(invoke("rename", "downloads", document.name, "quarantine", receipt), "AQ1 MOVED")
            self.assertEqual(invoke("stamp", "downloads", document.name), "AQ1 MISSING")
            self.assertEqual(invoke("stamp", "quarantine", receipt), before)
            self.assertEqual(invoke("rename", "quarantine", receipt, "downloads", document.name), "AQ1 MOVED")
            self.assertEqual(document.read_bytes(), data)

            # Older emulated storage uses an exclusive copy, then a separately
            # verified removal. An existing file or wrong stamp must survive.
            expected = invoke("stamp", "downloads", document.name).split()[2:]
            target.write_bytes(b"independent target")
            self.assertEqual(invoke("copy", "downloads", document.name, "quarantine", receipt, *expected),
                             "AQ1 ERROR COLLISION")
            self.assertEqual(target.read_bytes(), b"independent target")
            target.unlink()
            result = invoke("copy", "downloads", document.name, "quarantine", receipt, *expected)
            self.assertTrue(result.startswith("AQ1 STAMP "), result)
            copied = result.split()[2:]
            self.assertNotEqual(copied[0], expected[0])
            self.assertEqual(copied[1:], expected[1:])
            self.assertEqual((document.read_bytes(), target.read_bytes()), (data, data))
            wrong = copied[:-1] + ["0" * 64]
            self.assertEqual(invoke("remove-copy", "downloads", document.name, "quarantine", receipt,
                                    *expected, *wrong), "AQ1 ERROR UNSAFE")
            hold = quarantine / f".retired-{receipt}-0"
            hold.mkdir()
            self.assertEqual(invoke("remove-copy", "downloads", document.name, "quarantine", receipt,
                                    *expected, *copied), "AQ1 ERROR COLLISION")
            self.assertEqual((document.read_bytes(), target.read_bytes()), (data, data))
            hold.rmdir()
            self.assertEqual(invoke("remove-copy", "downloads", document.name, "quarantine", receipt,
                                    *expected, *copied), "AQ1 REMOVED")
            self.assertFalse(document.exists())
            reverse = invoke("copy", "quarantine", receipt, "downloads", document.name, *copied)
            self.assertTrue(reverse.startswith("AQ1 STAMP "), reverse)
            self.assertEqual(invoke("remove-copy", "quarantine", receipt, "downloads", document.name,
                                    *copied, *reverse.split()[2:]), "AQ1 REMOVED")
            self.assertEqual(document.read_bytes(), data)
            self.assertFalse(target.exists())

            expected = invoke("stamp", "downloads", document.name).split()[2:]
            transfer = ("downloads", document.name, "quarantine", receipt, *expected)
            # Impose a real OS write limit on the native process. The very
            # first marker write either fails or stops after a short prefix.
            limited = ("import os,resource,signal,sys;"
                       "signal.signal(signal.SIGXFSZ,signal.SIG_IGN);"
                       "resource.setrlimit(resource.RLIMIT_FSIZE,(int(sys.argv[1]),)*2);"
                       "os.execv(sys.argv[2],sys.argv[2:])")
            for limit in ("0", "7"):
                reserved = subprocess.check_output(
                    [sys.executable, "-c", limited, limit, helper, "reserve-copy", *transfer],
                    text=True, timeout=5).strip()
                self.assertEqual(reserved, f"AQ1 RESERVED {target.stat().st_ino}")
                self.assertEqual(target.read_bytes(), b"")
                self.assertEqual(invoke("probe-reservation", *transfer), "AQ1 ERROR CHANGED")
                self.assertEqual(invoke("cancel-copy", *transfer, reserved.split()[-1]), "AQ1 REMOVED")
                self.assertFalse(target.exists())
                self.assertEqual(document.read_bytes(), data)
            reserved = invoke("reserve-copy", *transfer)
            self.assertTrue(reserved.startswith("AQ1 RESERVED "), reserved)
            self.assertEqual(invoke("probe-reservation", *transfer), reserved)
            inode = reserved.split()[-1]
            self.assertEqual(invoke("cancel-copy", *transfer, inode), "AQ1 REMOVED")
            inode = invoke("reserve-copy", *transfer).split()[-1]
            target.write_bytes(data[:4])
            cancelled_hold = quarantine / f".retired-{receipt}-1"
            cancelled_hold.mkdir()
            self.assertEqual(invoke("cancel-copy", *transfer, inode), "AQ1 REMOVED")
            self.assertFalse(target.exists())
            self.assertFalse(cancelled_hold.exists())
            inode = invoke("reserve-copy", *transfer).split()[-1]
            target.write_bytes(data[:4])
            cancelled_hold.mkdir()
            target.rename(cancelled_hold / "source")
            self.assertEqual(invoke("cancel-copy", *transfer, inode), "AQ1 REMOVED")
            self.assertFalse(cancelled_hold.exists())
            inode = invoke("reserve-copy", *transfer).split()[-1]
            target.write_bytes(b"wrong prefix")
            self.assertEqual(invoke("cancel-copy", *transfer, inode), "AQ1 ERROR CHANGED")
            self.assertEqual(target.read_bytes(), b"wrong prefix")
            target.write_bytes(data[:4])
            self.assertEqual(invoke("cancel-copy", *transfer, "0"), "AQ1 ERROR CHANGED")
            self.assertEqual(target.read_bytes(), data[:4])
            self.assertEqual(invoke("cancel-copy", *transfer, inode), "AQ1 REMOVED")
            self.assertFalse(target.exists())
            self.assertEqual(document.read_bytes(), data)
            self.assertEqual(invoke("cancel-copy", *transfer, inode), "AQ1 REMOVED")
            reserved = invoke("reserve-copy", *transfer)
            inode = reserved.split()[-1]
            target.write_bytes(b"wrong prefix")
            self.assertEqual(invoke("fill-copy", *transfer, inode), "AQ1 ERROR CHANGED")
            self.assertEqual(target.read_bytes(), b"wrong prefix")
            target.write_bytes(data[:4])
            received = invoke("fill-copy", *transfer, inode)
            self.assertTrue(received.startswith("AQ1 STAMP "), received)
            self.assertEqual(target.read_bytes(), data)
            self.assertEqual(invoke("retire-copy", *transfer, *received.split()[2:]), "AQ1 RETIRED")
            self.assertEqual((hold / "source").read_bytes(), data)
            self.assertEqual(invoke("recovery-clean", receipt), "AQ1 HOLD PRESENT")
            self.assertEqual(invoke("finish-retirement", *transfer, *received.split()[2:]), "AQ1 REMOVED")
            self.assertEqual(invoke("finish-retirement", *transfer, *received.split()[2:]), "AQ1 REMOVED")
            self.assertEqual(invoke("recovery-clean", receipt), "AQ1 CLEAN")
            self.assertFalse(hold.exists())
            target.rename(document)

            symlink = downloads / "symlink.bin"
            symlink.symlink_to(document)
            self.assertEqual(invoke("stamp", "downloads", symlink.name), "AQ1 ERROR UNSAFE")
            folder = fixture / "relocated"
            downloads.rename(folder)
            downloads.symlink_to(folder, target_is_directory=True)
            self.assertEqual(invoke("stamp", "downloads", document.name), "AQ1 ERROR UNSAFE")
