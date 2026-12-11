"""Live acceptance using the published checkout and an isolated runner AVD."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import urlparse

PACKAGE = "org.androbolic.acceptance"
SERIAL = "emulator-5554"
FILENAME = "androbolic-acceptance.txt"
DOWNLOAD = "/storage/emulated/0/Download"


def invoke(*args, timeout=100, check=True):
    label = Path(args[0]).name
    try:
        return subprocess.run(
            args, text=True, stdin=subprocess.DEVNULL, capture_output=True,
            check=check, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{label} timed out after {timeout} seconds") from None
    except subprocess.CalledProcessError as error:
        raise RuntimeError(f"{label} exited with code {error.returncode}") from None


def shell(*args, check=True):
    return invoke("adb", "-s", SERIAL, "shell", "-n", *args, check=check)


def cli(*args):
    result = invoke(sys.executable, "-B", "start.py", *args, check=False)
    if result.returncode:
        # CLI's own error text is useful, but do not expose device/selection/receipt IDs.
        message = re.sub(r"emulator-\d+|\b[0-9a-f]{24,64}\b", "[redacted]", result.stderr.strip())
        raise RuntimeError(f"{args[0]} exited {result.returncode}: {message[:400]}")
    return json.loads(result.stdout)


def choose():
    listing = invoke("adb", "devices", "-l").stdout
    direct = [line.split() for line in listing.splitlines() if line.startswith("emulator-")]
    print("Direct ADB emulator states:", [(row[1], any(v.startswith("transport_id:") for v in row))
                                         for row in direct if len(row) >= 2])
    assert len(direct) == 1 and direct[0][:2] == [SERIAL, "device"]
    result = cli("discover", "--wait", "5")
    devices = result["devices"]
    print("Public discovery:", [(row["connection"], row["status"]) for row in devices],
          "notes:", result["notes"])
    matching = [row for row in devices if row["status"] == "ready" and row["connection"] == "emulator"]
    assert len(matching) == 1, "expected exactly one ready emulator from the public launcher"
    print("Public launcher listed one ready emulator; test harness selected it.")
    return matching[0]["id"]


CUT = """
import runpy
import subprocess
import sys
from androbolic.adb_tools import TransportError
from androbolic.android_quarantine import AndroidQuarantineBackend

command, *args = sys.argv[1:]
original = AndroidQuarantineBackend._call

def cut(self, *call):
    response = original(self, *call)
    if call[0] == command:
        expected = {"reserve-copy": "AQ1 RESERVED ", "fill-copy": "AQ1 STAMP ", "retire-copy": "AQ1 RETIRED"}
        assert response.startswith(expected[command])
        connection = subprocess.run(["adb", "-s", "emulator-5554", "reconnect"], capture_output=True, timeout=10)
        assert connection.returncode == 0
        print("INJECTED TRANSPORT LOSS:", command, file=sys.stderr, flush=True)
        raise TransportError("Injected loss of Android transport reply.")
    return response

AndroidQuarantineBackend._call = cut
sys.argv = ["start.py", *args]
runpy.run_path("start.py", run_name="__main__")
"""


def cut_cli(command, *args):
    result = invoke(sys.executable, "-B", "-c", CUT, command, *args, timeout=120, check=False)
    assert result.returncode == 0 and f"INJECTED TRANSPORT LOSS: {command}" in result.stderr, (
        f"Expected verified Android command and transport disconnect at {command}, exit {result.returncode}"
    )
    print("Disconnected ADB after native", command, "before the host processed its reply.")
    return json.loads(result.stdout)


def reconnect(avd):
    invoke("adb", "reconnect", "offline", timeout=15, check=False)
    invoke("adb", "-s", SERIAL, "wait-for-device", timeout=85)
    assert invoke("adb", "-s", SERIAL, "emu", "avd", "name").stdout.splitlines()[0] == avd
    return choose()


def absent(path):
    assert shell("test", "-e", path, check=False).returncode == 1


def digest(path):
    return shell("sha256sum", path).stdout.split()[0]


def interruptions(choice, avd, lab):
    quarantine = "/storage/emulated/0/.androbolic-quarantine"
    ndk = str(Path(os.environ["ANDROID_HOME"]) / "ndk/27.3.13750724")
    shell("mkdir", "-p", DOWNLOAD)
    for command in ("reserve-copy", "fill-copy", "retire-copy"):
        name = f"androbolic-interrupted-{command}.txt"
        fixture = lab / name
        fixture.write_bytes((name.encode() + b"\x00\xff\n") * 2048)
        expected = hashlib.sha256(fixture.read_bytes()).hexdigest()
        source = f"{DOWNLOAD}/{name}"
        backup = lab / (name + ".backup")
        invoke("adb", "-s", SERIAL, "push", str(fixture), source)
        copied = cli("storage-backup", choice, "--output", str(backup), "--", name)
        assert copied["sha256"] == expected
        plan = cli("quarantine-plan", choice, "--backup", str(backup), "--ndk", ndk, "--", name)
        apply_args = ("quarantine", choice, "--backup", str(backup), "--ndk", ndk,
                      "--confirm", plan["plan_id"], "--", name)
        if command != "retire-copy":
            result = cut_cli(command, *apply_args)
            receipt = result["receipt_id"]
            choice = reconnect(avd)
            assert result["status"] == "uncertain"
            assert digest(source) == expected
            if command == "fill-copy":
                assert digest(f"{quarantine}/{receipt}") == expected
                print("Observed both complete copies after the lost copy reply.")
            else:
                marker = shell("cat", f"{quarantine}/{receipt}").stdout.strip()
                assert marker == f"AQ1 reservation {receipt} 0"
                print("Observed the durable reservation after its reply was lost.")
                interrupted = cut_cli("fill-copy", "quarantine-rollback", choice, receipt)
                assert interrupted["status"] == "uncertain"
                choice = reconnect(avd)
                assert digest(source) == digest(f"{quarantine}/{receipt}") == expected
                print("Observed both complete copies after a second disconnect during recovery.")
        else:
            result = cli(*apply_args)
            assert result["status"] == "quarantined"
            receipt = result["receipt_id"]
            absent(source)
            assert digest(f"{quarantine}/{receipt}") == expected
            result = cut_cli(command, "quarantine-rollback", choice, receipt)
            assert result["status"] == "uncertain"
            choice = reconnect(avd)
            hold = f"{quarantine}/.retired-{receipt}-1/source"
            assert digest(source) == digest(hold) == expected
            absent(f"{quarantine}/{receipt}")
            print("Observed the verified file under .retired after the interrupted rollback.")
        assert cli("quarantine-status", choice)["receipt_id"] == receipt
        assert cli("quarantine-rollback", choice, receipt)["status"] == "restored"
        assert cli("quarantine-status", choice)["status"] == "idle"
        assert digest(source) == expected and hashlib.sha256(backup.read_bytes()).hexdigest() == expected
        absent(f"{quarantine}/{receipt}")
        for scope in (0, 1):
            absent(f"{quarantine}/.retired-{receipt}-{scope}")
        assert not shell("find /storage/emulated/0/.androbolic-quarantine -mindepth 1 -maxdepth 1 -name '.retired-*'").stdout.strip()
        print(f"PASS {command}: original SHA-256 restored, receipt closed, no quarantine or .retired files.")
    return choice


def main():
    public_link, mode, avd = sys.argv[1:]
    initial = Path.cwd()
    assert not list(initial.iterdir()) and mode == "maintenance"
    url = urlparse(public_link)
    path = url.path.split("/")
    assert url.scheme == "https" and url.netloc == "github.com" and len(path) == 6
    assert path[3] == "blob" and path[5] == "AGENTS.md" and re.fullmatch(r"[a-f0-9]{40}", path[4])
    repo = initial / path[2]
    clone_url = f"https://github.com/{path[1]}/{path[2]}.git"
    invoke("git", "clone", "--depth", "1", "--no-checkout", clone_url, str(repo))
    os.chdir(repo)
    revision = path[4]
    invoke("git", "fetch", "--depth", "1", "origin", revision)
    invoke("git", "checkout", "--detach", revision)
    assert invoke("git", "rev-parse", "HEAD").stdout.strip() == revision
    assert invoke("adb", "-s", SERIAL, "emu", "avd", "name").stdout.splitlines()[0] == avd
    print("Clean public candidate checked out:", revision)
    interruptions(choose(), avd, initial)
    assert not invoke("git", "status", "--porcelain").stdout.strip()


if __name__ == "__main__":
    main()
