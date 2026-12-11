"""Live acceptance using the published checkout and an isolated runner AVD."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
from uuid import uuid4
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


def package_state():
    dump = shell("dumpsys", "package", PACKAGE).stdout
    match = re.search(r"^\s*User 0:.*\benabled=(\d+)\b", dump, re.M)
    assert match, "unable to capture the fixture package's enabled state"
    return int(match[1])


def is_disabled():
    found = shell("pm", "list", "packages", "--user", "0", "-d", PACKAGE).stdout.splitlines()
    return f"package:{PACKAGE}" in found


def home_component():
    value = shell("cmd", "package", "resolve-activity", "--brief", "--user", "0",
                  "-a", "android.intent.action.MAIN", "-c",
                  "android.intent.category.HOME").stdout.strip().splitlines()[-1]
    assert "/" in value, "HOME resolution unavailable"
    return value


def cleanup(choice):
    cli("inspect", choice)
    shortlist = cli("cleanup-plan", choice)
    assert PACKAGE in json.dumps(shortlist["apps_to_review"]), "fixture absent from shortlist"
    plan = cli("cleanup-plan", choice, PACKAGE)
    before, home = package_state(), home_component()
    assert before in (0, 1) and not is_disabled()
    assert plan["action"] == "disable-user"
    receipt = cli("cleanup", choice, PACKAGE, "--confirm", plan["plan_id"])
    assert receipt["status"] == "disabled", receipt.get("status")
    try:
        assert package_state() == 3 and is_disabled()
        assert home_component() == home
    finally:
        reverse = cli("rollback", choice, receipt["receipt"])
    assert reverse["status"] == "restored" and reverse["restored_state"] == plan["previous_state"]
    assert package_state() == before and not is_disabled() and home_component() == home
    print("PASS cleanup: third-party package disabled, exact enabled state restored, HOME unchanged.")


def group(choice, lab):
    def scale():
        return shell("settings", "get", "global", "window_animation_scale").stdout.strip()

    def await_scale(expected):
        for _ in range(12):
            text = shell("dumpsys", "window", "-a", "windows").stdout
            if re.search(rf"Animation settings: disabled=false window={re.escape(expected)}\b", text):
                return
            time.sleep(1)
        raise AssertionError(f"WindowManager did not observe {expected}")

    shell("settings", "put", "global", "window_animation_scale", "1.0")
    await_scale("1.0")
    before, previous = package_state(), scale()
    manifest = lab / "group.json"
    manifest.write_text(json.dumps([
        {"kind": "package", "package": PACKAGE},
        {"kind": "animation", "action": "window-animation"},
    ]))
    plan = cli("group-plan", choice, str(manifest))
    assert len(plan["actions"]) == 2
    result = cli("group-apply", choice, str(manifest), "--confirm", plan["plan_id"])
    assert result["status"] == "applied", result.get("status")
    try:
        assert package_state() == 3 and is_disabled() and float(scale()) == 0.5
        await_scale("0.5")
    finally:
        reverse = cli("group-rollback", choice, result["receipt"])
    assert reverse["status"] == "restored" and len(reverse["steps"]) == 2
    assert all(step["status"] == "restored" for step in reverse["steps"])
    assert package_state() == before and scale() == previous
    assert cli("group-status", choice)["status"] == "idle"
    await_scale("1.0")
    print("PASS group: two live writes applied and restored; package state and animation scale verified.")


def quarantine(choice, lab):
    file = lab / FILENAME
    file.write_bytes(b"Androbolic disposable quarantine fixture\n" * 2048)
    expected = hashlib.sha256(file.read_bytes()).hexdigest()
    backup = lab / "verified-backup"
    source = f"{DOWNLOAD}/{FILENAME}"
    ndk = str(Path(os.environ["ANDROID_HOME"]) / "ndk/27.3.13750724")
    shell("mkdir", "-p", DOWNLOAD)
    invoke("adb", "-s", SERIAL, "push", str(file), source)
    assert shell("sha256sum", source).stdout.split()[0] == expected
    helper_pattern = "find /data/local/tmp -maxdepth 1 -type f -name 'androbolic-quarantine-*'"
    assert not shell(helper_pattern).stdout.strip(), "fixture must start without a quarantine helper"
    copied = cli("storage-backup", choice, "--output", str(backup), "--", FILENAME)
    assert copied["status"] == "verified_copy" and copied["sha256"] == expected
    assert hashlib.sha256(backup.read_bytes()).hexdigest() == expected
    try:
        plan = cli("quarantine-plan", choice, "--backup", str(backup), "--ndk", ndk, "--", FILENAME)
    except RuntimeError:
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(Path.cwd()))
        from quarantine_provision import _INSTALL
        checks = iter(range(1, 50))
        script = _INSTALL.replace('printf "AQ1 PROVISION FAILED"', 'printf "AQ1 PROVISION FAILED check=%s" "$1"')
        script = re.sub(r"\|\| reject", lambda _match: f"|| reject {next(checks)}", script)
        ids = [shell("getprop", "ro.serialno").stdout.strip(),
               shell("settings", "--user", "0", "get", "secure", "android_id").stdout.strip(),
               shell("getprop", "ro.build.fingerprint").stdout.strip()]
        session = uuid4().hex
        sample = b"temporary installer diagnostic"
        checksum = hashlib.sha256(sample).hexdigest()
        try:
            for operation, extra in (("begin", []), ("append", [base64.b64encode(sample).decode()]), ("publish", [])):
                output = shell(shlex.join(["sh", "-c", script, "diagnostic", *ids, operation,
                                           session, checksum, *extra]), check=False)
                response = output.stdout.strip()
                print("Installer diagnostic:", operation, response if re.fullmatch(r"AQ1 PROVISION (OK|FAILED check=\d+)", response) else "unexpected",
                      "exit", output.returncode)
                if response != "AQ1 PROVISION OK":
                    break
        finally:
            shell(shlex.join(["sh", "-c", script, "diagnostic", *ids, "discard", session, checksum]), check=False)
        raise
    auto = shell(helper_pattern).stdout.splitlines()
    assert len(auto) == 1, "quarantine-plan must automatically publish exactly one helper"
    assert re.fullmatch(r"/data/local/tmp/androbolic-quarantine-[a-f0-9]{64}", auto[0])
    assert shell("sha256sum", auto[0]).stdout.split()[0] == auto[0].rsplit("-", 1)[1]
    moved = cli("quarantine", choice, "--backup", str(backup), "--ndk", ndk,
                "--confirm", plan["plan_id"], "--", FILENAME)
    assert moved["status"] == "quarantined" and moved["reclaimed_bytes"] == 0
    receipt = moved["receipt_id"]
    destination = f"/storage/emulated/0/.androbolic-quarantine/{receipt}"
    try:
        assert shell("test", "-e", source, check=False).returncode == 1
        assert shell("sha256sum", destination).stdout.split()[0] == expected
    finally:
        restored = cli("quarantine-rollback", choice, receipt)
    assert restored["status"] == "restored"
    assert shell("sha256sum", source).stdout.split()[0] == expected
    assert shell("test", "-e", destination, check=False).returncode == 1
    assert cli("quarantine-status", choice)["status"] == "idle"
    print("PASS quarantine: built-in backup, automatic verified helper, move and exact SHA-256 after rollback.")


def art(choice, avd):
    def entries(identifier):
        return cli("art-assess", identifier, PACKAGE)["art"]["entries"]

    before = entries(choice)
    plan = cli("art-plan", choice, avd, PACKAGE, "speed")
    receipt = plan["plan_id"]
    try:
        result = cli("art-apply", choice, avd, PACKAGE, "speed", "--confirm", receipt)
        assert result["status"] == "applied"
        after = entries(choice)
        assert after != before and {item["compiler_filter"] for item in after} == {"speed"}
    finally:
        active = cli("art-status", choice, avd)
        if active["status"] != "idle":
            assert active["receipt_id"] == receipt
            try:
                restored = cli("art-rollback", choice, avd, receipt, "--confirm", receipt)
            except RuntimeError:
                invoke("adb", "-s", SERIAL, "wait-for-device", timeout=30)
                assert invoke("adb", "-s", SERIAL, "emu", "avd", "name").stdout.splitlines()[0] == avd
                choice = choose()
                restored = cli("art-rollback", choice, avd, receipt, "--confirm", receipt)
            assert restored["status"] == "restored"
    assert entries(choice) == before and cli("art-status", choice, avd)["status"] == "idle"
    print("PASS ART: verified speed compilation and exact baseline compiler entries after snapshot restore.")


def main():
    public_link, mode, avd = sys.argv[1:]
    initial = Path.cwd()
    assert not list(initial.iterdir()), "start folder is not empty"
    url = urlparse(public_link)
    path = url.path.split("/")
    assert url.scheme == "https" and url.netloc == "github.com" and len(path) == 6
    assert path[3] == "blob" and path[5] == "AGENTS.md"
    revision = path[4]
    assert re.fullmatch(r"[a-f0-9]{40}", revision)
    repo = initial / path[2]
    clone_url = f"https://github.com/{path[1]}/{path[2]}.git"
    invoke("git", "clone", "--depth", "1", "--no-checkout", clone_url, str(repo))
    os.chdir(repo)
    invoke("git", "fetch", "--depth", "1", "origin", revision)
    invoke("git", "checkout", "--detach", revision)
    assert invoke("git", "rev-parse", "HEAD").stdout.strip() == revision
    assert "start.py discover" in Path("AGENTS.md").read_text(encoding="utf-8")
    print("Clean public link clone verified at", revision[:12])
    assert invoke("adb", "-s", SERIAL, "emu", "avd", "name").stdout.splitlines()[0] == avd
    choice = choose()
    if mode == "art":
        assert avd == "androbolic-art-ci"
        art(choice, avd)
    else:
        assert mode == "maintenance" and avd == "androbolic-maintenance-ci"
        cleanup(choice)
        group(choice, initial)
        quarantine(choice, initial)
    assert not invoke("git", "status", "--porcelain").stdout.strip()


if __name__ == "__main__":
    main()
