"""Live acceptance using the checked-out commit and an isolated runner AVD."""
import hashlib
from contextlib import contextmanager
import json
import os
from pathlib import Path
from statistics import median
import re
import subprocess
import sys
import time
from uuid import uuid4
from tempfile import TemporaryDirectory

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
    # Keep all 18 launches and recovery within one invocation on slow legacy images.
    result = invoke(sys.executable, "-B", "start.py", *args, check=False,
                    timeout=600 if args[0] == "avd-run" else 100)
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
    replay = invoke(sys.executable, "-B", "start.py", "cleanup", choice, PACKAGE,
                    "--confirm", plan["plan_id"], check=False)
    assert replay.returncode == 1 and "stale or already used" in replay.stderr
    assert package_state() == before and not is_disabled()
    print("PASS single-use approval: replay rejected after rollback.")
    print("PASS cleanup: third-party package disabled, exact enabled state restored, HOME unchanged.")


def group(choice, lab):
    settings = "com.android.settings"
    task = "Cold launch of Android Settings measured by ActivityManager TotalTime"

    def scale():
        return shell("settings", "get", "global", "window_animation_scale").stdout.strip()

    def await_scale(expected):
        for _ in range(12):
            text = shell("dumpsys", "window", "-a", "windows").stdout
            if re.search(rf"Animation settings: disabled=false window={re.escape(expected)}\b", text):
                return
            time.sleep(1)
        raise AssertionError(f"WindowManager did not observe {expected}")

    def launch_time():
        shell("am", "force-stop", "--user", "0", settings)
        output = shell("am", "start", "-W", "-n", settings + "/.Settings").stdout
        match = re.search(r"^TotalTime: (\d+)$", output, re.M)
        assert "Status: ok" in output and match and 0 < int(match[1]) <= 600_000, "Settings launch not timed"
        return int(match[1])

    def record(phase, *options):
        assert home_component() == home
        values = [launch_time() for _ in range(5)]
        path = lab / (phase + ".trial.json")
        result = cli("trial-record", choice, phase, "app-start", str(path),
                     "--mode", "cold", "--check-function", "home=unchecked", *options,
                     "--samples-ms", *map(str, values))
        assert result["sample_count"] == 5 and result["collection"] == "owner_entered"
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["phase"] == phase and saved["samples_ms"] == values
        print(f"PASS {phase}: five measured Settings launches, median {median(values)} ms, "
              f"range {min(values)}–{max(values)} ms, HOME resolver unchanged.")
        return path, saved

    cli("inspect", choice)
    include_app = True
    try:
        shortlist = cli("cleanup-plan", choice)
        assert PACKAGE in json.dumps(shortlist["apps_to_review"])
    except RuntimeError as error:
        if os.environ["ANDROID_API"] != "36" or "Could not verify the Android role holders for user 0" not in str(error):
            raise
        # Preserve the denial. Capture only the dump schema, never values, to diagnose API drift.
        text = shell("dumpsys", "role").stdout
        keys = set(re.findall(r"^[ \t]*([a-z_]{1,48})=", text, re.M))
        headers = ("ROLE STATE (dumpsys role):", "ROLE MANAGER STATE (dumpsys role):")
        print("BLOCKED package trial: unverified roles. Known header:", text.startswith(headers),
              "field names:", sorted(keys)[:24], "user entries:", len(re.findall(r"(?m)^\s*user_id=", text)))
        include_app = False
    await_scale("1.0")
    before_state, original_scale, home = package_state(), scale(), home_component()
    assert before_state in (0, 1) and not is_disabled()
    assert cli("group-status", choice)["status"] == "idle"
    launch_time()
    baseline, before = record("before", "--scenario", task)
    manifest = lab / "group.json"
    actions = [{"kind": "animation", "action": "window-animation"}]
    if include_app:
        actions.insert(0, {"kind": "package", "package": PACKAGE})
    manifest.write_text(json.dumps(actions), encoding="utf-8")
    options = ("--trial", str(baseline), "--keep-package", settings, "--keep-function", "home")
    plan = cli("group-plan", choice, str(manifest), *options)
    assert len(plan["actions"]) == len(actions)
    result = cli("group-apply", choice, str(manifest), *options, "--confirm", plan["plan_id"])
    receipt = result["receipt"]
    common = ("--baseline", str(baseline), "--group", receipt)
    try:
        assert result["status"] == "applied", result.get("status")
        assert cli("group-status", choice)["receipt"] == receipt
        assert package_state() == (3 if include_app else before_state)
        assert is_disabled() == include_app and float(scale()) == 0.5
        await_scale("0.5")
        after_path, after = record("after", *common)
    finally:
        reverse = cli("group-rollback", choice, receipt)
    assert reverse["receipt"] == receipt and reverse["status"] == "restored"
    assert len(reverse["steps"]) == len(actions) and all(step["status"] == "restored" for step in reverse["steps"])
    assert package_state() == before_state and not is_disabled() and scale() == original_scale
    assert cli("group-status", choice)["status"] == "idle"
    await_scale("1.0")
    restored_path, restored = record("restored", *common)

    fingerprint = hashlib.sha256(json.dumps([before], sort_keys=True).encode()).hexdigest()
    assert before["receipt"] is None and before["baseline_digest"] is None
    assert after["receipt"] == restored["receipt"] == receipt
    assert after["baseline_digest"] == restored["baseline_digest"] == fingerprint
    assert after["operation"] == restored["operation"] == "group"
    assert before["boot_marker"] and before["boot_marker"] == after["boot_marker"] == restored["boot_marker"]
    args = ("trial-report", str(baseline), str(after_path), "--restored")
    report = cli(*args, str(restored_path))
    assert report["operation"] == "group" and receipt not in json.dumps(report)
    timing = report["timing"]
    assert timing["reference"] == "before" and timing["boot_comparability"] == "same_boot"
    assert timing["rollback_comparison"]["boot_comparability"] == "same_boot"
    for row in (before, after, restored):
        values = row["samples_ms"]
        assert timing[row["phase"]] == {"sample_count": len(values), "median_ms": median(values),
                                        "min_ms": min(values), "max_ms": max(values)}
    assert report["functional_checks"]["home"] == dict.fromkeys(("before", "after", "restored"), "unchecked")
    print("PASS group report: one baseline digest, one group receipt, exact timing summaries, "
          "matching boot and no receipt in public JSON.")
    print("PASS rollback: exact original scale, journal idle. Package trial:", "restored" if include_app else "blocked")
    print("Report timing:", json.dumps(timing, sort_keys=True))

    for field, failure in (("receipt", "rollback receipt does not match"), ("baseline_digest", "different trial baseline")):
        wrong = restored.copy()
        wrong[field] = ("0" if wrong[field][0] != "0" else "1") + wrong[field][1:]
        wrong_path = lab / ("wrong-" + field + ".json")
        wrong_path.write_text(json.dumps(wrong), encoding="utf-8")
        rejected = invoke(sys.executable, "-B", "start.py", *args, str(wrong_path), check=False)
        assert rejected.returncode == 1 and failure in rejected.stderr
    print("PASS negative controls: rejected a different receipt and a different baseline.")
    if not include_app:
        raise AssertionError("Animation-only rollback passed, but the protected-role package trial is still blocked.")


@contextmanager
def scale_fixture(key):
    """Provision an explicit fixture, including when a fresh guest has no stored value."""
    def read():
        return shell("settings", "get", "global", key).stdout.strip()

    original = read()
    assert original == "null" or re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,4})?", original)
    if original != "1.0":
        shell("settings", "put", "global", key, "1.0")
    try:
        assert read() == "1.0"
        yield
    finally:
        assert read() == "1.0", "the product must restore its baseline before fixture teardown"
        if original == "null":
            shell("settings", "delete", "global", key)
        elif original != "1.0":
            shell("settings", "put", "global", key, original)
        assert read() == original
        print("PASS fixture teardown restored the exact pre-test setting, including absence.")


def animation_benchmark(choice, avd):
    """Measure an actual one-second View animation independently of ActivityManager launch time."""
    sys.path.insert(0, str(Path.cwd()))
    from androbolic.trial import emulator_series

    boot = shell("cat", "/proc/sys/kernel/random/boot_id").stdout.strip()
    assert re.fullmatch("[0-9a-f-]{36}", boot)
    key = "animator_duration_scale"

    def check_origin():
        assert invoke("adb", "-s", SERIAL, "emu", "avd", "name").stdout.splitlines()[0] == avd
        assert shell("cat", "/proc/sys/kernel/random/boot_id").stdout.strip() == boot

    def measure(start, scale):
        check_origin()
        assert float(shell("settings", "get", "global", key).stdout.strip()) == scale
        values = []
        for sample in range(start, start + 6):
            nonce = uuid4().hex
            shell("am", "force-stop", "--user", "0", PACKAGE)
            activity = shell("am", "start", "-W", "-n", PACKAGE + "/.MainActivity",
                             "--ei", "sample", str(sample), "--es", "nonce", nonce).stdout
            assert "Status: ok" in activity
            assert re.search(r"^Activity: org\.androbolic\.acceptance/(?:org\.androbolic\.acceptance)?\.MainActivity$",
                             activity, re.M)
            for attempt in range(24):
                time.sleep(0.15)
                log = shell("logcat", "-d", "-v", "raw", "-s", "AndrobolicTime:I").stdout
                matches = re.findall(rf"^{nonce}/{sample}=(\d+)$", log, re.M)
                if matches:
                    break
            assert len(matches) == 1, "expected one sample from the foreground animation"
            if sample != start:
                values.append(int(matches[0]))
        check_origin()
        return values

    series = []
    with scale_fixture(key):
        for index in range(2):
            start = index * 100
            before = measure(start, 1.0)
            plan = cli("tune-plan", choice, "animator-duration")
            receipt = cli("tune", choice, "animator-duration", "--confirm", plan["plan_id"])
            try:
                assert receipt["status"] == "changed"
                after = measure(start + 10, 0.5)
            finally:
                result = cli("rollback", choice, receipt["receipt"])
            assert result["status"] == "restored" and result["home_check"] == "matches"
            restored = measure(start + 20, 1.0)
            series.append(dict(before=before, after=after, restored=restored))
    print("View animation only (ms):", json.dumps(emulator_series(series), sort_keys=True))


def legacy_benchmark(choice, avd, api):
    def experiment():
        preview = cli("avd-plan", choice, avd)
        if api >= 21:
            assert preview["previous"] == "1.0" and preview["action"] == "window_scale"
        assert cli("avd-status", choice, avd)["status"] == "idle"
        result = cli("avd-run", choice, avd, "--confirm", preview["plan_id"])
        assert result["api_level"] == api
        if result["scale_trial"] == "inactive_restored":
            assert preview["previous"] and result["action"] == preview["fallback"]
            assert shell("settings", "get", "global", "window_animation_scale").stdout.strip() == preview["previous"]
            print("PASS Settings write restored after inactive WindowManager update. Timed launch flag only.")
        else:
            assert result["action"] == preview["action"]
        assert result["rollback"] == ("restored" if preview["previous"] else "no_persistent_change")
        for phase in ("before", "after", "restored"):
            assert result["timing"][phase]["sample_count"] == 5
        assert cli("avd-status", choice, avd)["status"] == "idle"
        print("Legacy Settings benchmark:", json.dumps(result, sort_keys=True))
        denied = invoke(sys.executable, "-B", "start.py", "avd-run", choice, avd,
                        "--confirm", preview["plan_id"], check=False)
        assert denied.returncode == 1 and "Confirm the latest avd-plan" in denied.stderr

    if api >= 21:
        with scale_fixture("window_animation_scale"):
            time.sleep(1)
            experiment()
    else:
        experiment()


def quarantine(choice, lab):
    file = lab / FILENAME
    file.write_bytes(b"Androbolic disposable quarantine fixture\n" * 2048)
    expected = hashlib.sha256(file.read_bytes()).hexdigest()
    backup = lab / "verified-backup"
    source = f"{DOWNLOAD}/{FILENAME}"
    ndk = str(Path(os.environ["ANDROID_HOME"]) / "ndk/27.3.13750724")
    shell("mkdir", "-p", DOWNLOAD)
    invoke("adb", "-s", SERIAL, "push", str(file), source)
    assert digest(source) == expected
    helper_pattern = "find /data/local/tmp -maxdepth 1 -type f -name 'androbolic-quarantine-*'"
    assert not shell(helper_pattern).stdout.strip(), "fixture must start without a quarantine helper"
    try:
        copied = cli("storage-backup", choice, "--output", str(backup), "--", FILENAME)
    except RuntimeError:
        # Restrict failure diagnostics to stage numbers and known tool names.
        sys.path.insert(0, str(Path.cwd()))
        from androbolic.storage_backup import FILE_STAMP, READ_BLOCK
        import shlex
        for label, script in (("stamp", FILE_STAMP), ("read", READ_BLOCK)):
            numbered = script.split("exit 1")
            traced = "".join(part + f"exit {n}" for n, part in enumerate(numbered[:-1], 21)) + numbered[-1]
            probe = shell(shlex.join(["sh", "-c", traced, "probe", source, "0"] if label == "read"
                                     else ["sh", "-c", traced, "probe", source]), check=False)
            print(f"Storage {label} probe exit {probe.returncode}.")
        for tool in ("stat", "sha256sum", "base64", "od"):
            print(f"Storage tool {tool} available: {shell('command -v ' + tool, check=False).returncode == 0}")
        raise
    assert copied["status"] == "verified_copy" and copied["sha256"] == expected
    assert hashlib.sha256(backup.read_bytes()).hexdigest() == expected
    if int(os.environ["ANDROID_API"]) < 26:
        rejected = invoke(sys.executable, "-B", "start.py", "quarantine-plan", choice, "--backup", str(backup),
                          "--ndk", ndk, "--", FILENAME, check=False)
        assert rejected.returncode == 1 and "API 26" in rejected.stderr
        assert digest(source) == expected and not shell(helper_pattern).stdout.strip()
        print("PASS backup: exact bytes and unsupported helper rejected before installation.")
        return
    plan = cli("quarantine-plan", choice, "--backup", str(backup), "--ndk", ndk, "--", FILENAME)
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
    assert digest(source) == expected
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
                invoke("adb", "reconnect", "offline", timeout=15, check=False)
                invoke("adb", "-s", SERIAL, "wait-for-device", timeout=85)
                assert invoke("adb", "-s", SERIAL, "emu", "avd", "name").stdout.splitlines()[0] == avd
                choice = choose()
                restored = cli("art-rollback", choice, avd, receipt, "--confirm", receipt)
            assert restored["status"] == "restored"
    assert entries(choice) == before and cli("art-status", choice, avd)["status"] == "idle"
    print("PASS ART: verified speed compilation and exact baseline compiler entries after snapshot restore.")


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
        expected = {"reserve-copy": "AQ1 RESERVED ", "fill-copy": "AQ1 STAMP ", "retire-copy": "AQ1 RETIRED",
                    "cancel-copy": "AQ1 REMOVED"}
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
    if int(os.environ["ANDROID_API"]) == 25:
        with TemporaryDirectory() as work:
            copy = Path(work) / "independent-copy"
            invoke("adb", "-s", SERIAL, "pull", path, str(copy))
            return hashlib.sha256(copy.read_bytes()).hexdigest()
    return shell("sha256sum", path).stdout.split()[0]


def interruptions(choice, avd, lab):
    quarantine = "/storage/emulated/0/.androbolic-quarantine"
    ndk = str(Path(os.environ["ANDROID_HOME"]) / "ndk/27.3.13750724")
    shell("mkdir", "-p", DOWNLOAD)
    for command in ("reserve-copy", "fill-copy", "partial-copy", "retire-copy"):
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
            result = cut_cli("fill-copy" if command == "partial-copy" else command, *apply_args)
            receipt = result["receipt_id"]
            assert re.fullmatch(r"[a-f0-9]{32}", receipt)
            choice = reconnect(avd)
            assert result["status"] == "uncertain"
            assert digest(source) == expected
            if command in ("fill-copy", "partial-copy"):
                target = f"{quarantine}/{receipt}"
                assert digest(target) == expected
                if command == "partial-copy":
                    # Simulate a short write on the disposable fixture. The journal
                    # knows the reserved inode but has not received a final stamp.
                    inode = shell("stat", "-c", "%i", target).stdout.strip()
                    assert inode.isdigit()
                    shell("truncate", "-s", "4096", target)
                    assert shell("stat", "-c", "%i", target).stdout.strip() == inode
                    assert digest(target) == hashlib.sha256(fixture.read_bytes()[:4096]).hexdigest()
                    print("Simulated a partial copy on the original reserved inode.")
                else:
                    print("Observed both complete copies after the lost copy reply.")
            else:
                marker = shell("cat", f"{quarantine}/{receipt}").stdout.strip()
                assert marker == f"AQ1 reservation {receipt} 0"
                print("Observed the durable reservation after its reply was lost.")
            if command in ("reserve-copy", "partial-copy"):
                interrupted = cut_cli("cancel-copy", "quarantine-rollback", choice, receipt)
                assert interrupted["status"] == "uncertain"
                choice = reconnect(avd)
                assert digest(source) == expected
                absent(f"{quarantine}/{receipt}")
                print("Verified cancellation after a second disconnect during recovery.")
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


def catalog(avd, lab, api):
    import catalog_trial

    assert api in (10, 21, 36)
    assert avd == ("androbolic-group-ci" if api == 36 else "androbolic-legacy-ci")
    assert shell("getprop", "ro.kernel.qemu").stdout.strip() == "1"
    assert shell("getprop", "ro.build.version.sdk").stdout.strip() == str(api)
    manifest = json.loads((lab / "manifest.json").read_text(encoding="utf-8"))
    package = catalog_trial.PACKAGE
    boot = shell("cat", "/proc/sys/kernel/random/boot_id").stdout.strip()
    assert re.fullmatch("[0-9a-f-]{36}", boot)

    def guard():
        assert invoke("adb", "-s", SERIAL, "emu", "avd", "name").stdout.splitlines()[0] == avd
        assert shell("getprop", "ro.build.version.sdk").stdout.strip() == str(api)
        assert shell("cat", "/proc/sys/kernel/random/boot_id").stdout.strip() == boot

    def installed():
        return catalog_trial.installed(shell("pm", "list", "packages").stdout)

    def install():
        guard()
        invoke("adb", "-s", SERIAL, "install", "--no-incremental", "--no-streaming", str(lab / "catalog.apk"))

    def remove():
        invoke("adb", "-s", SERIAL, "uninstall", package)

    with catalog_trial.fixture(guard, installed, install, remove):
        catalog_trial.run(shell, api, manifest, guard)
    print("PASS temporary catalog uninstalled")


def pressure(choice, avd, api, lab):
    import catalog_trial
    import pressure_trial

    rc_trial = os.environ.get("RC_TRIAL") == "yes"
    if os.environ.get("RETURN_TRIAL") == "yes":
        import return_trial
        trial = return_trial.ReturnTrial(sys.modules[__name__], api, avd)
    elif os.environ.get("MULTITASK_TRIAL") == "yes":
        import multitasking_trial
        trial = multitasking_trial.JointTrial(sys.modules[__name__], api, avd)
    elif rc_trial:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import rc_avd
        trial = rc_avd.Rehearsal(sys.modules[__name__], api, avd)
    else:
        trial = pressure_trial.Trial(sys.modules[__name__], api, avd)

    def installed():
        return catalog_trial.installed(shell("pm", "list", "packages").stdout, PACKAGE)

    def install():
        trial.guard()
        invoke("adb", "-s", SERIAL, "install", "--no-incremental", "--no-streaming",
               str(lab.parent / "fixture" / "fixture.apk"))

    def remove():
        invoke("adb", "-s", SERIAL, "uninstall", PACKAGE)

    with catalog_trial.fixture(trial.guard, installed, install, remove):
        if rc_trial:
            rc_avd.run(trial, choice, lab)
        elif os.environ.get("RESOURCE_TRIAL") == "yes":
            trial.run_resources(choice, lab)
        else:
            trial.run(choice, lab)
    print("PASS load package removed, Home and package rollback verified.")


def main():
    mode, avd, scratch = sys.argv[1:]
    lab = Path(scratch)
    if mode != "catalog":
        assert not list(lab.iterdir())
    revision = os.environ["EXPECTED_SHA"]
    assert re.fullmatch(r"[a-f0-9]{40}", revision)
    assert invoke("git", "rev-parse", "HEAD").stdout.strip() == revision
    assert not invoke("git", "status", "--porcelain").stdout.strip()
    assert "start.py discover" in Path("AGENTS.md").read_text(encoding="utf-8")
    version = invoke(sys.executable, "-B", "start.py", "--version").stdout.strip()
    assert version == "Androbolic " + Path("VERSION").read_text(encoding="utf-8").strip()
    print("Verified checkout:", revision, version)
    assert invoke("adb", "-s", SERIAL, "emu", "avd", "name").stdout.splitlines()[0] == avd
    if mode == "catalog":
        catalog(avd, lab, int(os.environ["ANDROID_API"]))
        return
    assert avd == f"androbolic-{mode}-ci"
    choice = choose()
    api = int(os.environ["ANDROID_API"])
    inspected = cli("inspect", choice, "--purpose", "reading", "--device-type", "tablet")
    assert inspected["profile"]["api_level"] == api and inspected["batch"]["android"]
    assert inspected["reuse"]["purpose"] == "reading" and not inspected["reuse"]["live_writes"]
    assert cli("performance", choice, "--symptom", "memory")["api_level"] == api
    print("PASS version-specific inspection and memory diagnosis.")
    if mode == "pressure":
        pressure(choice, avd, api, lab)
    if mode in ("legacy", "inspect"):
        assert inspected["batch"]["mode"] == "read_only_only"
        blocked = invoke(sys.executable, "-B", "start.py", "cleanup-plan", choice, PACKAGE, check=False)
        assert blocked.returncode == 1
        if api == 37:
            assert "Live cleanup supports Android API 24" in blocked.stderr
        else:
            assert "Cleanup requires supported Android" in blocked.stderr
        print("PASS package planning blocked by version or missing legacy prerequisites.")
        if mode == "legacy":
            legacy_benchmark(choice, avd, api)
    if mode == "art":
        art(choice, avd)
    if mode in ("combined", "group"):
        with scale_fixture("window_animation_scale"):
            group(choice, lab)
        if api in (25, 34):
            animation_benchmark(choice, avd)
    if mode in ("combined", "maintenance"):
        if api < 34:
            rejected = invoke(sys.executable, "-B", "start.py", "art-plan", choice, "androbolic-art-ci",
                              PACKAGE, "speed", check=False)
            assert rejected.returncode == 1 and "Android 14" in rejected.stderr
            print("PASS ART trial rejected on unsupported Android.")
        cleanup(choice)
        quarantine(choice, lab)
        if api >= 26:
            interruptions(choice, avd, lab)
    assert mode in ("art", "combined", "group", "maintenance", "legacy", "inspect", "pressure")
    assert not invoke("git", "status", "--porcelain").stdout.strip()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Acceptance tests require Python assertions.")
    main()
