"""Private, pinned installation of the independent android-tools-static host tools."""

import hashlib
from pathlib import Path
import platform
import shutil
import sys
import tarfile
import tempfile

from .adb_download import download_https
from .adb_tools import CheckupError, adb_supported


VERSION = "36.0.1"
RELEASE = f"https://github.com/meator/android-tools-static/releases/download/{VERSION}"
# SHA-256 of each upstream standardlayout archive and every installed executable.
# Pin updates require a new dependency review. Never trust a digest fetched at install time.
ARCHIVES = {
    "linux-aarch64": (
        "f9cebbcbc36c9ad8ab246dc7f0c67d537c571d6c55945a6bb193818e6ab068a2",
        {
            "adb": "e17eda84386f0f266626715f902d5fd06534afb21a1be418e2785469aed4494e",
        },
    ),
    "linux-armv6l": (
        "23159ccf7c43d6496d7793c8b56a281518a09bb97c699bd2496beea4077eb20b",
        {
            "adb": "658ba34aec36498de7f79528867d17676b9ee57c51d37c24ea6c5bc475547544",
        },
    ),
    "linux-armv7l": (
        "17e32ef028b5ced917df747d34998d842d8633ea635009320e4f86489f4c3d10",
        {
            "adb": "881deba616bbfceb40982d767c93dc6c3beab45ed802fca1c9480027e3b89f57",
        },
    ),
    "linux-i686": (
        "d7b15bb19ba4dec8c2fc7e38d3e716ae591746cf3abff8d3e16770c13fcf8e26",
        {
            "adb": "52073e2c833f5ec6763ea5c17ccab4bb19f8a0a2cc5d389d2960bfb6e0f42438",
        },
    ),
    "linux-ppc64le": (
        "2eaf15f46db4e3c3449c317bed688f4e5f97a8ff473e7a7b50e2b7b774ff346a",
        {
            "adb": "bbf1e4abae54c5e14fbdc05754f9736af7c22eec388567908a49f4643b8a8c3d",
        },
    ),
    "linux-riscv64": (
        "8102f9699c4e414951c6e8c9a41b108b71ca26be351356d7444cdb4cd7eb61fc",
        {
            "adb": "147546c632bcb70664583ad111c00c479a7c8e99f35f153819231794ecc9cbd1",
        },
    ),
    "linux-x86_64": (
        "a49e62b843b4520ad0e10cff3ef0e211b23ecaa27fdcff56f2faafef1e04c317",
        {
            "adb": "1272aa84aadbab0acd1318050ebfb16d3f4a2d28ca36bed530e95a261e52fe4f",
        },
    ),
    "macos-universal2": (
        "e09c1a653d894b736a16a6ce19667a5c51b2f4c5ed184b518101f981afa1d56f",
        {
            "adb": "05da6c795abd59f5a544e6a4233daa0eb2d28b71322b1d6ab57e16178d340c95",
        },
    ),
    "windows-i686": (
        "4713cad39286d50b5381f0100b6fc8bfa200fbcccb2d4325da3d1be9c684bd95",
        {
            "AdbWinApi.dll": "25ce93c9ef2f4e79dda9c4039eac5467de38c5be98d833e40e45164ea51afa18",
            "AdbWinUsbApi.dll": "466b7edd8cf5f53f53fc38f89fe3923efd0ce4e4b3c4aca955147a7fb7ad036e",
            "adb": "c289cb43ded4791ce12f6931cb9b63482203bdc339220ce38ea12dec2512e2b4",
        },
    ),
    "windows-x86_64": (
        "2adaf21469000fc86bb1f955d92505b238e7a5a0f3a29f9e37a7b68507e02056",
        {
            "AdbWinApi.dll": "fd16a11a27ffc2961337b5730e5b45c0fdb9e31b62f937e4a6290d4ef2bdb99d",
            "AdbWinUsbApi.dll": "df555c8bf6208029d61de89623220d924e70e777ddd392dc5e5c97f6df10e9a3",
            "adb": "e4f94201ee68abe9ef6cba50643595e14908fcf2e7c1a58090f4d7966e282b8b",
        },
    ),
}

SBOMS = {
    "linux-aarch64": "89679783079e9254c41d18494cd832007b8a9acb45412e96ca204b3ee9266b7e",
    "linux-armv6l": "424d8ff4bc287526e839e00dd9bee1072a73054c66b8ee93a5d7fdc405f091f6",
    "linux-armv7l": "93f51aa6c0cdc7002cddd1d430a618aacb8a8c39fd9a0ecdefcbb937b11c0ee3",
    "linux-i686": "10097d544c4240db71bdeb6056aec952641b20c0250a077d0aa8d344f03ff3a8",
    "linux-ppc64le": "52c8da54f22c93545985760d4145d6d3c320c679bd365fa380a6e445727a06bd",
    "linux-riscv64": "8a980fe2ba22be3aeea2909c0fab006b488771fe0717bde37da96168e394ef79",
    "linux-x86_64": "7a0b7463e607189a5a72117a2e50817a89df7e6ff0089c1d6866627125560528",
    "macos-aarch64": "996e3f4761243fc23ba2bfac7d82990519383a1ce05a3f6082f897350096fe1c",
    "macos-x86_64": "ea15852da315dfad175147c5955cb2461faf5dbb538cd6e181a937a7dc85dd5d",
    "windows-i686": "a04e07adfd17bc7ac1f21a00bd206e72649ab397590f44bbd049568cbe276ecb",
    "windows-x86_64": "27d96e16aceb0a4e248d0e6ab09232eca597e9f603b0dd6480bb4d6db61962d6",
}


def target(system):
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86": "i686", "arm64": "aarch64"}.get(machine, machine)
    os_name = {"Windows": "windows", "Darwin": "macos", "Linux": "linux"}.get(system)
    key = f"{os_name}-{arch}"
    return key if key in SBOMS else None


def archive_key(host):
    return "macos-universal2" if host.startswith("macos-") else host


def download(url, destination):
    # The reviewed packages are under 26 MiB. Bound both the response and local storage.
    limit = 512 * 1024 if url.endswith(".json") else 32 * 1024 * 1024
    download_https(url, destination, limit=limit, timeout=60)


def verify(path, expected):
    digest = hashlib.sha256()
    if path.is_symlink() or not path.is_file():
        raise CheckupError("Missing or linked open ADB file.")
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected:
        raise CheckupError("Open ADB SHA-256 mismatch. No fallback or automatic replacement.")


def local_name(host, member):
    return "adb.exe" if host.startswith("windows-") and member == "adb" else member


def checked_binary(folder, host):
    _, members = ARCHIVES[archive_key(host)]
    expected = {local_name(host, name): digest for name, digest in members.items()}
    expected["SBOM.json"] = SBOMS[host]
    if (folder.is_symlink() or not folder.is_dir()
            or {p.name for p in folder.iterdir()} != set(expected) | {"LICENSE.txt"}):
        raise CheckupError("Unexpected open ADB cache contents. Inspect the cache before retrying.")
    for name, digest in expected.items():
        verify(folder / name, digest)
    license_file = folder / "LICENSE.txt"
    if license_file.is_symlink() or not license_file.is_file() or license_file.read_bytes() != license_text():
        raise CheckupError("Unexpected open ADB license file.")
    binary = folder / local_name(host, "adb")
    if not adb_supported(binary):
        raise CheckupError("The verified open ADB cannot run here. Check host compatibility.")
    return binary


def license_text():
    # Upstream's top-level Apache-2.0 text matches the project's LICENSE.
    return (Path(__file__).resolve().parents[1] / "LICENSE").read_text(encoding="utf-8").encode("utf-8")


def cached(cache, system):
    host = target(system)
    if host is None:
        return None
    folder = cache / f"open-adb-{VERSION}-{host}"
    if not folder.exists() and not folder.is_symlink():
        return None
    return checked_binary(folder, host)


def unpack(archive, directory, host):
    digest, members = ARCHIVES[archive_key(host)]
    verify(archive, digest)
    allowed = {"android-tools-static/" + name: local_name(host, name) for name in members}
    seen = set()
    with tarfile.open(archive, "r:gz") as package:
        for item in package:
            if item.name not in allowed:
                continue
            if item.name in seen or not item.isreg() or not 0 < item.size <= 48 * 1024 * 1024:
                raise CheckupError("Invalid file in the open ADB archive.")
            seen.add(item.name)
            with package.extractfile(item) as source, (directory / allowed[item.name]).open("xb") as dest:
                shutil.copyfileobj(source, dest)
    if seen != set(allowed):
        raise CheckupError("Missing required files in the open ADB archive.")


def install(cache, system):
    host = target(system)
    if host is None:
        raise CheckupError("No reviewed open ADB build for this host. Install compatible ADB on PATH.")
    binary = cached(cache, system)
    if binary:
        return binary
    key = archive_key(host).replace("-", "-standardlayout-", 1)
    final = cache / f"open-adb-{VERSION}-{host}"
    print(f"Downloading android-tools-static {VERSION} for {host} from {RELEASE} (SHA-256 pinned).",
          file=sys.stderr, flush=True)
    try:
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as temporary:
            archive = Path(temporary) / "bundle.tar.gz"
            staged = Path(temporary) / "selected"
            staged.mkdir()
            download(f"{RELEASE}/android-tools-static-{key}.tar.gz", archive)
            unpack(archive, staged, host)
            download(f"{RELEASE}/android-tools-static-{VERSION}-{host}-SBOM.json", staged / "SBOM.json")
            (staged / "LICENSE.txt").write_bytes(license_text())
            (staged / local_name(host, "adb")).chmod(0o755)
            binary = checked_binary(staged, host)
            try:
                staged.rename(final)
            except OSError:
                # A concurrent installer may have finished first. Validate its files independently.
                if not final.exists():
                    raise
                return checked_binary(final, host)
            return final / binary.name
    except (OSError, EOFError, tarfile.TarError, ValueError) as error:
        raise CheckupError("Cannot install open ADB. Check GitHub access or preinstall ADB on PATH.") from error
