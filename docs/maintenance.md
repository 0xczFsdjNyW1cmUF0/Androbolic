# Review flagged packages

[← Androbolic](../README.md) · [Русский](maintenance.ru.md)

Androbolic can flag installed apps and system components for a closer look. Each flag comes with a short reason.

> [!NOTE]
> Every real-device candidate is marked `review_only`. The simulator demonstrates disabling a package and restoring its previous state.

## Scan from the laptop

From the project folder run `py -3 debloat.py plan` on Windows or `python3 debloat.py plan` on macOS and Linux. You can also use `python` on Windows. The ADB list must contain just one authorised device, with Android user 0 active. [Connect and check your device](setup.md#terminal-commands)

The report lists known advertising or analytics packages, clues based on package names, and the Android Easter Egg when found as a system package. It shows how many package names matched protection rules and whether the home screen could be identified. An empty list means the scanner found no matches in its current catalogue.

## Try changes locally without connecting hardware

```text
python3 debloat.py simulate
python3 debloat.py simulate --launcher-failure
```

The first run shortens the simulated window animation and disables one test package, then undoes both changes in reverse order. The second simulates a failure of the home-screen check and shows the recovery. Use `py -3` or `python` on Windows. The simulator works in a local temporary folder without starting ADB.

Halving window animation duration changes how long those animations run. It does not measure CPU speed, memory savings or app launch speed. A used synthetic receipt cannot undo a later change.

## References for the design

| Reference | Practice used here |
| --- | --- |
| [CleanYourTV](https://github.com/Gathin23/cleanyourtv/blob/main/docs/restore.md) | Preview first, save pre-change state and validate the Home resolution before and after the simulated change. |
| [CleanYourHeadUnit](https://github.com/maxhayim/CleanYourHeadUnit#how-it-works) | Separate known candidates, uncertain clues and automotive/core protections. Require evidence before trusting a model/firmware-specific rule. |
| [headunit-debloat-skill](https://github.com/hamza39460/headunit-debloat-skill#whats-in-here) | Take a baseline, work in small steps and verify after the change. The demo uses one change at a time. |
| [Android Package Manager source](https://android.googlesource.com/platform/frameworks/base/+/master/services/core/java/com/android/server/pm/PackageManagerShellCommand.java) | Restore the previous default or explicitly enabled state, instead of always turning a package on. |

## Gate for real changes

Before enabling changes on hardware, verify a named model and firmware, prove that an ADB reconnect leads back to the same physical device, run one change at a time, and record its previous state before writing. Recovery must handle an interrupted command and use each record once. On a parked car, test the home screen, audio, Bluetooth and navigation. The owner checks safety-related vehicle functions separately where relevant. Unknown firmware and package names alone remain leads for review.

[Requirements for changes and recovery](optimization-policy.md#verified-reversal-is-a-release-condition) · [Device report template](device-report.md)
