# Cleanup preview

## Scan from the laptop

On Windows run **py -3 debloat.py plan**. On macOS or Linux run **python3 debloat.py plan**. Use **python** on Windows if that is how Python is launched on your machine. Run it from the repository root with one already authorised ADB device and Android user 0 in the foreground.

The report lists known advertising or analytics packages, name-based leads and an Android Easter Egg candidate. All carry **review_only**. A protected-name count and a launcher-verification flag show what the guard recognised. The catalogue is intentionally small. An empty list means no known signal matched; it does not prove that the device lacks advertising or unused services.

## Try changes locally without connecting hardware

- **python3 debloat.py simulate** runs one synthetic package disable, restores its exact prior enabled state, halves a synthetic window animation scale, and restores the original value.
- **python3 debloat.py simulate --launcher-failure** makes the synthetic launcher check fail and shows the package rollback.
- Use **py -3** or **python** on Windows. The simulator uses a local temporary directory and never starts ADB.

Halving window animation duration changes how long those animations run. It does not measure CPU speed, memory savings or app launch speed. A used synthetic receipt cannot undo a later change.

## Practices adopted from competitors

| Reference | Practice used here |
| --- | --- |
| [CleanYourTV](https://github.com/Gathin23/cleanyourtv/blob/main/docs/restore.md) | Preview first, save pre-change state and validate the Home resolution before and after the simulated change. |
| [CleanYourHeadUnit](https://github.com/maxhayim/CleanYourHeadUnit#how-it-works) | Separate known candidates, uncertain clues and automotive/core protections. Require evidence before trusting a model/firmware-specific rule. |
| [headunit-debloat-skill](https://github.com/hamza39460/headunit-debloat-skill#whats-in-here) | Take a baseline, work in small steps and verify after the change. The demo uses one change at a time. |
| [Android Package Manager source](https://android.googlesource.com/platform/frameworks/base/+/master/services/core/java/com/android/server/pm/PackageManagerShellCommand.java) | Restore the previous default or explicitly enabled state, instead of always turning a package on. |

The implementation is original. The links document approaches and platform behavior.

[Optimization policy and mandatory batch rollback](optimization-policy.md).

## Gate for real changes

Before enabling live writes, prove that the tool can pin the active ADB transport and verify physical identity on reconnect, serialize changes and persist a one-use recovery receipt before writing, and handle an uncertain command outcome. Then verify approved packages on a named firmware and prove recovery with the physical device. A head-unit test includes the Home screen, audio, Bluetooth and navigation while parked; the owner checks safety-relevant vehicle integrations separately as applicable. Unknown firmware and name-based guesses stay in review. File a [device report](device-report.md) with the model, firmware, observed candidate and relevant limitations. Keep raw diagnostic dumps and pairing data private.
