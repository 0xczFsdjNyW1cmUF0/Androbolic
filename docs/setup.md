# Connect your device

[← Androbolic](../README.md) · [Русский](setup.ru.md)

Use a Windows, macOS or Linux computer and an Android device you own or manage. For a first connection, a USB data cable is the simplest option. Use Wi-Fi if your device has Wireless debugging and both devices are on the same local network.

## Start with a local assistant

1. Send the [Androbolic launch link](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/blob/main/AGENTS.md) to an assistant that can run commands **on your computer**. It opens or downloads the project and starts discovery. If a compatible Android Debug Bridge (ADB) is missing, Androbolic [installs an open-source build automatically](#prepare-adb).
2. Pick your device by number. If Android asks for permission, approve it on the device. For first-time Wi-Fi pairing, enter the six-digit code in the local terminal.
3. Tell the assistant what feels slow and what must keep working. It checks the device and can show you a cleanup plan to review. [What cleanup changes](maintenance.md)

> [!IMPORTANT]
> Work on a car stereo only while parked. Approve debugging only on devices you own or administer.

### Copyable prompt

Use this when your assistant can run local commands but does not open a bare link or load repository instructions automatically.

```text
Open or clone https://github.com/0xczFsdjNyW1cmUF0/Androbolic on my computer. Read AGENTS.md from the checkout. Run start.py discover yourself and show me the numbered device list. Wait for my choice before inspecting a device. Ask for my explicit approval before applying any cleanup.
```

The workflow needs file access and a terminal that can reach your device over USB or a trusted local network. If your chat cannot run local commands, use the [terminal route](#terminal-commands).

## If your device is missing

| What you see | What to do |
| --- | --- |
| Android asks to allow USB debugging | Unlock the device and approve the prompt. |
| Nothing appears over USB | Use a cable that transfers data. On Android, enable **Developer options → USB debugging**. Windows may need the manufacturer's driver, and Linux may need USB access rules. [Official USB setup](https://developer.android.com/studio/run/device#set-up) |
| Linux reports `usb_permissions` | Linux sees the USB device. Check your user's USB access and Android udev rules, reconnect the cable and run discovery again. [Linux USB setup](https://developer.android.com/studio/run/device#set-up) |
| Nothing appears over Wi-Fi, or this is the first connection | Join the same trusted Wi-Fi on both devices. Turn on **Developer options → Wireless debugging**, open **Pair device with pairing code**, and leave it open while the assistant scans again. Standard Wireless debugging is available from Android 11 on phones and Android 13 on TVs that support it. [Official Android guide](https://developer.android.com/tools/adb) |
| The network blocks Wi-Fi discovery | Use a USB data cable. For manual Wi-Fi setup, pair in a local terminal first if needed, using the address and port in the pairing dialog. Once paired, connect using the address on the main **Wireless debugging** screen. [Manual Wi-Fi connection](https://developer.android.com/tools/adb#connect-to-a-device-over-wi-fi) |

Wi-Fi discovery depends on the device announcing its debugging service on the local network. Some car stereos and other manufacturer firmware expose only USB debugging or use a vendor-specific network setup.

<details>
<summary>Where are Developer options?</summary>

Find **Build number** in the device settings and tap it seven times. The exact menu varies by device. Return to the settings and look for **Developer options**. [Android's guide](https://developer.android.com/studio/debug/dev-options#enable)

</details>

## Terminal commands

The main archive below follows the public version. To test RC1 use its extracted folder or the `codex/androbolic-rc-readiness` checkout. Confirm `python3 start.py --version` prints `Androbolic 0.1.0-rc.1`. Follow [guided diagnosis](guide.md) after discovery and inspection.

1. [Download the project as a ZIP](https://github.com/0xczFsdjNyW1cmUF0/Androbolic/archive/refs/heads/main.zip) and extract it, or clone the repository with Git.
2. Open a terminal in the extracted `Androbolic-main` folder, or in your Git checkout. You need [Python 3.9 or later](https://www.python.org/downloads/). Use `py -3` or `python` on Windows and `python3` on macOS and Linux.
3. Run discovery, then replace `ID` with the selection ID from the fresh device list. Each new scan on this computer replaces the previous IDs, including when another local assistant starts it.

```text
python3 start.py discover
python3 start.py inspect ID
```

Continue with [cleanup and undo](maintenance.md#clean-up-from-your-computer). After first-time Wi-Fi pairing, run discovery again to get the ID for the connected device. Standalone checks such as `batch.py inspect` and `checkup.py snapshot` require exactly one entry in ADB's device list with status `device`.

## Prepare ADB

To prepare ADB without scanning devices, run `py -3 start.py setup-adb` on Windows or `python3 start.py setup-adb` on macOS and Linux. Discovery runs the same check. Androbolic checks its managed open build first, then PATH, older caches and the Android SDK. The minimum revision on the `Version` line of `adb version` is 30.0.2.

If no compatible ADB is available, Androbolic automatically downloads [android-tools-static 36.0.1](https://github.com/meator/android-tools-static/releases/tag/36.0.1) from GitHub. This independent build uses open-source AOSP code without downloading Google's SDK archive. To select it even with an existing SDK, run the following command.

```text
python3 start.py setup-adb --source open
```

On Windows use `py -3` in place of `python3`. Builds are available for Windows x86 and x64, macOS Intel and Apple Silicon, and Linux x86, x86-64, ARMv6, ARMv7, ARM64, ppc64le and riscv64. For other architectures or offline setup, preinstall compatible ADB on PATH.

Androbolic checks pinned SHA-256 values for the archive, ADB, Windows libraries and component inventory (`SBOM.json`) before execution. It saves `LICENSE.txt` alongside them. It checks the cache again before reuse and stops on failure without switching sources. [Component licensing](licensing.md).

Setup leaves system ADB, PATH and any running ADB server alone. To restore normal lookup, close programs using the managed build and move only the `open-adb-36.0.1-…` directory out of the cache. The cache is under `%LOCALAPPDATA%\Androbolic` on Windows, `~/Library/Caches/Androbolic` on macOS and `$XDG_CACHE_HOME/androbolic` or `~/.cache/androbolic` on Linux. If no compatible installation remains, the next launch downloads the open build again.

### Optional Google download

Only `start.py setup-adb --source google` offers a [Google download](https://developer.android.com/tools/releases/platform-tools) when no compatible ADB is present on Windows, macOS or x86-64 Linux. The launcher shows the exact URL and requests two decisions in an interactive local terminal.

1. Read the [Android SDK License Agreement](https://developer.android.com/studio/terms). Type `I ACCEPT` only if you accept the terms and are eligible to do so. You need authority to act on behalf of an organisation. The download starts only after this step.
2. Open the temporary `NOTICE.txt` at the displayed path while the prompt is open. Check the component licences for your intended use, including any Windows libraries. Type `USE ADB` only if permitted. The launcher checks the ADB version and caches the selected files with their notices locally.

Press Enter to decline. Declining at the second step discards the temporary files. An assistant must leave both decisions to you. [Component licensing](licensing.md).

## Install the Androbolic skill

For repeated use with a compatible assistant, install the [Androbolic skill folder](../skills/androbolic/) using that client's skill installation process. The folder contains the portable `SKILL.md` instructions. In a client without skill support, use the launch link or the prompt above. [Agent Skills specification](https://agentskills.io/specification)

For Codex, one option is to run this command from the checkout where you want to use the skill.

```text
gh skill install 0xczFsdjNyW1cmUF0/Androbolic androbolic --agent codex --scope project
```

Open a new chat in that checkout and select the skill in your client. In Codex, invoke `$androbolic`. Try “Show me the demo” or “Help me disable an app and check whether it helped.” The GitHub CLI command accepts `--scope user` for all your local projects. [Skill instructions](../skills/androbolic/SKILL.md) · [GitHub CLI manual](https://cli.github.com/manual/gh_skill_install)

## Save and compare reports

```text
python3 checkup.py snapshot --output before.snapshot.json
python3 checkup.py snapshot --output after.snapshot.json
python3 checkup.py compare before.snapshot.json after.snapshot.json
```

Take both snapshots on the same physical device and software build. The offline comparison checks the reported manufacturer, model, Android version and API level. It shows changes in storage and memory. To check responsiveness, [time the same action before and after the change](maintenance.md#measure-one-task).

## Local agent workflow

Discovery prepares the open build when needed. If setup fails, show the owner the [setup instructions](#prepare-adb). Never switch to Google without the owner's request. Leave both Google decisions to the owner. Never prefill the answers or bypass the prompts with a separate download.

1. Reuse an Androbolic checkout or clone the repository. Read **AGENTS.md** and find a working Python 3.9+ interpreter by running its version command. On Windows try `py -3`, then `python`, then available app runtimes. Codex may have a bundled interpreter at `%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe`. On macOS and Linux try `python3`. If Python is missing, use the platform's trusted package manager or the [official Python downloads](https://www.python.org/downloads/), subject to local installation permissions.
2. Run `start.py discover` yourself. It finds or prepares ADB and scans for USB transports and advertised Wi-Fi services during the discovery window. Display the model where available, connection type and status in a numbered list. Keep the mapping to the selection IDs. If several generic Wi-Fi entries look alike, ask the owner to open the pairing screen on the intended device and refresh. For `duplicate_usb_serial`, ask the owner to leave only the intended USB device connected and scan again.
3. If the list is empty, ask for one concrete action from [the table above](#if-your-device-is-missing), then retry. Wait for the owner's choice, even with one candidate. For `authorize_usb`, explain the approval prompt before opening the connection. For `pairing_code`, start the next command in a visible local terminal so the owner can type the code privately.
4. Run `start.py inspect ID` with the ID from the latest list. It connects the chosen Wi-Fi device when needed, waits for approval and runs the read-only batch. If Wi-Fi fails before pairing, ask the owner to open the pairing screen and refresh. If the selected entry has disappeared, refresh the list and ask the owner to choose again.
5. Summarise the model, Android version and API level, available storage and memory, then the findings supported by this run's package plan. Report a non-empty `package_scan_error`. Keep raw output, serial numbers, addresses, selection IDs and pairing codes out of replies and public reports.

6. After first-time Wi-Fi pairing, refresh discovery and reselect the connected device. Follow [cleanup and undo](maintenance.md) and ask for approval of the exact app before applying the plan.

[Cleanup and undo](maintenance.md) · [Browse Android versions](android-batches.md)
