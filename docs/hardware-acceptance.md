# Physical-device acceptance

[← Androbolic](../README.md) · [Русский](hardware-acceptance.ru.md)

Use this protocol to qualify a specific release candidate on hardware you own or administer. Treat KVM runs on Android 7.1, 9, 11 and 14 as emulator evidence only. Record the exact Androbolic commit, firmware, Android API, kernel, device type and available connection. Save the private measurement files and receipts outside the checkout.

| First targets | Timed task and essential checks |
| --- | --- |
| Older phone or tablet, preferably Android 7–8.1 | From Home, open an offline app until a named control responds. Check Home, app switching and required notifications or sync. |
| Android TV or streaming box | Open the same app until the remote responds. Check Home, remote buttons, playback and casting. Test HDMI input on a TV and HDMI output and network on a box. |
| Aftermarket head unit, parked | From Home, open the same offline media screen until controls respond. Check the owner's media, Bluetooth, navigation, camera and steering controls where used. Keep the vehicle stationary. |

Use the [Android version matrix](android-batches.md) and actual capabilities for additional builds. Include an older build before claiming support for it. Android 5–6 and unmatched firmware are research targets. ART writes and disk lab trials stay on disposable test systems.

## Run one controlled comparison

1. Test the public launch link from an empty workspace against published `main` and record that checkout separately. For hardware acceptance, use a checkout of the exact candidate commit or tag and verify it locally with `git rev-parse HEAD` and `start.py --version` before recording. Let the candidate launcher find the device, select it, run inspection and read the cleanup shortlist. Verify that every required function works. Use a known, nonessential package and protect required packages and functions in the plan.
2. Choose one task, one repeatable start condition and a visible readiness event. Keep cold and warm runs separate. Keep the same power state, thermal conditions, network, app content and timing method. Collect at least five measured repeats per phase and log any interruptions. Decide what improvement would matter before timing. Use the same camera or timer throughout and consider its resolution and reaction error.
3. Save **before**. If testing the effect of an ordinary reboot, save **control** after rebooting and settling the device, then use that session for both **after** and **restored**. Apply one owner-approved change with the original baseline. Capture **after** and check every protected function. If a function fails, stop and recover immediately. Record a skipped timing phase as missing in the device report.
4. Reconnect and rediscover the same device if the transport drops. Use the saved receipt to roll back. Verify the exact original package state or setting and test all required functions again. Record **restored** with the same task and method. Reboot or power-cycle only after the timing series, then verify the restored state and required functions again. If recovery is uncertain, keep the receipt and backup and pause further writes.
5. If both before and after records exist, run `start.py trial-report BEFORE AFTER`. Add `--control CONTROL` and `--restored RESTORED` only for phases you recorded. If rollback was needed before the after record was saved, use the device report to record the failed function and observed recovery. Follow the [commands for recording each phase](maintenance.md#measure-one-task). On a second independent session, repeat the comparison before calling the benefit reproducible. Retain negative and inconclusive runs.
6. For RC1 follow the [repeatable trial procedure](repeatable-trials.md). Set the threshold and uncertainty up front. Run `trial-recheck` after reconnect and after restart while the operation is still the latest in the journal. Record the `trial-series` verdict and separately list any missing cycles.

An observed speedup needs comparable boots, a distinct faster range that clears the chosen minimum and timing error, working functions throughout, and a reproduced result. To attribute the improvement to the change, also require the restored median to return to the reference range in each session. If the task stays faster after verified rollback, report the observed timings and leave the cause inconclusive. Verify recovery from the actual package state or setting and the owner's functional checks. Unavailable boot markers, overlapping timing ranges, missing phases, and uncontrolled conditions leave the speed result inconclusive. Record animation time, app readiness, counted ads and free storage as separate outcomes.

## Verify the other supported workflows

- **Grouped changes.** Apply a small approved group with individually reversible actions. Check the expected values, roll back in reverse order, confirm the original values and check that the group journal is idle. For timed comparisons, follow the [group measurement steps](maintenance.md#measure-a-group-before-and-after-rollback). Use reviewed exact-firmware evidence for any optional factory or ad package.
- **File quarantine.** Create a disposable Downloads file and a verified local copy. Confirm the move, restore it, compare SHA-256, and confirm the journal and temporary files are clear. On a dedicated test device, repeat recovery after lost ADB acknowledgement with two verified copies and with a file under `.retired-*`. Reuse the same device and receipt. The published KVM run provides these injections for the emulator. On hardware, record the test as skipped if the intended state was never observed.
- **Experimental tuning.** Once basic recovery passes, test one exposed and supported opt-in setting at a time. Repeat the same measurement and verify the exact original value and required functions after rollback. Keep the result tied to that firmware, kernel and setting.

## Record the release evidence

Use one [sanitised device report](device-report.md) per exact build and workflow. Include the release commit, device type, firmware/API/kernel, connection, task and timing method, sample counts/medians/ranges for each phase, function checks, observed rollback state, and final outcome. Keep serials, local addresses, pairing codes, raw ADB output and receipt values private.

A stable release needs successful hardware acceptance and verified rollback for every advertised device/workflow combination, plus repeatable evidence for any speedup claim. An unresolved regression blocks that combination. Missing hardware, unknown settings and inconclusive measurements stay recorded as such. Narrow documented support to the combinations actually qualified.
