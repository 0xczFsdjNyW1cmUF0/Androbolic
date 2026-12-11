# Android optimization and rollback policy

[← Androbolic](../README.md) · [Русский](optimization-policy.ru.md)

Start with what you can observe and compare the same task before and after a change.

[Machine-readable catalogue and usage](feature-catalogue.md).

## Choose a fix based on the symptom

| Symptom | First check and proposed action |
| --- | --- |
| Lag immediately after setup | Check ongoing app updates, low physical memory, the vendor Home screen, and background software. Wait for initial installs and updates, then compare the Home screen and the same app separately. A slow vendor interface can justify a validated firmware-specific debloat rule. |
| Lag appeared as storage filled up | Check available space and use Android's storage tools to identify large downloads or offline content. Google flags less than 10% free as a possible issue on phones. Treat it as a lead rather than a universal threshold. |
| Only one app is slow | Compare it with other apps, check for updates, and try a targeted restart. Test the network separately for streaming and wireless projection. Clearing cache or app data is outside automatic rollback because the original bytes cannot be reconstructed. |
| Lag grows as the device warms up or stays up | Compare the same task after a normal restart and when the device is warm. Look for sustained load and vendor thermal limits. Leave thermal protections enabled. |
| Animations feel slow while apps otherwise run acceptably | Test a shorter window animation as an optional presentation change. Before and after, record when the app actually becomes usable. |
| The whole UI is slow on a low-end device | Measure runtime behaviour and check firmware-specific reports. Preserve essential functions while testing one cause at a time. |

[Slow Android devices](https://support.google.com/android/answer/7667018) · [Slow Google TV devices](https://support.google.com/googletv/answer/12364830) · [Android startup measurement](https://developer.android.com/topic/performance/issues/launch-time) · [Thermal behaviour](https://support.google.com/pixelphone/answer/3333708)

## What Androbolic can change

- **Available now.** Scan, measure and [prepare a cleanup plan](maintenance.md) for one optional third-party app. The CLI checks package roles, Home and the build before the owner can approve the change.
- **Beta for compatibility testing.** Supported settings and optional packages can be grouped under one recovery record. The factory package path requires reviewed exact-firmware evidence. Quarantine requires a verified local copy. ART changes use whole-snapshot restoration on a dedicated emulator. [Group recovery](maintenance.md#apply-and-restore-a-group) · [ART](maintenance.md#rehearse-art-on-a-disposable-emulator)
- **Experimental.** Animation scales, the app background AppOp, strict Private DNS, the freezer setting and compatible CPUFreq, swappiness or lab-disk I/O settings have bounded trials with recovery. These changes still need physical-device acceptance. [Performance diagnostics and system trial](maintenance.md#performance-diagnostics-and-system-trial)
- **Under research.** Manufacturer recommendation switches, wider memory and zRAM policy, and additional scheduling and I/O controls. [Roadmap](landscape.md)

Android 8 limits background work for qualifying apps. Android 9 adds App Standby Buckets, with actual restrictions affected by OEM and power state. Android 11 supports the cached-app freezer where the kernel exposes cgroup v2 freezer, and updated memory-pressure handling through lmkd. Android 14 strengthens freezer behaviour and moves dexopt to ART Service. Android API level, firmware, kernel build and actual available capabilities must be separate fields. A kernel version alone is too coarse. Android generations can share kernel families, and features such as PSI can be backported.

[Android background limits](https://developer.android.com/about/versions/oreo/background) · [Android standby buckets](https://developer.android.com/topic/performance/appstandby) · [Cached apps freezer](https://source.android.com/docs/core/perf/cached-apps-freezer) · [Android lmkd](https://source.android.com/docs/core/perf/lmkd) · [ART Service](https://source.android.com/docs/core/runtime/configure/art-service) · [Android common kernels](https://source.android.com/docs/core/architecture/kernel/android-common)

## Verified reversal is a release condition

Live cleanup records the exact package state before sending the change. Androbolic tries automatic recovery if it can confirm that disabling the app succeeded but verification failed. If the connection drops or the command is interrupted after the write may have begun, use the [recovery instructions](maintenance.md#undo-or-recover-after-losing-the-connection). Reconnect the same device, review the active receipt and explicitly request rollback. If the outcome is uncertain, check whether anyone changed the app independently before confirming rollback.

For future multi-step changes, each recoverable action needs an exact pre-change record, a verification step and a recovery path. Test recovery of individual actions and the whole sequence before enabling a batch on real hardware. Check Home and remote buttons directly on TVs. On a head unit, check Home, media, Bluetooth and navigation while parked. [Measured cleanup](maintenance.md#measure-one-task)
