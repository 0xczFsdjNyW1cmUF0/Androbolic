# Checks by Android version

[← Androbolic](../README.md) · [Русский](android-batches.ru.md)

See the [version-specific optimisation scenarios](landscape.md#version-specific-scenarios) for planned profiles and hardware checks.

The [version matrix](../androbolic/android-batches.json) has a plan for each Android API level from 24 to 37. Inspection reads the device profile, resource readings and package inventory. The plan also lists topics for further investigation on that Android version. [Full catalogue](feature-catalogue.md)

~~~text
python3 batch.py inspect
python3 batch.py plan --api-level 34
python3 batch.py plan --profile examples/device-profile.json
python3 batch.py simulate --api-level 24 --launcher-failure
~~~

On Windows, use `py -3` or `python`. Start with [guided discovery](setup.md#terminal-commands) if ADB is not ready. Standalone `batch.py inspect` requires one authorised device and ADB with transport ID support. `plan` runs offline and `simulate` changes only a virtual device.

| API | Android | Topics for further investigation |
| --- | --- | --- |
| 24–25 | 7.0–7.1 | Legacy ADB and dexopt checks. Do not assume Wireless debugging or a modern freezer. |
| 26–27 | 8.0–8.1 | Review Android 8 background limits before proposing any per-app restriction. |
| 28–29 | 9–10 | Add App Standby and Private DNS compatibility checks. Android 10 adds PSI as a device-dependent signal. |
| 30–32 | 11–12L | Check scoped storage, cgroup v2 and the actual freezer capability. Android 12 adds unused-app hibernation effects. |
| 33 | 13 | Add Android TV Wireless debugging check. Use the legacy dexopt path for review. |
| 34–36 | 14–16 | ART Service, cached-app freezer, foreground-service timeouts and job quotas. |
| 37 | 17 | Read-only. Memory and background audio are topics for hardware testing. |
| Other or unknown | — | Read-only inventory. |

Test fixtures deliberately use an absent animation setting on older profiles and an explicit value on newer ones to cover two rollback representations. These fixtures do not assert defaults for production firmware. Tests run successful and failed recovery on each synthetic API 24–36 and verify that API 37 and unknown versions remain read-only.

[Live cleanup](maintenance.md) is available for one eligible third-party app on API 24–36 with Android user 0 active and a verifiable device and build. The API range defines which versions the CLI can accept. Use the [report template](device-report.md) to record results for your exact firmware.

[SDK releases and API levels](https://developer.android.com/tools/releases/platforms) · [Android Wireless debugging](https://developer.android.com/tools/adb#connect-to-a-device-over-wi-fi) · [Background limits](https://developer.android.com/about/versions/oreo/background) · [App Standby](https://developer.android.com/topic/performance/appstandby) · [Hibernation](https://developer.android.com/topic/performance/app-hibernation) · [Cached apps freezer](https://source.android.com/docs/core/perf/cached-apps-freezer) · [ART Service](https://source.android.com/docs/core/runtime/configure/art-service) · [Android 15 foreground service timeouts](https://developer.android.com/about/versions/15/changes/foreground-service-types) · [Android 17 changes](https://developer.android.com/about/versions/17/release-notes)
