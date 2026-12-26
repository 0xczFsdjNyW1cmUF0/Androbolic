# Milestones after beta.6

[Русский](milestones.ru.md) · [Trial guide](guide.md) · [Published releases](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/releases)

Each development build has its own version and commit. From the selected checkout run `python3 start.py --version` and `python3 -B -m unittest discover -s tests`. On Windows use `py -3` and put Git sh on PATH. Use a fresh checkout for each build. Preserve the journal and backups for unfinished operations.

| Build | Source | Verify |
| --- | --- | --- |
| 0.1.0-beta.7 | [e26b1ed](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/tree/e26b1eda4b8649c63a68aa376e1ecdc2d845eec9) | Compare variants, review the live receipt and retain a regression. |
| 0.1.0-beta.8 | [e3d5a93](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/tree/e3d5a937da32fe29988c1f27df42863647f3580a) | Compare system observations over equal intervals. |
| 0.1.0-beta.9 | [f4c4c2d](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/tree/f4c4c2d86fc6ef174b2ed0a3bb9557b35717980b) | Plan a lighter task and distinguish a guest observation from a physical build. |
| 0.1.0-beta.10 | [41ad327](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/tree/41ad327b7d5f116d2c81fe9e39ea061921820e1e) | Rehearse recovery, interrupt a synthetic write and reconnect. |

## Beta 7

Reproduce the delay. Use `performance ID --symptom memory` to identify a signal and `resource-scan` to check a suspected consumer over several samples. Set the minimum gain in milliseconds, optional percentage and timing uncertainty on the baseline. Keep all [independent cycles](repeatable-trials.md) for a task in a private folder. Use `trial-history HISTORY` offline and `trial-decision ID BEFORE AFTER --history HISTORY` during a fresh trial outside this folder.

Advice to consider keeping a change requires two or more successful, restored cycles of the preferred option, a comparable new trial and a matching current receipt, build, installation and protections. The owner checks all required functions and decides. Local records are unauthenticated. See `test_decisions`, `test_trial_history` and `test_trial_series`.

## Beta 8

Use `resource-scan ID --system` to look for competing work, low memory, I/O waits, storage pressure and heat. A CPUFreq plan needs a supported, already writable policy. Leave thermal protections and frequency limits intact. Use `runtime-profile ID --package PACKAGE` for Dalvik and ART observations. A launch flag trial on API 9–23 or an ART snapshot experiment on API 34–36 requires a dedicated disposable emulator.

Use `observe ID --seconds 60` while repeating the task. For [a measured trial](guide.md) add `--observe-seconds 60` only to the baseline. Repeat the workload for this extra interval after timing each phase. Keep screen, network, power, load and transport comparable. Repeat the optional `--watch-package PACKAGE` in every phase. This needs a unique user 0 installation on API 30–36. New [low-memory exit reports](https://developer.android.com/reference/android/app/ApplicationExitInfo#REASON_LOW_MEMORY) can arrive late. Missing entries cannot exclude an eviction.

Average completed read and write times come from [block device statistics](https://docs.kernel.org/admin-guide/iostats.html). Only `data_device` identifies a direct data volume. `single_block_device` covers the only recognised device. Neither measures application latency. Swap counts are in pages and zRAM changes in KiB. Resets and missing data remain unknown. Compare the [charge counter](https://developer.android.com/reference/android/os/BatteryManager#BATTERY_PROPERTY_CHARGE_COUNTER) in µAh only over equal discharging intervals of at least 60 seconds with stable starting conditions. Initial battery levels may differ by up to five percentage points and temperature by up to 2 °C. These comparison limits cannot establish energy savings. See `test_observation`, `test_runtime_profile` and `test_system_profile`.

## Beta 9

Use `batch.py plan --api-level 10 --ram-mib 256 --device-type box --purpose playback`. Offline RAM estimates and measured MemTotal guide workload size. Check HDMI output on a box and HDMI input on a TV. Keep device and workload checks together. Use a head unit only while parked. Inspect CPU architecture, active cores, ABI and storage hints separately. The name sda alone cannot identify the storage technology.

Try a lookup in a lighter local reference index or a return to the same open document. Use `--purpose reference` or `--purpose resume`, respectively. Record reloads separately. Compare the original task, alternate task and original again using `workload-check`. Manual restoration needs owner confirmation.

`firmware-catalog` lists seven sourced emulator observations. It contains no qualified physical firmware. Use `firmware-review` for a local evidence library. Offline planning covers 37 API levels, 12 classes including unknown, ten workloads and three RAM bands. These 13,320 plans are not Android runs. See `test_legacy_profiles`, `test_workload` and `test_firmware_profiles`.

## Beta 10

Use `guide ID --symptom app --device-type phone --format en`. Review unfinished changes first. Check the evidence, expected effect, risks and required functions for the one proposed step. Only the owner may classify an app as unused. Planning and application each check the original state and rehearse a journal write, read and closure inside a discarded transaction. This cannot guarantee later recovery if data are lost or the device changes.

After a disconnect, select the same device from fresh discovery. Confirm an uncertain state only if sure there was no independent change. Recheck the latest rollback. Test every required function again. Use `--format en` or `--format ru` on guide, trial-decision, trial-report, trial-series, trial-history and workload-check. Keep JSON and package names local. See `test_recovery_readiness`, `test_guide`, `test_readable` and `test_rollback_check`.

## RC1 verification

Use the exact source SHA and archive digest. Run the full host suites on Windows with Git sh, Linux and macOS. Check the version, installation, licensing, source contents and the links and commands in both languages. Upgrade a journal with a pending single change or group from each earlier beta in the table and from the two previous public betas. Reconnect in a new process and recheck the rollback. Keep the synthetic results separate from the [physical protocol](hardware-acceptance.md).

The optional `rc-candidate` workflow shares the open ADB installation and emulator startup. API 25 uses a CPU and memory competitor. API 34 checks memory pressure separately, then the background restriction. The latter is a policy and recovery test. A process may stay alive. Keep all measurements, including incomplete phases.

- Measure cold launch and the next screen separately. For switching, first open Settings and Files, exclude one return to each, then alternate five pairs per phase. Check window focus, resumed activity, task, process and activity identity. [ActivityManager WaitTime](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/services/core/java/com/android/server/am/ActivityManagerShellCommand.java) measures the start command's wait inside the guest. The app may accept input later.
- Compare two independent before, changed and restored cycles. Require non-overlap and return to the original range in both. For the relative target, subtract 10 ms from the fastest reference including recovery and add 10 ms to the slowest changed reading. Check for at least 15% for cold launch and switching and 20% for delays under load. A timing result alone cannot confirm load, input readiness, physical performance or required functions.
- Check available memory under documented pressure, each changed value, the original Home handler and outstanding receipts. Record untested functions as unchecked. Count a reversal only when the original state is confirmed. Report measured observations and missing evidence separately.
