# Androbolic

[Русский](README.ru.md)

Android package review and reversible maintenance experiments from a Windows, macOS or Linux laptop.

**Get started by sending this repository URL to a local coding agent.** It prepares the tools, looks for Android devices over USB and Wi-Fi, and asks you to choose one. Confirm debugging on Android if prompted. The agent then runs the read-only check.

[Getting started](docs/setup.md) · [Cleanup preview](docs/maintenance.md) · [Optimization and rollback policy](docs/optimization-policy.md) · [Device report](docs/device-report.md) · [Feature catalogue](docs/feature-catalogue.md) · [Android version batches](docs/android-batches.md)

- **Review real packages.** The scanner identifies known advertising and analytics packages and flags name-based clues separately. It excludes recognised vehicle-critical patterns and a known active launcher. Each candidate is for review.
- **Test changes in the simulator.** Run **debloat.py simulate** to apply two synthetic changes and undo both in reverse order. Add **--launcher-failure** to test automatic recovery after the second change fails. The simulator never connects to Android hardware.
- **Measure independently.** Use **checkup.py snapshot** and **compare** with two reports from the same physical device and software profile. Storage and memory changes are separate from responsiveness.

The launcher uses Python 3.9+ and downloads Android Platform-Tools from Google if it cannot find ADB. Run **start.py discover** to list devices from a terminal. On Windows use **py -3** or **python**. On macOS and Linux use **python3**.

The preview writes to a synthetic device only. A live automatic action must have verified firmware support and a tested way to restore the previous state. APK and Google Play are later milestones.

Run **batch.py plan --api-level 34** for an offline plan. Simulations cover API 24–36. Android 17 and unknown versions stay read-only.
