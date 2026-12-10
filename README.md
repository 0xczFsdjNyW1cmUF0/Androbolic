<p align="right"><a href="README.ru.md" lang="ru">Русский</a></p>

<h1 align="center">Androbolic</h1>

<p align="center"><strong>Give an older Android a lighter workload by turning off apps you no longer need.</strong></p>

<p align="center">
  <img src="docs/images/androbolic-cover.webp" width="900" alt="Illustration of a phone, TV and car stereo with diagnostic graphs">
</p>

<p align="center">
  <a href="docs/setup.md">Quick start</a> ·
  <a href="examples/head-unit.md">Example report</a> ·
  <a href="docs/maintenance.md">Cleanup and undo</a>
</p>

Androbolic helps you find apps that may contribute to a slow Android phone, TV or car stereo. It can disable an optional app after you approve it and restore its previous enabled state. Connect over USB or Wi-Fi from Windows, macOS or Linux.

> [!NOTE]
> This first cleanup mode handles one app Android classifies as third-party. It preserves app data. System and manufacturer packages flagged by the diagnostic scan require separate investigation.

## Run your first cleanup

1. Copy the [launch link](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/blob/main/AGENTS.md) into a coding assistant that can run commands **on your computer**, such as local Codex. The assistant prepares the tools and looks for devices.
2. Pick your device from the list. Android may ask you to allow USB debugging or enter a six-digit Wi-Fi pairing code in a local terminal.
3. Review the assistant's cleanup proposal and approve one app you recognise and can do without. After cleanup, repeat the same task on Android to see whether it feels faster. Ask the assistant to roll back if you want the app back.

[Getting connected and troubleshooting](docs/setup.md) · [Running the commands yourself](docs/setup.md#terminal-commands)

## Explore the results

| I want to… | Read |
| --- | --- |
| See what a report looks like | [Example for a car stereo](examples/head-unit.md) |
| Disable an app or undo cleanup | [Cleanup and undo](docs/maintenance.md) |
| Investigate lag, heat or low storage | [Checks by symptom](docs/optimization-policy.md) |
| Look up a version or technical feature | [Android versions](docs/android-batches.md) · [Feature catalogue](docs/feature-catalogue.md) |
| Share the findings for my device | [Device report template](docs/device-report.md) |

<details>
<summary>Do I need to install an Android app or root my device?</summary>

No app or root access is required on Android. Your computer uses Android Debug Bridge (ADB), Google's tool for talking to a device after you approve debugging. The guided launcher can prepare ADB for you.

</details>

<details>
<summary>Will it tell me why my device feels slow?</summary>

The report helps narrow down where to look. Free storage and memory are measurements of available resources. To measure responsiveness, time the same task on the same device under comparable conditions.

</details>
