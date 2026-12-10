# Androbolic handoff

## Current goal

Make older Android devices more responsive through reversible cleanup. Diagnostic reads prepare the change and provide a baseline. The English and Russian README and setup guides describe the first cleanup flow.

[PR #4](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/pull/4) merged as `db5ff099`. Ubuntu, macOS and Windows all passed on the [PR run](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/48555937445) and on [published main](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/48560006187). GitHub cancelled the first queued macOS job after 15 minutes. Its rerun passed before merge.

The [optimisation roadmap](../landscape.md) tracks OEM cleanup, version and firmware-specific profiles, batch recovery and measurable tuning. The project uses Apache-2.0 for its original materials. See the [licensing notes](../licensing.md).

The trial workflow binds an owner-timed scenario and baseline to a confirmed cleanup plan. It supports a reboot control, a post-change check and optional remeasurement after rollback. Cleanup can protect exact package names and record the functions the owner needs to test. The offline report omits the private baseline description, device binding and receipt. The installed [skill](../../skills/androbolic/SKILL.md) and offline demo use the same launcher.

## Workflow

The public launch instructions guide the assistant through discovery, device selection and a read-only checkup. After first-time Wi-Fi pairing, refresh the list for the connected device. The owner approves one optional third-party app before live cleanup.

Use `start.py cleanup-plan ID [PACKAGE]`, `start.py cleanup ID PACKAGE --confirm PLAN_ID` and `start.py rollback ID RECEIPT`. The selected transport, device identifiers, build, foreground user, app installation and enabled state are checked at the write boundary. A local SQLite journal stores the pre-change values before writes. An interrupted or uncertain change leaves an active receipt. Verified rollback closes the receipt and retains the most recent restored plan for diagnosis. System and manufacturer packages flagged by diagnostics remain under review for their exact firmware. Offline batch planning and simulation retain their original scope.

## Verification

On Windows with Python 3.13.17, CLI tests cover exact default and explicit-enabled recovery, Home check failure, uncertain recovery after transport loss, reconnecting to the same hardware, rejecting a different device or changed app, protecting one or several holders of a role, and recognising Android TV launcher entries. `python -B start.py discover --wait 0` reached the local ADB server and returned an empty device list. The code review findings were checked against the revised implementation and tests.

A controlled comparison ran the same PowerShell command under both backends. Elevated Windows sandbox exited 1 with `app runtime provisioning service is unavailable; refusing helper fallback`. MXC exited 0 with `SHELL_OK`. MXC's default network policy blocked GitHub. A temporary workspace profile with GitHub in the proxy allowlist allowed Git access and still blocked an unrelated domain. No Windows, registry or global Codex settings were changed.

After the merge, a fresh agent in the MXC profile received just the public launch link in an empty directory, cloned `main` at `db5ff099` and listed one read-only synthetic Android TV. After the test owner's numbered choice and app selection, the agent ran `inspect` and prepared a package-specific `cleanup-plan` with Home and media checks. The checkout remained clean. No cleanup or rollback command was sent.

The local suite passed 73 tests with `python -B -m unittest discover -s tests` on Windows. Synthetic ADB coverage includes baseline binding, reboot comparability, function checks and package recovery. GitHub CLI installed `androbolic` from the public repository pinned to the merge commit. The installed instructions matched published `main`. A fresh Codex session read the installed `SKILL.md` and ran `start.py demo` with exit code 0 without connecting to Android. The demo exercises both owner-requested and automatic recovery after a failed Home check.

## Acceptance still open

- On a physical older device, exercise USB and Wi-Fi discovery, app selection, disabling, rollback after reconnect, and verification after Android power cycling. Capture a sanitised before/after timing on a repeatable task to see whether cleanup improves responsiveness.
- Establish and test per-build rules for the first optional preinstalled package. A package name or a community report alone does not qualify it.
- Repeat the bare-link acceptance on a physical Android when one is connected.

## Documentation refresh

Both READMEs lead with reversible cleanup. The public link starts the first run on its own. Installing the optional skill provides a named entry point for repeat use. Both languages link to the current setup, offline demo, measurements, recovery and the scope of version-specific plans. The docs describe package inventory for review separately from the live cleanup plan. The sample timings in the demo and the fictional head-unit report are labelled.

Checked the 24 Markdown files for 165 local links and 41 fragments. The full Windows test suite passed 73 tests. The documented offline demo and representative batch, catalogue and simulator commands exited 0. Installed `androbolic` from published `main` using the documented project-scoped GitHub CLI command in a disposable checkout.

## Cleanup shortlist

`cleanup-plan ID` now lists enabled third-party apps with a phone or TV launcher activity. The read-only shortlist checks Home resolution and excludes Home providers, known protected names, system packages, Android role holders on API 29+ and navigation handlers. The exact package plan still checks protected components. An active recovery receipt is returned before the shortlist probes run.

The launch instructions keep the package shortlist separate from diagnostic matches. The cleanup guides include owner checks for phones, TVs and aftermarket head units. Rollback confirms enabled-package inventory even when the exact original state is already present. It reports Home verification separately from owner checks. An interrupted Home check leaves the receipt recoverable without a second package write.

Both READMEs offer a local assistant launch, a portable prompt, an optional Agent Skills folder with its own Apache 2.0 license, and a terminal workflow. The full Windows suite passed 78 tests, including the shortlist and recovery regressions. Stock Android Emulator attempts did not complete a live cleanup in this environment. Hardware compatibility and performance remain open.

## Review fixes in the working tree

The public CLI issues fresh device choices on each explicit discovery. ADB authorisation and Wi-Fi autoconnection can still complete between discovery and the next command. Linux reports inaccessible USB devices even when the serial is missing. Batch planning uses the second SDK reading if the first is unavailable.

Package inventory accepts the Android framework entry. Role checks require a complete RoleManager dump for user 0. Cleanup excludes camera intent handlers and camera-button receivers. After an Android update or app replacement/removal, the owner can review the device and archive the stale local receipt. Archived receipts are kept separately from verified restores. Both maintenance guides describe the command.

The offline demo also runs the production cleanup and rollback functions against an in-memory Android and temporary SQLite journal. The public CLI regression uses package names observed on HiOS and exercises discovery, inspection, selection, disabling, reconnection and rollback. A physical-device run remains open.

On Windows with Python 3.13.17, `python -B -m unittest discover -s tests` passed 89 tests. The standalone `python -B start.py demo` restored the original package state and Home handler. A separate review checked receipt retention for hidden apps, API 36 camera actions, the hardware camera button and apps that only call an external camera.
