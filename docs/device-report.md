# Share a device report

[← Androbolic](../README.md) · [Русский](device-report.ru.md)

For a recorded trial, start from `start.py trial-report`. Add `--include-device-profile` to include the model, Android API and build after reviewing them. Keep the private measurement files and recovery receipt local. [Measured cleanup](maintenance.md#measure-one-task)

A good report helps someone with the same model understand what you observed. Copy the template below and keep only the relevant readings from your JSON snapshot. Use “not measured” when a reading is missing.

> [!IMPORTANT]
> Keep serial numbers, local addresses, pairing codes and raw ADB output out of public reports.

## Report template

| Field | What to include |
| --- | --- |
| Device | Phone, tablet, TV or car stereo and the model or board name |
| Android | Version, API level and firmware build if known |
| Computer and connection | Windows, macOS or Linux and authorised USB or Wi-Fi |
| What you noticed | The symptom and the exact action you timed, if any |
| Before | Free storage, available memory and any comparable timings |
| What changed | Describe the change made separately or record “diagnostics only” |
| After | The same readings on the same physical device and software build |
| Observations | What improved, what still happens and what remains uncertain |
| Functions checked | Any affected features you personally verified |

Confirming support for a model takes an identified firmware build, a repeatable scenario and observed results on hardware. A proposed change also needs a precise scope, a way to check the result and a recovery plan where possible. Reports are evidence. The owner approves actions separately.

[See a completed example](../examples/head-unit.md) · [Save a JSON snapshot](setup.md#save-and-compare-reports)
