# Checks by Android version

[← Androbolic](../README.md) · [Русский](android-batches.ru.md)

See the [version-specific optimisation scenarios](landscape.md#version-specific-scenarios) for planned profiles and hardware checks.

Run Androbolic from a Windows, macOS or Linux laptop. The [machine-readable matrix](../android-batches.json) has an explicit entry for each Android API from 24 to 37. Related versions can share a policy when their tested behavior is the same. A reported Android version is an input to planning, not evidence that an OEM firmware supports a tweak. Each batch lists release-specific priorities, and the full catalogue remains available separately.

~~~text
python3 batch.py inspect
python3 batch.py plan --api-level 34
python3 batch.py plan --profile examples/device-profile.json
python3 batch.py simulate --api-level 24 --launcher-failure
~~~

On Windows, use `py -3` or `python`. The `inspect` command reads device capabilities, resource readings and installed packages when the ADB list has just one authorised device. The `plan` command works offline. The `simulate` command applies changes to a virtual device. [Connecting from the terminal](setup.md#terminal-commands)

| API | Android | What changes in the batch |
| --- | --- | --- |
| 24–25 | 7.0–7.1 | Legacy ADB and dexopt checks. Do not assume Wireless debugging or a modern freezer. |
| 26–27 | 8.0–8.1 | Review Android 8 background limits before proposing any per-app restriction. |
| 28–29 | 9–10 | Add App Standby and Private DNS compatibility checks. Android 10 adds PSI as a device-dependent signal. |
| 30–32 | 11–12L | Check scoped storage, cgroup v2 and the actual freezer capability. Android 12 adds unused-app hibernation effects. |
| 33 | 13 | Add Android TV Wireless debugging check. Use the legacy dexopt path for review. |
| 34–36 | 14–16 | Use ART Service, retain hardened-freezer safeguards, and account for Android 15 foreground service timeouts and Android 16 job quotas. |
| 37 | 17 | Read-only until we verify the new memory and background-audio behavior on hardware. |
| Other or unknown | — | Read-only inventory. No version-specific simulated batch or automatic modifications. |

Test fixtures deliberately use an absent animation setting on older profiles and an explicit value on newer ones to cover two rollback representations. These fixtures do not assert defaults for production firmware. Tests run successful and failed recovery on each synthetic API 24–36 and verify that API 37 and unknown versions remain read-only.

Live mutation requires exact model/build, a protected-role check, a pinned ADB transport, a durable one-use receipt and proven physical recovery. After updating firmware, rerun read-only inspection. Reports of working behavior should use the [device report template](device-report.md).

[SDK releases and API levels](https://developer.android.com/tools/releases/platforms) · [Android Wireless debugging](https://developer.android.com/tools/adb#connect-to-a-device-over-wi-fi) · [Background limits](https://developer.android.com/about/versions/oreo/background) · [App Standby](https://developer.android.com/topic/performance/appstandby) · [Hibernation](https://developer.android.com/topic/performance/app-hibernation) · [Cached apps freezer](https://source.android.com/docs/core/perf/cached-apps-freezer) · [ART Service](https://source.android.com/docs/core/runtime/configure/art-service) · [Android 15 foreground service timeouts](https://developer.android.com/about/versions/15/changes/foreground-service-types) · [Android 17 changes](https://developer.android.com/about/versions/17/release-notes)
