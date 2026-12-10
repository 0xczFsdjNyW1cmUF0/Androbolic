# Androbolic handoff

## Current goal

Make older Android devices more responsive through reversible cleanup. Diagnostic reads prepare the change and provide a baseline. The English and Russian README and setup guides describe the first cleanup flow.

[PR #3](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/pull/3) merged as `4fecb737`. Ubuntu, macOS and Windows all passed in both the final pull request run and the post-merge run.

The [optimisation roadmap](../landscape.md) tracks OEM cleanup, version and firmware-specific profiles, batch recovery and measurable tuning. The project uses Apache-2.0 for its original materials. See the [licensing notes](../licensing.md).

The trial workflow binds an owner-timed scenario and baseline to a confirmed cleanup plan. It supports a reboot control, a post-change check and optional remeasurement after rollback. Cleanup can protect exact package names and record the functions the owner needs to test. The offline report omits the private baseline description, device binding and receipt. The installed [skill](../../skills/androbolic/SKILL.md) and offline demo use the same launcher.

## Workflow

The public launch instructions guide the assistant through discovery, device selection and a read-only checkup. After first-time Wi-Fi pairing, refresh the list for the connected device. The owner approves one optional third-party app before live cleanup.

Use `start.py cleanup-plan ID [PACKAGE]`, `start.py cleanup ID PACKAGE --confirm PLAN_ID` and `start.py rollback ID RECEIPT`. The selected transport, device identifiers, build, foreground user, app installation and enabled state are checked at the write boundary. A local SQLite journal stores the pre-change values before writes. An interrupted or uncertain change leaves an active receipt. Verified rollback closes the receipt and retains the most recent restored plan for diagnosis. System and manufacturer packages flagged by diagnostics remain under review for their exact firmware. Offline batch planning and simulation retain their original scope.

## Verification

On Windows with Python 3.13.17, CLI tests cover exact default and explicit-enabled recovery, Home check failure, uncertain recovery after transport loss, reconnecting to the same hardware, rejecting a different device or changed app, protecting one or several holders of a role, and recognising Android TV launcher entries. `python -B start.py discover --wait 0` reached the local ADB server and returned an empty device list. The code review findings were checked against the revised implementation and tests.

A controlled comparison ran the same PowerShell command under both backends. Elevated Windows sandbox exited 1 with `app runtime provisioning service is unavailable; refusing helper fallback`. MXC exited 0 with `SHELL_OK`. MXC's default network policy blocked GitHub. A temporary workspace profile with GitHub in the proxy allowlist allowed Git access and still blocked an unrelated domain. No Windows, registry or global Codex settings were changed.

An anonymous clean clone of published `main` passed 62 tests and returned an empty physical device list with the default discovery window. In the MXC profile, a fresh agent received just the public launch link in an empty directory, cloned `main` at `4fecb737`, then found one read-only synthetic Android. After the test owner's numbered selection, the same agent ran `inspect`, listed cleanup candidates, prepared the package-specific plan and asked for final approval. The clean checkout and three turns were verified from the session events. No cleanup or rollback command was sent.

The local suite passed 73 tests with `python -B -m unittest discover -s tests` on Windows. The new synthetic ADB coverage includes baseline binding, reboot comparability, function checks and package recovery. The offline demo also exercises automatic rollback on an injected Home failure. The skill passed the bundled validator. A fresh Codex session invoked the installed `$androbolic` from an isolated checkout and ran the demo without discovering a device.

## Acceptance still open

- On a physical older device, exercise USB and Wi-Fi discovery, app selection, disabling, rollback after reconnect, and verification after Android power cycling. Capture a sanitised before/after timing on a repeatable task to see whether cleanup improves responsiveness.
- Establish and test per-build rules for the first optional preinstalled package. A package name or a community report alone does not qualify it.
- Repeat the bare-link acceptance on a physical Android when one is connected.
