<p align="right"><a href="README.ru.md" lang="ru">Русский</a></p>

<h1 align="center">Androbolic</h1>

<p align="center"><strong>Help older Android devices respond faster. Measure each change and keep a way back.</strong></p>

Androbolic helps you clean up and tune an older Android phone, tablet, TV, streaming box or aftermarket head unit from your computer. Disable an app you no longer use, deal with crowded Downloads, or try a targeted system adjustment. Measure the same everyday task before and after, then keep the change or restore the original state.

[Diagnostic plans for Android 1–17](docs/android-batches.md) account for what you use the device for. Ordinary changes require API 24–36 and the relevant firmware capabilities. A separate benchmark targets disposable legacy emulators.

**0.1.0-beta.6** can identify sustained background load, record resource readings alongside timings and prepare a verified open-source ADB build. [Published builds](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/releases). See the [release notes](CHANGELOG.md) and [recovery guide](docs/maintenance.md). Compatibility and repeatable speed gains on physical hardware still need verification. Check your local version with `python3 start.py --version` or `py -3 start.py --version` on Windows.

The development branch adds [repeated comparisons and recovery checks](docs/repeatable-trials.md) after beta.6. See the [release candidate roadmap](docs/landscape.md).

**First run.** Send the launch link to an AI assistant that can open the repository and run commands on your computer. It prepares the tools and shows a numbered list of devices.

```text
https://github.com/0xczFsdjNyW1cmUF0/Androbolic/blob/main/AGENTS.md
```

If your computer has no compatible ADB, Androbolic [automatically installs the open-source build](docs/setup.md#prepare-adb) from android-tools-static.

**Repeat use.** Install the optional [Androbolic skill](docs/setup.md#install-the-androbolic-skill) if your assistant supports Agent Skills. Select `androbolic` or invoke `$androbolic` where supported. If the link alone does not start discovery, use the [copyable prompt](docs/setup.md#copyable-prompt).

<p align="center">
  <img src="docs/images/androbolic-cover.webp" width="780" alt="Phone, TV and car stereo shown in an X-ray style">
</p>

## Your first session

1. **Pick your Android.** Connect by USB or Wi-Fi. Select the device from the assistant's list and approve debugging if Android prompts you.
2. **Pick the problem.** Tell the assistant what feels slow and what must keep working. It can show available performance readings and prepare a change for you to approve.
3. **Compare the same task.** Repeat the timing and check playback, notifications, the remote or any other feature you rely on. Use the local recovery record if you need to undo the change.

Works from Windows, macOS and Linux, without an Android app or root access. [Connection help](docs/setup.md) · [Terminal commands](docs/setup.md#terminal-commands)

## What this beta includes

| Available | What it gets you |
| --- | --- |
| **Review and disable an optional app** | Get a shortlist of launchable third-party apps on Android 7–16 (API 24–36). Androbolic checks the exact package before asking you to approve a change. |
| **Review factory apps and ads** | With reviewed evidence for the exact firmware and package, disable an optional factory app or a dedicated ad package for the primary user. [Factory cleanup and group recovery](docs/maintenance.md#apply-and-restore-a-group) |
| **Measure the effect and undo it** | Compare repeated timings for one task and record which functions still work. Androbolic can restore the app's original enabled state and record the result of a repeat measurement. |
| **Identify sustained app load** | Run [resource-scan](docs/maintenance.md#identify-background-load) for user 0 on API 24–36. Review CPU and memory evidence before choosing a reversible trial. Changes require approval. |
| **Inspect system load and trial a change** | Read performance, kernel and ART data. Experimental trials include animation, background apps, cached-app freezing, strict Private DNS and compatible kernel settings. Each action has its own recovery record. |
| **Quarantine a file from Downloads** | Save a verified copy to your computer. With a local Android NDK, Androbolic prepares the matching helper automatically, then moves the selected file after approval. If the connection drops, reconnect to the same device and retry rollback. Keep the local backup until recovery is complete. [Storage guide](docs/maintenance.md#review-downloads-and-save-a-verified-copy) |
| **Try ART compilation in a disposable emulator** | Compile one test app on Android 14–16 and restore the whole saved emulator snapshot. On ordinary Android devices, ART inspection is read-only. [ART trial](docs/maintenance.md#rehearse-art-on-a-disposable-emulator) |

**Try the full sequence offline.** Run `python3 start.py lab` or `py -3 start.py lab` on Windows. The lab tests ad and OEM package changes, Private DNS, ART, cached apps, memory and I/O in a synthetic batch with reverse recovery. It also rehearses file quarantine and restoration. [Run the lab](docs/maintenance.md#run-the-batch-lab) · [Roadmap](docs/landscape.md)

## Guides

- [Cleanup and rollback](docs/maintenance.md) · [How to measure a change](docs/maintenance.md#measure-one-task)
- [Checks by Android version](docs/android-batches.md) · [Example device report](examples/head-unit.md)
- [Physical-device acceptance protocol](docs/hardware-acceptance.md)

Source code lives in [androbolic/](androbolic/), with the Android helper in [native/](native/) and tests in [tests/](tests/).

[Apache License 2.0](LICENSE) · [Licensing notes](docs/licensing.md) · [Brand policy](docs/brand-policy.md) · [ADB setup](docs/setup.md#prepare-adb)
