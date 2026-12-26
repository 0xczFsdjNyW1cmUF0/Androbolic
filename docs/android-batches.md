# Checks by Android version

[← Androbolic](../README.md) · [Русский](android-batches.ru.md)

See the [version-specific optimisation scenarios](landscape.md#version-specific-scenarios) for planned profiles and hardware checks.

The [version matrix](../androbolic/android-batches.json) has a plan for each Android API level from 1 to 37. Inspection reads the device profile, resource readings and package inventory. The plan also lists topics for further investigation on that Android version. [Full catalogue](feature-catalogue.md)

Try a [manual workload comparison](guide.md#compare-workloads-on-older-android). Estimate capacity offline with `batch.py plan --api-level 10 --ram-mib 256 --purpose reading`.

~~~text
python3 batch.py inspect
python3 batch.py plan --api-level 34
python3 batch.py plan --profile examples/device-profile.json
python3 batch.py simulate --api-level 24 --launcher-failure
~~~

On Windows, use `py -3` or `python`. Start with [guided discovery](setup.md#terminal-commands) if ADB is not ready. Standalone `batch.py inspect` requires one authorised device and ADB with transport ID support. `plan` runs offline and `simulate` changes only a virtual device.

| API | Android | Topics for further investigation |
| --- | --- | --- |
| 1–4 | 1.0–1.6 | Early properties, memory and storage. An exact release string may hint at a missing SDK for reading only. |
| 5–10 | 2.0–2.3.7 | Dalvik, CPU0 governors, older df and ps formats. |
| 11–13 | 3.0–3.2 | Honeycomb and tablet workloads. |
| 14–16 | 4.0–4.1 | Inspect packages without assuming an Android user. |
| 17–20 | 4.2–4.4W | Global settings, check Dalvik or ART on KitKat. API 20 is for wearables. |
| 21–23 | 5.0–6.0 | ART and animation verification. Consider Doze and App Standby on Android 6. |
| 24–25 | 7.0–7.1 | Legacy ADB and dexopt checks. Do not assume Wireless debugging or a modern freezer. |
| 26–27 | 8.0–8.1 | Review Android 8 background limits before proposing any per-app restriction. |
| 28–29 | 9–10 | Add App Standby and Private DNS compatibility checks. Android 10 adds PSI as a device-dependent signal. |
| 30–32 | 11–12L | Check scoped storage, cgroup v2 and the actual freezer capability. Android 12 adds unused-app hibernation effects. |
| 33 | 13 | Add Android TV Wireless debugging check. Use the legacy dexopt path for review. |
| 34–36 | 14–16 | ART Service, cached-app freezer, foreground-service timeouts and job quotas. |
| 37 | 17 | Read-only. Memory and background audio are topics for hardware testing. |
| Other or unknown | — | Read-only inventory. |

Test fixtures deliberately use an absent animation setting on older profiles and an explicit value on newer ones to cover two rollback representations. These fixtures do not assert defaults for production firmware. Tests run successful and failed recovery on each synthetic API 24–36 and verify that API 37 and unknown versions remain read-only.

[Live cleanup](maintenance.md) is available for one eligible third-party app on API 24–36 with a verifiable device, foreground user and build. User 0 is the default. For another active profile, keep the same `--user N` through rollback and omit timing. The API range defines which versions the CLI can accept. Use the [report template](device-report.md) to record results for your exact firmware.

[SDK releases and API levels](https://developer.android.com/tools/releases/platforms) · [Android Wireless debugging](https://developer.android.com/tools/adb#connect-to-a-device-over-wi-fi) · [Background limits](https://developer.android.com/about/versions/oreo/background) · [App Standby](https://developer.android.com/topic/performance/appstandby) · [Hibernation](https://developer.android.com/topic/performance/app-hibernation) · [Cached apps freezer](https://source.android.com/docs/core/perf/cached-apps-freezer) · [ART Service](https://source.android.com/docs/core/runtime/configure/art-service) · [Android 15 foreground service timeouts](https://developer.android.com/about/versions/15/changes/foreground-service-types) · [Android 17 changes](https://developer.android.com/about/versions/17/release-notes)

## Reuse a device

Choose a task with `--purpose` and optionally identify the device with `--device-type`. Plans combine owner checks with firmware hints. Only work on a head unit while parked. Choose `--device-type box` for a TV box with an HDMI output. On a TV check its input. Use `reference` for a local lookup and `resume` to try returning to an open document.

~~~text
python batch.py plan --api-level 10 --purpose music --device-type player
python start.py inspect ID --purpose navigation --device-type head-unit
python start.py firmware-review ID PACKAGE --library DIRECTORY --keep-function media
~~~

Choose everyday, music, reading, photo-frame, navigation, dashboard, playback, reference, resume or kiosk. See `inspect --help` for device types. Carry keep_functions into individual trials. No task grants permission to change a device. Use offline planning when ADB is unavailable. Leave missing evidence unchecked. Prefer local content on unpatched systems.

On API 1–23 inventory reports only a package count. Home resolution and app eligibility remain unknown. MemFree and MemAvailable differ. KGSL counters describe one interval. Battery temperature does not establish CPU temperature. Overclocking beyond stock limits, bypassing protections and disabling thermal controls are excluded.

The local library scans up to 256 top-level directory entries. Keep a single [reviewed evidence file](feature-catalogue.md) per exact firmware and app. Conflicting records require review. Matches never permit writes. No validated OEM records ship with the project. Offline `python start.py firmware-catalog --api-level 21` lists sourced [emulator observations](milestones.md) only.

## Legacy emulator experiment

For Gingerbread, start on the stock emulator Home or the main Settings screen. A timed reopen waits for stable Home focus after Back and confirms Settings focus after launch. An unknown foreground window blocks the trial.

The [offline catalog benchmark](../.github/catalog_trial.py) runs separately from Settings on disposable API 10, 21 and 36 guests. It compares the same 96 rows from 12 queries over 65,536 generated records across two baseline, indexed and restored cycles. The index lives in a temporary private copy of the test app's database. The harness verifies the original file hash and checks for leftover copy files and journals. It does not modify any other app's data.

Read ActivityManager launch time (ms), time from onCreate to the first content draw (µs) and the next six queries (µs) separately. API 10 reopens the activity. API 21 and 36 require a fresh process. For a repeatable result, both sets of five indexed observations must be faster than every corresponding baseline and restored sample, with each restored median inside its initial range. A system launch timeout fails the job even when the app returns valid internal timings.

Use a dedicated local androbolic-legacy-* AVD on API 9–23 with an authenticated console and a verifiable boot marker. Select it from the latest discover output. Preview the forced Settings restarts before approval. Each phase has one warm-up and five timed launches. On API 17–23 an explicit window scale above 0.5 confirmed by Settings and WindowManager enables a reversible trial at 0.5. Otherwise the no-animation flag applies to individual launches only.

~~~text
python start.py avd-plan ID AVD
python start.py avd-run ID AVD --confirm PLAN_ID
python start.py avd-status ID AVD
python start.py avd-rollback ID AVD --confirm RECEIPT
~~~

When Settings accepts a scale but WindowManager does not confirm it, the experiment restores and verifies the original setting before testing the launch flag. The report marks this as `inactive_restored`. Guests through API 15 use Back and reopen. Later guests force-stop Settings before launching. Only compare timings within one mode.

After interruption rediscover the same AVD and check avd-status. If the original value has not returned, add --confirm-uncertain only when the owner confirms no independent change. Stop on a boot change or conflict. Retain the local journal. ActivityManager TotalTime measures launch time. Input readiness remains unverified. A separate KVM fixture times a View animation. Emulator results cannot establish a hardware gain.
