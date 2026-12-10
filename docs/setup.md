# Connect your device

[← Androbolic](../README.md) · [Русский](setup.ru.md)

Use a Windows, macOS or Linux computer and an Android phone, tablet, TV or car stereo you own or manage. You only need to choose the device and approve the connection if Android asks.

## Start with a local assistant

1. Send the [Androbolic launch link](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/blob/main/AGENTS.md) to a coding assistant that can run commands **on your computer**. A chat running only in the cloud cannot reach your USB ports or local Wi-Fi.
2. Pick your device from the numbered list. If the list is empty, the assistant can check again after you enable debugging or connect a data cable.
3. If Android requests permission, approve it on the device. For first-time Wi-Fi pairing, enter the six-digit code at the local terminal prompt. Keep the code out of the chat.

> [!IMPORTANT]
> Work on a car stereo only while parked. Approve debugging only on devices you own or administer.

## If your device is missing

| What you see | What to do |
| --- | --- |
| Android asks to allow USB debugging | Unlock the device and approve the prompt. |
| Nothing appears over USB | Use a cable that transfers data. On Android, enable **Developer options → USB debugging**. Windows may need the manufacturer's driver, and Linux may need USB access rules. [Official USB setup](https://developer.android.com/studio/run/device#set-up) |
| Nothing appears over Wi-Fi, or this is the first connection | Join the same trusted Wi-Fi on both devices. Turn on **Developer options → Wireless debugging**, open **Pair device with pairing code**, and leave it open while the assistant scans again. Standard Wireless debugging is available from Android 11 on phones and Android 13 on TVs that support it. [Official Android guide](https://developer.android.com/tools/adb) |
| The network blocks Wi-Fi discovery | Use a USB data cable. For manual Wi-Fi setup, pair in a local terminal first if needed, using the address and port in the pairing dialog. Once paired, connect using the address on the main **Wireless debugging** screen. [Manual Wi-Fi connection](https://developer.android.com/tools/adb#connect-to-a-device-over-wi-fi) |

Wi-Fi discovery depends on the device announcing its debugging service on the local network. Some car stereos and other manufacturer firmware expose only USB debugging or use a vendor-specific network setup.

<details>
<summary>Where are Developer options?</summary>

Find **Build number** in the device settings and tap it seven times. The exact menu varies by device. Return to the settings and look for **Developer options**. [Android's guide](https://developer.android.com/studio/debug/dev-options#enable)

</details>

## Terminal commands

1. [Download the project as a ZIP](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/archive/refs/heads/main.zip) and extract it, or clone the repository with Git.
2. Open a terminal in the extracted `Androbolic-main` folder, or in your Git checkout. You need [Python 3.9 or later](https://www.python.org/downloads/). Use `py -3` or `python` on Windows and `python3` on macOS and Linux.
3. Run discovery, then replace `ID` with the selection ID from the fresh device list.

```text
python3 start.py discover
python3 start.py inspect ID
```

The launcher can download [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools) when ADB is missing. The standalone commands also look in the launcher cache.

Continue with [cleanup and undo](maintenance.md#clean-up-from-your-computer). After first-time Wi-Fi pairing, run discovery again to get the ID for the connected device. Standalone checks such as `batch.py inspect` and `checkup.py snapshot` require exactly one entry in ADB's device list with status `device`.

## Install the Androbolic skill

The public launch link works without installing a skill. For repeated use, open an Androbolic checkout and install the skill with a GitHub CLI version that supports `gh skill`:

```text
gh skill install . androbolic --from-local --agent codex --scope user
```

In another Codex chat, invoke `$androbolic` and say what you want to clean up, measure or restore. For Claude Code, use `--agent claude-code` when installing, then invoke `/androbolic`. The client still needs local command access and an authorised Android connection for live work. Use `start.py demo` to try the workflow without both. [Skill instructions](../skills/androbolic/SKILL.md) · [GitHub CLI manual](https://cli.github.com/manual/gh_skill_install)

## Save and compare reports

```text
python3 checkup.py snapshot --output before.snapshot.json
python3 checkup.py snapshot --output after.snapshot.json
python3 checkup.py compare before.snapshot.json after.snapshot.json
```

Take the second snapshot after the change you want to measure. Use the same physical device and software version for both snapshots. The offline comparison checks the software profile and reports changes in available resources in KiB.

## Local agent workflow

1. Reuse an Androbolic checkout or clone the repository. Read **AGENTS.md** and find a working Python 3.9+ interpreter by running its version command. On Windows try `py -3`, then `python`, then available app runtimes. Codex may have a bundled interpreter at `%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe`. On macOS and Linux try `python3`. If Python is missing, use the platform's trusted package manager or the [official Python downloads](https://www.python.org/downloads/), subject to local installation permissions.
2. Run `start.py discover` yourself. It finds or prepares ADB and scans for USB transports and advertised Wi-Fi services during the discovery window. Display the model where available, connection type and status in a numbered list. Keep the mapping to the selection IDs. If several generic Wi-Fi entries look alike, ask the owner to open the pairing screen on the intended device and refresh. For `duplicate_usb_serial`, ask the owner to leave only the intended USB device connected and scan again.
3. If the list is empty, ask for one concrete action from [the table above](#if-your-device-is-missing), then retry. Wait for the owner's choice, even with one candidate. For `authorize_usb`, explain the approval prompt before opening the connection. For `pairing_code`, start the next command in a visible local terminal so the owner can type the code privately.
4. Run `start.py inspect ID` with the ID from the latest list. It connects the chosen Wi-Fi device when needed, waits for approval and runs the read-only batch. If Wi-Fi fails before pairing, ask the owner to open the pairing screen and refresh. If the selected entry has disappeared, refresh the list and ask the owner to choose again.
5. Summarise the model, Android version and API level, available storage and memory, then the findings supported by this run's package plan. Report a non-empty `package_scan_error`. Keep raw output, serial numbers, addresses, selection IDs and pairing codes out of replies and public reports.

6. After first-time Wi-Fi pairing, refresh discovery and reselect the connected device. Follow [cleanup and undo](maintenance.md) and ask for approval of the exact app before applying the plan.

[Cleanup and undo](maintenance.md) · [Browse Android versions](android-batches.md)
