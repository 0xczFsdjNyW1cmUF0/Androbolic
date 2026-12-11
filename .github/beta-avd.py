"""Live acceptance using the published checkout and an isolated runner AVD."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlparse

PACKAGE = "org.androbolic.acceptance"
SERIAL = "emulator-5554"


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


def main():
    public_link, mode, avd = sys.argv[1:]
    initial = Path.cwd()
    assert not list(initial.iterdir()), "start folder is not empty"
    url = urlparse(public_link)
    path = url.path.split("/")
    assert url.scheme == "https" and url.netloc == "github.com" and len(path) == 6
    assert path[3:] == ["blob", "main", "AGENTS.md"]
    repo = initial / path[2]
    clone_url = f"https://github.com/{path[1]}/{path[2]}.git"
    invoke("git", "clone", "--depth", "1", "--branch", "main", clone_url, str(repo))
    os.chdir(repo)
    revision = invoke("git", "rev-parse", "HEAD").stdout.strip()
    assert revision == os.environ["EXPECTED_MAIN_SHA"], "public main changed"
    assert invoke(sys.executable, "-B", "start.py", "--version").stdout.strip() == "Androbolic 0.1.0-beta.2"
    assert "start.py discover" in Path("AGENTS.md").read_text(encoding="utf-8")
    print("Clean public main link cloned:", revision)
    assert mode == "maintenance" and avd == "androbolic-maintenance-ci"
    assert invoke("adb", "-s", SERIAL, "emu", "avd", "name").stdout.splitlines()[0] == avd
    choice = choose()
    cli("inspect", choice)
    shortlist = cli("cleanup-plan", choice)
    assert PACKAGE in json.dumps(shortlist["apps_to_review"]), "fixture absent from shortlist"
    plan = cli("cleanup-plan", choice, PACKAGE)
    assert plan["action"] == "disable-user" and plan["plan_id"]
    assert not invoke("git", "status", "--porcelain").stdout.strip()
    print("PASS main startup: find the real Android 14 AVD, inspect it and prepare a cleanup plan.")


if __name__ == "__main__":
    main()
