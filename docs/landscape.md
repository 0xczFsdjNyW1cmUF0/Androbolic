# Optimisation roadmap

[← Androbolic](../README.md) · [Русский](landscape.ru.md)

Androbolic helps the owner remove unnecessary work from an older Android. A cleanup should preserve the owner's essential functions and have a recoverable, measurable result.

## Available now

The offline lab rehearses a single ordered sequence for device-specific ad and package changes, strict Private DNS, ART, cached apps, memory and I/O. It exercises refusal, uncertain writes, recovery and a file quarantine dry run. [Batch lab](maintenance.md#run-the-batch-lab)

Experimental tools include symptom-based performance diagnostics and a reversible window-animation trial. Physical-device performance evidence remains open. [Run diagnostics and measure a trial](maintenance.md#performance-diagnostics-and-system-trial)

- Review large Downloads files, verify a local copy and quarantine one selected file. The beta builds and installs the helper using a local Android NDK. On-device verification remains open. [Downloads](maintenance.md#review-downloads-and-save-a-verified-copy)
- Match preinstalled-package evidence to the exact firmware. A matching report stays read-only. [Firmware evidence](feature-catalogue.md#review-evidence-for-a-firmware-specific-package)
- Record CPU frequency policies and zRAM counters before a kernel experiment. [Kernel profile](maintenance.md#performance-diagnostics-and-system-trial)
- Trial one optional app's background restriction or one already-writable CPUFreq governor. The journal binds the change to its measured baseline when supplied. A governor trial requires the baseline. [Reversible trials](maintenance.md#performance-diagnostics-and-system-trial)

- Discover a device, inspect it and prepare a plan for one eligible third-party app. The owner can mark required apps and functions. Recovery restores the recorded package state on the same device and Android build.
- Record one user task before and after the approved change, compare repeated timings and record function checks. Reboot-only and post-rollback measurements are optional. [Measured cleanup](maintenance.md#measure-one-task)
- Start device discovery from the public launch link. To preview cleanup and recovery without a device, run `start.py demo` or ask the installed agent skill to show the demo. [Demo](maintenance.md#try-the-demo-without-a-device) · [Agent skill](setup.md#install-the-androbolic-skill)

## Version-specific scenarios

The inspection supplies a version-specific plan from the [Android matrix](android-batches.md). The topics below guide further investigation. Any change under consideration depends on the device type, firmware, kernel capabilities and the owner's needs.

| Android | Profile and research focus |
| --- | --- |
| 5–6, API 21–23 | Compatibility research for old tablets, TVs and head units. Current live cleanup starts at API 24. |
| 7–8.1, API 24–27 | USB or confirmed vendor transport, app inventory, memory pressure and legacy ART checks. |
| 9–10, API 28–29 | Check per-app background settings, Private DNS and available memory-pressure and tracing signals. |
| 11–12L, API 30–32 | Detect transport, scoped storage, app hibernation and cached-app freezer where the firmware supports them. |
| 13, API 33 | TV wireless debugging, remote-control and input checks, and legacy dexopt behaviour. |
| 14–16, API 34–36 | Check ART Service, cached-app freezer support and the newer rules for background services and jobs. |
| 17/API 37 and other builds | Inspect in read-only mode until a supported change is verified. |

Aftermarket head units have their own stationary checks for Home, media, Bluetooth, navigation, camera and the steering controls used by the owner. Factory Android Automotive, vehicle controllers and safety functions are outside project scope. Fire OS needs a distinct profile; verify the operating system before applying Android rules.

## Next milestones

1. **Validate the first hardware profiles.** Test an older phone, TV or box, and an aftermarket head unit. Record build, required functions, repeated timings and recovery after reconnecting and power cycling. Include negative or inconclusive results.
2. **Cover selected preinstalled extras.** Verify OEM recommendations, ads, telemetry, and unused integrations on specific firmware. A rule records the exact package, build, purpose, dependencies, tested effects and recovery. Use a staged journal before extending real cleanup beyond one operation.
3. **Add storage and privacy changes separately.** Show large files and leftovers, quarantine selected files with a verified restore path, and offer reversible recommendations or DNS changes where supported. Track bytes, ads and responsiveness independently.
4. **Investigate deeper tuning on authorised lab devices.** Measure first, then test one supported change at a time for ART, app freezer, zRAM and memory pressure, scheduling or I/O. Use the same task and conditions and record the median and spread. Require repeatable benefit and recovery on the exact build and kernel. Keep thermal protections and boot settings outside changes. [Android timing guidance](https://developer.android.com/topic/performance/performance-measurement-examples) · [AOSP LMKD](https://source.android.com/docs/core/perf/lmkd) · [Linux zRAM](https://docs.kernel.org/admin-guide/blockdev/zram.html)
