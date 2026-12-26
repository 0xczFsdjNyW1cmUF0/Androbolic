# Androbolic handoff

## Published beta.6

[Beta.6](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/releases/tag/v0.1.0-beta.6) shipped from `e1388fe` after [PR #16](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/pull/16). The release and main have the tree of `8ed3821`. Changes after the release live on `codex/androbolic-rc-readiness`. VERSION identifies each development milestone. Compare the exact Git commit before testing.

2026-12-26 CET. Verified all 144 files in the published ZIP against the merge tree, its [SHA-256](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/releases/download/v0.1.0-beta.6/Androbolic-0.1.0-beta.6.zip.sha256), 326 local links, demo and lab from a fresh public clone. Windows with Git sh ran 436 tests on the identical extracted candidate tree (three Linux-only skips). [API 25 and 34](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51862681947) verified both foreground sources, required app protection, approved cleanup, replayed load, Home recovery and fixture removal. Only API 25 showed separated cold launch times in this cycle. No physical devices tested.

## Work toward a release candidate

Beta.7 e26b1ed and beta.8 e3d5a93 passed 73 and 138 focused Windows checks from
their archives. All four observation review findings were reproduced and fixed.
Beta.9 f4c4c2d passed 66 checks in its archive. The planning matrix includes
37 API levels, 12 classes, 10 workloads and three RAM bands. No physical builds
are shipped in the catalogue. Beta.10 rehearses receipt handling and reports risk.
The crash test recovered a verified original only after a new transport selection
and explicit uncertain-state confirmation. Finish host, upgrade and emulator checks.
See the [milestones](../milestones.ru.md) for reproduction steps.

- Follow the [roadmap](../landscape.md) and [repeatable trial procedure](../repeatable-trials.md). `trial-series` compares 2–30 complete, independent cycles with the same supported operation and predeclared conditions, threshold and timing uncertainty. A passing result is limited to the records supplied. Keep negative outcomes visible.
- `trial-recheck` compares the latest restored journal state to the current device and saved measurements. `rollback-check` needs only a receipt and the correct foreground profile. The latter cannot infer a reboot. Owner answers always start unchecked. A matching Home resolver does not prove that Home works. Profile flags on both checks and both reports add missing functions without granting permission to change anything.
- On `8852507`, the clean Git archive ran 487 tests with Git sh on Windows (484 passed and 3 Linux-only skips). Independently checked profile defaults, incomplete observations and recovery across a simulated reboot. Local matrix checks covered 3,256 API, device class and use case combinations. The simulator restored 26 API 24–36 runs including launcher faults. All other 24 API levels rejected that simulation. Complete, rejection and disconnection labs recovered their initial states.
- In isolated synthetic CLI tests, the original tag started a single cleanup or a two-step group, with and without timings. A new process then reselected the same simulated device on a new transport and recovered the existing journal. All 12 combinations passed across beta.5 → beta.6, beta.5 → development and beta.6 → development. Both older versions lack protection metadata for an untimed group. Its rollback succeeded, but the development recheck correctly withheld confirmation. No device or network was used by these upgrade tests.
- [Android 14 AppOps](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51866721866/job/160354083335) on `6e065f6` passed measured CPU selection and the package-only allow → ignore → allow sequence with UID and Home unchanged. The process stayed alive under restriction. The three Linux-only checks passed in that job. It stopped later at the separate memory preflight.
- [Memory-only guest](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51872933698/job/160374165200) on `8852507`. On Android 14, the open ADB client and server, memory-only selection, required-package exclusion and both five-sample A/B/A cycles passed. One unused-package scan had no sustained finding. A subsequent scan confirmed it before the plan. The median of available memory increased by 963 and 956 MiB. Files cold launch medians in ms were 1022 / 1205 / 1298 and 1301 / 1235 / 1256. Both cycles were inconclusive for speed. Verified the package and Home through both read-only checks after each rollback and after a confirmed guest reboot. No pending receipt, fixture removed. Owner checks remain open. The successful boot had no saved ANR. Historical and multi-display cases have synthetic coverage.
- Earlier incomplete runs involved [an unconfirmed foreground](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51867681673), [a stricter calibration threshold than the scanner](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51869834019) and [two focus entries](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51871248940). The new test reads live display focus separately. A total of two entries alone cannot establish the cause. The Windows API 34 guest did not boot. Use a single targeted run only for a material new check, never rerun the generation matrix for this.

## Recovery constraints

- Single-app cleanup supports an explicit foreground profile. Reuse the same `--user N` through recovery. Timing, global settings, groups and storage remain scoped to user 0.
- Preserve the original quarantine helper source and NDK for existing receipts. A receipt pins the executable digest. Keep unverified entries, especially after an interrupted reservation. A short write can be resumed or cancelled only when ownership is established.
- Verify the original installation before confirming an old receipt. A stale step does not authorise a new write. Replan after any evidence change and record a new baseline after intervening operations.
- An updated factory application may have a hidden factory copy. Only a verified active package can establish the reason for archival. A missing resource alone cannot establish a reboot.
- Legacy AVD plans and single-use consent are bound to an authenticated console, guest identity, transport and boot. Recover interrupted global-scale changes with avd-status and avd-rollback. Leave conflicts unresolved. The launch flag alternative has no persistent setting.

## Brand and ADB setup

[ADB setup](../setup.md#prepare-adb) prefers the verified managed build, then compatible local ADB. When missing, it fetches pinned android-tools-static 36.0.1 and the host SBOM. `start.py setup-adb --source open` skips SDK lookup. Only `--source google` offers a new Google download when ADB is missing. Leave both decisions to the owner. Never include the tools cache in a release. See the [component review](../adb-licensing.ru.md) for SDK section 3.5, Windows Platform-Tools 37.0.1, the independent DLLs and limits on redistribution.

[Open ADB acceptance](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50396710038) at `9568af1` verified installation, cache, client and the listening server on native macOS 15 Intel and Apple Silicon (41 tests each) and Linux x86-64. Six additional Linux architectures ran `adb version` in QEMU user mode only. On both KVM guests the same verified server was observed at setup, boot and completion. Scans detected the disposable load, protected the required package and suggested cleanup only after its explicit unused declaration. Rollback, Home, replayed load and fixture removal passed.

The [Linux host check](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50398336260) at `f663b82` passed all 433 tests with an installed cache after an isolated mock correction. Recheck licences and provenance before changing pins or distributing binaries.

## Earlier compatibility and timing evidence

The [host workflow](../../.github/workflows/tests.yml) covers Python 3.12 on Ubuntu, Windows and macOS. The [KVM workflow](../../.github/workflows/beta-avd.yml) shares one guest for group timing and maintenance on API 25, 28, 30 and 34. ART uses a separate guest. The optional generations sweep includes API 10, 15, 19, 21, 23, 36 and 37. Review successful boot, inspection, timing and rollback separately. Avoid repeating a full sweep for individual failures.

- [Maintenance and ART](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50302770284) covered maintenance on API 25, 28, 30 and 34, ART on 34, inspection on 37. [Compatibility](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50304586515) covered API 19 and 23. On 23 the scale database changed without a confirmed WindowManager change. The trial restored and verified the original before testing the launch flag.
- [API 21](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50318840676/job/155215985357) and [API 36](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50318840676/job/155215985292) passed both KVM checks at `709d0c0`. On 21 WindowManager did not adopt the scale change. The trial reverted it before testing the launch flag and restored the initially absent setting after the fixture. On 36 package and animation recovery both passed with the original Home handler and no pending group.
- API 10 failed in the first matrix. The [targeted API 10 job](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50320046353/job/155220213422) at `9f1fd43` passed both catalog cycles and removal but failed the Settings check. [Settings only](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50321950431/job/155226831768) at `df9b8bc` passed all 18 launches with stable Home and Settings focus checks. The flag affects one launch. These series came from separate guests.
- Across all three APIs the catalog index reduced the median for launch, first draw and queries in both cycles. No metric passed both separation and timing recovery in both cycles. Settings timing ranges overlapped. Keep these observations specific to the workload. No generic app modification was introduced.
- [Application pressure](../pressure-trial.ru.md) and [scanner observations](../resource-scan.ru.md) cover Settings and DocumentsUI. [API 25](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50380022319/job/155429864484) lacked MemAvailable and used a lab-only file page estimate. [API 34](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50376055327/job/155415183946) showed more memory available after the competitor stopped. Neither established a stable improvement.

## Next acceptance step

Use [the physical protocol](../hardware-acceptance.md) only after the owner authorises hardware testing. Verify the exact candidate on an older phone or tablet, TV or box and a parked aftermarket head unit. Check each declared profile and workflow separately, including required functions, reconnection, rollback and power cycling. No physical acceptance, general performance promise or release candidate publication yet.
