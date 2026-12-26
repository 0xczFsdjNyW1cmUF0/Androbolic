# Clean up an Android device and undo changes

[← Androbolic](../README.md) · [Русский](maintenance.ru.md)

Start with an optional app you recognise. Androbolic disables it for the selected foreground Android user and keeps its data. While it is disabled, its icon, notifications and integrations may disappear. A local recovery record lets you restore the original enabled state.

## Clean up from your computer

1. [Connect and select the device](setup.md#terminal-commands). Run the checkup. To measure a change, pick one task and [record its baseline before cleanup](#measure-one-task).
2. Run `cleanup-plan` with the device ID and choose a launchable third-party app you recognise. The shortlist excludes system apps, Home providers, known protected components, and apps handling camera capture or navigation. On Android 10 and later, Androbolic also checks system roles for the selected user. An incomplete role check stops planning.
3. Use the resulting plan ID to approve the change. Androbolic verifies that the app is disabled and Android still resolves the same Home screen. Test the functions you use and repeat the timed task if you took a baseline.

```text
python3 start.py cleanup-plan ID
python3 start.py cleanup-plan ID PACKAGE
python3 start.py cleanup ID PACKAGE --confirm PLAN_ID
```

Replace the uppercase placeholders with values from the local output. Use `py -3` or `python` on Windows. The eligible set is limited to enabled third-party apps with a launcher entry, on Android API 24–36. Cleanup rejects system packages, Home providers and recognised protected components. Manufacturer packages found during diagnostics remain under review for their exact firmware.

Use the latest single-operation plan once. After a rollback, an installation change or a new plan, review the new preview and obtain fresh approval. A changed role, UID or update time can stop a write. If you enabled an app yourself and rollback refuses to overwrite your choice, verify it and use the reviewed archive procedure below. A CPUFreq receipt is bound to the original boot. After a reboot, verify the live policy before archiving a stale receipt.

The default profile is user 0. For a different foreground driver profile, confirm its numeric ID locally and add the same `--user N` to `cleanup-plan`, `cleanup`, `rollback` and `archive-receipt`. The ID must match the active profile. Switch back to that profile before recovery. This option is limited to individual app cleanup without `--trial`. Keep group operations, system tuning and storage recovery on user 0.

## Choose what to check

Pick functions you actually use. Check them before and after the change, then again after rollback if needed.

| Device | Functions to check |
| --- | --- |
| Phone or tablet | Calls, alarms, notifications, payments and your usual apps. |
| TV | Home, remote buttons, playback with sound, HDMI input and casting. |
| Streaming box | Home, remote buttons, network, playback with sound, HDMI output and casting. |
| Aftermarket car stereo | While parked, check Home, radio and audio, Bluetooth calls, navigation, the reversing camera and the steering wheel controls you use. Use the reported Android API and the exact firmware when recording results. |

`--keep-package` reserves an exact app package. `--keep-function` adds a manual check for the owner. Use `start.py cleanup-plan --help` for the supported function names, or keep other checks in your own notes.

## Undo or recover after losing the connection

```text
python3 start.py discover
python3 start.py cleanup-plan ID
python3 start.py rollback ID RECEIPT
```

Select the same physical device from the fresh list. `cleanup-plan ID` shows the active receipt on this computer, including after an interrupted command. Androbolic checks the build and installed app, restores the exact original enabled state and closes the receipt after verifying that Android lists the app as enabled. The result reports the restored app state, whether Android still resolves the same Home screen, and which functions still need your check. Finish the active trial before trying another app. Keep the local recovery database and receipts private.

In RC1, verify the latest restored package or setting with `python3 start.py rollback-check ID RECEIPT` after reconnecting and selecting the device again. Repeat the original `--user N` for app cleanup in another profile. Use `--group` for a group with recorded protections. The check never applies rollback. For recorded timings follow [the recovery recheck](repeatable-trials.md#verify-recovery-again).

If the connection dropped and the app is now disabled, Androbolic may be unable to tell who made the change. Add `--confirm-uncertain` to the rollback command only after confirming nobody changed the app's enabled state separately.

Avoid updating or reinstalling the app during the trial. If the build or the installed app changed, Androbolic stops and leaves the receipt for investigation. After rollback, the tool reports the state Android returned and keeps the last restored plan for reference. On equipment that loses power when switched off, check the app again after power returns. For a car stereo, check Home, media, Bluetooth, navigation and vehicle controls while parked.

**If an update or removal prevents rollback**, check the app in Android Settings and test the functions you need. To close the old record after that review, select the same device and run the command below. It archives the original plan on this computer and leaves the app in its current state. Future cleanup can proceed on supported Android versions.

```text
python3 start.py archive-receipt ID RECEIPT --confirm-reviewed
```

For a legacy receipt without installation details, check that the original app is still installed and nobody changed it independently before using `--confirm-uncertain`. A group step previously marked stale can also require this check. If in doubt, keep the receipt open.

## Read the diagnostic candidates

`debloat.py plan` lists packages that match known advertising or analytics names and other clues. A name match is a lead. The report marks these entries `review_only` because firmware can assign an unexpected role to a package. [Checks by symptom and rollback policy](optimization-policy.md#verified-reversal-is-a-release-condition) · [Device report template](device-report.md)

## Identify background load

On API 24–36 with foreground user 0, run `start.py resource-scan ID` during the slowdown. Reserve important apps with `--keep-package PACKAGE`. This read-only scan excludes observed active windows and ambiguous ownership. A dedicated app UID must use at least 10% of one core in each of three intervals, or account for at least 10% of RAM by PSS during pressure in both snapshots. Missing signals stay unknown. A service may still be doing useful work.

The compact `dumpsys meminfo -c -S` report has one PSS pass on API 24–29. On API 30–36 [AOSP emits RSS followed by PSS](https://github.com/aosp-mirror/platform_frameworks_base/blob/android-11.0.0_r1/services/core/java/com/android/server/am/ActivityManagerService.java#L13649-L13673) in the same process order. The scanner subtracts reported proportional swap from [Android's total PSS](https://github.com/aosp-mirror/platform_frameworks_base/blob/android-14.0.0_r1/core/java/android/os/Debug.java#L390-L394). Plain swap in KiB is a different counter. An unavailable proportional counter means the swap contribution is unknown.

On API 30–36 under pressure, missing compact PSS values can trigger up to eight system-only `dumpsys meminfo -s --local` process reads per sample. Larger sets skip the fallback entirely. Each PID and full process name must match, every process must be accounted for and pressure must persist. PSS and RSS totals must match the component rows. `pss_sources` distinguishes `compact` from `local_summary`. RSS is never used in place of PSS. Check `incomplete_memory_apps` even if other apps have findings. Repeat an `incomplete_memory_sample` before drawing conclusions about memory use.

Review the suggested `next_plan` with the owner. A verified background mode may allow `background-plan`. Only rescan with `--unused-package PACKAGE` if the owner confirms the app is unnecessary. A matching finding may then suggest `cleanup-plan`. Keep `review_only` entries unchanged. The scan creates no approval. Record the baseline with `--resources`, carry over the same package and function protections into a fresh plan, then wait for approval. After rollback, reproduce the workload before recording the restored phase. The report's `optimization_review` considers timing separation, recovery and functional checks. [Detailed guide in Russian](resource-scan.ru.md).

## Measure one task

[Repeat a trial and recheck recovery](repeatable-trials.md) in RC1. Choose a useful threshold and timing uncertainty before measuring. See [guided trials and history](guide.md).

Record a new baseline after any intervening operation, even if you have already restored or archived it. Changing a reviewed firmware profile also requires a fresh group plan.

Pick a repeatable task such as opening a streaming app to the point where it responds. Use the same device, task, readiness criterion and timing method throughout. Record five runs in each phase in a local terminal, or supply 5–30 measured whole-millisecond values with `--samples-ms`. The timer includes your reactions, so treat small or variable differences as uncertain. Keep cold and warm starts separate with `--mode cold` or `--mode warm` if you can reproduce those conditions.

The following trial keeps media playback on the checklist. Use `--keep-package EXACT.PACKAGE` to protect a specific app, and repeat `--keep-function` for other required functions listed in `start.py cleanup-plan --help`. Use the same protection options in the plan and the approved command.

```text
python3 start.py trial-record ID before app-start before.trial.json --scenario "Open video app until controls respond" --check-function media=works
python3 start.py cleanup-plan ID PACKAGE --trial before.trial.json --keep-function media
python3 start.py cleanup ID PACKAGE --confirm PLAN_ID --trial before.trial.json --keep-function media
python3 start.py trial-record ID after app-start after.trial.json --baseline before.trial.json --check-function media=works
python3 start.py trial-report before.trial.json after.trial.json
```

To compare resource conditions across phases, add `--resources` to the `before` invocation of `trial-record`. Later records inherit that choice. The report's `resource_snapshots` contains total and available RAM in KiB and recent CPU and memory pressure (PSI `some avg10`, percent). Unavailable fields stay `null`. Readings describe the time of recording, even when you supply earlier timings with `--samples-ms`. More available memory alone does not establish a speed improvement. [Emulator workload and recovery tests (Russian)](pressure-trial.ru.md).

Replace `media=works` with the actual result. Use `media=fails` if playback stopped working and `media=unchecked` until someone tests it. Stop and review recovery if an essential function fails. If the owner asks for rollback, run `start.py rollback ID RECEIPT`, then record with `restored` in place of `after` and add `--restored restored.trial.json` to the report command.

For a reboot-only control, restart before applying cleanup, rediscover the device and record the `control` phase with `--baseline before.trial.json`. Add `--control control.trial.json` to the report. If the firmware withholds a boot marker, use `--confirm-reboot` after verifying the restart yourself. The report indicates how the restart was checked.

The report includes medians, observed ranges and the source of the timings. Overlapping ranges, a reboot or missing boot markers give an unclear timing result. If you include the restored phase, the report shows whether its median falls within the reference range on the same boot. This is a timing comparison. Verify rollback and required functions separately. When entering external timings with `--samples-ms`, the boot marker reflects when the record was saved. Keep those runs in that Android session. Optional `--ad-events COUNT` records the ads you counted during the same task and observation window. Free space and ad counts appear separately from timing.

Keep the measurement files and receipt local. The offline report omits device identifiers, private task descriptions and the receipt. For a compatibility report, `--include-device-profile` adds the available model, Android API and build. Review these fields before sharing. [Device report template](device-report.md)

## Performance diagnostics and system trial

After connecting, run `python3 start.py performance ID --symptom memory`. Other symptoms include `startup`, `app`, `home`, `storage`, `heat` and `streaming`. Omit `--symptom` for all scenarios. The report uses available CPU, memory and I/O pressure, swap and zRAM, storage and thermal readings. Missing readings stay unknown. A single snapshot gives you a place to look while reproducing the symptom.

Use `python3 start.py kernel-profile ID` to see the kernel release, exposed CPUFreq policies and readable zRAM counters. CPUFreq reports policy limits in kHz. On older kernels, the profile may report `cpu0` alone with limited coverage. Take readings during the same workload before comparing changes across runs. [CPUFreq](https://docs.kernel.org/admin-guide/pm/cpufreq.html) · [zRAM](https://docs.kernel.org/admin-guide/blockdev/zram.html)

`python3 start.py runtime-profile ID --package PACKAGE` looks for the configured and observed freezer state and reports the available compilation status of one package. The report uses the package-manager dump on older Android or ART Service on Android 14 and later. [Cached-app freezer](https://source.android.com/docs/core/perf/cached-apps-freezer) · [ART Service](https://source.android.com/docs/core/runtime/configure/art-service)

An experimental animation trial changes one scale to `0.5` for the whole device. Choose `window-animation` for window animations, `transition-animation` for transitions or `animator-duration` for Animator timing. The CLI requires an explicit original value above `0.5` that Settings and WindowManager agree on. Measure the visible transition and the time until the app is usable as separate tasks.

```text
python3 start.py tune-plan ID window-animation --trial before.trial.json --keep-function home
python3 start.py tune ID window-animation --trial before.trial.json --keep-function home --confirm PLAN_ID
python3 start.py rollback ID RECEIPT
```

Create `before.trial.json` with `trial-record` as shown above. Repeat the same measurement and check Home after the change. You can measure again after rollback. Each device has one active recovery record shared by app cleanup and system trials.

If you change the scale independently, Androbolic preserves your current value. After checking Android and its Home screen, you can archive the stale receipt with `archive-receipt ID RECEIPT --confirm-reviewed`.

### Trial a background restriction

On Android 9–16, test one optional, launchable app with a dedicated UID and a verified package-scoped AppOps mode. The app stays enabled. Check notifications, synchronisation or playback if you need them.

```text
python3 start.py background-plan ID PACKAGE --trial before.trial.json --keep-function notifications
python3 start.py background ID PACKAGE --trial before.trial.json --keep-function notifications --confirm PLAN_ID
python3 start.py rollback ID RECEIPT
```

### Trial a CPU governor

Use the kernel profile to choose one `policyN` whose current permissions allow changing its governor. The recorded baseline is required. Match the same workload and temperature conditions before comparing results. After the trial, use the same local receipt to restore the prior governor.

```text
python3 start.py governor-plan ID policy0 schedutil --trial before.trial.json
python3 start.py governor ID policy0 schedutil --trial before.trial.json --confirm PLAN_ID
python3 start.py rollback ID RECEIPT
```

Each plan checks the exact kernel and policy, available governors, CPU set and frequency bounds. This trial changes the governor of a single policy. [CPUFreq policy interface](https://docs.kernel.org/admin-guide/pm/cpufreq.html#policy-interface-in-sysfs)

### Trial Private DNS or an isolated kernel setting

The DNS trial accepts a provider you choose on Android 9+ with strict Private DNS already configured. It preserves strict mode. After applying, check DNS connectivity and the functions you use, such as casting. The CLI confirms the stored setting. Reachability and TLS validation stay unchecked in its report.

```text
python3 start.py dns-plan ID dns.example.test --keep-function casting
python3 start.py dns ID dns.example.test --keep-function casting --confirm PLAN_ID
python3 start.py rollback ID RECEIPT
```

For a memory trial use `resource-plan ID swappiness vm VALUE --trial before.trial.json`. For I/O use `resource-plan ID io-scheduler DISK SCHEDULER --trial before.trial.json`. The latter accepts only an unused lab disk. Use `resource` with the same arguments and `--confirm PLAN_ID`. These trials require pre-existing write access and do not adjust other parameters.

Use `freezer-plan ID enabled` or `freezer-plan ID disabled` for the cached-app freezer setting on Android 11–16. Apply with `freezer ID SETTING --confirm PLAN_ID`. The receipt covers the explicit setting value. Recheck `runtime-profile` to see what ActivityManager reports.

## Review Downloads and save a verified copy

Use the latest device ID. The scan lists visible regular files directly inside the primary user's Downloads folder. Results are ordered by size. A scan that hits its directory limit reports an incomplete inventory. File names and hashes stay on the local computer.

```text
python3 start.py storage-scan ID --minimum-mib 10 --limit 20
python3 start.py storage-backup ID --output androbolic-backup.zip -- "example.zip"
```

Give the exact name from the list and a new destination inside an existing local directory. Androbolic checks the original file and the copied bytes with SHA-256. It publishes the verified copy without replacing an existing file. Files up to 256 MiB are supported. On macOS and Linux, the destination filesystem needs hard-link support for atomic publication. The Android original stays in Downloads and the report shows zero bytes reclaimed.

On Android API 26–36, `quarantine-plan ID --backup LOCAL_COPY -- NAME` builds the helper from this checkout with an installed Android NDK, selects the Android ABI, installs the verified binary and prepares the quarantine directory. Supply the NDK path with `--ndk` if it is outside the SDK. Then run `quarantine ID --backup LOCAL_COPY --confirm PLAN_ID -- NAME`. If the move was interrupted, reselect the device and run `quarantine-status ID`. Restore with `quarantine-rollback ID RECEIPT`. If the recorded helper is missing, pass `--ndk` to rollback to rebuild the exact recorded digest. Use the same checkout and toolchain. The fallback `--helper-sha256 HASH` uses the manually installed helper at `/data/local/tmp/androbolic-quarantine`.

Use the helper on a trusted device where another process cannot modify its contents during execution. Pause activity that writes or replaces the selected Downloads file. A concurrent replacement can make the move uncertain. The journal and local copy support recovery, and a destination collision leaves the existing file in place. Android ABI and storage compatibility remain to be checked on devices. [Native source](../native/) · [Android NDK build guide](https://developer.android.com/ndk/guides/cmake)

Where Android storage rejects an atomic no-replace rename, quarantine creates the other file exclusively, checks its contents and modification time, and records the new file identity before removing the confirmed duplicate. If a reply is lost after the copy was reserved, rollback can resume the same file and clear the verified temporary retirement directory. A missing reservation or a replaced file requires manual review; the tool preserves unverified files. Use the existing receipt and keep the verified backup until recovery is complete.

When the disk fills during a move, keep the original and the verified backup. The helper can cancel its own incomplete forward copy after verifying the original, reserved inode and copied prefix. A mismatched file, insufficient space for directory metadata or an older helper can still require manual review. If the result is `uncertain`, keep the receipt, free space outside quarantine and retry recovery with the original helper.

If rollback reports `reservation_unverified`, the device could not prove ownership of the destination. Preserve both files and the backup. Check the original and the incomplete entry manually before retrying. Never remove an entry based on its name alone. On devices without `sha256sum`, backup reads the source twice more to compute independent SHA-256 digests on the computer.

If `quarantine-status` reports `build_changed`, locate and check the local backup and review the files on the updated device. Use `quarantine-archive ID RECEIPT --backup LOCAL_COPY --confirm RECEIPT` only after that review. The command checks the saved size and SHA-256, preserves the old record locally and releases the active slot. It leaves files on Android untouched. Archiving does not restore the file to Downloads.

## Apply and restore a group

Put one to sixteen actions in a local JSON file in the order you want them applied. This example combines one factory package review with an animation adjustment. Replace the placeholder package and evidence filename with your own reviewed values.

```json
[
  {"kind": "ads", "package": "org.example.promotions", "profile": "reviewed-firmware.json"},
  {"kind": "animation", "action": "window-animation"}
]
```

```text
python3 start.py group-plan ID actions.json
python3 start.py group-apply ID actions.json --confirm PLAN_ID
python3 start.py group-status ID
python3 start.py group-rollback ID RECEIPT
```

Use `preinstalled` for another optional factory package. Both require a local profile matching the exact firmware and package. Ads require evidence of fewer ad impressions. Relative profile paths resolve from the manifest directory. The supplied profile must be independently reviewed. A matching file alone cannot prove its claims. No vendor profiles ship with this build. [Firmware evidence format](feature-catalogue.md#review-evidence-for-a-firmware-specific-package)

Other action kinds are `package` and `background` with a `package` field, `private_dns` with `hostname`, `freezer` with `value`, `governor` with `policy` and `value`, and `kernel_resource` with `action`, `selector` and `value` as strings. Supply the same `--keep-package`, `--keep-function` and, for kernel actions, `--trial` baseline on both commands. Use the same baseline on both commands to measure a group.

After loss of connection, select the same device again and use `group-status` to pick up the receipt. Undo confirmed writes in reverse order. Add `--confirm-uncertain` only after confirming nobody changed the affected settings independently. If a firmware update permanently blocks recovery, check the device and archive with `group-archive ID RECEIPT --confirm RECEIPT`. This preserves the record and performs no Android write.

After an app update or a kernel reboot, run `group-rollback` first. It skips proven stale targets and restores independent steps. A group with a `stale` step stays `pending`. Review the affected functions and use the same archive command only after resolving the other steps. A failed read or unexplained change still blocks closure. Record the restored timing before starting another operation, even if you intend to undo that operation.

### Measure a group before and after rollback

Use the [same task and timing method](#measure-one-task) in all phases. Save the baseline before starting the group. Approve the plan before applying it, then use the receipt returned by group application for both later measurements and rollback.

```text
python3 start.py trial-record ID before app-start before.trial.json --scenario "Open video app until controls respond" --check-function home=works
python3 start.py group-plan ID actions.json --trial before.trial.json --keep-function home
python3 start.py group-apply ID actions.json --trial before.trial.json --keep-function home --confirm PLAN_ID
python3 start.py trial-record ID after app-start after.trial.json --baseline before.trial.json --group RECEIPT --check-function home=works
python3 start.py group-rollback ID RECEIPT
python3 start.py trial-record ID restored app-start restored.trial.json --baseline before.trial.json --group RECEIPT --check-function home=works
python3 start.py trial-report before.trial.json after.trial.json --restored restored.trial.json
```

Record the actual result of each required function. If one fails, recover promptly and report any skipped timing phase. The group must have been fully applied and match the recorded state at each measurement. Record the restored phase before starting another group. An interrupted group can still be rolled back through its receipt. Keep the receipt and measurement files local.

## Rehearse ART on a disposable emulator

Use `art-assess ID PACKAGE` on any supported Android to inspect one package. Stock ADB offers no way to restore its exact prior compilers' artifacts. The write trial uses an Android 14–16 emulator with the name `androbolic-art-*`, a local authenticated emulator console, working snapshots and a test app installed as a single APK.

```text
python3 start.py art-plan ID AVD PACKAGE speed-profile
python3 start.py art-apply ID AVD PACKAGE speed-profile --confirm PLAN_ID
python3 start.py art-status ID AVD
python3 start.py art-rollback ID AVD RECEIPT --confirm RECEIPT
```

Restoring the snapshot can discard every change made inside that emulator after the snapshot was saved. Keep the emulator disposable and use it only for the ART trial. [ART Service](https://source.android.com/docs/core/runtime/configure/art-service) · [Android Emulator console](https://developer.android.com/studio/run/emulator-console)

## Run the batch lab

The lab prepares seven simulated changes, applies them in order and restores them in reverse. The result also includes a separate simulated file quarantine and recovery. No Android connection is required.

```text
python3 start.py lab
python3 start.py lab --scenario reject
python3 start.py lab --scenario disconnect
```

`reject` rehearses automatic recovery after a confirmed refusal before a write. `disconnect` leaves a pending receipt after an uncertain change, opens the journal again and completes recovery after synthetic confirmation. `original_state_matches` confirms the final simulated settings match the starting state. On Windows, use `py -3` or `python`.

## Try the demo without a device

[Download the ZIP](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/archive/refs/heads/main.zip) and extract it, or use your existing checkout. Open a terminal in the project folder with Python 3.9 or later.

```text
python3 start.py demo
```

On Windows, run `py -3 start.py demo` or `python start.py demo`. The demo runs without ADB.

| Simulated result | Before | After cleanup | After rollback |
| --- | ---: | ---: | ---: |
| Median time | 920 ms | 720 ms | 920 ms |
| Remote buttons | Work | Fail | Work |

This example shows why timing and function checks both matter. The second scenario shows automatic rollback when the Home check fails. The timings are synthetic.

The `app_cleanup` section runs the same shortlist, disable and rollback code used on a connected device. It uses a simulated app and a temporary recovery database.

The `system_trial` section uses the production tuning and rollback code with a simulated WindowManager. It shows the scale changing from `1.0` to `0.5` and returning to `1.0`.

The `file_quarantine` section shows a synthetic move and verified restoration on the same volume, with zero bytes reclaimed. Live Downloads support currently covers inventory and verified copies.

### Package and animation simulator

```text
python3 debloat.py simulate
python3 debloat.py simulate --launcher-failure
```

The simulator changes a window animation and a test package, then restores them in reverse order. The second command demonstrates recovery after a failed Home check.
