# Choose and verify one reversible experiment

[← Androbolic](../README.md) · [Русский](guide.ru.md)

Start with one everyday action and a clear end point, such as opening a page until its controls respond. Keep transition time, available memory and app readiness separate. Work on an aftermarket head unit only while parked.

## Select the device and protect required functions

Open the Androbolic directory. Substitute `py -3` for `python3` on Windows. Use a device you own or administer and [connect it locally](setup.md). Replace `ID` with the selection from the latest list and `REQUIRED.PACKAGE` with a required app. Repeat that flag for every protected app.

~~~text
python3 start.py --version
python3 start.py discover
python3 start.py inspect ID --device-type phone --purpose everyday
python3 start.py guide ID --symptom app --device-type phone --purpose everyday --keep-package REQUIRED.PACKAGE --keep-function notifications --format en
~~~

Reproduce the delay and keep the affected app visible. For app switching under memory pressure use `--symptom memory`. See `guide --help` for other symptoms. Omit `--format en` for detailed JSON. This local output can include app names. Review it before sharing.

1. If an operation is pending, check its recovery first. Use `cleanup-plan ID` for a single change, `group-status ID` for a group or `quarantine-status ID` for a file. Keep the receipt on your computer. Rediscover and select the same device after a disconnect. Finish [recovery](maintenance.md) before another experiment.
2. On API 24–36 the guide works with foreground user 0. For a cleanup in another profile use the same `--user N` in the regular cleanup workflow. The guide checks the Home handler, boot and observation consistency. Test Home, notifications and other essential functions yourself.
3. Review any suggestion with the owner. Restricting background work can delay notifications. Disabling an app removes its functions until restoration. Only pass `--unused-package PACKAGE` when the owner confirms the exact app is unnecessary. Leave observations without a supported action under review.
4. Record a [baseline](repeatable-trials.md), repeat `guide` with `--trial FILE` and request a separate plan. Carry over all required `--keep-function`, supported `--keep-package` and the same `--trial` when planning and applying. Get explicit approval after showing the plan. The guide never writes to Android or issues approval.

Inspect `recovery_check` for the original state and the journal rehearsal. Some checks require a baseline first. The rehearsal cannot guarantee that Android will later permit the restore. Stop if it fails.

## Interpret pressure readings

`resource-scan ID --system` returns the detailed observations. The [scanner](maintenance.md#identify-background-load) checks CPU over three intervals and app memory in two snapshots, excluding visible apps. In the system summary, `both`, `one`, `neither` and `unknown` describe how often a signal was seen in two readings or whether information was missing.

- Screening uses at least 1% CPU, memory or I/O stall time from [ten-second PSI trends](https://docs.kernel.org/accounting/psi.html). Windows can overlap. At most 20% of total RAM available is an additional memory signal. Occupied swap alone cannot establish memory pressure.
- A `governor-plan` experiment is possible with CPU waits in both samples, no attributed competitor and no other detected pressure. It requires verified power and thermal conditions and an already writable CPUFreq policy currently using `powersave` with `schedutil` or `ondemand` available. Measure the effect. The tool preserves frequency limits, voltage and thermal protections.
- Setting `--system` on the initial `trial-record` includes `--resources` and extra readings throughout the trial. Android's [battery service](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/services/core/java/com/android/server/BatteryService.java) supplies charge level, external power and [battery temperature in tenths of a degree Celsius](https://android.googlesource.com/platform/hardware/interfaces/+/refs/heads/main/health/aidl/android/hardware/health/HealthInfo.aidl). Charge differences cannot establish energy savings. Missing readings stay unknown.

Repeat the task during the specified interval. Readings cover the device. In the last command, substitute one installed app on API 30–36 for PACKAGE.

~~~text
python3 start.py observe ID --seconds 60
python3 start.py observe ID --seconds 60 --watch-package PACKAGE
~~~

To include [an observation](milestones.md) in a comparison add `--observe-seconds 60` only to the baseline. If watching an app, repeat `--watch-package PACKAGE` in every phase. After the timings, reproduce the workload again for the observation interval. Keep power, temperature and transport comparable.

## Launch, in-app work and switching under low memory

On API 24–36, select a device, reproduce the delay and keep the affected app visible. Identify possible competitors with `resource-scan` first. Protect both target apps and any other required packages with `--keep-package`. Substitute actual package names. Only use the second command if the owner has confirmed the background app is unnecessary.

~~~text
python3 start.py resource-scan ID --system --keep-package com.example.reader --keep-package com.example.notes
python3 start.py guide ID --symptom multitasking --keep-package com.example.reader --keep-package com.example.notes --unused-package com.example.optional --keep-function notifications --format en
~~~

The recommendation requires at least 10% of one CPU core in each of three intervals, plus PSS of at least 10% of total RAM in both snapshots with concurrent memory pressure. For multiple candidates the guide compares the lowest CPU sample first, then the lowest PSS. Visible apps, required packages and protected apps are excluded. With no suitable target, `review_joint_pressure` leaves settings unchanged.

On API 24–25 without `MemAvailable` or memory PSI, a separate estimate adds `MemFree`, `Active(file)` and `Inactive(file)`. The sum must be at most 20% of RAM in both samples. The guide marks this approximation as `memory_signal=estimated_low`. Some file pages may be unavailable for reclaim. The `available_kib` field stays unknown. The ordinary `memory` guide does not use this estimate.

`guide` never applies the recommendation. Record [all three activities](repeatable-trials.md#three-activities-in-one-trial) and repeat the guide with `--trial` and the baseline file. Only perform the reviewed operation after a fresh plan and owner approval. Disabling the optional app also stops its notifications and sync. Preserve the receipt for [rollback](maintenance.md). The [emulator results in Russian](pressure-trial.ru.md) apply only to the tested workload.

## If the app reloads on return

To find out **how often** the main process restarts, use the [20-return protocol](retention.md). It requires no forced stops. Keep these records separate from timing trials. Older releases can use the [manual count of visible reloads](#compare-workloads-on-older-android).

On API 24–36 use `reload` to investigate repeated reloads while switching between apps such as a reader and notes. Protect both apps and every other required package. The first command only observes. In the second, replace `com.example.optional` with an app the owner confirms is unnecessary. Record a [return and first-action baseline](repeatable-trials.md#return-after-process-loss-and-first-action) in `observed-pair` or `reloaded` mode before the second command.

~~~text
python3 start.py guide ID --symptom reload --keep-package com.example.reader --keep-package com.example.notes --format en
python3 start.py guide ID --symptom reload --keep-package com.example.reader --keep-package com.example.notes --unused-package com.example.optional --trial b1.trial.json --format en
~~~

- Without an unused app declaration, `memory_review` identifies the largest persistent background memory user that met both pressure checks. Only eligible, unprotected apps are considered. You see the package, two proportional set size (PSS) readings and the CPU samples. This is a local observation. It neither proposes a command nor establishes that you can do without the app. If you need that app, add it to `--keep-package` and repeat the scan.
- `target_observations` compares four process samples for each protected app, matching both PID and start time. A surviving process may be a helper. Missing entries may reflect incomplete data. Process turnover or a splash screen alone cannot identify the cause of an exit.
- On API 30–36, `new_low_memory_reports` counts new [Android low-memory exit records](https://developer.android.com/reference/android/app/ApplicationExitInfo#REASON_LOW_MEMORY) during this scan for a package with a dedicated UID. A reset or unrecognised history gives `?`. Zero means no new reports in the available history. It cannot rule out eviction. This count includes all processes of the package.
- Both snapshots must show memory pressure and the background app's PSS must reach 10% of total RAM in each. The lower PSS reading ranks first, with minimum sustained CPU use breaking ties. This can identify a large app that is barely using CPU. The approximate API 24–25 fallback still requires sustained CPU use. Incomplete evidence gives no recommendation.
- Disabling an app stops its work, including notifications and sync. The guide grants no approval. Repeat all protections and `--trial` when planning and applying an approved change. Keep the receipt, [roll back](maintenance.md) and check required functions. Recreate the original load to compare speed after rollback.

The [emulator measurements and rollback checks](app-return-trial.ru.md) (in Russian) separate resident returns from process recreation. Lower medians alone do not establish stable acceleration.

## Compare options from local history

Record 5–30 readings per phase. Choose the minimum gain in milliseconds, uncertainty and conditions upfront. Add an optional relative target such as `--min-gain-percent 15` at baseline. Both targets must pass. Subtract the uncertainty from the fastest reference including restoration, and add it to the slowest changed reading. The percentage uses that adjusted reference without rounding.

Keep all related records together in a private folder outside the checkout. Substitute its path for `HISTORY`. The command reads `*.trial.json` files directly in that folder, up to 30 sessions. Each variant binds one installation, original state, protection set and change. Use the same task, device, build, method, conditions, function checks and reboot design throughout the folder. Variants are numbered by first appearance in time order, independent of file names.

~~~text
python3 start.py trial-history HISTORY --device-type phone --purpose everyday --format en
python3 start.py guide ID --symptom app --device-type phone --purpose everyday --keep-package REQUIRED.PACKAGE --history HISTORY --trial NEW.trial.json
~~~

The first command runs offline. Each option needs at least two independent complete cycles. Incomplete sessions with a baseline remain visible. Failed functions, regression, overlapping alternatives within timing error or drifting reference ranges prevent a preference. Invalid, duplicated or incompatible records block comparison. Files and owner answers are unauthenticated observations.

The second command checks the latest restored receipt against the device. `NEW.trial.json` is a fresh baseline outside the history folder. Match the rules, checks, conditions and timing. The guide requires current evidence of load and a matching installation and protections before suggesting a fresh plan. Review trials with a separate reboot control manually. If an essential function fails, stop and agree on recovery. Offer rollback if the benefit is unclear.

After an approved change, record the `after` phase alongside the fresh baseline outside the history folder. Review the current trial while it is still active.

~~~text
python3 start.py trial-decision ID NEW.trial.json AFTER.trial.json --history HISTORY --device-type phone --purpose everyday --format en
~~~

The command checks the live change against the journal twice. Offer immediate rollback if a required function failed. If evidence is insufficient, agree on recovery and record the `restored` phase. Even a repeatable gain leaves the decision to the owner. Keep the receipt.

## Compare workloads on older Android

For API 1–23, 37 and unknown versions use a manual workload without system changes. For offline planning, supply estimated capacity. Inspection uses `MemTotal` when readable. Bands up to 256, 512 and 1024 MiB guide workload size. They cannot establish current memory pressure.

~~~text
python3 batch.py plan --api-level 10 --ram-mib 256 --device-type reader --purpose reading
python3 batch.py plan --api-level 21 --ram-mib 512 --device-type box --purpose playback
python3 start.py firmware-catalog --api-level 21
~~~

On API 1–23, for memory, multitasking and reload symptoms the guide reuses two existing reads of `/proc/meminfo`. With unchanged capacity, two readings of `MemAvailable` at or below 20% of RAM indicate little headroom. On kernels without this field, the sum of `MemFree`, `Active(file)` and `Inactive(file)` can provide an estimate. `MemFree` alone cannot establish pressure. Even with repeated low readings, try only a lighter workload without system changes.

On an older Android device with little memory, start with one familiar task. On a reader, for instance, compare an illustrated chapter, a text copy and the original chapter after restoring it. Preserve the book and reading position. Other options include display-sized photos or local media.

If you want to **keep a page open**, choose `--symptom reload`. In each of the three phases switch to the same second app and return to the book 20 times. Leave both tasks open. Count returns with a visible screen reload. Use your actual counts in place of these illustrative numbers. Include `--same-conditions` only if all other workloads were comparable.

~~~text
python3 start.py guide ID --symptom reload --device-type reader --purpose reading --format en
python3 start.py workload-check --purpose reading --device-type reader --reload-counts 10 7 12 --same-conditions --check-function home=unchecked --check-function remote-buttons=unchecked --format en
~~~

The second command works offline on any version. It compares the trial with the smaller of the original and restored counts. Here, 10 down to 7 is a 30% reduction. If either reference is zero the reduction is undefined. Even a reduction of 30% needs functional checks and a repeat. Seeing a reload cannot establish a process exit or its cause, verify system rollback or measure speed. Stop if a function fails, restore the original workload and check it again.

If every required function works, repeat all three phases on the same device with the same two apps. Make 20 new returns in each phase. Keep the original three counts in `--reload-counts` and add the new observations with `--repeat-reload-counts`. Mark a function `works` only if you verified it in all six phases. These example counts meet the threshold twice.

~~~text
python3 start.py workload-check --purpose reading --device-type reader --reload-counts 10 7 12 --repeat-reload-counts 13 3 5 --same-conditions --check-function home=works --check-function remote-buttons=works --format en
~~~

The reference counts are 10 and 5, giving reductions of 30% and 40%. Each cycle must reach at least 30%. A failed or missing check or a change in conditions precludes a positive verdict. The command cannot verify that the two sets of observations are independent.

To measure **response time**, run a separate timing comparison. Choose thresholds before measuring. Replace the illustrative numbers with actual timings. Only mark functions `works` if tested throughout. If unsure, keep `unchecked` and omit `--same-conditions`.

~~~text
python3 start.py workload-check --purpose reading --device-type reader --before-ms 840 860 850 855 845 --after-ms 650 620 640 655 645 --restored-ms 835 850 865 855 840 --min-gain-ms 100 --timing-error-ms 20 --min-gain-percent 15 --same-conditions --check-function home=unchecked --check-function remote-buttons=unchecked --format en
~~~

This command runs without ADB and cannot verify the device's restored state. Distinguish the manual check from [hardware qualification](hardware-acceptance.md).
