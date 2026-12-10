<p align="right"><a href="README.ru.md" lang="ru">Русский</a></p>

<h1 align="center">Androbolic</h1>

<p align="center"><strong>Clean up an older Android. Keep the apps and features you rely on.</strong></p>

Turn off an app you no longer use, keep its data, and bring it back if you need it. Androbolic works from your computer with Android phones, tablets, TVs, TV boxes and aftermarket car stereos that have debugging enabled.

**First run.** The launch link is all you need. Paste it into a coding assistant that can run commands on your computer, such as local Codex. The assistant gets the project, prepares the tools and shows a numbered list of devices.

```text
https://github.com/0xczFsdjNyW1cmUF0/Androbolic/blob/main/AGENTS.md
```

**Repeat use.** Install the optional [`$androbolic` skill](docs/setup.md#install-the-androbolic-skill) to start the same workflow by name in a new Codex chat.

<p align="center">
  <img src="docs/images/androbolic-cover.webp" width="780" alt="Phone, TV and car stereo shown in an X-ray style">
</p>

## Your first cleanup

1. **Pick your Android.** Connect by USB or Wi-Fi. Select the device from the assistant's list and approve debugging if Android prompts you.
2. **Choose what can go.** Tell the assistant what feels slow and what must keep working. Review the plan before approving an app you recognise. Androbolic disables it for the main Android user and keeps its data.
3. **Check the result.** Open the same app or screen again and check what matters to you, such as playback or the remote. You can time the task before and after. If you want the disabled app back, ask for a rollback.

Works from Windows, macOS and Linux, without an Android app or root access. [Connection help](docs/setup.md) · [Terminal commands](docs/setup.md#terminal-commands)

## What you can do today

| Available | What it gets you |
| --- | --- |
| **Disable one optional app** | Live cleanup for eligible third-party apps on Android 7–16 (API 24–36). Androbolic records the app's original enabled state for rollback. |
| **Check whether the change helped** | Compare repeated timings for one task and record which functions still work. Results depend on the device, the app and what you measure. |
| **Try it without an Android device** | The offline demo shows a cleanup, a failed function check and recovery. Run `python3 start.py demo` from the project folder, or use `py -3 start.py demo` on Windows. [Get the project and run the demo](docs/maintenance.md#try-the-demo-without-a-device) |

Android's built-in and manufacturer packages stay in review. Ad and recommendation controls, file cleanup and kernel tuning are on the [roadmap](docs/landscape.md).

## Guides

- [Cleanup and rollback](docs/maintenance.md) · [How to measure a change](docs/maintenance.md#measure-one-task)
- [Checks by Android version](docs/android-batches.md) · [Example device report](examples/head-unit.md)

[Apache License 2.0](LICENSE) · [Licensing notes](docs/licensing.md)
