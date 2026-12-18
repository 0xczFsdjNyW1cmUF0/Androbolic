# Androbolic handoff

## Current goal

Extend published beta.5 (`c8736d0`) across Android generations on `codex/androbolic-beta-generations`. Keep VERSION at beta.5 pending a release decision. [Generation plans](../android-batches.md) cover API 1–37, with read-only legacy inventory, device and task checks and a dedicated legacy emulator experiment. The [maintenance guide](../maintenance.md) covers ordinary recovery. No physical device is part of this milestone.

## Brand and ADB setup

2026-12-18 UTC, work paused on `codex/androbolic-beta-generations`. The branch includes the verified ADB changes through `f663b82`, setup guides and the [brand policy](../brand-policy.md). Both Apache 2.0 licence files remain unchanged. No PR, main update or release.

[ADB setup](../setup.md#prepare-adb) prefers the verified managed build, then compatible local ADB. When missing, it fetches pinned android-tools-static 36.0.1 and the host SBOM. `start.py setup-adb --source open` skips SDK lookup. Only `--source google` offers a new Google download when ADB is missing. Leave both decisions to the owner. Never include the tools cache in a release. See the [component review](../adb-licensing.ru.md) for SDK section 3.5, Windows Platform-Tools 37.0.1, the independent DLLs and limits on redistribution.

[Open ADB acceptance](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50396710038) at `9568af1` verified installation, cache, client and the listening server on native macOS 15 Intel and Apple Silicon (41 tests each) and Linux x86-64. Six additional Linux architectures ran `adb version` in QEMU user mode only. On both KVM guests the same verified server was observed at setup, boot and completion. Scans detected the disposable load, protected the required package and suggested cleanup only after its explicit unused declaration. Rollback, Home, replayed load and fixture removal passed.

Files medians in ms, five samples per phase (loaded / disabled / restored with load replayed). [API 25](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50396710038/job/155488475099) cold 1815 / 472 / 1283, next screen 102 / 106 / 102. [API 34](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50396710038/job/155488474793) cold 1126 / 1132 / 1126, next screen 279 / 269 / 272. Only API 25 met the pressure criterion and had separated cold times. One cycle per guest. Required user functions remain unchecked.

The Linux suite after the API 25 trial failed one mock that returned an invalid version for the installed ADB. `f663b82` isolates the mock and verifies server override filtering for both commands. [Linux host-only retry](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50398336260) passed all 433 tests with the populated cache. Only the test and workflow changed between commits. Windows previously ran 433 tests with three Linux-only skips. The six checkup tests also passed locally after the fix with populated and empty caches. Recheck licences and provenance before changing pins or distributing binaries.

## Recovery constraints

- Single-app cleanup supports an explicit foreground profile. Reuse the same `--user N` through recovery. Timing, global settings, groups and storage remain scoped to user 0.
- Preserve the original quarantine helper source and NDK for existing receipts. A receipt pins the executable digest. Keep unverified entries, especially after an interrupted reservation. A short write can be resumed or cancelled only when ownership is established.
- Verify the original installation before confirming an old receipt. A stale step does not authorise a new write. Replan after any evidence change and record a new baseline after intervening operations.
- An updated factory application may have a hidden factory copy. Only a verified active package can establish the reason for archival. A missing resource alone cannot establish a reboot.
- Legacy AVD plans and single-use consent are bound to an authenticated console, guest identity, transport and boot. Recover interrupted global-scale changes with avd-status and avd-rollback. Leave conflicts unresolved. The launch flag alternative has no persistent setting.

## Verification

Local checks covered 3,256 combinations of API, device class and reuse task, 26 synthetic rollback paths across API 24–36 and the complete, rejected and disconnected batch rehearsals. The focused run checked interrupted recovery, approval replay after a failed launch, duplicate samples, catalogue boundaries and ambiguous OEM evidence.

The [host workflow](../../.github/workflows/tests.yml) covers Python 3.12 on Ubuntu, Windows and macOS. The [KVM workflow](../../.github/workflows/beta-avd.yml) shares one guest for group timing and maintenance on each API 25, 28, 30 and 34. ART uses a separate guest. The optional generations sweep includes API 10, 15, 19, 21, 23, 36 and 37. Review successful boot, inspection, timing and rollback separately. Avoid repeating a full sweep for individual failures.

The [first sweep](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50302770284) at `fd0f41a` passed combined maintenance on API 25, 28, 30 and 34, ART on 34, and inspection on 37. Two View animation rounds on 25 and 34 shortened the transition and returned to baseline. Settings TotalTime ranges overlapped on all four. Functional checks remain open. The [host run](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50302770268) passed 348 tests on Ubuntu, with 3 platform skips on Windows and 5 on macOS.

The [compatibility sweep](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50304586515) at `0a5b0f4` passed API 19, 23 and 37. On 23 the scale database changed without a confirmed WindowManager change. The trial restored and verified the original before testing only the launch flag. API 10 and 15 passed inspection but failed at launch, 21 lost an ADB completion marker and 36 restored the animation but blocked the package trial. Both KVM runs had failures. The [second host run](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50304586540) passed 351 tests on Ubuntu with 3 platform skips on Windows and 5 on macOS.

Local work addressed missing toolbox commands on API 15, missing printf on 21 and active_user_id in the Android 16 role dump. Guard every identity and scale read by both exit code and exact value. API 15 completed 18 Back/reopen launches on WHPX with no persistent changes. Keep this mode separate from cold starts. Local API 10 and 21 trials covered inspection, memory diagnosis and early cleanup rejection. Launch timeouts excluded those local series from performance evidence.

## Focused application trials

The `[app-trials]` branch push selects API 10, 21 and 36 only. Each guest runs the system trial and a separate [catalog benchmark](../catalog-trial.ru.md). Select a single target for any necessary follow-up. A Windows API 10 emulator verified APK installation, an equal result checksum before, during and after indexing, exact restoration of the source hash, zero extra bytes and uninstallation.

- [API 21](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50318840676/job/155215985357) and [API 36](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50318840676/job/155215985292) passed both KVM checks at `709d0c0`. On 21 WindowManager did not adopt the scale change. The trial reverted it before testing the launch flag and restored the initially absent setting after the fixture. On 36 package and animation recovery both passed with the original Home handler and no pending group.
- API 10 failed in the first matrix. The [targeted API 10 job](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50320046353/job/155220213422) at `9f1fd43` passed both catalog cycles and removal but failed the Settings check. [Settings only](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50321950431/job/155226831768) at `df9b8bc` passed all 18 launches with stable Home and Settings focus checks. The flag affects one launch. These series came from separate guests.
- Across all three APIs the catalog index reduced the median for launch, first draw and queries in both cycles. No metric passed both separation and timing recovery in both cycles. Settings timing ranges overlapped. Keep these observations specific to the workload. No generic app modification was introduced.
- The [host run](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50318840549) at `709d0c0` passed on Ubuntu and Windows. GitHub cancelled the queued macOS job due to runner capacity. On `df9b8bc` the local Windows suite with Git sh available (`python -B -m unittest discover -s tests`) completed 370 tests with 3 platform skips.

## Ordinary app performance under load

[Protocol and limits](../pressure-trial.ru.md). Select the dedicated `pressure-25` or `pressure-34` dispatch instead of a generation sweep. The temporary service competes for CPU and holds memory. Settings and DocumentsUI are the timing targets. The public cleanup and rollback path operates only on the service package. Each cycle replays the original load after restoring the package. Low available memory, application latency and exact rollback are separate outcomes.

The [API 34 job](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50376055327/job/155415183946) on `d2918f1` completed an idle series and two full cycles per app. Home and the package state were restored and the load fixture was removed. Median MemAvailable increased by 612–677 MiB on disabling it. Two loaded phase medians exceeded the predeclared 25% threshold. All timing ranges overlapped. There is no confirmed speedup on this image.

The [API 25 job](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50380022319/job/155429864484) on `6ed503d` passed both cycles and recovery. Use `am start -S -W` on Nougat and verify a new PID. The fixture activity finishes without drawing, so wait for its service heartbeat only. The kernel exposed MemTotal but no MemAvailable. Only the lab uses free plus active and inactive file pages as a separate proxy. All 10 disabled-load Files launches were faster than the 20 loaded controls. The first restored median fell outside the baseline range and one loaded memory median exceeded the threshold. Neither app met all repeatability gates. No physical-device conclusion. The API 34 run predates the new start checks, chunked allocation and resource option.

On `6ed503d` the local Windows suite with Git sh (`python -B -m unittest discover -s tests`) finished 393 tests with 3 platform skips. The optional `trial-record --resources` baseline captures measurement-time RAM and CPU/memory PSI observations for all phases. The offline report validates snapshots independently from the timing verdict.

## Measured app selection

Use [resource-scan](../resource-scan.ru.md) on API 24–36 with foreground user 0. Scan while the symptom is present. Sustained CPU or repeated high PSS during pressure can justify review. Only an explicit owner declaration can make an unnecessary app eligible for a disable suggestion. The scan creates no approval. Keep the same protections and a fresh `--resources` baseline on the separate plan and approved operation. Record a restored phase after replaying the workload. Check owner functions separately.

The [resources dispatch](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50385860056) at `f1dc6e7` passed API 25 and 34. Both guests identified the disposable service by CPU without a package hint, excluded it when required, suggested cleanup only on an explicit unused declaration, verified rollback, found the replayed load and removed the fixture. The API 25 Files cold start improved in one cycle (1914 / 809 / 2194 ms), with owner checks open. No separated timing for the second screen or API 34. AppOps restriction and memory-only recommendations have host coverage. Neither guest established those paths. No stable speedup claim. The Windows host suite with Git sh at the same code revision ran 416 tests with three Linux-only skips.

Retain the per-guest targets `resources-25` and `resources-34` for focused checks. Future emulator work should verify a genuinely eligible package-scoped background mode and a sustained memory-only workload with MemAvailable or PSI before extending the recommendation policy.

## Physical acceptance

Follow the [physical-device protocol](../hardware-acceptance.md) on an older device before a stable release. Verify foreground profile selection, protected functions, same-device timings and rollback after reconnect and power cycling. No physical speed improvement or OEM profile has been validated for this candidate.
