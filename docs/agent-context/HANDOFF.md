# Androbolic handoff

## Current goal

Release 0.1.0-beta.4 from the tested pull request based on `b9aaaaa`. The [changelog](../../CHANGELOG.md) covers the release and the [maintenance guide](../maintenance.md) describes the recovery commands. Keep stable release decisions separate from beta preparation.

## What changed

- Single-operation approvals expire on use or replacement. Application checks bind the installation and recheck role information before writing. A manual enabled-state change can be reviewed and archived.
- Recovery can restore independent steps after a package update or kernel restart. A group with a verified stale step stays pending until explicit archival. Unexpected conflicts still stop recovery. Power saving allows restoration of a matching recorded animation scale.
- Kernel actions check the encoded ADB requests in both directions. CPUFreq recovery requires the original boot. Measurements reject an intervening operation across single and grouped trials.
- Local backup publication checks the staged data again. Quarantine recovery verifies the final Downloads entry and can cancel a verified partial copy. After a firmware change, archival requires a matching local backup and explicit confirmation. Archival leaves files on the device unchanged.

## Verified on the beta.4 working tree

- `python -B -m unittest discover -s tests -v` exited 0 on Windows with Python 3.13.17 (297 passed, three Linux-only skips) and on Debian with Python 3.13.5 (300 passed, no skips). The suite includes 22 new test methods. The Linux input files matched the working tree byte for byte.
- Both platforms passed `batch.py simulate --api-level 24 --launcher-failure`, `batch.py plan --api-level 37`, `start.py demo` and the complete, reject and disconnect lab scenarios. The lab reported the original state in each synthetic scenario.
- Bash parsed nine device scripts. A simulated package change accepted matching evidence and rejected a different UID, update time or role digest.
- The pinned Android NDK r27d built the helper twice for arm64-v8a, armeabi-v7a, x86_64 and x86. Each pair matched byte for byte. The native execution tests ran on Linux.

## Recovery and remaining acceptance

Keep the original helper source and NDK for active quarantine receipts. Recovery checks the pinned digest. A legacy helper lacks partial-copy cancellation. Unknown file ownership or insufficient room for recovery metadata can still require manual review.

The [test matrix](../../.github/workflows/tests.yml) covers Python 3.12 on Ubuntu, Windows and macOS. The [Android workflow](../../.github/workflows/beta-avd.yml) uses three disposable Android 14 emulators to exercise maintenance, group measurements and ART against the PR head and again on main. The [first PR matrix](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50255866792) and [three emulator jobs](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/50255866758) passed at `c80d9e8`. The expanded acceptance also checks cancellation of a short copy on its reserved inode. A matching HOME resolver leaves functional status unchecked. Use the workflow results for the final commit when assessing a release.

Follow the [physical-device protocol](../hardware-acceptance.md) on an older device before a stable release. Verify protected functions, same-device timings and rollback after reconnect and power cycling. No physical speed improvement or OEM profile has been validated for this release.
