"""Foreground Androbolic checks inside one labtest allocation. No device discovery."""
import argparse
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
PROFILES = {
    f"{app}-{ram}-{peak}": ("--app", app, "--ram", str(ram), "--peak-mib", str(peak))
    for app in ("files", "clock")
    for ram, peak in ((1536, 436), (1280, 308), (1280, 326))
}
GROUPS = {
    "smoke": ("batch", "simulator", "features"),
    "guide": ("guide", "readable", "observation"),
    "generations": ("batch", "simulator", "generations", "workload", "guide", "resource_scan",
                    "retention_cli", "multitasking_avd"),
    "retention": ("retention", "retention_cli", "retention_lab"),
    "cleanup": ("cleanup", "device_batch", "rollback_check"),
    "performance": ("performance", "pressure_advice", "pressure_trial"),
}


def plan(args):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("level", choices=("quick", "target", "release"))
    p.add_argument("--suite", choices=GROUPS, action="append")
    p.add_argument("--profile", choices=PROFILES)
    p.add_argument("--plan", action="store_true", help="Print scope only")
    opt = p.parse_args(args)
    if (opt.level == "target") != bool(opt.profile):
        p.error("Only target requires one explicit retention --profile")
    if opt.level == "release" and opt.suite:
        p.error("Release discovery cannot be filtered")
    suites = (opt.suite or []) + (["retention"] if opt.level == "target" else [])
    files = sorted({f"tests/test_{n}.py" for group in suites or ["smoke"] for n in GROUPS[group]})
    profiles = list(PROFILES) if opt.level == "release" else ([opt.profile] if opt.profile else [])
    return opt, ([] if opt.level == "release" else files), profiles


def snapshot(work):
    if ROOT.is_relative_to(work):
        return ROOT
    if not (ROOT / ".git").exists():
        raise SystemExit("Supply a reviewed snapshot under LAB_RUN or run from a checkout")
    dst = work / "and-source"
    dst.mkdir()
    listing = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT
    )
    for entry in listing.split(b"\0"):
        if not entry:
            continue
        rel = Path(os.fsdecode(entry))
        src = ROOT / rel
        if not src.exists() and not src.is_symlink():
            continue
        if rel.is_absolute() or ".." in rel.parts or src.resolve() != src or not src.is_file():
            raise SystemExit("Unexpected snapshot entry")
        (dst / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst / rel)
    return dst


def dispatch(offline, profiles, invoke):
    for stage, cmd in offline:
        rc = invoke(stage, cmd)
        if rc:
            return rc
    if not profiles:
        return 0

    from tools.retention.run import prepared_fixtures
    quiet = runpy.run_path(str(Path.home() / ".local/share/labtest/labquiet.py"))["quiet"]
    with prepared_fixtures() as stamps:
        start = time.monotonic()
        print("Requesting quiet interval for the guest measurements.", flush=True)
        try:
            with quiet("timing"):
                print("Quiet wait s", round(time.monotonic() - start, 1), flush=True)
                for key in profiles:
                    rc = invoke(key, ["-u", "-m", "tools.retention.run", *PROFILES[key]], stamps)
                    if rc:
                        return rc
        finally:
            print("Assigned workers after timing", int(os.environ["LAB_WORKERS"]), flush=True)
    return 0


def main(args):
    opt, files, profiles = plan(args)
    if opt.plan:
        print(json.dumps(dict(level=opt.level, tests=files or "full discovery", profiles=profiles)))
        return 0
    # The Windows lab permits only infrastructure-free tests. Even the simulated
    # retention CLI opens a real SQLite recovery journal in its private directory.
    windows_smoke = {"tests/test_batch.py", "tests/test_simulator.py", "tests/test_features.py"}
    if sys.platform == "win32" and (profiles or not files or set(files) - windows_smoke):
        raise SystemExit("Use the Debian lab for suites beyond Windows smoke, including all journal tests.")
    ident = os.environ.get("LAB_ID", "")
    work = Path(os.environ.get("LAB_RUN", "")).resolve(strict=True)
    if not ident or not work.name.startswith("run-" + ident + "-") or os.environ.get("LAB_PROJECT") != "androbolic":
        raise SystemExit("Run under labtest androbolic")
    workers = int(os.environ["LAB_WORKERS"])
    if profiles and (sys.platform != "linux" or not Path("/etc/debian_version").exists()
                     or os.geteuid() == 0 or workers != 1 or not os.access("/dev/kvm", os.R_OK | os.W_OK)):
        raise SystemExit("Use the existing unprivileged VM 101 AVD adapter with one worker")
    if profiles and os.environ.get("LAB_QUIET_STAGE") != "timing":
        raise SystemExit("Set LAB_QUIET_STAGE=timing on the Debian labtest launcher")
    root = snapshot(work)
    if profiles:
        sys.path.insert(0, str(root))
    python = [sys.executable, "-B"]
    commands = []
    if files:
        if not all((root / f).is_file() for f in files):
            raise SystemExit("Selected suite missing from this snapshot")
        helper = Path.home() / ".local/share/labtest/labfiles.py"
        commands.append(("unit", [str(helper), "unittest", *files]))
    else:
        commands.append(("discovery", ["-m", "unittest", "discover", "-s", "tests", "-v"]))
    commands.extend([
        ("rollback", ["batch.py", "simulate", "--api-level", "24", "--launcher-failure"]),
        ("boundary", ["batch.py", "plan", "--api-level", "37"]),
    ])
    start = time.monotonic()
    print("level", opt.level, "assigned", workers, "profiles", len(profiles), flush=True)
    stages = [key for key, _ in commands] + profiles

    def invoke(stage, cmd, extra=None):
        tmp = work / "and-progress.tmp"
        percent = 100 * stages.index(stage) // len(stages)
        tmp.write_text(json.dumps(dict(stage=stage, percent=percent)), encoding="utf-8")
        tmp.replace(work / "lab-progress.json")
        print("stage", stage, flush=True)
        rc = subprocess.run(python + cmd, cwd=root, env=dict(os.environ, **(extra or {}))).returncode
        if rc:
            print("failed", stage, "code", rc, "elapsed", round(time.monotonic() - start, 1))
        return rc if rc >= 0 else 128 - rc

    rc = dispatch(commands, profiles, invoke)
    if rc:
        return rc
    print("passed", opt.level, "elapsed", round(time.monotonic() - start, 1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
