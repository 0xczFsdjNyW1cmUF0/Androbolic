"""Verify the independent ADB installer without reaching GitHub or starting a device server."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import http.client
import io
import json
from pathlib import Path
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
import urllib.request
from unittest.mock import Mock, patch

from androbolic import adb_tools, start
from androbolic.adb_tools import CheckupError


def sha(data):
    return hashlib.sha256(data).hexdigest()


def bundle(rows):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as archive:
        for name, payload in rows:
            member = tarfile.TarInfo("android-tools-static/" + name)
            if payload is None:
                member.type = tarfile.SYMTYPE
                member.linkname = "../../outside"
                archive.addfile(member)
            else:
                member.size = len(payload)
                archive.addfile(member, io.BytesIO(payload))
    return out.getvalue()


class OpenAdbTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cache = Path(folder.name)
        self.version = "Version 36.0.1-android-tools-static\n"
        self.payload = {"adb": b"cli", "AdbWinApi.dll": b"api", "AdbWinUsbApi.dll": b"usb"}
        self.sbom = b'{"bomFormat":"CycloneDX"}'
        self.archive = bundle([*self.payload.items(), ("../../outside", b"bad"), ("fastboot", b"unused")])
        self.requests = []

    def fixture(self):
        from androbolic import open_adb
        pins = (sha(self.archive), {k: sha(v) for k, v in self.payload.items()})
        for guard in (
            patch.dict(open_adb.ARCHIVES, {"windows-x86_64": pins}),
            patch.dict(open_adb.SBOMS, {"windows-x86_64": sha(self.sbom)}),
            patch.object(start.platform, "machine", return_value="AMD64"),
            patch.object(start.platform, "system", return_value="Windows"),
            patch.object(start, "cache_dir", return_value=self.cache),
            patch.object(open_adb, "download", side_effect=self.fetch),
        ):
            guard.start()
            self.addCleanup(guard.stop)
        return open_adb

    def fetch(self, url, path):
        self.requests.append(url)
        path.write_bytes(self.sbom if url.endswith(".json") else self.archive)

    def test_select_known_platforms_and_never_guess_unknown_abis(self):
        from androbolic import open_adb
        for system, machine, key in [
            ("Windows", "AMD64", "windows-x86_64"), ("Windows", "x86", "windows-i686"),
            ("Darwin", "arm64", "macos-aarch64"), ("Darwin", "x86_64", "macos-x86_64"),
            ("Linux", "arm64", "linux-aarch64"), ("Linux", "armv7l", "linux-armv7l"),
            ("Linux", "riscv64", "linux-riscv64"), ("Linux", "ppc64le", "linux-ppc64le"),
            ("Linux", "armv6l", "linux-armv6l"), ("Linux", "i686", "linux-i686"),
            ("Linux", "x86_64", "linux-x86_64"),
        ]:
            with patch.object(start.platform, "machine", return_value=machine):
                self.assertEqual(open_adb.target(system), key)
        with patch.object(start.platform, "machine", return_value="arm64"), patch.object(
            open_adb, "download", side_effect=AssertionError("network")
        ):
            with self.assertRaises(CheckupError):
                open_adb.install(self.cache, "Windows")

    def test_default_missing_adb_auto_installs_only_open_distribution_and_preserves_licenses(self):
        self.fixture()
        with patch.object(start, "find_adb", return_value=None), patch.object(
            adb_tools, "run_adb", return_value=self.version
        ) as run, patch.object(sys, "stdin", None), redirect_stderr(io.StringIO()):
            installed = start.ensure_adb(self.cache)
        self.assertEqual(installed.name, "adb.exe")
        self.assertEqual(installed.read_bytes(), self.payload["adb"])
        self.assertEqual((installed.parent / "AdbWinApi.dll").read_bytes(), self.payload["AdbWinApi.dll"])
        self.assertEqual((installed.parent / "AdbWinUsbApi.dll").read_bytes(), self.payload["AdbWinUsbApi.dll"])
        self.assertEqual((installed.parent / "SBOM.json").read_bytes(), self.sbom)
        self.assertIn("Apache License", (installed.parent / "LICENSE.txt").read_text(encoding="utf-8"))
        self.assertFalse((installed.parent / "fastboot").exists())
        self.assertFalse((self.cache / "outside").exists())
        self.assertEqual(run.call_args.args, ("version",))
        self.assertEqual(len(self.requests), 2)
        self.assertTrue(all(u.startswith("https://github.com/meator/android-tools-static/releases/download/36.0.1/")
                            for u in self.requests))
        self.assertTrue(any(u.endswith("-windows-standardlayout-x86_64.tar.gz") for u in self.requests))

    def test_forced_open_setup_avoids_existing_sdk_then_reuses_verified_cache_in_standalone_commands(self):
        self.fixture()
        with patch.object(sys, "argv", ["start.py", "setup-adb", "--source", "open"]), patch.object(
            adb_tools, "adb_candidates", side_effect=AssertionError("must not probe the installed SDK")
        ), patch.object(adb_tools, "run_adb", return_value=self.version), redirect_stdout(
            io.StringIO()
        ) as out, redirect_stderr(io.StringIO()):
            start.main()
            self.assertEqual(json.loads(out.getvalue())["adb"], "ready")
            installed = start.ensure_adb(self.cache)
            self.assertEqual(adb_tools.find_adb(self.cache, "Windows"), installed)
            self.assertEqual(installed.read_bytes(), b"cli")
            self.assertEqual(len(self.requests), 2)

    def test_wrong_digest_prevents_unpack_or_execution_and_never_requests_google(self):
        self.fixture()
        for attr in ("archive", "sbom"):
            original = getattr(self, attr)
            setattr(self, attr, original + b"bad")
            with self.subTest(asset=attr), patch.object(start, "find_adb", return_value=None), patch.object(
                adb_tools, "run_adb", side_effect=AssertionError("execute")
            ), patch.object(start, "confirm_platform_tools", side_effect=AssertionError("Google")), (
                redirect_stderr(io.StringIO())
            ):
                with self.assertRaisesRegex(CheckupError, "SHA-256"):
                    start.ensure_adb(self.cache)
                self.assertEqual(list(self.cache.iterdir()), [])
            setattr(self, attr, original)
        self.assertTrue(all("github.com/meator/" in url for url in self.requests))

    def test_even_pinned_archive_must_contain_each_required_file_once_with_expected_bytes(self):
        module = self.fixture()
        for rows in ([("adb", b"cli")], [*self.payload.items(), ("adb", b"cli")],
                     [*self.payload.items(), ("AdbWinApi.dll", None)],
                     list(dict(self.payload, adb=None).items()), list(dict(self.payload, adb=b"wrong").items())):
            self.archive = bundle(rows)
            current = module.ARCHIVES["windows-x86_64"][1]
            with self.subTest(rows=rows), patch.dict(module.ARCHIVES, {"windows-x86_64": (sha(self.archive), current)}), (
                patch.object(adb_tools, "run_adb", side_effect=AssertionError("execute"))
            ), redirect_stderr(io.StringIO()):
                with self.assertRaises(CheckupError):
                    module.install(self.cache, "Windows")
                self.assertEqual(list(self.cache.iterdir()), [])

    def test_corrupted_cache_and_unexpected_libraries_fail_before_version_or_fallback(self):
        module = self.fixture()
        with redirect_stderr(io.StringIO()), patch.object(adb_tools, "run_adb", return_value=self.version):
            binary = module.install(self.cache, "Windows")
        for name in ("adb.exe", "AdbWinUsbApi.dll", "SBOM.json", "other.dll"):
            item = binary.parent / name
            original = item.read_bytes() if item.exists() else None
            item.write_bytes(b"tampered")
            with self.subTest(name=name), patch.object(adb_tools, "run_adb", side_effect=AssertionError("execute")), (
                patch.object(adb_tools, "adb_candidates", side_effect=AssertionError("fallback"))
            ):
                with self.assertRaises(CheckupError):
                    start.ensure_adb(self.cache)
                with self.assertRaises(CheckupError):
                    module.install(self.cache, "Windows")
            if original is not None:
                item.write_bytes(original)
        self.assertEqual(len(self.requests), 2)

    def test_download_stops_on_incomplete_response_and_removes_partial_files(self):
        from androbolic import open_adb
        response = io.BytesIO()
        response.read = Mock(side_effect=http.client.IncompleteRead(b"partial"))
        with patch.object(urllib.request.OpenerDirector, "open", return_value=response), (
            patch.object(start.platform, "machine", return_value="AMD64")
        ), redirect_stderr(io.StringIO()), self.assertRaises(CheckupError):
            open_adb.install(self.cache, "Windows")
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_download_rejects_non_https_redirects_before_following(self):
        from androbolic import adb_download
        request = urllib.request.Request("https://example.org/first")
        handler = adb_download.HttpsRedirectHandler()
        for target in ("http://example.org/next", "ftp://example.org/next"):
            with self.subTest(target=target), self.assertRaises(CheckupError):
                handler.redirect_request(request, None, 302, "Found", {}, target)
        url = "https://example.org/next"
        self.assertEqual(handler.redirect_request(request, None, 302, "Found", {}, url).full_url, url)

    def test_download_stops_at_sbom_size_limit(self):
        from androbolic import open_adb
        url = "https://example.org/sbom.json"
        response = io.BytesIO(b"x" * (512 * 1024 + 1))
        with patch.object(urllib.request.OpenerDirector, "open", return_value=response), self.assertRaises(CheckupError):
            open_adb.download(url, self.cache / "SBOM.json")

    def test_offline_or_broken_executable_leaves_old_cache_and_no_partial_install(self):
        module = self.fixture()
        old = self.cache / "platform-tools"
        old.mkdir()
        (old / "adb.exe").write_bytes(b"old")
        with redirect_stderr(io.StringIO()), patch.object(adb_tools, "run_adb", return_value="unknown"):
            with self.assertRaises(CheckupError):
                module.install(self.cache, "Windows")
            with patch.object(module, "download", side_effect=OSError("offline")):
                with self.assertRaises(CheckupError):
                    module.install(self.cache, "Windows")
        self.assertEqual(list(self.cache.iterdir()), [old])
        self.assertEqual((old / "adb.exe").read_bytes(), b"old")
