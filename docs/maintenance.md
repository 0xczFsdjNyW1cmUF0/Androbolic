# Clean up an Android device and undo changes

[← Androbolic](../README.md) · [Русский](maintenance.ru.md)

Start with an optional app you recognise. Disabling it stops Android from launching that app for the main user and preserves its data. While it is disabled, its icon, notifications and integrations may disappear. The result you can undo is the Android package's enabled state.

## Clean up from your computer

1. [Connect and select the device](setup.md#terminal-commands). Run the checkup to establish a baseline and pick a task to time, such as opening the same app.
2. Run `cleanup-plan` with the device ID to see third-party apps for review. Choose an exact package for an app you know and can do without. Run the package-specific plan and review its result.
3. Use the resulting plan ID to approve the change. Android's package state and Home resolution are checked after the change. Try the same timed task and check the features you still need.

```text
python3 start.py cleanup-plan ID
python3 start.py cleanup-plan ID PACKAGE
python3 start.py cleanup ID PACKAGE --confirm PLAN_ID
```

Replace the uppercase placeholders with values from the local output. Use `py -3` or `python` on Windows. The eligible set is limited to enabled third-party apps with a launcher entry, for Android API 24–36 and the foreground Android user 0. Cleanup rejects system packages, Home providers and recognised protected components. Manufacturer packages found during diagnostics remain under review for their exact firmware.

## Undo or recover after losing the connection

```text
python3 start.py discover
python3 start.py cleanup-plan ID
python3 start.py rollback ID RECEIPT
```

Select the same physical device from the fresh list. `cleanup-plan ID` shows the active receipt on this computer, including after an interrupted command. Androbolic checks that the build and installed app still match the record, restores the exact original enabled state and consumes the receipt. Finish the active trial before trying another app on the same device. Keep the local recovery database and receipts private.

If the connection dropped and the app is now disabled, Androbolic may be unable to tell who made the change. Add `--confirm-uncertain` to the rollback command only after confirming nobody changed the app's enabled state separately.

Avoid updating or reinstalling the app during the trial. If the build or the installed app changed, Androbolic stops and leaves the receipt for investigation. After rollback, the tool reports the state Android returned and keeps the last restored plan for reference. On equipment that loses power when switched off, check the app again after power returns. For a car stereo, check Home, media, Bluetooth, navigation and vehicle controls while parked.

## Read the diagnostic candidates

`debloat.py plan` lists packages that match known advertising or analytics names and other clues. A name match is a lead. The report marks these entries `review_only` because firmware can assign an unexpected role to a package. [Checks by symptom and rollback policy](optimization-policy.md#verified-reversal-is-a-release-condition) · [Device report template](device-report.md)

## Try the simulator without a device

```text
python3 debloat.py simulate
python3 debloat.py simulate --launcher-failure
```

The simulator changes a window animation and a test package, then restores them in reverse order. The second command demonstrates recovery after a failed Home check.
