# Milestones after beta.6

[Русский](milestones.ru.md) · [Trial guide](guide.md) · [Published releases](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/releases)

Committed milestones link to their version commits. A build in progress links to its local version file. From the selected checkout run `python3 start.py --version` and `python3 -B -m unittest discover -s tests` on a host that permits temporary SQLite databases. In the shared lab follow the [test levels](../AGENTS.md#test-selection-on-the-shared-lab) and run discovery on Debian. Other Windows environments require Git sh on PATH for shell tests. Use a fresh checkout for each build. Preserve the journal and backups for unfinished operations.

| Build | Source | Verify |
| --- | --- | --- |
| 0.1.0-beta.7 | [e26b1ed](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/tree/e26b1eda4b8649c63a68aa376e1ecdc2d845eec9) | Compare variants, review the live receipt and retain a regression. |
| 0.1.0-beta.8 | [e3d5a93](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/tree/e3d5a937da32fe29988c1f27df42863647f3580a) | Compare system observations over equal intervals. |
| 0.1.0-beta.9 | [f4c4c2d](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/tree/f4c4c2d86fc6ef174b2ed0a3bb9557b35717980b) | Plan a lighter task and distinguish a guest observation from a physical build. |
| 0.1.0-beta.10 | [41ad327](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/tree/41ad327b7d5f116d2c81fe9e39ea061921820e1e) | Rehearse recovery, interrupt a synthetic write and reconnect. |
| 0.1.0-beta.11 | [2d124ee](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/tree/2d124ee13133e58f2281ed4b0675f5660b559b0c) | [Compare a resident return and a restored task](repeatable-trials.md#return-after-process-loss-and-first-action). Check the first action and rollback in both cases. |
| 0.1.0-beta.12 | [Source version](../VERSION) | [Count unforced restarts](retention.md) under memory pressure across two reversible trials. |

## Beta 7

Reproduce the delay. Use `performance ID --symptom memory` to identify a signal and `resource-scan` to check a suspected consumer over several samples. Set the minimum gain in milliseconds, optional percentage and timing uncertainty on the baseline. Keep all [independent cycles](repeatable-trials.md) for a task in a private folder. Use `trial-history HISTORY` offline and `trial-decision ID BEFORE AFTER --history HISTORY` during a fresh trial outside this folder.

Advice to consider keeping a change requires two or more successful, restored cycles of the preferred option, a comparable new trial and a matching current receipt, build, installation and protections. The owner checks all required functions and decides. Local records are unauthenticated. See `test_decisions`, `test_trial_history` and `test_trial_series`.

## Beta 8

Use `resource-scan ID --system` to look for competing work, low memory, I/O waits, storage pressure and heat. A CPUFreq plan needs a supported, already writable policy. Leave thermal protections and frequency limits intact. Use `runtime-profile ID --package PACKAGE` for Dalvik and ART observations. A launch flag trial on API 9–23 or an ART snapshot experiment on API 34–36 requires a dedicated disposable emulator.

Use `observe ID --seconds 60` while repeating the task. For [a measured trial](guide.md) add `--observe-seconds 60` only to the baseline. Repeat the workload for this extra interval after timing each phase. Keep screen, network, power, load and transport comparable. Repeat the optional `--watch-package PACKAGE` in every phase. This needs a unique user 0 installation on API 30–36. New [low-memory exit reports](https://developer.android.com/reference/android/app/ApplicationExitInfo#REASON_LOW_MEMORY) can arrive late. Missing entries cannot exclude an eviction. The reader supports per-field [Android 11](https://github.com/aosp-mirror/platform_frameworks_base/blob/android-11.0.0_r1/core/java/android/app/ApplicationExitInfo.java#L947-L965) and 12 records and compact [Android 13–16](https://github.com/aosp-mirror/platform_frameworks_base/blob/android-14.0.0_r1/core/java/android/app/ApplicationExitInfo.java#L1209-L1239) records. An incomplete record, conflicting reasons, a lost entry or a change to an earlier reason leaves the count unknown.

Average completed read and write times come from [block device statistics](https://docs.kernel.org/admin-guide/iostats.html). Only `data_device` identifies a direct data volume. `single_block_device` covers the only recognised device. Neither measures application latency. Swap counts are in pages and zRAM changes in KiB. Resets and missing data remain unknown. Compare the [charge counter](https://developer.android.com/reference/android/os/BatteryManager#BATTERY_PROPERTY_CHARGE_COUNTER) in µAh only over equal discharging intervals of at least 60 seconds with stable starting conditions. Initial battery levels may differ by up to five percentage points and temperature by up to 2 °C. These comparison limits cannot establish energy savings. See `test_observation`, `test_runtime_profile` and `test_system_profile`.

## Beta 9

Use `batch.py plan --api-level 10 --ram-mib 256 --device-type box --purpose playback`. Offline RAM estimates and measured MemTotal guide workload size. Check HDMI output on a box and HDMI input on a TV. Keep device and workload checks together. Use a head unit only while parked. Inspect CPU architecture, active cores, ABI and storage hints separately. The name sda alone cannot identify the storage technology.

Try a lookup in a lighter local reference index or a return to the same open document. Use `--purpose reference` or `--purpose resume`, respectively. Record reloads separately. Compare the original task, alternate task and original again using `workload-check`. Manual restoration needs owner confirmation.

`firmware-catalog` lists seven sourced emulator observations. It contains no qualified physical firmware. Use `firmware-review` for a local evidence library. Offline planning covers 37 API levels, 12 classes including unknown, ten workloads and three RAM bands. These 13,320 plans are not Android runs. See `test_legacy_profiles`, `test_workload` and `test_firmware_profiles`.

## Beta 10

Use `guide ID --symptom app --device-type phone --format en`. Review unfinished changes first. Check the evidence, expected effect, risks and required functions for the one proposed step. Only the owner may classify an app as unused. Planning and application each check the original state and rehearse a journal write, read and closure inside a discarded transaction. This cannot guarantee later recovery if data are lost or the device changes.

After a disconnect, select the same device from fresh discovery. Confirm an uncertain state only if sure there was no independent change. Recheck the latest rollback. Test every required function again. Use `--format en` or `--format ru` on guide, trial-decision, trial-report, trial-series, trial-history and workload-check. Keep JSON and package names local. See `test_recovery_readiness`, `test_guide`, `test_readable` and `test_rollback_check`.

## RC1 verification

Use the exact source SHA and archive digest. Run the full host suites on Windows with Git sh, Linux and macOS. Check the version, installation, licensing, source contents and the links and commands in both languages. Upgrade a journal with a pending single change or group from beta.5 through beta.10. Reconnect in a new process and recheck the rollback. Keep the synthetic results separate from the [physical protocol](hardware-acceptance.md).

The optional `rc-candidate` workflow shares the open ADB installation and emulator startup. API 25 uses a CPU and memory competitor. API 34 checks memory pressure separately, then the background restriction. The latter is a policy and recovery test. A process may stay alive. Keep all measurements, including incomplete phases.

Use `rc-candidate-34` to recheck the watched intervals on API 34 with Linux and macOS 15 Intel regression and no API 25 guest. All six windows require exit-history coverage. Each cycle also checks the system's per-process PSS independently of scanner findings. Missing readings still allow the independent recovery checks to run.

- Measure cold launch and the next screen separately. For switching, first open Settings and Files, exclude one return to each, then alternate five pairs per phase. Check window focus, resumed activity, task, process and activity identity. [ActivityManager WaitTime](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/services/core/java/com/android/server/am/ActivityManagerShellCommand.java) measures the start command's wait inside the guest. The app may accept input later.
- Compare two independent before, changed and restored cycles. Require non-overlap and return to the original range in both. For the relative target, subtract 10 ms from the fastest reference including recovery and add 10 ms to the slowest changed reading. Check for at least 15% for cold launch and switching and 20% for delays under load. A timing result alone cannot confirm load, input readiness, physical performance or required functions.
- Check available memory under documented pressure, each changed value, the original Home handler and outstanding receipts. Record untested functions as unchecked. Count a reversal only when the original state is confirmed. Report measured observations and missing evidence separately.

### First RC1 results

[Commit 65461b0](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/tree/65461b0c3f3f4d940ddb1872eb02ac44ad9e70a7) ran on two disposable emulator configurations. The [first API 25 attempt](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51929591505/job/160555347682) stopped during idle sampling before any change when Android did not confirm a Files cold launch. Only that job was repeated on a fresh guest at the same commit.

Each triplet shows the median of five measurements in milliseconds before disabling the test app, after disabling it and after restoration with replayed load. Positive percentages indicate a shorter median relative to the first phase. Load coverage is separate from the timing threshold, which includes spread and timing uncertainty.

| API | Task | Cycle 1 | Cycle 2 | Repeated | Load verified | Threshold |
| --- | --- | --- | --- | --- | --- | --- |
| 25 | Settings · cold launch | 1035 / 929 / 997 (+10.2%) | 1113 / 1188 / 1059 (-6.7%) | no | yes | no |
| 25 | Settings · next screen | 368 / 226 / 400 (+38.6%) | 359 / 233 / 382 (+35.1%) | yes | yes | no |
| 25 | Files · cold launch | 2616 / 810 / 1759 (+69%) | 1992 / 848 / 1635 (+57.4%) | yes | yes | 20% |
| 25 | Files · next screen | 107 / 102 / 116 (+4.7%) | 115 / 106 / 104 (+7.8%) | no | yes | no |
| 25 | Settings · switch | 86 / 99 / 90 (-15.1%) | 101 / 108 / 104 (-6.9%) | no | yes | no |
| 25 | Files · switch | 47 / 51 / 48 (-8.5%) | 45 / 44 / 51 (+2.2%) | no | yes | no |
| 34 | Files · cold launch | 1266 / 965 / 989 (+23.8%) | 790 / 904 / 958 (-14.4%) | no | no | no |
| 34 | Files · next screen | 205 / 138 / 142 (+32.7%) | 92 / 118 / 115 (-28.3%) | no | no | no |
| 34 | Settings · switch | 102 / 75 / 75 (+26.5%) | 100 / 86 / 90 (+14%) | no | no | no |
| 34 | Files · switch | 80 / 75 / 72 (+6.2%) | 79 / 76 / 77 (+3.8%) | no | no | no |

On [Android 7.1](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51929591505/job/160560339980), with one virtual core and competing CPU and memory use, Files cold launch cleared 20% in both cycles. Conservative observed differences were 467 and 417 ms. Settings next-screen ranges separated but the first cycle cleared only 11.9% conservatively. The guest lacked MemAvailable and used an estimate based on free and file-backed pages.

On [Android 14](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51929591505/job/160555347776) memory pressure varied. Median MemAvailable in the Files launch trials rose by 839 and 861 MiB. Settings reported WARM in preflight and was excluded from cold launches. The tool offered rollback in both cycles. Recovery was rechecked after reboot. The separate AppOps trial restored the original mode. The process stayed alive under the restriction.

The first API 34 run lacked process exit observations in all six windows. Raw logs were not retained. Subsequent testing reproduced and fixed a parser failure with mixed Android exit records. The table preserves the original measurements. These results cannot predict performance on other apps or physical devices.

### Exit history and incomplete measurements

At [b86b87f](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/tree/b86b87fa4cf609a102c95fd3145b3c7f7d40cec0) the [Android 14 job](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51935608332/job/160574327546) failed. Four scans missed the worker in cycle one with 387–473 MiB available. The next cycle found it after the load was restarted. The unsuccessful scans had no saved PSS values, so the exact cause is unknown. The [macOS job](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51935608332/job/160574327935) had no runner and no step started.

All six observed windows had zero new `LOW_MEMORY` entries for the fixture. The system may not report every eviction. The package was restored twice and checked again after reboot. AppOps returned to its original mode. Files cold launch medians were 1206 / 1100 / 1259 and 1269 / 1239 / 1196 ms. Available memory increased by 994 and 955 MiB. No speed metric passed its threshold in both cycles.

### Follow-up memory checks

[Source 8cfcd5e](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/tree/8cfcd5e8d2dccf108cb5126f56c6bca34a7a140a) matched all 174 files of the verified archive. Windows with Git sh and Python 3.13 passed 612 tests, with three Linux-only skips. An additional 115 focused checks passed on Python 3.9. [Linux](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51941772167/job/160593723309) passed all 615 tests. [macOS 15 Intel](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51941772167/job/160593723628) passed 610 with five platform-specific skips. All three hosts verified the open ADB installation. All 24 simulated journal upgrades from beta.5 through beta.10 restored and rechecked the original state.

[Android 14](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51941772167/job/160593723309) found the memory consumer on the first scan, excluded it when protected and suggested a cleanup plan only when declared unused. All memory scans used complete compact reports. Separate process summary checks read 943,685 and 1,019,313 KiB PSS. Only synthetic tests exercised the automatic fallback after an incomplete report.

MemAvailable increased by 1,028 and 953 MiB during the Files launch trials. Restored timing drifted in cycle one. The restored workload in cycle two did not meet the memory pressure criterion. All six windows had zero new `LOW_MEMORY` entries for the fixture. The tool offered both rollbacks. The package and Home resolver were checked after each rollback and after reboot. In the separate AppOps trial the process stayed alive during the restriction and the setting returned from `ignore` to `allow`.

Times in milliseconds show baseline, disabled and restored phases with the load replayed. Load coverage requires both cycles to meet the specified conditions. The threshold column evaluates timing only.

| API | Task | Cycle 1 | Cycle 2 | Repeated | Load verified | Threshold |
| --- | --- | --- | --- | --- | --- | --- |
| 25 | Settings · cold launch | 1076 / 963 / 1085 (+10.5%) | 1133 / 1258 / 1163 (-11%) | no | no | no |
| 25 | Settings · next screen | 411 / 225 / 508 (+45.3%) | 365 / 233 / 353 (+36.2%) | yes | no | no |
| 25 | Files · cold launch | 2127 / 867 / 2171 (+59.2%) | 1782 / 841 / 2248 (+52.8%) | yes | no | 20% |
| 25 | Files · next screen | 118 / 112 / 110 (+5.1%) | 117 / 122 / 107 (-4.3%) | no | no | no |
| 25 | Settings · switch | 91 / 99 / 104 (-8.8%) | 97 / 98 / 92 (-1%) | no | no | no |
| 25 | Files · switch | 56 / 55 / 51 (+1.8%) | 44 / 50 / 46 (-13.6%) | no | no | no |
| 34 | Files · cold launch | 1068 / 1007 / 944 (+5.7%) | 934 / 934 / 958 (0%) | no | no | no |
| 34 | Files · next screen | 127 / 127 / 168 (0%) | 124 / 134 / 146 (-8.1%) | no | no | no |
| 34 | Settings · switch | 117 / 118 / 109 (-0.9%) | 117 / 128 / 104 (-9.4%) | no | yes | no |
| 34 | Files · switch | 99 / 94 / 100 (+5.1%) | 92 / 93 / 83 (-1.1%) | no | yes | no |

[Android 7.1](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51941772167/job/160593723594) repeated the shorter Files cold launches with CPU contention. Conservative timing gains were 697 and 391 ms. The memory estimate met the pressure criterion in cycle one. In cycle two the two reference phases had 387 and 386 MiB available against a maximum of 378.5 MiB. The result cannot establish an improvement under simultaneous CPU and memory pressure in both cycles on this revision. The test restarted the competing app after each rollback.

Settings reached its next screen faster in both cycles. The second conservative gain was 12.2%, below 15%. Switching apps showed no repeatable gain. The two guests restored all four package changes and the separate AppOps change. Owner function checks remain open.

## Beta 11

Beta testing resumed after the internal RC1 build. The [combined workload](guide.md#launch-in-app-work-and-switching-under-low-memory) and [reload checks](guide.md#if-the-app-reloads-on-return) cover separate questions. In the [Android 14 return experiment](app-return-trial.ru.md), both rollbacks succeeded. The timings did not establish a consistent gain. Android 7.1 stopped before changing the package. These results belong to the commits identified in each report.

## Beta 12

All generations use one `start.py`. The selection `python3 -B tools/test_levels.py quick --suite generations` checks API 1–37 plans and trial selection with simulated Android replies, the real CLI and the recovery journal. On API 1–23 exercise the [manual comparison](guide.md#compare-workloads-on-older-android). On API 24–29 check that a restart has no attributed cause. On API 30–36 use two independent receipts for two cycles and check the missing exit history case separately. API 37 remains diagnostic. Firmware validation is separate.

[Measure unforced restarts](retention.md) over 20 returns per phase. Run two consecutive cycles with separate receipts. Each cycle needs at least 30% fewer restarts during the intervention than under both the original and the restored workload. A reference phase with no restarts leaves the reduction unproven.

The [earlier Files and Clock measurements](retention-trial.ru.md) and [active reader trials](retention-active.ru.md) apply to Android 14 and the specified workloads. Check owner functions and response time separately. See the [Debian test protocol](../tools/retention/README.md) and host tests in `test_retention`, `test_retention_cli`, `test_retention_lab` and `test_guide`.
