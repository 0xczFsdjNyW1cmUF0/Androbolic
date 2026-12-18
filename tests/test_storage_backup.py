import base64
import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from androbolic.adb_tools import CheckupError, TransportError
from androbolic.storage_backup import backup


CONTENTS = b"sample file contents\x00\xff"


class Fixture:
    def __init__(self):
        self.payload = CONTENTS
        self.links = False
        self.stamp = "37 2000"
        self.reads = []
        self.calls = []
        self.on_read = lambda: self.payload
        self.filename = "Résumé 1.bin"

    def shell(self, *args):
        self.calls.append(args)
        if args[3] == "androbolic-storage-stamp":
            digest = hashlib.sha256(self.payload).hexdigest()
            return "invalid" if self.links else f"{self.stamp} {len(self.payload)} {digest}"
        if args[3] == "androbolic-storage-read":
            self.reads.append(args[-1])
            self.assert_source(args[-2])
            offset = int(args[-1]) * 1024 * 1024
            return base64.b64encode(self.on_read()[offset:offset + 1024 * 1024]).decode()
        raise AssertionError(args)

    def assert_source(self, source):
        if source != f"/storage/emulated/0/Download/{self.filename}":
            raise AssertionError(source)


class BackupTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.directory = Path(root.name)
        self.output = self.directory / "result.bin"
        self.fixture = Fixture()

    def copy(self, name="Résumé 1.bin"):
        return backup(self.fixture.shell, name, self.output)

    def test_staging_change_during_final_android_check_is_not_published(self):
        shell = self.fixture.shell

        def concurrent(*args):
            if args[3] == "androbolic-storage-stamp" and self.fixture.reads:
                staging = next(self.directory.glob(".androbolic-*/data"))
                staging.write_bytes(b"x" * len(CONTENTS))
            return shell(*args)

        self.fixture.shell = concurrent
        with self.assertRaises(CheckupError):
            self.copy()
        self.assertFalse(self.output.exists())

    def test_legacy_android_checks_sha256_locally_on_independent_reads(self):
        calls = []

        def legacy(*args):
            if args[3] == "androbolic-storage-stamp":
                return f"1 100 {len(CONTENTS)} local"
            calls.append(args[-1])
            return "hex:" + CONTENTS.hex(" ")

        self.fixture.shell = legacy
        self.assertEqual(self.copy()["sha256"], hashlib.sha256(CONTENTS).hexdigest())
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.output.read_bytes(), CONTENTS)

    def test_legacy_android_same_size_replacement_blocks_publication(self):
        blocks = iter([CONTENTS, CONTENTS, b"x" * len(CONTENTS)])

        def legacy(*args):
            if args[3] == "androbolic-storage-stamp":
                return f"1 100 {len(CONTENTS)} local"
            return "hex:" + next(blocks).hex()

        self.fixture.shell = legacy
        with self.assertRaises(CheckupError):
            self.copy()
        self.assertFalse(self.output.exists())

    def test_exact_verified_copy_with_spaces_and_unicode(self):
        result = self.copy()
        self.assertEqual(self.output.read_bytes(), CONTENTS)
        self.assertEqual(result["bytes"], len(CONTENTS))
        self.assertEqual(result["sha256"], hashlib.sha256(CONTENTS).hexdigest())
        self.assertEqual(result["reclaimed_bytes"], 0)
        self.assertFalse(result["device_writes"])
        self.assertEqual(list(self.directory.iterdir()), [self.output])

    def test_refuses_paths_links_and_reserved_names_before_pull(self):
        for name in ("../example", "/example", r"..\example", ".hidden", "sub/file", "test\n.txt", "a\x00b"):
            with self.subTest(name=name), self.assertRaises(CheckupError):
                self.copy(name)
        self.fixture.links = True
        with self.assertRaises(CheckupError):
            self.copy()
        self.assertEqual(self.fixture.reads, [])

    def test_rejects_mismatched_bytes_and_removes_temporary_copy(self):
        self.fixture.on_read = lambda: b"partial"
        with self.assertRaises(CheckupError):
            self.copy()
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_does_not_replace_destination_created_during_transfer(self):
        def racing():
            self.output.write_bytes(b"keep existing")
            return CONTENTS

        self.fixture.on_read = racing
        with self.assertRaises(FileExistsError):
            self.copy()
        self.assertEqual(self.output.read_bytes(), b"keep existing")

    def test_source_change_or_lost_transport_prevents_copy_publication(self):
        for disconnect in (False, True):
            def interrupted():
                self.fixture.stamp = "38 2001"
                if disconnect:
                    raise TransportError("test disconnect")
                return CONTENTS

            self.fixture.on_read = interrupted
            with self.subTest(disconnect=disconnect), self.assertRaises((CheckupError, TransportError)):
                self.copy()
            self.assertEqual(list(self.directory.iterdir()), [])
            self.fixture.stamp = "37 2000"

    def test_reads_large_file_in_bounded_blocks(self):
        self.fixture.payload = CONTENTS * 70000
        self.copy()
        self.assertEqual(self.output.read_bytes(), self.fixture.payload)
        self.assertEqual(self.fixture.reads, ["0", "1"])
