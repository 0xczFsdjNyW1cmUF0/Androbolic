# Run on Windows, macOS or Linux

Use an AI agent that can run commands on **this laptop**, or run the commands below yourself. An ordinary cloud chat cannot use the laptop's ADB connection.

## One-time setup

Download the package for your operating system from [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools). Extract it and add the extracted platform-tools directory to PATH. If you already have ADB and Python, skip installation. Use Python 3.9 or later.

| Laptop | Check prerequisites | Start the snapshot from this repository |
| --- | --- | --- |
| Windows (PowerShell) | Run **adb version** and **py -3 --version** | **py -3 checkup.py snapshot** |
| macOS | Run **adb version** and **python3 --version** | **python3 checkup.py snapshot** |
| Linux | Run **adb version** and **python3 --version** | **python3 checkup.py snapshot** |

On Windows, if your Python installation provides **python** instead of **py**, use **python checkup.py snapshot** after checking **python --version**.

## Connect the device

If your device exposes **Wireless debugging**, connect it and the laptop to the same trusted Wi-Fi. On the device select **Pair device with pairing code**. Run **adb pair PAIRING_ADDRESS** with the address and pairing port shown there and enter the code locally. If the device does not auto-connect, run **adb connect CONNECTION_ADDRESS** using the address on the main Wireless debugging screen. The pairing and connection ports can differ.

Alternatively use a USB data cable on a device with standard USB debugging and accept Android's authorisation prompt on the device. Confirm **adb devices** lists exactly one device and its state is **device**. Disconnect other devices and emulators, including any offline or unauthorised entries. Windows may require an OEM USB driver, and Ubuntu may require udev setup. [USB setup](https://developer.android.com/studio/run/device#set-up). Keep pairing codes and device identifiers out of the chat. [Official ADB guide](https://developer.android.com/tools/adb)

## Prompt for a local coding agent

~~~text
Запусти Androbolic из корня репозитория на этом ноутбуке. Используй batch.py inspect для нашей ОС и сопоставь результаты с docs/android-batches.md. Устройство уже подключено и авторизовано. Если CLI не видит ровно одно устройство, остановись и назови проблему. Возьми кандидатов только из package_plan этого запуска. Если указан package_scan_error, сообщи его и не объединяй данные с другим сканом. Верни короткий вывод по модели, версии/API Android, доступному месту и памяти. Ничего на устройстве не меняй. Не копируй в ответ адреса, код сопряжения, серийники и сырые логи. Не называй рост свободной памяти ускорением.
~~~

## Save and compare reports

Add **--output before.snapshot.json** to the snapshot command to save UTF-8 JSON. After a later change made outside this tool, capture **after.snapshot.json** on the same physical device. Run **python3 checkup.py compare before.snapshot.json after.snapshot.json**, using **py -3** or **python** on Windows. The comparison works offline and reports new minus old in KiB. It checks matching software profiles, which does not establish that the captures came from the same physical device. Use its output to compare readings on the same device without an intervening Android version change.

[Review candidates and run the simulator](maintenance.md).

Use **batch.py inspect** to collect the complete read-only package for the selected Android API. [Android batch matrix](android-batches.md).
