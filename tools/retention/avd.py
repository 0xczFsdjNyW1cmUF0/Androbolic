"""Local Android 14 rehearsal. Only a new, private KVM guest on a Debian test host."""

from contextlib import suppress
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time

from . import protocol


def lab_directory():
    identifier = os.environ.get("LAB_ID", "")
    protocol.endpoints(identifier)
    parent = Path(os.environ.get("LAB_RUN", ""))
    if (not parent.is_absolute() or parent.resolve() != parent or parent.parent != Path.home() / ".labtest"
            or not parent.name.startswith("run-" + identifier + "-") or not parent.is_dir()
            or parent.stat().st_uid != os.getuid() or parent.stat().st_mode & 0o077):
        raise RuntimeError("A private labtest run directory is required.")
    return parent


def headroom():
    meminfo = Path("/proc/meminfo").read_text()
    return int(re.search(r"^MemAvailable:\s+([0-9]+)", meminfo, re.M)[1]) // 1024


def _free(port, *, after_stop=False):
    with socket.socket() as sock:
        try:
            if after_stop:
                # A session in TIME_WAIT can outlive our server. Never connect to a new listener.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def _cancel(*_):
    raise KeyboardInterrupt


class PrivateAVD:
    def __init__(self, root, ram_mib):
        # Never use an existing AVD, household ADB server, USB transport or an SDK installer.
        if (sys.platform != "linux" or not Path("/etc/debian_version").is_file() or os.geteuid() == 0
                or "microsoft" in os.uname().release.lower() or os.getenv("CI") or os.getenv("GITHUB_ACTIONS")
                or not os.access("/dev/kvm", os.R_OK | os.W_OK) or ram_mib not in (1280, 1536)):
            raise RuntimeError("Run only on the dedicated Debian KVM test host.")
        if (root.parent != lab_directory() or not root.name.startswith("and12-") or root.resolve() != root
                or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077
                or Path.cwd() != root / "src" or Path(os.environ["ANDROID_AVD_HOME"]) != root / "private/.android/avd"):
            raise RuntimeError("A fresh private work directory is required.")
        self.root = root
        self.ram = ram_mib
        identifier = os.environ["LAB_ID"]
        self.name = "and12-" + identifier[:10]
        self.workers = []
        self.port, self.adb_port = protocol.endpoints(identifier)
        self.serial = f"emulator-{self.port}"
        self.ports = (self.port, self.port + 1, self.adb_port)
        self.transport = None

    def _create(self):
        avds = Path(os.environ["ANDROID_AVD_HOME"])
        if avds.resolve() != avds or any(avds.iterdir()):
            raise RuntimeError("Refusing to reuse a virtual device.")
        path = avds / (self.name + ".avd")
        path.mkdir()
        (avds / (self.name + ".ini")).write_text(f"avd.ini.encoding=UTF-8\npath={path}\ntarget=android-34\n")
        (path / "config.ini").write_text(f"""AvdId={self.name}
avd.ini.displayname={self.name}
avd.ini.encoding=UTF-8
abi.type=x86_64
disk.dataPartition.size=2048M
hw.cpu.arch=x86_64
hw.cpu.ncore=3
hw.ramSize=1536
hw.lcd.width=432
hw.lcd.height=768
hw.lcd.density=160
hw.audioInput=no
hw.audioOutput=no
hw.camera.back=none
hw.camera.front=none
hw.keyboard=yes
hw.gps=no
hw.sdCard=no
hw.gpu.enabled=no
hw.gpu.mode=off
fastboot.forceColdBoot=yes
image.sysdir.1=system-images/android-34/default/x86_64/
tag.id=default
tag.display=Default
target=android-34
vm.heapSize=180
""")

    def _start(self, label, cmd, **env):
        # The emulator and its ADB processes share a disposable profile for keys and Qt state.
        # Neither the caller's environment nor cleanup uses that profile as a home directory.
        private = dict(os.environ, HOME=str(self.root / "private"), **env)
        with (self.root / (label + ".log")).open("xb") as log:
            process = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                       start_new_session=True, env=private)
        self.workers.append(process)
        return process

    def run(self, *args, timeout=30):
        if self.server.poll() is not None:
            raise RuntimeError("The private ADB server stopped.")
        # Only read-only discovery may use a serial. Never reselect a guest on reconnect.
        if args in (("devices", "-l"), ("emu", "avd", "name")):
            target = ("-s", self.serial)
        elif self.transport is not None:
            target = ("-t", self.transport)
        elif args in (("get-state",), ("shell", "getprop", "sys.boot_completed"),
                      ("shell", "getprop", "ro.kernel.qemu"), ("shell", "getprop", "ro.build.version.sdk"),
                      ("shell", "am", "get-current-user")):
            target = ("-s", self.serial)
        else:
            raise RuntimeError("The private guest has not been verified.")
        return subprocess.run(["adb", "-P", str(self.adb_port), *target, *args], timeout=timeout,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              encoding="utf-8", errors="replace", env=dict(os.environ, HOME=str(self.root / "private")))

    def shell(self, *args, timeout=30):
        result = self.run("shell", *args, timeout=timeout)
        if result.returncode:
            raise RuntimeError("Emulator shell command failed.", args[0])
        return result.stdout.strip()

    def guard(self):
        if self.emulator.poll() is not None or headroom() < 345:
            raise RuntimeError("Guest stopped or host is short of RAM.")
        console = self.run("emu", "avd", "name")
        if console.returncode or console.stdout.strip().splitlines() != [self.name, "OK"]:
            raise RuntimeError("The ADB client could not confirm the new console name.", console.returncode)
        selected = protocol.authorize(self.name, self.shell("getprop", "ro.kernel.qemu"),
                                      self.shell("getprop", "ro.build.version.sdk"),
                                      self.shell("am", "get-current-user"),
                                      console.stdout.strip(),
                                      self.run("devices", "-l").stdout, serial=self.serial)
        if self.transport is not None and self.transport != selected:
            raise RuntimeError("The emulator reconnected on another transport.")
        self.transport = selected

    def boot(self):
        if not all(map(_free, self.ports)) or headroom() < 1910:
            raise RuntimeError("Need three free loopback ports and host RAM for one guest.")
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            signal.signal(sig, _cancel)
        self._create()
        os.environ.update(ADB_SERVER_SOCKET=f"tcp:127.0.0.1:{self.adb_port}", ANDROID_ADB_SERVER_PORT=str(self.adb_port),
                          ANDROID_SERIAL=self.serial, ADB_MDNS_AUTO_CONNECT="0",
                          ADB_LOCAL_TRANSPORT_MAX_PORT=str(self.port+1), ANDROID_EMULATOR_USE_SYSTEM_LIBS="1",
                          ANDROID_EMULATOR_WAIT_TIME_BEFORE_KILL="5")
        self.server = self._start("adb", ["adb", "-P", str(self.adb_port), "--one-device", self.serial,
                                          "server", "nodaemon"])
        for _ in range(60):
            if self.server.poll() is not None:
                raise RuntimeError("Private ADB failed to start.")
            if not _free(self.adb_port):
                break
            time.sleep(.2)
        else:
            raise RuntimeError("ADB startup timed out.")
        if self.run("devices", "-l").stdout.strip() != "List of devices attached":
            raise RuntimeError("Unexpected device on the private server.")
        # Some emulator builds raise the frontend RAM minimum to 2560 MiB.
        # Verify the effective guest memory instead of trusting the command line.
        args = [os.environ["AVDEMU"], "-avd", self.name, "-port", str(self.port), "-accel", "on",
                "-cores", "3", "-memory", "1536", "-gpu", "off", "-feature", "-Vulkan",
                "-no-window", "-no-snapshot", "-no-audio", "-no-boot-anim", "-no-metrics",
                "-qemu", "-m", str(self.ram)]
        lib = os.environ.get("AVDDLL")
        self.emulator = self._start("avd", args, **({"LD_LIBRARY_PATH": lib} if lib else {}))
        then = time.monotonic()
        progress = 0
        while time.monotonic() - then < 900:
            if self.emulator.poll() is not None or self.server.poll() is not None or headroom() < 345:
                raise RuntimeError("Boot failed or host memory low.")
            try:
                if (self.run("get-state", timeout=6).stdout.strip() == "device"
                        and self.shell("getprop", "sys.boot_completed", timeout=10) == "1"):
                    break
            except (RuntimeError, subprocess.TimeoutExpired):
                pass
            if time.monotonic() >= progress:
                print("Booting Android 14", round(time.monotonic()-then), "s", flush=True)
                progress = time.monotonic() + 90
            time.sleep(4)
        else:
            raise RuntimeError("Guest boot timed out.")
        self.guard()
        total = int(re.search(r"^MemTotal:\s+([0-9]+)", self.shell("cat", "/proc/meminfo"), re.M)[1])
        if not self.ram - 120 < total / 1024 <= self.ram:
            raise RuntimeError("Unexpected RAM configuration.")
        self.total_kib = total
        print("Isolated API 34 guest verified. RAM in KiB", total, flush=True)

    def settle(self):
        def current():
            dump = self.shell("dumpsys", "window", "displays")
            windows = re.findall(r"^[ \t]*mCurrentFocus\b([^\r\n]*)", dump, re.M)
            return windows[0] if len(windows) == 1 else None

        time.sleep(75)
        previous = None
        deadline = time.monotonic() + 240
        i = 0
        while time.monotonic() < deadline:
            i += 1
            self.guard()
            window = current()
            if window and window.startswith("=Window{") and "Not Responding" not in window:
                if previous == window:
                    return
                previous = window
                time.sleep(8)
                continue
            previous = None
            if window and protocol.STARTUP_ANR.fullmatch(window):
                # The UI dump lives only inside the disposable guest.
                path = f"/data/local/tmp/{self.name}-boot-{i}.xml"
                dump = self.run("shell", "uiautomator", "dump", "--compressed", path, timeout=75)
                xml = self.run("shell", "cat", path)
                if not dump.returncode and not xml.returncode:
                    wait = protocol.boot_wait(window, xml.stdout)
                    if wait and current() == window:
                        self.shell("input", "tap", *map(str, wait))
                        print("Chose Wait during initial boot for", protocol.STARTUP_ANR.fullmatch(window)[1])
            else:
                item = re.search(r"Not Responding: (com\.android\.[a-z.]+|android\.process\.[a-z.]+)\}", window or "")
                print("Waiting for desktop", item[1] if item else "unresolved")
            time.sleep(15)
        raise RuntimeError("The Android desktop is not ready.")

    def close(self):
        if not self.workers:
            return
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            signal.signal(sig, signal.SIG_IGN)
        for process in reversed(self.workers):
            if process.poll() is None:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(15)
                except subprocess.TimeoutExpired:
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
                    process.wait(10)
        time.sleep(2)
        ports = self.ports if hasattr(self, "emulator") else (self.adb_port,)
        if any(not _free(port, after_stop=True) for port in ports):
            raise RuntimeError("A test port is still occupied.")
        print("Emulator and private server stopped. Listeners closed.", flush=True)
