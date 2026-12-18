# Androbolic handoff

## Current goal

Extend published beta.5 (`c8736d0`) across Android generations on `codex/androbolic-beta-generations`. Keep VERSION at beta.5 pending a release decision. [Generation plans](../android-batches.md) cover API 1–37, with read-only legacy inventory, device and task checks and a dedicated legacy emulator experiment. The [maintenance guide](../maintenance.md) covers ordinary recovery. No physical device is part of this milestone.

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

Subsequent local work addressed the missing toolbox commands on API 15, missing printf on 21 and active_user_id in the Android 16 role dump. Guard every identity and scale read by both exit code and exact value. API 15 completed 18 Back/reopen launches on WHPX with no persistent changes. Keep this mode separate from cold starts. Verify the API 36 package guard again on an emulator. These changes have no new KVM run.

The Windows run of `python -B -m unittest discover -s tests` with Git sh available completed 359 tests with 3 platform skips. A separate local API 21 AVD passed inventory, memory diagnosis and early cleanup rejection. The second cold start timed out before the scale trial. A separate functional check verified the Settings write, unchanged WindowManager, exact scale restoration and removal of the temporary fixture. No API 21 timing conclusion is available.

On API 10 the local AVD passed inspection, memory diagnosis, early cleanup rejection and the shell guard. A single flagged launch succeeded, but the control series timed out inside Android and returned Home. Do not count it as a valid timing series. Only a disposable guest launch gets a longer ADB deadline. No pending recovery remained on the three local guests.

## Focused application trials

The `[app-trials]` branch push selects API 10, 21 and 36 only. Each guest runs the system trial and a separate [catalog benchmark](../catalog-trial.ru.md). The latter uses a private indexed copy, checks the output against a host reference, and measures launch, content draw and subsequent queries independently. A real API 10 emulator on Windows verified APK installation, an equal result checksum before, during and after indexing, exact restoration of the source hash, zero extra bytes and uninstallation. WHPX reported launch timeouts, so the local rehearsal is functional evidence only.

## Physical acceptance

Follow the [physical-device protocol](../hardware-acceptance.md) on an older device before a stable release. Verify foreground profile selection, protected functions, same-device timings and rollback after reconnect and power cycling. No physical speed improvement or OEM profile has been validated for this candidate.
