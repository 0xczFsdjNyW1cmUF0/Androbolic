import base64
import hashlib
import shlex
import shutil
import struct
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from androbolic.adb_tools import CheckupError, EXIT_MARKER, TransportError, request
from androbolic.quarantine_provision import _INSTALL, ensure_helper


def fixture_elf(machine=183):
    ident = b"\x7fELF\x02\x01\x01" + bytes(9)
    header = struct.pack("<HHI", 3, machine, 1)
    return ident + header + bytes(40) + b"fixture code"


class FixtureDevice:
    identity = ("fixture-device", "0123456789abcdef", "fixture/build")
    api = 34

    def __init__(self):
        self.abi = "arm64-v8a,armeabi-v7a"
        self.staged = None
        self.installed = None
        self.history = []
        self.interrupt = False

    def shell(self, *args):
        if args == ("getprop", "ro.product.cpu.abilist"):
            return self.abi
        action, *options = args[3:]
        self.history.append(action)
        assert tuple(options[:3]) == self.identity
        if action == "androbolic-quarantine":
            checksum, *helper_args = options[3:]
            assert f"/data/local/tmp/androbolic-quarantine-{checksum}" in args[2]
            if self.installed is None:
                return "AQ1 HELPER MISSING"
            if hashlib.sha256(self.installed).hexdigest() != checksum:
                return "AQ1 ERROR UNVERIFIED_HELPER"
            if helper_args == ["prepare"]:
                self.history[-1] = "prepare"
                return "AQ1 PREPARED"
            if helper_args == ["version"]:
                return "AQ1 READY"
            raise AssertionError(helper_args)
        operation, _, checksum, *payload = options[3:]
        self.history[-1] = operation
        if operation == "begin":
            self.staged = bytearray()
        elif operation == "append":
            if self.interrupt:
                if self.interrupt is True:
                    self.interrupt = False
                raise TransportError("Fixture lost the pinned transport.")
            self.staged.extend(base64.b64decode(payload[0], validate=True))
        elif operation == "publish":
            assert hashlib.sha256(self.staged).hexdigest() == checksum
            assert self.installed is None
            self.installed = bytes(self.staged)
        elif operation == "discard":
            if self.interrupt == "until-reconnect":
                raise TransportError("Fixture remains disconnected.")
            self.staged = None
        else:
            raise AssertionError(operation)
        return "AQ1 PROVISION OK"


class QuarantineProvisionTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ndk = Path(folder.name)
        compiler = self.ndk / "toolchains/llvm/prebuilt/windows-x86_64/bin/clang.exe"
        compiler.parent.mkdir(parents=True)
        compiler.touch()
        self.device = FixtureDevice()
        self.binary = fixture_elf() + bytes(4096)
        system = patch("androbolic.quarantine_provision.platform.system", return_value="Windows")
        system.start()
        self.addCleanup(system.stop)
        compiler = patch("androbolic.quarantine_provision.subprocess.run", side_effect=self.compile)
        self.build = compiler.start()
        self.addCleanup(compiler.stop)

    def compile(self, command, **kwargs):
        self.assertIn("--target=aarch64-linux-android26", command)
        self.assertIn("-pie", command)
        self.assertIn("-Wl,--build-id=none", command)
        self.assertTrue(any(str(arg).endswith("android_quarantine.c") for arg in command))
        Path(command[command.index("-o") + 1]).write_bytes(self.binary)

    def test_build_only_does_not_transfer(self):
        expected = hashlib.sha256(self.binary).hexdigest()
        self.assertEqual(ensure_helper(self.device, self.ndk, install=False), expected)
        self.assertEqual(self.device.history, [])

    def test_installs_exact_bytes_then_reuses_verified_executable(self):
        expected = hashlib.sha256(self.binary).hexdigest()
        self.assertEqual(ensure_helper(self.device, self.ndk), expected)
        self.assertEqual(self.device.installed, self.binary)
        self.assertIsNone(self.device.staged)
        self.assertEqual(ensure_helper(self.device, self.ndk), expected)
        self.assertEqual(self.device.history.count("publish"), 1)
        self.assertEqual(self.device.history.count("prepare"), 2)

    def test_every_install_chunk_fits_the_transport_service_limit(self):
        class Ack:
            def sendall(self, data):
                pass

            def settimeout(self, seconds):
                pass

            def recv(self, size):
                return b"OKAY"[:size]

        self.device.identity = ("fixture-device", "0123456789abcdef",
                                "google/sdk_gphone64_x86_64/emu64xa:14/UE1A.230829.036.A4/11211172:userdebug/dev-keys")
        original = self.device.shell

        def bounded(*args):
            service = "exec:" + shlex.join(args) + " 2>/dev/null; printf '\\n" + EXIT_MARKER + "%s\\n' \"$?\""
            self.assertTrue(request(Ack(), service, time.monotonic() + 1))
            return original(*args)

        self.device.shell = bounded
        self.assertEqual(ensure_helper(self.device, self.ndk), hashlib.sha256(self.binary).hexdigest())

    def test_rejects_wrong_binary_architecture_before_transport_mutation(self):
        self.binary = fixture_elf(machine=62)
        with self.assertRaisesRegex(CheckupError, "ELF"):
            ensure_helper(self.device, self.ndk)
        self.assertEqual(self.device.history, [])

    def test_receipt_checksum_mismatch_never_installs_a_different_build(self):
        with self.assertRaisesRegex(CheckupError, "receipt"):
            ensure_helper(self.device, self.ndk, expected_checksum="1" * 64)
        self.assertEqual(self.device.history, [])
        self.assertIsNone(self.device.installed)

    def test_rejects_occupied_destination_and_does_not_overwrite(self):
        self.device.installed = b"unrelated file"
        with self.assertRaisesRegex(CheckupError, "verified"):
            ensure_helper(self.device, self.ndk)
        self.assertEqual(self.device.history, ["androbolic-quarantine"])
        self.assertEqual(self.device.installed, b"unrelated file")

    def test_interrupted_transfer_can_retry_without_partial_installation(self):
        self.device.interrupt = True
        with self.assertRaises(TransportError):
            ensure_helper(self.device, self.ndk)
        self.assertIsNone(self.device.installed)
        self.assertIsNone(self.device.staged)
        ensure_helper(self.device, self.ndk)
        self.assertEqual(self.device.installed, self.binary)

    def test_disconnect_cleanup_does_not_replace_original_failure(self):
        self.device.interrupt = "until-reconnect"
        with self.assertRaisesRegex(TransportError, "lost the pinned transport"):
            ensure_helper(self.device, self.ndk)
        self.assertIsNone(self.device.installed)


@unittest.skipUnless(sys.platform == "linux" and shutil.which("bash") and shutil.which("cc"),
                     "native staging fixture needs Linux, Bash and cc")
class ProvisionShellTests(unittest.TestCase):
    def test_publishes_only_after_full_digest_match_and_preserves_a_directory_collision(self):
        stub = (
            'getprop() { case "$1" in ro.serialno) echo fixture-device;; '
            'ro.build.fingerprint) echo fixture/build;; esac; }\n'
            'settings() { echo 0123456789abcdef; }\n'
            'am() { echo 0; }\n'
        )
        with TemporaryDirectory() as work:
            local = Path(work)
            bash = shutil.which("bash")
            remote = subprocess.check_output(
                [bash, "-c", 'cd "$1" && pwd -P', "fixture", local.as_posix()], text=True, timeout=15,
            ).strip()
            shell = stub + _INSTALL.replace("/data/local/tmp", shlex.quote(remote))
            native = local / "native"
            source = Path(__file__).resolve().parents[1] / "native" / "android_quarantine.c"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                            f'-DAQ_TEST_INSTALL_ROOT="{remote}"', str(source), "-o", str(native)],
                           check=True, timeout=30)
            payload = native.read_bytes()
            native.unlink()
            hash_value = hashlib.sha256(payload).hexdigest()
            destination = local / f"androbolic-quarantine-{hash_value}"

            def invoke(action, *args):
                result = subprocess.run(
                    [bash, "-c", shell, "fixture", *FixtureDevice.identity,
                     action, "a" * 32, hash_value, *args],
                    capture_output=True, check=True, text=True, timeout=15,
                )
                return result.stdout.strip()

            ok = "AQ1 PROVISION OK"
            failed = "AQ1 PROVISION FAILED"
            self.assertEqual(invoke("begin"), ok)
            self.assertEqual(invoke("publish"), failed)
            self.assertFalse(destination.exists())
            self.assertEqual(invoke("append", base64.b64encode(payload).decode("ascii")), ok)
            destination.mkdir()
            self.assertEqual(invoke("publish"), failed)
            self.assertEqual(list(destination.iterdir()), [])
            destination.rmdir()
            destination.write_bytes(b"existing file")
            self.assertEqual(invoke("publish"), failed)
            self.assertEqual(destination.read_bytes(), b"existing file")
            destination.unlink()
            self.assertEqual(invoke("publish"), ok)
            self.assertEqual(destination.read_bytes(), payload)
            self.assertEqual(invoke("discard"), ok)
            self.assertEqual(list(local.iterdir()), [destination])


if __name__ == "__main__":
    unittest.main()
