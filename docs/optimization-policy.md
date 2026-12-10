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

## Automatic, opt-in and expert actions

- **Default:** scan and measure. Then [prepare a cleanup plan](maintenance.md) for one optional third-party app. Check package roles, current Home and the build before asking the owner to approve the change. System and vendor packages need evidence for their exact firmware before any automation.
- **Opt-in:** short UI animations, user-facing vendor recommendation toggles, selected third-party background restrictions and a removable alternate launcher. Check the exact available controls and observe the affected function after the change. Keep the original Home available.
- **Expert:** manually scheduling system storage maintenance or per-app ART compilation, changing freezer behaviour or memory-pressure tuning, changing CPU/GPU policies, zRAM or block I/O settings. Where these are reviewed, base the plan on concrete supported capabilities and measure heat, storage and sustained performance. Keep firmware, bootloader, verified boot, SELinux, updates, thermal protection and vehicle functions outside the program.
- **Outside automatic cleanup:** deleting data or logs, cache clears, removing apps and other actions that cannot be restored exactly. A recoverable staged copy and verified restoration would be a separate feature.

Android 8 limits background work for qualifying apps. Android 9 adds App Standby Buckets, with actual restrictions affected by OEM and power state. Android 11 supports the cached-app freezer where the kernel exposes cgroup v2 freezer, and updated memory-pressure handling through lmkd. Android 14 strengthens freezer behaviour and moves dexopt to ART Service. Android API level, firmware, kernel build and actual available capabilities must be separate fields. A kernel version alone is too coarse. Android generations can share kernel families, and features such as PSI can be backported.

[Android background limits](https://developer.android.com/about/versions/oreo/background) · [Android standby buckets](https://developer.android.com/topic/performance/appstandby) · [Cached apps freezer](https://source.android.com/docs/core/perf/cached-apps-freezer) · [Android lmkd](https://source.android.com/docs/core/perf/lmkd) · [ART Service](https://source.android.com/docs/core/runtime/configure/art-service) · [Android common kernels](https://source.android.com/docs/core/architecture/kernel/android-common)

## Verified reversal is a release condition

1. Before touching the device, persist an exact pre-change record and an actionable undo method. Distinguish an unset value from an explicit value, and a default package state from explicitly enabled. Associate each record with the build, physical device, target user and selected ADB transport.
2. Keep one active transaction per device. For third-party cleanup, admit one app that passes the device checks and whose owner confirms it is optional on this device. System and vendor packages require a verified firmware-specific allowlist. Verify the effect and required functions before continuing.
3. On failure or cancellation, undo completed actions in reverse order. Keep attempting independent recoveries if one fails. Re-read state after each restore, report unresolved operations and leave their recovery data available. On a head unit, test Home, media, Bluetooth and navigation while parked. The affected vehicle functions also need the owner's physical check.
4. After loss of transport or timeout, the result is unknown until verified. A later connection must revalidate the device. Recovery must survive process failure and must not overwrite independent later changes or replay an already consumed receipt.
5. The user must be able to undo an individual action or the entire batch. Any action without exact, tested recovery is outside the automatic plan.

Live cleanup handles a single optional app with a local recovery receipt. The simulator exercises multi-step rollback. A TCL owner reported noticeable improvement and lost direct streaming buttons after removing packages. Another report described intermittent loss of remote input after combined changes. Treat these reports as examples of why physical checks matter.

[Positive result with remote-key regression](https://www.reddit.com/r/techIndia/comments/1xniuhd/android_tv_debloated/) · [Remote input failure report](https://github.com/Gathin23/cleanyourtv/issues/4712) · [FDE.AI kernel tuning examples](https://github.com/fitsuli/FDE.AI-docs/blob/master/coreinfo.md) · [Linux zRAM](https://docs.kernel.org/admin-guide/blockdev/zram.html)
