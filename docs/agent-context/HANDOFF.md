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

The development run of `python -B -m unittest discover -s tests` on Windows completed 348 tests with 3 platform skips. The focused run additionally checked interrupted recovery, approval replay after a failed launch, duplicate samples, catalogue boundaries and ambiguous OEM evidence. Use the exact revision's CI for final host and guest results.

The [host workflow](../../.github/workflows/tests.yml) covers Python 3.12 on Ubuntu, Windows and macOS. The [KVM workflow](../../.github/workflows/beta-avd.yml) shares one guest for group timing and maintenance on each API 25, 28, 30 and 34. ART uses a separate guest. The optional generations sweep includes API 10, 15, 19, 21, 23, 36 and 37. Review successful boot, inspection, timing and rollback separately. Avoid repeating a full sweep for individual failures.

The [first sweep](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50302770284) at `fd0f41a` passed combined maintenance on API 25, 28, 30 and 34, ART on 34, and inspection on 37. Two View animation rounds on 25 and 34 shortened the transition and returned to baseline. Settings TotalTime ranges overlapped on all four. Functional checks remain open. The [host run](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50302770268) passed 348 tests on Ubuntu, with 3 platform skips on Windows and 5 on macOS.

API 10 reached ADB but did not report boot completion. API 15 and 19 rejected the launch command. API 21 lost a read marker. API 23 recorded a new scale without confirming WindowManager. API 36 rejected unverifiable roles. The follow-up handles these cases, retains the role denial and checks the actual reason for blocked operations. Review the [compatibility jobs](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/workflows/beta-avd.yml?query=branch%3Acodex%2Fandrobolic-beta-generations) separately from the first sweep.

## Physical acceptance

Follow the [physical-device protocol](../hardware-acceptance.md) on an older device before a stable release. Verify foreground profile selection, protected functions, same-device timings and rollback after reconnect and power cycling. No physical speed improvement or OEM profile has been validated for this candidate.
