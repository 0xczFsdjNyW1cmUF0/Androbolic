# Clean up an Android device and undo changes

[← Androbolic](../README.md) · [Русский](maintenance.ru.md)

Start with an optional app you recognise. Androbolic disables it for the main Android user and keeps its data. While it is disabled, its icon, notifications and integrations may disappear. A local recovery record lets you restore the original enabled state.

## Clean up from your computer

1. [Connect and select the device](setup.md#terminal-commands). Run the checkup. To measure a change, pick one task and [record its baseline before cleanup](#measure-one-task).
2. Run `cleanup-plan` with the device ID and choose a launchable third-party app you recognise. The shortlist excludes system apps, Home providers, known protected components, and apps handling camera capture or navigation. On Android 10 and later, Androbolic also checks system roles for the main user. An incomplete role check stops planning.
3. Use the resulting plan ID to approve the change. Androbolic verifies that the app is disabled and Android still resolves the same Home screen. Test the functions you use and repeat the timed task if you took a baseline.

```text
python3 start.py cleanup-plan ID
python3 start.py cleanup-plan ID PACKAGE
python3 start.py cleanup ID PACKAGE --confirm PLAN_ID
```

Replace the uppercase placeholders with values from the local output. Use `py -3` or `python` on Windows. The eligible set is limited to enabled third-party apps with a launcher entry, for Android API 24–36 and the foreground Android user 0. Cleanup rejects system packages, Home providers and recognised protected components. Manufacturer packages found during diagnostics remain under review for their exact firmware.

## Choose what to check

Pick functions you actually use. Check them before and after the change, then again after rollback if needed.

| Device | Functions to check |
| --- | --- |
| Phone or tablet | Calls, alarms, notifications, payments and your usual apps. |
| TV or streaming box | Home and remote buttons, a streaming app, playback with sound, and HDMI inputs or casting if you use them. |
| Aftermarket car stereo | While parked, check Home, radio and audio, Bluetooth calls, navigation, the reversing camera and the steering wheel controls you use. Use the reported Android API and the exact firmware when recording results. |

`--keep-package` reserves an exact app package. `--keep-function` adds a manual check for the owner. Use `start.py cleanup-plan --help` for the supported function names, or keep other checks in your own notes.

## Undo or recover after losing the connection

```text
python3 start.py discover
python3 start.py cleanup-plan ID
python3 start.py rollback ID RECEIPT
```

Select the same physical device from the fresh list. `cleanup-plan ID` shows the active receipt on this computer, including after an interrupted command. Androbolic checks the build and installed app, restores the exact original enabled state and closes the receipt after verifying that Android lists the app as enabled. The result reports the restored app state, whether Android still resolves the same Home screen, and which functions still need your check. Finish the active trial before trying another app. Keep the local recovery database and receipts private.

If the connection dropped and the app is now disabled, Androbolic may be unable to tell who made the change. Add `--confirm-uncertain` to the rollback command only after confirming nobody changed the app's enabled state separately.

Avoid updating or reinstalling the app during the trial. If the build or the installed app changed, Androbolic stops and leaves the receipt for investigation. After rollback, the tool reports the state Android returned and keeps the last restored plan for reference. On equipment that loses power when switched off, check the app again after power returns. For a car stereo, check Home, media, Bluetooth, navigation and vehicle controls while parked.

**If an update or removal prevents rollback**, check the app in Android Settings and test the functions you need. To close the old record after that review, select the same device and run the command below. It archives the original plan on this computer and leaves the app in its current state. Future cleanup can proceed on supported Android versions.

```text
python3 start.py archive-receipt ID RECEIPT --confirm-reviewed
```

## Read the diagnostic candidates

`debloat.py plan` lists packages that match known advertising or analytics names and other clues. A name match is a lead. The report marks these entries `review_only` because firmware can assign an unexpected role to a package. [Checks by symptom and rollback policy](optimization-policy.md#verified-reversal-is-a-release-condition) · [Device report template](device-report.md)

## Measure one task

Pick a repeatable task such as opening a streaming app to the point where it responds. Use the same device, task, readiness criterion and timing method throughout. Record five runs in each phase in a local terminal, or supply 5–30 measured whole-millisecond values with `--samples-ms`. The timer includes your reactions, so treat small or variable differences as uncertain. Keep cold and warm starts separate with `--mode cold` or `--mode warm` if you can reproduce those conditions.

The following trial keeps media playback on the checklist. Use `--keep-package EXACT.PACKAGE` to protect a specific app, and repeat `--keep-function` for other required functions listed in `start.py cleanup-plan --help`. Use the same protection options in the plan and the approved command.

```text
python3 start.py trial-record ID before app-start before.trial.json --scenario "Open video app until controls respond" --check-function media=works
python3 start.py cleanup-plan ID PACKAGE --trial before.trial.json --keep-function media
python3 start.py cleanup ID PACKAGE --confirm PLAN_ID --trial before.trial.json --keep-function media
python3 start.py trial-record ID after app-start after.trial.json --baseline before.trial.json --check-function media=works
python3 start.py trial-report before.trial.json after.trial.json
```

Replace `media=works` with the actual result. Use `media=fails` if playback stopped working and `media=unchecked` until someone tests it. Stop and review recovery if an essential function fails. If the owner asks for rollback, run `start.py rollback ID RECEIPT`, then record with `restored` in place of `after` and add `--restored restored.trial.json` to the report command.

For a reboot-only control, restart before applying cleanup, rediscover the device and record the `control` phase with `--baseline before.trial.json`. Add `--control control.trial.json` to the report. If the firmware withholds a boot marker, use `--confirm-reboot` after verifying the restart yourself. The report indicates how the restart was checked.

The report includes medians, observed ranges and the source of the timings. Overlapping ranges or a detected reboot between the reference and the after measurement give an unclear result. Without boot markers, the report shows that boot comparability is unknown. Optional `--ad-events COUNT` records the ads you counted during the same task and observation window. Free space and ad counts appear separately from timing.

Keep the measurement files and receipt local. The offline report omits device identifiers, private task descriptions and the receipt. For a compatibility report, `--include-device-profile` adds the available model, Android API and build. Review these fields before sharing. [Device report template](device-report.md)

## Try the demo without a device

[Download the ZIP](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/archive/refs/heads/main.zip) and extract it, or use your existing checkout. Open a terminal in the project folder with Python 3.9 or later.

```text
python3 start.py demo
```

On Windows, run `py -3 start.py demo` or `python start.py demo`. The demo runs without ADB.

| Simulated result | Before | After cleanup | After rollback |
| --- | ---: | ---: | ---: |
| Median time | 920 ms | 720 ms | 920 ms |
| Remote buttons | Work | Fail | Work |

This example shows why timing and function checks both matter. The second scenario shows automatic rollback when the Home check fails. The timings are synthetic.

The `app_cleanup` section runs the same shortlist, disable and rollback code used on a connected device. It uses a simulated app and a temporary recovery database.

### Package and animation simulator

```text
python3 debloat.py simulate
python3 debloat.py simulate --launcher-failure
```

The simulator changes a window animation and a test package, then restores them in reverse order. The second command demonstrates recovery after a failed Home check.
