# Androbolic

[Русский](README.ru.md)

Android package review and reversible maintenance experiments from a Windows, macOS or Linux laptop. Start with one authorised device and a local AI agent or terminal.

[Setup and agent prompt](docs/setup.md) · [Cleanup preview](docs/maintenance.md) · [Optimization and rollback policy](docs/optimization-policy.md) · [Device report](docs/device-report.md) · [Feature catalogue](docs/feature-catalogue.md) · [Android version batches](docs/android-batches.md)

- **Review real packages.** The scanner identifies known advertising and analytics packages and flags name-based clues separately. It excludes recognised vehicle-critical patterns and a known active launcher. Each candidate is for review.
- **Test changes in the simulator.** Run **debloat.py simulate** to apply two synthetic changes and undo both in reverse order. Add **--launcher-failure** to test automatic recovery after the second change fails. The simulator never connects to Android hardware.
- **Measure independently.** Use **checkup.py snapshot** and **compare** with two reports from the same physical device and software profile. Storage and memory changes are separate from responsiveness.

Real scanning requires Python 3.9+ and Android Platform-Tools. On Windows run commands with **py -3** or **python**. On macOS and Linux use **python3**.

The preview writes to a synthetic device only. A live automatic action must have verified firmware support and a tested way to restore the previous state. APK and Google Play are later milestones.

Run **batch.py inspect** on one authorised device or **batch.py plan --api-level 34** offline. Simulations cover API 24–36. Android 17 and unknown versions stay read-only.
