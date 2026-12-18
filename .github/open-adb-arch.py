"""Run each remaining Linux client under QEMU user mode without starting a server."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from androbolic import open_adb

for arch, cpu in (("aarch64", "aarch64"), ("armv6l", "arm"), ("armv7l", "arm"),
                  ("i686", "i386"), ("ppc64le", "ppc64le"), ("riscv64", "riscv64")):
    with TemporaryDirectory() as scratch:
        host = "linux-" + arch
        folder = Path(scratch)
        archive = folder / "bundle.tar.gz"
        open_adb.download(f"{open_adb.RELEASE}/android-tools-static-linux-standardlayout-{arch}.tar.gz", archive)
        open_adb.unpack(archive, folder, host)
        binary = folder / "adb"
        open_adb.verify(binary, open_adb.ARCHIVES[host][1]["adb"])
        binary.chmod(0o755)
        result = subprocess.check_output(["qemu-" + cpu, binary, "version"], text=True, timeout=30)
        assert f"Version {open_adb.VERSION}-android-tools-static" in result, arch
        print("PASS open ADB version in QEMU user mode:", arch, flush=True)
