"""Disposable AVD only. Compare the same offline media queries with and without an index."""
import hashlib
from contextlib import contextmanager
import json
from pathlib import Path
import re
import sqlite3
from statistics import median
import sys
import time
from uuid import uuid4
import zlib

PACKAGE = "org.androbolic.catalog"
QUERY = "SELECT id, title FROM tracks WHERE shelf=? ORDER BY played DESC, id DESC LIMIT 8"
CREATE_INDEX = "CREATE INDEX shelf_played ON tracks(shelf, played, id)"


def create_catalog(path):
    if path.exists():
        raise FileExistsError(path)
    db = sqlite3.connect(path)
    try:
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("CREATE TABLE tracks(id INTEGER PRIMARY KEY, title TEXT NOT NULL, shelf INTEGER, played INTEGER)")
        db.executemany("INSERT INTO tracks VALUES(?,?,?,?)", (
            (n, f"Track {n:05d}", (n * 17) % 97, (n * 137 + 19) % 4099) for n in range(65536)))
        db.commit()
    finally:
        db.close()


def results(db):
    return "".join(f"{row[0]} {row[1]}\n" for shelf in range(12) for row in db.execute(QUERY, (shelf,)))


def prepare(directory):
    directory.mkdir()
    path = directory / "media.db"
    create_catalog(path)
    db = sqlite3.connect(path)
    try:
        crc = zlib.crc32(results(db).encode())
    finally:
        db.close()
    (directory / "query.txt").write_text(QUERY, encoding="ascii")
    (directory / "index.txt").write_text(CREATE_INDEX, encoding="ascii")
    return {"crc": str(crc), "sha": hashlib.sha256(path.read_bytes()).hexdigest(), "bytes": path.stat().st_size}


def launch_time(output):
    lines = output.replace("\r", "").splitlines()
    times = [int(s[11:]) for s in lines if re.fullmatch(r"TotalTime: [0-9]{1,6}", s)]
    activities = [s[10:] for s in lines if s.startswith("Activity: ")]
    if (len(times) != 1 or not 1 <= times[0] <= 600000
            or activities not in ([PACKAGE + "/.Catalog"], [PACKAGE + "/" + PACKAGE + ".Catalog"])
            or [s for s in lines if s.startswith("Status:")] != ["Status: ok"]
            or "Warning:" in output or "Error:" in output):
        raise ValueError("ActivityManager did not confirm the requested catalog activity")
    return times[0]


def sample(log, nonce, mode, crc):
    lines = [s for s in log.splitlines() if s.startswith(nonce + " ")]
    match = re.fullmatch(r"([a-f0-9]{32}) (plain|indexed) ([1-9]\d{0,8}) ([1-9]\d{0,8}) (\d{1,20}) (\d{1,10})",
                         lines[0]) if len(lines) == 1 else None
    if not match or match[1] != nonce or match[2] != mode or match[6] != crc:
        raise ValueError("Catalog measurement missing, duplicated or inconsistent with reference data")
    return int(match[3]), int(match[4]), match[5]


def installed(text, package=PACKAGE):
    # Gingerbread's PTY can produce CR CR LF, decoded as two line endings.
    rows = [line for line in text.splitlines() if line]
    if "package:com.android.settings" not in rows or not all(
            re.fullmatch(r"package:[a-zA-Z0-9._]+", s) for s in rows):
        raise ValueError("Unverified PackageManager inventory")
    return "package:" + package in rows


@contextmanager
def fixture(guard, present, install, remove):
    guard()
    if present():
        raise ValueError("A fresh disposable guest without the catalog is required")
    try:
        install()
        guard()
        if not present():
            raise ValueError("Catalog installation not verified")
        yield
    finally:
        guard()
        if present():
            guard()
            remove()
        guard()
        if present():
            raise ValueError("Temporary app still installed")


def indexed_phase(command, guard):
    guard()
    try:
        command("enable")
        return [command("indexed") for _ in range(6)]
    finally:
        guard()
        command("restore")


def summarize(rounds):
    """Keep noisy observations. Both control distributions must clear every indexed sample."""
    result = []
    observed = set()
    for row in rounds:
        if set(row) != {"before", "after", "restored"} or any(
                len(values) != 5 or any(type(v) is not int or v <= 0 for v in values)
                for values in row.values()):
            raise ValueError("Expected five valid observations for each of three phases")
        observed.add(tuple(tuple(row[key]) for key in ("before", "after", "restored")))
        before, after, restored = (row[key] for key in ("before", "after", "restored"))
        result.append({"samples": row, "median": {key: median(vals) for key, vals in row.items()},
                       "separated": max(after) < min(min(before), min(restored)),
                       "returned": min(before) <= median(restored) <= max(before)})
    return {"rounds": result, "repeatable": len(observed) >= 2 and
            all(r["separated"] and r["returned"] for r in result)}


def run(shell, api, manifest, check_origin):
    processes = set()
    costs = []
    invalid_starts = 0
    metrics = {name: [] for name in ("activity_ms", "content_draw_us", "query_batch_us")}

    def command(mode):
        nonlocal invalid_starts
        check_origin()
        nonce = uuid4().hex
        if api >= 21:
            shell("am", "force-stop", PACKAGE)
        output = shell("am", "start", "-W", "-n", PACKAGE + "/.Catalog",
                       "--es", "mode", mode, "--es", "nonce", nonce).stdout
        for _ in range(60):
            log = shell("logcat", "-d", "-v", "raw", "-s", "AndroCatalog:I").stdout
            entries = [s for s in log.splitlines() if s.startswith(nonce + " ")]
            if entries:
                break
            time.sleep(0.25)
        if len(entries) != 1:
            raise ValueError("Missing or repeated catalog response for " + mode)
        if api == 10:
            # Gingerbread's am has no force-stop. Finish this activity before
            # reopening it, and do not classify this series as cold starts.
            shell("input", "keyevent", "4")
            time.sleep(0.5)
        if mode in ("prepare", "enable", "restore"):
            fields = entries[0].split()
            if (len(fields) != 5 or fields[1] != mode or fields[2] != manifest["sha"]
                    or not fields[3].isdigit() or not fields[4].isdigit()):
                raise ValueError("Invalid source hash or working copy state for " + mode)
            extra = int(fields[3])
            if (extra <= manifest["bytes"] if mode == "enable" else extra != 0):
                raise ValueError("Unexpected catalog storage after " + mode)
            costs.append([mode, int(fields[3]), int(fields[4])])
            print("PASS catalog", mode, "original SHA-256 verified, extra bytes", fields[3], "operation ms", fields[4])
            return
        draw, task, process = sample(log, nonce, mode, manifest["crc"])
        try:
            elapsed = launch_time(output)
        except ValueError:
            # The activity can return the exact requested data even if am
            # timed out. Preserve the independent app clocks and fail the job.
            invalid_starts += 1
            elapsed = None
        if api >= 21 and process in processes:
            raise ValueError("Catalog process was reused after force-stop")
        processes.add(process)
        return elapsed, draw, task

    check_origin()
    command("prepare")
    for number in range(2):
        # Exclude exactly one warm-up per phase.
        before = [command("plain") for _ in range(6)][1:]
        after = indexed_phase(command, check_origin)[1:]
        restored = [command("plain") for _ in range(6)][1:]
        check_origin()
        for index, name in enumerate(metrics):
            metrics[name].append({k: [r[index] for r in rows] for k, rows in
                                  (("before", before), ("after", after), ("restored", restored))})
        print("PASS catalog round", number + 1, "same boot, matching results and restored database")
    if invalid_starts:
        del metrics["activity_ms"]
    report = {"api": api, "launch": "cold" if api >= 21 else "reopen", "costs": costs,
              "invalid_starts": invalid_starts,
              "bytes": manifest["bytes"], "metrics": {k: summarize(v) for k, v in metrics.items()}}
    print("Catalog timing:", json.dumps(report, separators=(",", ":")))
    if invalid_starts:
        raise ValueError("ActivityManager did not verify every catalog launch")


if __name__ == "__main__":
    print(json.dumps(prepare(Path(sys.argv[1]))))
