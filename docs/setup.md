# Run Androbolic from a laptop

Send the [repository URL](https://github.com/0xczFsdjNyW1cmUF0/Androbolic) to a coding agent that can run commands on **this laptop**. When the list appears, pick your device by number. If Android asks for approval, accept it on the device. For a first Wi-Fi pairing, enter the six-digit code into the local terminal prompt. A cloud-only chat has no access to the laptop's USB ports or local Wi-Fi.

## Local agent workflow

1. Open a local checkout or clone the URL, then read **AGENTS.md**. Find a working Python 3.9+ interpreter by running its version command. On Windows try **py -3** and **python**, then check available local app runtimes before installing. On macOS and Linux try **python3**. Use an existing interpreter where possible. If Python is missing, use the platform's trusted package manager or the [official Python downloads](https://www.python.org/downloads/), subject to local installation permissions. Complete this on the laptop instead of handing command entry to the owner.
2. Run **start.py discover** with that interpreter. The launcher reuses local ADB or downloads official Android Platform-Tools into a per-user cache. It uses ADB's USB list and advertised Wi-Fi services. Display a numbered list with model when available, USB/Wi-Fi/emulator, and the connection status. Retain the mapping to the selection IDs and use those IDs for the next command. Ask the owner to choose a device they recognise as theirs. If several generic Android entries look the same, ask the owner to open the pairing screen only on the intended device, then refresh.
3. If the list is empty, ask for one concrete action suited to the device using the steps below and run discovery again. If a candidate is available, wait for the owner to choose it, including when there is only one. Show the USB approval instruction before selecting an `authorize_usb` entry. For a `pairing_code` entry, start the next command in a visible local terminal so the owner can type the code privately.
4. Run **start.py inspect ID**. It connects the chosen Wi-Fi device when needed, waits for Android authorisation, checks the selected transport, and runs the read-only batch. If Wi-Fi connection fails before pairing, ask the owner to open **Pair device with pairing code** and refresh the list. If the selected entry has disappeared, rediscover and show the new list before proceeding.
5. Summarise the model, Android version/API, storage and memory, then the findings supported by this run's package plan. If the report has `package_scan_error`, report the gap. Keep local addresses, serials, selection IDs, pairing codes and raw output out of the reply. Free space and memory readings describe resource availability.

## When Android needs an action

| What the agent sees | What the owner does |
| --- | --- |
| USB debugging needs authorisation | Unlock Android and approve the USB debugging prompt. |
| No USB device | Use a USB data cable and turn on **Developer options → USB debugging**. Windows may need the manufacturer's driver. Linux may need USB access rules. [Official USB setup](https://developer.android.com/studio/run/device#set-up) |
| No Wi-Fi device, or first-time pairing | Join the same trusted Wi-Fi as the laptop, turn on **Developer options → Wireless debugging**, and open **Pair device with pairing code**. Keep the screen open during discovery. Wi-Fi debugging needs Android 11+ on phones and Android 13+ on TVs with standard support. [Official Android debugging setup](https://developer.android.com/tools/adb) |
| Wi-Fi discovery is unavailable on the network | Use a USB data cable, or have the agent connect locally using the address on Android's Wireless debugging screen. The address and port in the pairing dialog serve only for pairing. [Manual Wi-Fi connection](https://developer.android.com/tools/adb#connect-to-a-device-over-wi-fi) |

Use the system settings for the device you own or administer. On a head unit, work only while parked. Some firmware offers USB debugging or vendor-specific network debugging. Automatic Wi-Fi discovery requires the device to advertise an ADB service on the local network.

## Terminal commands

Use **py -3** or **python** on Windows and **python3** on macOS and Linux. Replace `ID` with the selection ID from the freshly discovered list.

```text
python3 start.py discover
python3 start.py inspect ID
```

For manual ADB setup, see [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools). Once exactly one authorised device is available, **batch.py inspect** also works directly with ADB on PATH.

## Save and compare reports

Add **--output before.snapshot.json** to **checkup.py snapshot** to save UTF-8 JSON. After a later change made outside this tool, capture **after.snapshot.json** on the same physical device. Run **python3 checkup.py compare before.snapshot.json after.snapshot.json**, using **py -3** or **python** on Windows. The comparison works offline and reports new minus old in KiB. It checks matching software profiles. Use it with captures you know came from the same device without an intervening Android version change.

[Cleanup candidates and the simulator](maintenance.md) · [Android batch matrix](android-batches.md)
