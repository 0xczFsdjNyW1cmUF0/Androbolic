# Does the improvement repeat?

[← Measurements](maintenance.md#measure-one-task) · [Русский](repeatable-trials.ru.md)

Use RC1. The published beta.6 still reads ordinary single trials. These extra commands apply to supported operations on API 24–36 with foreground user 0. Keep timing files, receipts and the recovery database on this computer, outside the checkout. Use `py -3` on Windows in place of `python3`.

## Decide what would count

Choose one everyday task with a clear end point, such as tapping an offline app and waiting until its controls respond. Keep the start state, app version and content, power, temperature, network and competing workload as constant as possible. Separate cold and warm starts. Replaying a stopped workload after rollback is a separate step. Enabling a package does not restart its process.

Set the smallest useful gain and a conservative uncertainty **per reading** before measuring. The example uses 150 ms and ±50 ms to illustrate the calculation. Choose values appropriate to your task and method. The terminal timer includes human reaction time. Record at least five runs per phase, or enter 5–30 actual integer readings with `--samples-ms` in every phase. Keep the same method throughout.

## Three activities in one trial

The development branch after RC1 can compare launch, work and switching together. This can catch a faster start that makes returning to an app slower. [Identify the competing workload](guide.md#launch-in-app-work-and-switching-under-low-memory) first.

1. Define the app pair, content, process state and observable end points. Time a cold start to the chosen response, one repeatable in-app action and a return from another app to the existing screen. Record a reload if the screen restarts. Do not count it as a hot return or discard slow attempts.
2. Use `trial-record ID before app-start` with `--mode cold`. As in the example below, declare the scenario, conditions, uncertainty and absolute threshold. A relative threshold via `--min-gain-percent` is also required. All three activities share the same criteria. Allow for the accuracy needed to time the shortest one.
3. Supply three equally sized sets of 5–30 positive integer millisecond readings in **every** phase. Keep the sample count constant. Use `--samples-ms` for cold launches, `--work-ms` for the action and `--switch-ms` for returns. This automatically includes system snapshots, which may be taken at a different moment from the delay. The entered times are observations provided by the operator.
4. Keep every required function check. Bind the plan and the approved change to the original file with `--trial`. Record `after`, carry out the agreed rollback, confirm the state and replay the competing workload. Only then record `restored`. Re-enabling a package does not resume its previous work.
5. Compare at least two independent complete cycles. Look at `activities` for `work` and `switch` and at `timing` for launch. A regression in any one task, drift between reference ranges, copying entire sets of readings, unchecked functions or unconfirmed recovery blocks a positive verdict.

These records use version 2. Compare them separately from version 1 single-activity trials. Leave the recorded fields intact and preserve all files and receipts until recovery is confirmed.

## Return after process loss and first action

For this version 3 trial, choose two apps. For example, leave a book open, switch to notes, return to the book and turn one page. Keep the starting page, time away and readiness cue fixed. Measure the return to that cue separately from the first action after it. Use [reload diagnostics](guide.md#if-the-app-reloads-on-return) to investigate competition for memory.

| `app-switch` mode | `--samples-ms` and `--work-ms` | `--reload-ms` and `--reload-work-ms` |
| --- | --- | --- |
| `resident` | Resident return and first action | Omit |
| `reloaded` | Same task restored in a new process and first action | Omit |
| `observed-pair` | Resident return and first action | Same task restored in a new process and the same action |
| `controlled-pair` | Resident return and first action | Same task after controlled process removal on a disposable emulator and the same action |

Replace these example numbers with **your own** measurements and `RESULT` with actual answers. Include every function from `guide`. Set thresholds and uncertainty in advance. A hand-operated stopwatch will rarely support the ±10 ms error in this example.

~~~text
python3 start.py trial-record ID before app-switch b1.trial.json --mode observed-pair --keep-package com.example.reader --keep-package com.example.notes --scenario "Return to book, turn page" --conditions "Same book and notes, 30 seconds in background" --min-gain-ms 10 --min-gain-percent 20 --timing-error-ms 10 --samples-ms 170 165 195 180 173 --work-ms 125 119 122 131 120 --reload-ms 941 823 912 859 907 --reload-work-ms 220 202 189 211 205 --check-function home=RESULT
~~~

- Repeat the same set of `--keep-package` options in `guide --trial`, `cleanup-plan` and the approved `cleanup`. Protect at least two distinct enabled apps. The baseline stores a digest of this set. For `after` and `restored`, supply `--baseline b1.trial.json`, the same number of fresh readings and the function checks. These measurements inherit the mode and protections. Only pass `--same-conditions` if true.
- Record 5–30 samples per metric in every phase. Decide on the order in advance. If you cannot tell which kind of return occurred, or reloads stop after the change, document the difference and leave the paired trial incomplete. Never substitute zero or a resident return. Do not terminate apps on the owner's device to fill a series.
- The CLI records observer input. It does not launch apps or verify the cause of process loss. The `controlled-pair` mode is diagnostic only and can never support keeping a change. Use separate folders for different modes and store the active cycle outside completed history.
- Read `timing` for the primary return and `activities.work` for the first action. Paired reports also show `activities.reload` and `activities.reload_work`. Decisions account for every metric, repetition across two cycles, function checks and [verified rollback](#verify-recovery-again).

## Record the first cycle

Use a fresh selection from `discover`. Inspect the device and review the [maintenance guide](maintenance.md). Substitute actual results for `RESULT` each time. Use `works`, `fails` or `unchecked` for Home and for every other protected function. Only the owner can verify that the functions work.

The example uses a reader with page buttons. `trial-report`, `trial-series`, `trial-recheck` and `rollback-check` accept the same `--device-type` and `--purpose` options as `inspect`. These options add the profile's function checks to the owner's list. For example, `--device-type tv --purpose playback` adds checks for remote buttons, HDMI input, media and casting. Missing observations stay `unchecked`. A report cannot create a new protection on a change you have already made. Pass the required `--keep-function` and `--keep-package` values when planning and applying it.

```text
python3 start.py trial-record ID before app-start b1.trial.json --scenario "Offline reader until page controls respond" --mode cold --min-gain-ms 150 --timing-error-ms 50 --conditions "Same book, battery, offline, cool, background radio stream off" --resources --check-function home=RESULT --check-function notifications=RESULT --check-function remote-buttons=RESULT
```

All three protocol options travel together. The record stores a digest of the conditions, plus a local scenario description. Save the exact wording for reuse. Leave personal information out of command lines and terminal history. A changed launcher or mismatched Android build stops the comparison.

For an optional relative threshold and additional system readings, add `--min-gain-percent 15 --system` to the baseline. Compare alternatives with [trial-history](guide.md#compare-options-from-local-history). Keep the original three required options.

1. For a reboot-only control, restart before making the change, rediscover the device and record `control` against the original baseline. Use the same control design for every cycle. After that, keep the same boot for the change and recovery measurements.
2. Review a new plan with `--trial b1.trial.json --keep-function home --keep-function notifications --keep-function remote-buttons` and every required package protection. Apply only after explicit approval and with the same options. Record the new timing while the change is active. For groups, pass `--group RECEIPT` on both subsequent records.
3. Confirm `--same-conditions` only if you reproduced the declared conditions in that phase, apart from the intended change. Omit it if unsure. Stop if a necessary function fails. Recover with the owner's permission before further experiments. Save an incomplete cycle as such.

```text
python3 start.py trial-record ID after app-start a1.trial.json --baseline b1.trial.json --same-conditions --check-function home=RESULT --check-function notifications=RESULT --check-function remote-buttons=RESULT
```

After the approved rollback, verify the original state, replay the reference workload and repeat the task. The first command below records the recovery observation. It does not undo a change.

```text
python3 start.py trial-record ID restored app-start r1.trial.json --baseline b1.trial.json --same-conditions --check-function home=RESULT --check-function notifications=RESULT --check-function remote-buttons=RESULT
python3 start.py trial-report b1.trial.json a1.trial.json --restored r1.trial.json --device-type reader --purpose reading
```

## Verify recovery again

If you had to roll back before collecting all timings, keep the restored receipt. Choose the same device from a new discovery and run `python3 start.py rollback-check ID RECEIPT`. This read-only check also works after an ordinary single change without a timing trial. For app cleanup on another foreground profile, repeat the original `--user N`. For a group use `--group` on user 0. Supply fresh observations with `--check-function home=RESULT` and the other required functions. An active receipt still needs recovery first.

A receipt alone cannot establish a boot change or app speed. The check refuses unknown or superseded receipts and missing installation evidence. Untimed beta.5 and beta.6 groups can lack a separate protection record. A fully restored group with an app cleanup or background step, optionally with animation steps, can be rechecked if every saved step exactly matches a fresh read of the originals and the same app and function protections. If evidence is insufficient, keep the receipt and verify manually.

After the timed phases and before any new operation, reconnect, run `discover` and select the same device again. If you also check persistence across a normal restart or power cycle, repeat discovery and the check afterwards. The command itself never restarts Android or changes settings.

```text
python3 start.py trial-recheck ID b1.trial.json r1.trial.json --check-function home=RESULT --check-function notifications=RESULT --check-function remote-buttons=RESULT --device-type reader --purpose reading
```

The check compares the latest restored journal entry with the device, installation or setting, protected packages and Home resolver. The result distinguishes the same boot, a different boot and an unknown boot. A changed boot alone cannot establish that the power was disconnected. An older trial needs a recorded Home target in its plan. A boot-specific setting may be impossible to verify after restart. If the check refuses, retain the receipt and investigate without another write.

The owner checks start as `unchecked` every time. Home resolution cannot prove that the Home screen works. A passing recheck does not replace failed or missing observations from an earlier phase.

## Compare independent cycles offline

Start another session from a new baseline. Reuse the wording, options, app installation, change and protections. Get fresh approval, use a fresh receipt, then record and check recovery again. Keep negative outcomes. Pass 2–30 complete cycles in chronological order. If present, put the control file between the baseline and the after file in **each** cycle and use `--control FILE` for the individual report.

```text
python3 start.py trial-series --device-type reader --purpose reading --cycle b1.trial.json a1.trial.json r1.trial.json --cycle b2.trial.json a2.trial.json r2.trial.json
```

This command reads files locally without ADB. It rejects mixed trials, repeated receipts, identical complete sets of samples and overlapping record times. Files and owner answers are observations, without independent authentication.

- Each cycle compares the slowest changed reading with the fastest reading across the reference and restored phases. Subtract twice the per-reading error. The remaining gain must reach the declared minimum. With the example settings, a gap of 250 ms just qualifies.
- The reference is the control when present, otherwise the baseline. The restored median must return to the reference range. Every required check, including Home, must pass throughout. The boot evidence and conditions must be comparable.
- `repeated_in_records` means every supplied cycle met those conditions. `regression` requires a slower range beyond the error margin of both comparisons. A smaller observed slowdown remains visible as `slower_observed`. Failed functions take priority. Missing checks or weak evidence leave the benefit inconclusive.

A series cannot establish causation, certify hardware or grant permission to apply a change again. Report missing runs separately and follow the [hardware protocol](hardware-acceptance.md) before making a device-specific claim.
