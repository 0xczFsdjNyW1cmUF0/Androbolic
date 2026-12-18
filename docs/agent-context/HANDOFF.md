# Androbolic handoff

## Current goal

Prepare 0.1.0-beta.5 from beta.4 (`e9abc9a`). The [changelog](../../CHANGELOG.md) covers the candidate and the [maintenance guide](../maintenance.md) describes the recovery commands. Publication and stable qualification remain separate decisions.

## Recovery constraints

- Single-app cleanup supports an explicit foreground profile. Reuse the same `--user N` through recovery. Timing, global settings, groups and storage remain scoped to user 0.
- Preserve the original quarantine helper source and NDK for existing receipts. A receipt pins the executable digest. Keep unverified entries, especially after an interrupted reservation. A short write can be resumed or cancelled only when ownership is established.
- Verify the original installation before confirming an old receipt. A stale step does not authorise a new write. Replan after any evidence change and record a new baseline after intervening operations.
- An updated factory application may have a hidden factory copy. Only a verified active package can establish the reason for archival. A missing resource alone cannot establish a reboot.

## Verification

The beta.4 suite had 300 methods. The candidate adds coverage for device binding, grouped recovery, trial histories, old Android tools and storage faults. Run `python -B -m unittest discover -s tests -v`. The native fixture also exercises zero-byte and partial marker writes under Linux file-size limits. Three tests require Linux, including the native and descriptor fixtures.

The [host workflow](../../.github/workflows/tests.yml) covers Python 3.12 on Ubuntu, Windows and macOS. The [KVM workflow](../../.github/workflows/beta-avd.yml) checks the selected commit on API 25, 28, 30 and 34. Each version exercises app cleanup and group recovery. Older systems must reject unsupported actions. API 34 also checks repeatable builds for all four helper ABIs and runs ART on a dedicated emulator. Review both workflow results on the exact candidate before release.

During development, the [first matrix](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50271396533) exposed an API 25 startup problem and an API 28 directory-access failure. The [next matrix](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50273606171) verified API 25 group rollback and API 28 quarantine, and exposed missing SHA-256 tooling on API 25. Check all nine jobs in the [candidate runs](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/workflows/beta-avd.yml?query=branch%3Acodex%2Fandrobolic-beta-5). The group checks cover HOME resolution. Actual functions remain unchecked.

## Physical acceptance

Follow the [physical-device protocol](../hardware-acceptance.md) on an older device before a stable release. Verify foreground profile selection, protected functions, same-device timings and rollback after reconnect and power cycling. No physical speed improvement or OEM profile has been validated for this candidate.
