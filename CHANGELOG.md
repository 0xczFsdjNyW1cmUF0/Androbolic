# Changelog

[Русский](CHANGELOG.ru.md) · [Current version](VERSION)

## 0.1.0-beta.12

Development snapshot. [Six-profile acceptance](docs/retention-active.ru.md) remains open.

- On [older devices](docs/guide.md#compare-workloads-on-older-android), use the same launcher to compare visible reloads before a lighter workload, during the trial and after restoring the original content. Offline `workload-check --reload-counts` keeps owner observations separate from measured process restarts. Add `--repeat-reload-counts` to check a second cycle independently.
- The guide separates restart counts from timings. Reporting a required function failure after a change stops recording before the first switch, leaving the receipt available for approved recovery.
- [App retention](docs/retention.md) follows the same task and main process over 20 unforced returns. It separates confirmed low-memory exits, other causes and missing evidence.
- `guide --symptom reload` can use a retention baseline. One approved package change stays bound to the protected apps, original installation, boot and recovery journal.
- `retention-report` checks the reduction against both the initial workload and replay after rollback. Separate results show whether every loaded return recorded memory pressure and whether required functions such as notifications and sync worked.
- In [Android 14 emulator trials on Debian](docs/retention-trial.ru.md), disabling the test service reduced restarts in both cycles of four out of eight series. All 16 rollbacks were verified. The full local check stopped because a replay had no restarts to compare against.
- The [active background trial](docs/retention-active.ru.md) now checks whether the service is doing work during the foreground task and again before each return. Separate results cover interrupted trials and measurements excluded for interference.

## 0.1.0-beta.11

Beta testing continues after the internal RC1 build. The [Android 14 trials](docs/app-return-trial.ru.md) verified two rollbacks after controlled process removal. They did not establish a consistent speedup. Android 7.1 stopped before the package change.

- [Combined diagnostics](docs/guide.md#launch-in-app-work-and-switching-under-low-memory) check sustained CPU use and an optional app's memory share during low memory.
- [Three-activity measurements](docs/repeatable-trials.md#three-activities-in-one-trial) bind launch, work and switching to one reversible trial. Earlier single-activity reports remain readable separately.
- [Returns after process loss](docs/guide.md#if-the-app-reloads-on-return) track process changes, Android low-memory reports and first-action time. Both apps stay protected throughout the trial.

## 0.1.0-rc.1

Internal test build. Preserve the journal, backups, previous sources and NDK for pending quarantine operations before upgrading.

[Beta builds 7–10](docs/milestones.md) have distinct source commits and checks. RC1 covers recovery from old journals. The emulator harness measures launch, the next screen and switching between existing tasks separately.

- [Guided trials](docs/guide.md) use `guide` to check for unfinished recovery, retain protected apps and functions, and review current load alongside previous measurements. Changes still need a new plan and owner approval. Before application the tool checks the original state and rehearses writing, reading and closing a journal entry.
- `trial-history` compares alternatives in a selected folder and retains incomplete and unsuccessful cycles. Set an optional `--min-gain-percent` before the first measurement. Review the active change with `trial-decision`.
- `--system` adds I/O pressure, swap, power and thermal observations to RAM and CPU readings. Conflicting conditions prevent a recommendation. Use `observe` or `--observe-seconds` to track storage counters, swap activity, charge and newly reported low-memory exits over a separate interval.
- Try lower-memory workloads and compare a manual reversal with `workload-check`. Use `--format en` or `--format ru` for a concise local summary. JSON remains the default. The `box` profile checks HDMI output. New tasks include `reference` and `resume`. Use `firmware-catalog` for sourced guest observations.

- Set a minimum gain, timing uncertainty and test conditions before a trial. [Compare independent cycles](docs/repeatable-trials.md) offline with `trial-series`. Keep inconclusive and slower results visible.
- Recheck the latest restored package, setting or group after reconnect. Use `rollback-check` with a receipt alone, or `trial-recheck` with saved observations for a boot comparison. Report fresh owner checks separately.
- Reject ambiguous measurement files and inconsistent package state. Preserve the required apps, functions and Home information for group recovery checks even without timings.
- Add device and workload checks to timing reports and recovery rechecks. Missing observations stay visible in every phase.
- Separate Android's saved unresponsive-app snapshot from live windows. Stop the scan when the current focus cannot be verified.

## 0.1.0-beta.6

- Choose a device type and a reuse task with `inspect --device-type` and `--purpose`. The [diagnostic plans](docs/android-batches.md) cover API 1–37. Ordinary changes stay limited to supported operations on API 24–36. The separate legacy benchmark is for disposable emulators.
- [Find sustained background load](docs/maintenance.md#identify-background-load) with `resource-scan` on foreground user 0. Protect required apps and functions. A scan can suggest a plan. Disabling an app still requires an explicit unused declaration for that suggestion, a fresh plan and the owner's approval.
- Capture optional RAM and pressure readings with `trial-record --resources`. Compare the same task before a change, after it and after rollback. Emulator runs distinguish cold launches, in-app work and shorter transitions. Performance on physical devices remains unverified.
- Withhold background suggestions if either window focus or active activities cannot be verified. Exclude apps visible on another screen.
- Improve shell compatibility on older systems and recognition of Android 16 role holders. Check the effective animation state and restore the original value if a legacy emulator ignores the requested setting.
- [Prepare ADB](docs/setup.md#prepare-adb) using compatible local tools or the pinned open-source build. Verify the archive, selected binaries and component inventory. Downloading Google's archive requires a separate interactive choice. Added the [brand policy](docs/brand-policy.md) under the existing Apache 2.0 licensing model.
- **Before updating**, keep the original checkout and NDK for any open quarantine receipt. Restoring those files needs the matching helper.

## 0.1.0-beta.5

- Use `--user N` to clean up one optional app in an explicitly selected foreground profile. Verify the selected ADB transport even when two devices report the same serial.
- Compare installation and update timestamps independently of time zones when Android provides machine-readable values. Recheck roles without treating a change to the inventory hash as a role change. Require confirmation for legacy recovery records without installation metadata.
- Bind group approval to the reviewed firmware evidence and invalidate it after another operation. Record a fresh baseline after an intervening operation, including an archived one.
- Restore independent steps when a factory app changes, the kernel restarts or an untouched resource becomes unavailable. Recheck power saving before writing an animation scale. Recognise equivalent spellings of the original scale and preserve evidence of manual changes.
- Recheck the published backup and calculate SHA-256 locally on older Android systems without `sha256sum`. Record reverse moves before dispatch. Preserve unknown files after an interrupted reservation. Keep the original source and NDK for existing quarantine receipts.
- Exercise cleanup and group recovery on Android 7.1, 9, 11 and 14 with KVM. Quarantine setup requires API 26 or higher. ART writes remain exclusive to a dedicated disposable Android 14 emulator.

## 0.1.0-beta.4

- Bind single approvals to one use and the latest plan. Recheck Android roles, application UID and update time before changing optional apps. Allow reviewed archival after an independent enabled-state change.
- Recover independent group steps after a package update or kernel reboot. Keep stale steps visible until explicit archival. Restore recorded animation scales even when power saving temporarily hides their effect.
- Check both kernel commands against the ADB request limit and bind CPUFreq writes to the original boot. Reject restored measurements after an intervening operation.
- Verify local backup publication, recheck Downloads after interrupted recovery and let the new helper cancel an identified partial quarantine copy. Firmware changes require explicit archival with a matching local backup.
- Keep the original checkout and NDK for existing quarantine receipts. A new helper cannot replace a binary pinned by a previous release.

- Timing reports require matching boot markers for a faster or slower result and compare the restored median with the original reference range.
- Added a physical-device protocol for performance, compatibility and rollback checks.
- Group plans can bind a baseline and record timings after application and rollback under the same receipt. Each measurement checks the recorded group state.

## 0.1.0-beta.3

- After an ADB disconnect, retrying quarantine rollback resumes a partial copy or reconciles two verified copies.
- Rollback verifies the restored original before removing a leftover `.retired-*` file and its directory. The operation closes once the cleanup is verified.
- If a copy cannot be identified safely, Androbolic preserves it for manual review. Keep the verified local backup until recovery is complete.

## 0.1.0-beta.2

- Fixed the Android Downloads backup and quarantine helper verification when the shell closes extra file descriptors. Helper installation now sends smaller requests over the selected ADB transport. Verified helpers are published atomically without hard links or replacing an existing file.
- Added verified copy-and-remove recovery for Android storage that does not support no-replace rename.

## 0.1.0-beta.1

- Added ordered Android group application and reverse recovery with one-use plan confirmation, a durable receipt and separate archive for a verified firmware change.
- Added exact-firmware cleanup of optional factory packages and dedicated ad packages with a reviewed local profile. No OEM profiles are bundled.
- Added one-app ART trials on disposable Android 14–16 emulators with whole-snapshot restoration. ART assessment on ordinary Android remains read-only.
- Added automatic quarantine-helper build and installation using an existing local NDK. Recovery reuses the saved digest and can rebuild the same helper.
- This beta is for compatibility testing. Device compatibility, recovery and repeatable performance measurements are required for stable release.

## 0.1.0-alpha.1

- First numbered development build. Device discovery, optional app cleanup, measurements and single-action recovery form the baseline.
- Added the offline batch lab for firmware package and ad changes, Private DNS, ART, freezer, memory and I/O. It verifies reverse recovery and tests rejected changes or transport loss.
- The lab also tests non-overwriting file quarantine and recovery. No measured improvement on physical hardware is claimed for this build.
- Added a quarantine CLI bound to a verified native helper, a local backup and an exact file snapshot. The latest confirmation works once, and a fresh invocation can retrieve recovery after a lost response. Automatic helper provisioning is still open.
- Added experimental single-action strict Private DNS, a freezer setting and compatible memory or lab-disk I/O changes to the recovery CLI.

## From alpha to release

| Version | What qualifies |
| --- | --- |
| `0.1.0-alpha.N` | Development milestones with their documented implementation, simulator coverage and known limits. Increase `N` for the next numbered build. |
| `0.1.0-beta.N` | The planned workflows are wired to the product. Review and simulator checks pass and documented physical-device acceptance can start. |
| `1.0.0` | The advertised targets have passed device acceptance, recovery and repeatable performance validation for the supported workflows. |

Change [VERSION](VERSION) and both changelogs together. The CLI reads `VERSION`. A numbered working-tree build and a published Git tag are recorded separately.
