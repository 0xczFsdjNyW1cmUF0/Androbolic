"""Regression coverage for Android shell commands that do not inherit fd 3."""

import base64
import hashlib
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from androbolic.android_quarantine import HELPER_PATH, _RUN_HELPER
from androbolic.storage_backup import DOWNLOADS, FILE_STAMP, READ_BLOCK


def bash_path():
    if os.name == "nt":
        candidate = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/bin/bash.exe"
        return str(candidate) if candidate.is_file() else None
    return shutil.which("bash") if sys.platform == "linux" else None


@unittest.skipUnless(bash_path(), "shell descriptor fixture requires Bash")
class AndroidDescriptorTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.remote = self.run_shell('cd "$1" && pwd -P', self.directory.as_posix()).stdout.strip()
        self.fixture = self.directory / "fixture.bin"
        self.payload = b"Android quarantine fixture\n"
        self.fixture.write_bytes(self.payload)

    def run_shell(self, script, *args):
        return subprocess.run([bash_path(), "-c", script, "fixture", *args],
                              capture_output=True, text=True, timeout=15)

    def test_backup_works_with_commands_that_do_not_inherit_the_open_descriptor(self):
        stubs = ('am() { echo 0; }\n'
                 'stat() { command stat "$@" 3<&-; }\n'
                 'readlink() { command readlink "$@" 3<&-; }\n')
        source = f"{self.remote}/{self.fixture.name}"
        stamp = self.run_shell(stubs + FILE_STAMP.replace(DOWNLOADS, self.remote), source)
        self.assertEqual(stamp.returncode, 0, stamp.stderr)
        self.assertTrue(stamp.stdout.strip().endswith(hashlib.sha256(self.payload).hexdigest()))
        block = self.run_shell(stubs + READ_BLOCK.replace(DOWNLOADS, self.remote), source, "0")
        self.assertEqual(block.returncode, 0, block.stderr)
        self.assertEqual(base64.b64decode(block.stdout), self.payload)

    def test_backup_metadata_without_stat_dereference_keeps_descriptor_check(self):
        stubs = ('am() { echo 0; }\n'
                 'stat() { [ "$1" != -Lc ] || return 1; command stat "$@" 3<&-; }\n')
        source = f"{self.remote}/{self.fixture.name}"
        result = self.run_shell(stubs + FILE_STAMP.replace(DOWNLOADS, self.remote), source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.strip().endswith(hashlib.sha256(self.payload).hexdigest()))
        swapped = ('stat() { [ "$1" != -Lc ] || return 1; '
                   'mv "$3" "$3.moved" && cp "$3.moved" "$3"; command stat "$@"; }\n')
        result = self.run_shell(stubs + swapped + FILE_STAMP.replace(DOWNLOADS, self.remote), source)
        self.assertNotEqual(result.returncode, 0)

    @unittest.skipUnless(sys.platform == "linux", "executing a descriptor path requires Linux /proc")
    def test_helper_executes_the_verified_descriptor_and_rejects_changed_bytes(self):
        self.fixture.write_text("#!/bin/sh\nprintf 'AQ1 READY'\n", encoding="utf-8")
        self.fixture.chmod(0o500)
        stub = (
            'getprop() { case "$1" in ro.serialno) echo fixture-device;; '
            'ro.build.fingerprint) echo fixture/build;; esac; }\n'
            'settings() { echo 0123456789abcdef; }\n'
            'am() { echo 0; }\n'
            'readlink() { command readlink "$@" 3<&-; }\n'
        )
        script = stub + _RUN_HELPER.replace(HELPER_PATH, shlex.quote(f"{self.remote}/{self.fixture.name}"))
        identity = ("fixture-device", "0123456789abcdef", "fixture/build")
        digest = hashlib.sha256(self.fixture.read_bytes()).hexdigest()
        result = self.run_shell(script, *identity, digest, "version")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "AQ1 READY")
        rejected = self.run_shell(script, *identity, "0" * 64, "version")
        self.assertEqual(rejected.stdout, "AQ1 ERROR UNVERIFIED_HELPER")

        alternate = self.directory / "replacement"
        alternate.write_text("#!/bin/sh\nprintf 'UNVERIFIED'\n", encoding="utf-8")
        alternate.chmod(0o500)
        swap = ('sha256sum() { command sha256sum; mv -f ' + shlex.quote(str(alternate))
                + " " + shlex.quote(str(self.fixture)) + '; }\n')
        pinned = self.run_shell(swap + script, *identity, digest, "version")
        self.assertEqual(pinned.returncode, 0, pinned.stderr)
        self.assertEqual(pinned.stdout, "AQ1 READY")
        self.assertIn(b"UNVERIFIED", self.fixture.read_bytes())


if __name__ == "__main__":
    unittest.main()
