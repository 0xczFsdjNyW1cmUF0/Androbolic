# Androbolic handoff

## Current state · 2026-12-07

Androbolic has a guided launch for Windows, macOS and Linux. A local agent handling only the repository URL follows [AGENTS.md](../../AGENTS.md) to run **start.py discover**. The launcher finds a compatible ADB or prepares it in a per-user cache, lists ADB transports and advertised Wi-Fi services, then accepts the owner's choice through **start.py inspect ID**. It verifies the chosen transport and runs the read-only batch. Android still controls authorisation. [Setup](../setup.md) documents the steps and local pairing prompt.

On Windows with Python 3.12.14, **python -B -m unittest discover -s tests -v** passed all 42 tests. The startup tests exercise the selected USB transport with other devices present, transitions after USB authorisation and Wi-Fi autoconnect, pairing and connection ports, and cached ADB installation. **batch.py simulate --api-level 24 --launcher-failure** restored the launcher, and **batch.py plan --api-level 37** reported `live_writes: false`. A Windows smoke test downloaded official ADB 37.0.3 into a temporary cache and verified reuse. **start.py discover** returned an empty list with the laptop's real ADB. No Android device was changed. Mac and Linux checks are pending.

The JSON catalogue records 42 researched features. The CLI exposes catalog, probe and offline plan. Status and capability checks are separate and all plans report live_writes=false.

## Next working milestone

Run the published agent-by-link flow after the change is released. On a physical TV or head unit, verify discovery, first-time authorisation, selection with multiple visible devices, and the read-only report. Save a sanitised report for the first device profile. Before a live mutating trial, close durable-transaction, transport-pinning and verified-build gaps. The current batch pins a transport ID and verifies it around the report. An ADB server restart can recycle transport IDs.

Version-specific batch mode covers API 24–37. Tests exercise full rollback on synthetic API 24–36. API 37 and unknown releases remain read-only. The GitHub CI matrix is configured for Windows, Linux and macOS.
