"""Opt-in lab for an existing Debian test host. Does not install, provision or download tools."""

import argparse
from contextlib import contextmanager
import hashlib
import os
import re
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from .avd import PrivateAVD, lab_directory
from .protocol import APPS, PROFILES, profile
from .rehearsal import Rehearsal, require


SOURCE = Path(__file__).resolve().parents[2]


def build(root, source, name, jar, tools):
    target = root / name
    classes = target / "classes"
    dex = target / "dex"
    classes.mkdir(parents=True)
    dex.mkdir()
    private = root / "private"
    private.mkdir(exist_ok=True)
    java = Path(os.environ["JAVA_HOME"]).resolve(strict=True)
    sdk = Path(os.environ["ANDROID_SDK_ROOT"]).resolve(strict=True)
    require((java / "bin/javac").is_file(), "Missing compiler in the selected JDK.")
    env = dict(JAVA_HOME=str(java), ANDROID_SDK_ROOT=str(sdk), ANDROID_HOME=str(sdk),
               PATH=os.pathsep.join(map(str, (java / "bin", tools, "/usr/bin", "/bin"))),
               HOME=str(private), ANDROID_USER_HOME=str(private / ".android"), LC_ALL="C.UTF-8",
               TMPDIR=str(private), XDG_CACHE_HOME=str(private / "cache"),
               JAVA_TOOL_OPTIONS=f"-XX:ActiveProcessorCount=2 -Xmx224m -Duser.home={private} -Djava.io.tmpdir={private}")

    def run(*args, cwd=target, quiet=False):
        subprocess.run(args, cwd=cwd, stdin=subprocess.DEVNULL, env=env, check=True, timeout=180,
                       stderr=subprocess.DEVNULL if quiet else None)

    run(java / "bin/javac", "-J-Xmx128m", "--release", "8", "-parameters", "-g", "-Xlint:-options",
        "-cp", jar, "-d", classes, *source.glob("*.java"))
    if name == "load":
        # Run the real counter logic without an Android runtime and keep the check outside the APK.
        checks = target / "host-tests"
        checks.mkdir()
        run(java / "bin/javac", "--release", "8", "-Xlint:-options", "-cp", os.pathsep.join(map(str, (classes, jar))),
            "-d", checks, SOURCE / "tests/ReaderPulseCheck.java")
        run(java / "bin/java", "-cp", os.pathsep.join(map(str, (checks, classes))),
            "org.androbolic.acceptance.ReaderPulseCheck")
    run(tools / "d8", "--min-api", "25", "--thread-count", "2", "--lib", jar, "--output", dex,
        *sorted(classes.glob("org/androbolic/*/*.class")))
    run(tools / "aapt", "package", "-f", "-M", source / "AndroidManifest.xml", "-I", jar, "-F", "unsigned.apk")
    run(tools / "aapt", "add", "../unsigned.apk", "classes.dex", cwd=dex)
    run(tools / "zipalign", "-f", "4", "unsigned.apk", "aligned.apk")
    run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
        "-subj", "/CN=Disposable acceptance/", "-keyout", "key.pem", "-out", "cert.pem", quiet=True)
    run("openssl", "pkcs8", "-topk8", "-nocrypt", "-in", "key.pem", "-outform", "DER", "-out", "key.pk8")
    run(tools / "apksigner", "sign", "--key", "key.pk8", "--cert", "cert.pem", "--out", "fixture.apk", "aligned.apk")
    run(tools / "apksigner", "verify", "fixture.apk")
    print("Verified", name, "fixture.")


def build_tools():
    sdk = Path(os.environ["ANDROID_SDK_ROOT"]).resolve(strict=True)
    jar = Path(os.environ.get("JAR", sdk / "platforms/android-34/android.jar")).resolve(strict=True)
    tools = Path(os.environ.get("BT", sdk / "build-tools/34.0.0")).resolve(strict=True)
    return jar, tools


@contextmanager
def prepared_fixtures():
    """Build once before requesting the quiet interval. Only the two signed APKs survive setup."""
    parent = lab_directory()
    jar, tools = build_tools()
    with tempfile.TemporaryDirectory(prefix="and12-fixtures-", dir=parent) as dest:
        bundle = Path(dest)
        require(bundle.resolve() == bundle and bundle.parent == parent, "Unexpected fixture directory.")
        stamps = {"ANDROBOLIC_FIXTURES": bundle.name}
        with tempfile.TemporaryDirectory(prefix="and12-build-", dir=parent) as tmp:
            root = Path(tmp)
            require(root.resolve() == root and root.parent == parent, "Unexpected build directory.")
            for name, source in (("load", SOURCE / ".github/pressure"), ("turn", SOURCE / "tools/retention/turn")):
                build(root, source, name, jar, tools)
                apk = root / name / "fixture.apk"
                require(apk.resolve() == apk and apk.is_file(), "Unexpected build output.")
                data = apk.read_bytes()
                stamps["ANDROBOLIC_SHA_" + name.upper()] = hashlib.sha256(data).hexdigest()
                with (bundle / (name + ".apk")).open("xb") as file:
                    file.write(data)
        yield stamps


def stage_fixtures(root, stamps):
    parent = lab_directory()
    folder = stamps.get("ANDROBOLIC_FIXTURES", "")
    require(re.fullmatch(r"and12-fixtures-[a-zA-Z0-9_-]+", folder), "Invalid fixture directory.")
    bundle = parent / folder
    require(bundle.resolve() == bundle and bundle.is_dir() and bundle.stat().st_uid == parent.stat().st_uid,
            "Foreign fixture directory.")
    for name in ("load", "turn"):
        apk = bundle / (name + ".apk")
        require(apk.resolve() == apk and apk.is_file() and apk.stat().st_uid == parent.stat().st_uid,
                "Unexpected fixture file.")
        data = apk.read_bytes()
        require(hashlib.sha256(data).hexdigest() == stamps.get("ANDROBOLIC_SHA_" + name.upper()),
                "Signed fixture changed after preparation.")
        (root / name).mkdir()
        with (root / name / "fixture.apk").open("xb") as file:
            file.write(data)
        print("Verified", name, "fixture.")


def wait_helpers(root):
    # The emulator can spawn a delayed, detached netsimd. Keep its temporary home
    # until all such processes have stopped. Never signal unrelated processes.
    for attempt in range(90):
        time.sleep(1)
        if attempt < 10:
            continue
        for status in Path("/proc").glob("[0-9]*/comm"):
            try:
                if status.stat().st_uid != os.getuid() or status.parent.name == str(os.getpid()):
                    continue
                if status.read_text().strip() not in ("netsimd", "adb", "crashpad_handle", "qemu-system-x86", "emulator"):
                    continue
                environment = (status.parent / "environ").read_bytes().split(b"\0")
                if ("HOST_AVD_ROOT=" + str(root)).encode() in environment:
                    break
            except OSError:
                continue
        else:
            return
    raise RuntimeError("An isolated helper failed to terminate.")


def cancel(*_):
    raise KeyboardInterrupt


def dispose(temporary, root, ident):
    wait_helpers(root)
    now = root.lstat()
    require(Path(temporary.name) == root and root.resolve() == root and now.st_uid == ident.st_uid
            and os.path.samestat(ident, now), "Workspace identity changed.")
    temporary.cleanup()
    require(not root.exists() and not root.is_symlink(), "The workspace was not removed.")
    print("Verified automatic cleanup.")


@contextmanager
def workspace():
    require(sys.platform == "linux" and Path("/etc/debian_version").is_file() and os.geteuid() != 0
            and "microsoft" not in os.uname().release.lower() and not os.getenv("CI") and not os.getenv("GITHUB_ACTIONS")
            and os.access("/dev/kvm", os.R_OK | os.W_OK) and shutil.rmtree.avoids_symlink_attacks,
            "Only the dedicated Debian KVM test host is supported.")
    parent = lab_directory()
    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, cancel)
    require(sys.version_info >= (3, 12), "Use Python 3.12 or later for the Debian lab.")
    temporary = tempfile.TemporaryDirectory(dir=parent, prefix="and12-", delete=False)
    with temporary as tmp:
        root = Path(tmp)
        ident = root.lstat()
        require(root.resolve() == root and root.parent == parent and ident.st_uid == os.getuid()
                and not (ident.st_mode & 0o077), "Expected a new private workspace.")
        initial = Path.cwd()
        try:
            (root / "src").mkdir()
            os.chdir(root / "src")
            for key, subdir in {"XDG_CACHE_HOME": "cache", "XDG_STATE_HOME": "state", "XDG_CONFIG_HOME": "cfg",
                                "TMPDIR": "tmp", "XDG_RUNTIME_DIR": "run", "ANDROID_USER_HOME": "private/.android",
                                "ANDROID_AVD_HOME": "private/.android/avd"}.items():
                (root / subdir).mkdir(parents=True, exist_ok=True)
                os.environ[key] = str(root / subdir)
            os.environ.update(HOST_AVD_ROOT=tmp, ANDROID_ADB_LOG_PATH=str(root / "adb-client.log"),
                              ANDROID_EMULATOR_HOME=os.environ["ANDROID_USER_HOME"])
            yield root
        finally:
            for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
                signal.signal(sig, signal.SIG_IGN)
            os.chdir(initial)
            dispose(temporary, root, ident)


def execute(guest, app, workload):
    try:
        guest.boot()
        guest.settle()
        print("Stock target", app, "guest profile", guest.ram, "buffers in MiB", *workload[:2])
        return Rehearsal(guest, *workload, app=app).run()
    finally:
        guest.close()


def result_code(report):
    """The laboratory claim requires both fewer exits and pressure on every reference return."""
    return 0 if report["goal_met"] and report["all_reference_returns_under_pressure"] else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ram", choices=tuple(PROFILES), type=int, required=True, help="disposable guest MiB")
    parser.add_argument("--app", choices=tuple(APPS), default="files")
    parser.add_argument("--peak-mib", type=int, help="1280 MiB guest: 308 (default) or 326. 1536 MiB guest: 436.")
    args = parser.parse_args()
    try:
        workload = profile(args.ram, args.peak_mib)
    except RuntimeError as error:
        parser.error(str(error))
    sdk = Path(os.environ["ANDROID_SDK_ROOT"]).resolve(strict=True)
    java = Path(os.environ["JAVA_HOME"]).resolve(strict=True)
    jar, tools = build_tools()
    stamps = {key: value for key, value in os.environ.items() if key.startswith("ANDROBOLIC_")}
    emulator = sdk / "emulator/emulator"
    require(all(p.is_file() for p in (emulator, sdk / "platform-tools/adb", jar, java / "bin/javac",
                                      sdk / "system-images/android-34/default/x86_64/system.img")),
            "Missing a required installed component.")
    # Run as a separate process. Ignore credentials, accounts, SDK update helpers and external debug settings.
    for key in list(os.environ):
        if key not in {"HOME", "USER", "LOGNAME", "LANG", "CI", "GITHUB_ACTIONS", "AVDDLL", "LAB_RUN", "LAB_ID"}:
            del os.environ[key]
    os.environ.update(ANDROID_HOME=str(sdk), ANDROID_SDK_ROOT=str(sdk), JAVA_HOME=str(java),
                      AVDEMU=str(emulator), PATH=f"{sdk}/platform-tools:{tools}:{java}/bin:/usr/bin:/bin")
    os.umask(0o077)
    with workspace() as root:
        guest = PrivateAVD(root, args.ram)
        stage_fixtures(root, stamps)
        report = execute(guest, args.app, workload)
    return result_code(report)


if __name__ == "__main__":
    sys.exit(main())
