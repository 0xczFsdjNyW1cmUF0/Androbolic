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
| 1–4.4W, API 1–20 | Read the available fields only. Missing commands and manufacturer-specific formats can leave gaps. Older disposable emulator benchmarks do not enable cleanup on these devices. |
| 5–6, API 21–23 | Compatibility research for old tablets, TVs and head units. Current live cleanup starts at API 24. |
| 7–8.1, API 24–27 | USB or confirmed vendor transport, app inventory, memory pressure and legacy ART checks. |
| 9–10, API 28–29 | Check per-app background settings, Private DNS and available memory-pressure and tracing signals. |
| 11–12L, API 30–32 | Detect transport, scoped storage, app hibernation and cached-app freezer where the firmware supports them. |
| 13, API 33 | TV wireless debugging, remote-control and input checks, and legacy dexopt behaviour. |
| 14–16, API 34–36 | Check ART Service, cached-app freezer support and the newer rules for background services and jobs. |
| 17/API 37 and other builds | Inspect in read-only mode until a supported change is verified. |

Aftermarket head units have their own stationary checks for Home, media, Bluetooth, navigation, camera and the steering controls used by the owner. Factory Android Automotive, vehicle controllers and safety functions are outside project scope. Fire OS needs a distinct profile; verify the operating system before applying Android rules.

## From beta.6 to a release candidate

[Beta.6](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/releases/tag/v0.1.0-beta.6) is the published starting point. The [API 25 and 34 run](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51862681947) used the same code tree. It identified a controlled CPU load, excluded the protected package, checked the approved change, restored the package and replayed the load. Only the API 25 cold launch ranges separated in this one cycle.

1. **Published.** The [beta.6 archive](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/releases/tag/v0.1.0-beta.6) matches the merge tree. Its 144 files, digest, launcher, demo and offline recovery were verified. The API 1–37 plan matrix is separate from permission to change a device.
2. **In RC1.** [Versions beta.7–10](milestones.md) have separate development commits and checks. The [guided workflow](guide.md) combines measurement, recovery checks and the next step. It includes [repeated comparisons and recovery rechecks](repeatable-trials.md), local history, system observations and manual workloads for older Android. Matching Home resolution cannot establish that the launcher works.
3. **Emulator evidence.** On [Android 14](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51866721866/job/160354083335) the scanner selected the package-scoped background trial. The app setting changed from `allow` to `ignore` and back, with no UID override. The process continued running. The job stopped at the separate memory test. A [separate memory-only rehearsal](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/51872933698/job/160374165200) verified selection, two package rollbacks and a read-only recheck after reboot. Neither cycle established faster app launch. See the [measurements and limits](resource-scan.ru.md) for positive and negative results. In [two RC1 cycles](milestones.md#first-rc1-results) only Files cold launch on Android 7.1 under the specified load cleared 20%. App switching did not show a repeatable gain.
4. **Beta.11.** Compare [launch, work and switching](guide.md#launch-in-app-work-and-switching-under-low-memory) or investigate [returns after process loss](guide.md#if-the-app-reloads-on-return). Two [controlled Android 14 cycles](app-return-trial.ru.md) verified rollback. The speedup varied between cycles.
5. **Open.** Review the exact candidate and its [hardware evidence](hardware-acceptance.md) for each proposed workflow. No physical profile is qualified yet.

| Workstream | Evidence and implementation so far | Remaining verification |
| --- | --- | --- |
| First run, app cleanup and group recovery | The public beta.6 clone and release archive passed offline launch and lab recovery. Earlier Android 14 KVM tests covered a two-action group. Beta.11 can recheck a restored receipt even if a trial ended early. | Use the candidate on an older phone or tablet, TV or box and a parked aftermarket head unit. Verify owner functions and recovery after reconnect and power cycling. |
| Factory apps, ads and integrations | Exact-firmware evidence review and an approved group operation exist. OEM recommendations and privacy toggles are lab scenarios. | Collect reviewed profiles from physical hardware. Validate purpose, dependencies, effect and reversal for each package. |
| Downloads and privacy | Verified backup, helper installation, quarantine and recovery after a dropped reply passed on Android 14 with KVM. Strict Private DNS is a separate experimental recovery workflow. | Validate storage and DNS on each proposed hardware profile. Count ads and reclaimed bytes separately. |
| System and kernel tuning | Diagnostics and guarded trials exist for animation, background restriction, freezer, CPUFreq, swappiness and eligible lab I/O. ART compilation and snapshot recovery passed on a disposable Android 14 emulator. | Repeat one supported change at a time on hardware and verify the original setting after rollback. Wider zRAM and scheduling policy remain research and are outside the current stable scope. |
| Speed and reliability | Beta.11 compares 2–30 complete cycles using a preselected threshold, per-reading uncertainty and an optional reboot control. | Record full sessions on each exact build. Separate app readiness, internal navigation, transition time, available memory and owner feedback. |

The experiment targets are 15% for cold launch and switching between apps and 20% for delays under load. Check available RAM under observed pressure. Confirm each reversal and test every required function. Lab observations cannot guarantee results on owner hardware.

[Earlier KVM acceptance log](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/48884215132) · [Physical-device acceptance protocol](hardware-acceptance.md)
