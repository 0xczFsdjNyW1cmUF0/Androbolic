# Androbolic handoff

## Current state · 2026-12-07

Local preview on main for Windows, macOS and Linux with local ADB. The existing diagnostic snapshots and comparisons are joined by a real-device candidate plan. All real candidates are review-only. A synthetic device exercises one-package disable/restore, a window-animation tweak, and forced launcher-check failure with rollback. Used receipts cannot be replayed in the simulator. The release includes the guidance and credits in [maintenance](../maintenance.md).

Thirty-one synthetic tests, including the version matrix and repeatable recovery for API 24–36, cover snapshots, candidate detection and mandatory batch rollback, including reverse order, partial failure, and a failure after writing the recovery receipt. English and Russian README files describe the same preview. Both simulator commands completed with exit code 0. Local ADB responded but listed no attached devices. The live plan and any firmware compatibility remain unverified on hardware. No Android device was changed.

The JSON catalogue records 42 researched features. The CLI exposes catalog, probe and offline plan. Status and capability checks are separate and all plans report live_writes=false.

## Next working milestone

Connect the owner's Android TV or head unit and run **debloat.py plan** only. Save a sanitised report for the first device profile. Before a live mutating trial, close durable-transaction, transport-pinning and verified-build gaps. Verify on physical hardware and then decide which change can be enabled first. Preview distribution can start with the read-only scanner and simulator.

Version-specific batch mode covers API 24–37. Tests exercise full rollback on synthetic API 24–36. API 37 and unknown releases remain read-only. The GitHub CI matrix is configured for Windows, Linux and macOS.
