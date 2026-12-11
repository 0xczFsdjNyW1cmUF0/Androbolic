import importlib.util
import unittest

from androbolic.adb_tools import CheckupError, TransportError


def inventory_output(*records, footer=None):
    fields = ["ANDROBOLIC-DOWNLOADS-1"]
    for metadata, name in records:
        fields.extend((metadata, name))
    fields.extend((f"END:{len(records)}" if footer is None else footer, ""))
    return "\0".join(fields)


class StorageInventoryTests(unittest.TestCase):
    def scan(self, shell, **kwargs):
        self.assertIsNotNone(importlib.util.find_spec("androbolic.storage_inventory"), "Storage inventory module is missing")
        from androbolic.storage_inventory import scan

        return scan(shell, **kwargs)

    def test_selects_largest_files_with_inclusive_threshold_and_stable_ties(self):
        output = inventory_output(
            ("1048576 81a4", "zeta.bin"),
            ("3145728 81a4", "Видео 01.mp4"),
            ("1048575 81a4", "small.bin"),
            ("1048576 81a4", "alpha.bin"),
        )
        result = self.scan(lambda *_: output, limit=2)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["matching_count"], 3)
        self.assertEqual(result["files"], [
            {"name": "Видео 01.mp4", "size_bytes": 3145728},
            {"name": "alpha.bin", "size_bytes": 1048576},
        ])

    def test_excludes_non_regular_entries_even_if_metadata_changes(self):
        output = inventory_output(
            ("4500000 a1ff", "link"), ("4500000 41ed", "directory"), ("4500000 11a4", "pipe"),
        )
        result = self.scan(lambda *_: output)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["matching_count"], 0)
        self.assertEqual(result["files"], [])

    def test_omits_unsafe_names_without_breaking_framing(self):
        output = inventory_output(
            ("2300000 81a4", "control\x1b.bin"),
            ("2300000 81a4", "direction\u202e.bin"),
            ("2300000 81a4", "replacement\ufffd.bin"),
            ("2300000 81a4", "line\nbreak.bin"),
            ("2300000 81a4", ".hidden.bin"),
            ("2300000 81a4", "back\\slash.bin"),
            ("2300000 81a4", "no\u00a0break.bin"),
            ("2300000 81a4", "Я" * 128),
            ("1048575 81a4", ".small.bin"),
            ("2300000 81a4", "good file.bin"),
        )
        result = self.scan(lambda *_: output)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["omitted_filename_count"], 8)
        self.assertEqual(result["matching_count"], 9)
        self.assertEqual(result["files"], [{"name": "good file.bin", "size_bytes": 2300000}])

    def test_incomplete_or_invalid_protocol_never_returns_partial_files(self):
        valid = inventory_output(("2300000 81a4", "demo.bin"))
        inputs = (
            valid[:-2],
            inventory_output(("2300000 81a4", "demo.bin"), footer="END:2"),
            inventory_output(("2300000 81a4", "nested/demo.bin")),
            inventory_output(("2300000 81a4", "demo.bin"), ("2300000 81a4", "demo.bin")),
            inventory_output(("9223372036854775808 81a4", "demo.bin")),
            inventory_output(("2300000 mode", "demo.bin")),
            inventory_output(("2300000 81a4", "demo.bin"), footer="ENTRY_LIMIT"),
            inventory_output(("2300000 81a4", "demo.bin"), footer="ENTRY_ERROR"),
        )
        for index, output in enumerate(inputs):
            with self.subTest(case=index):
                result = self.scan(lambda *_: output)
                self.assertEqual(result["status"], "incomplete")
                self.assertEqual(result["files"], [])
                self.assertIsNone(result["matching_count"])

    def test_shared_basename_predicate_rejects_empty_and_accepts_printable_unicode(self):
        from androbolic.storage_inventory import supported_name

        self.assertFalse(supported_name(""))
        self.assertFalse(supported_name("synthetic\ud800.bin"))
        self.assertTrue(supported_name("-Запись 01.mp4"))

    def test_reports_unavailable_without_echoing_device_errors(self):
        def unsupported(*_):
            raise CheckupError("synthetic private output")

        for read in (unsupported, lambda *_: inventory_output(footer="UNAVAILABLE")):
            result = self.scan(read)
            self.assertEqual(result["status"], "unavailable")
            self.assertNotIn("synthetic private output", repr(result))

    def test_propagates_loss_of_pinned_transport(self):
        def disconnected(*_):
            raise TransportError("Lost the selected ADB connection.")

        with self.assertRaises(TransportError):
            self.scan(disconnected)

    def test_rejects_bad_options_before_connecting(self):
        def unexpected(*_):
            self.fail("Invalid options reached Android")

        for options in ({"limit": 0}, {"limit": 101}, {"minimum_mib": -1}, {"minimum_mib": 1.5}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.scan(unexpected, **options)
