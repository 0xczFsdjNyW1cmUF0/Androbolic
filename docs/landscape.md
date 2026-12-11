# Optimisation roadmap

[← Androbolic](../README.md) · [Русский](landscape.ru.md)

Androbolic helps the owner remove unnecessary work from an older Android. A cleanup should preserve the owner's essential functions and have a recoverable, measurable result.

## Available now

The offline lab rehearses a single ordered sequence for device-specific ad and package changes, strict Private DNS, ART, cached apps, memory and I/O. It exercises refusal, uncertain writes, recovery and a file quarantine dry run. [Batch lab](maintenance.md#run-the-batch-lab)

Experimental tools include symptom-based performance diagnostics and a reversible window-animation trial. Physical-device performance evidence remains open. [Run diagnostics and measure a trial](maintenance.md#performance-diagnostics-and-system-trial)

- Review large Downloads files, verify a local copy and quarantine one selected file. The beta builds and installs the helper using a local Android NDK. The published beta passed move and recovery on Android 14 with KVM. [Downloads](maintenance.md#review-downloads-and-save-a-verified-copy)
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

## Beta.3 against the stable release plan

| Workstream | Evidence in 0.1.0-beta.3 | What still needs work |
| --- | --- | --- |
| First run, app cleanup and group recovery | Clean clone from the public link, discovery, optional third-party app disable, exact rollback and a two-action group on Android 14 with KVM. | Validate old phone/tablet, TV/box and aftermarket head-unit profiles. Verify owner functions and recovery after reconnect and after a full power cycle. |
| Factory apps, ads and integrations | Exact-firmware evidence review and an approved group operation exist. OEM recommendations and privacy toggles are lab scenarios. | Collect reviewed profiles from physical hardware. Validate purpose, dependencies, effect and reversal for each package. |
| Downloads and privacy | Verified backup, helper installation, quarantine and recovery after a dropped reply passed on Android 14 with KVM. Strict Private DNS is a separate experimental recovery workflow. | Validate storage and DNS on each proposed hardware profile. Count ads and reclaimed bytes separately. |
| System and kernel tuning | Diagnostics and guarded trials exist for animation, background restriction, freezer, CPUFreq, swappiness and eligible lab I/O. ART compilation and snapshot recovery passed on a disposable Android 14 emulator. | Repeat one supported change at a time on hardware and verify the original setting after rollback. Wider zRAM and scheduling policy remain research and are outside the current stable scope. |
| Speed and reliability | The trial records before, after, optional reboot control and restored measurements. | Gather repeatable timing and recovery evidence on exact builds before advertising compatibility or performance. |

[Published beta acceptance log](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/48884215132) · [Physical-device acceptance protocol](hardware-acceptance.md)
