# Licensing

[← Androbolic](../README.md) · [Русский](licensing.ru.md)

Androbolic's original materials are offered under the [Apache License 2.0](../LICENSE). Keep applicable notices when distributing copies or modifications and mark modified files as required. [Apache application guide](https://www.apache.org/legal/apply-license)

The [brand policy](brand-policy.md) explains how to identify a fork, integration or repair service. It leaves the software licence unchanged.

## Why Apache 2.0

The project is intended to be used and adapted in other agent tools, repair workflows and integrations. Apache 2.0 permits that reuse and includes an express patent license for covered contributor claims. MIT is a shorter permissive option with a simpler notice requirement. GPLv3 is a good fit when reciprocal source-sharing terms for distributed derivatives are a project goal. Androbolic uses permissive terms so downstream integrations can choose how to license their own work. [Apache 2.0 text](https://www.apache.org/licenses/LICENSE-2.0.html) · [MIT text](https://opensource.org/license/mit) · [GPLv3](https://www.gnu.org/licenses/gpl-3.0.html)

## What the repository distributes

Androbolic ships its own source. ADB binaries, USB libraries, drivers and SDK archives are outside the repository. Keep the tools cache out of releases. Bundling third-party binaries would require a separate dependency and redistribution review.

[ADB setup](setup.md#prepare-adb) reuses compatible local ADB. When missing, it downloads [android-tools-static 36.0.1](https://github.com/meator/android-tools-static/releases/tag/36.0.1) directly to the user's computer. Use `start.py setup-adb --source open` to select this build even with an installed SDK. [ADB](https://android.googlesource.com/platform/packages/modules/adb/+/78f769e0904c21771cccf6e4e7b239b21800e189/Android.bp) and [AdbWinApi](https://github.com/meator/AdbWinApi/tree/36.0.1p3) use Apache 2.0. Dependencies retain their own licences. Review the upstream component inventory and [libusb terms](https://github.com/libusb/libusb/blob/master/COPYING) before redistribution.

The optional [Google archive](https://developer.android.com/tools/releases/platform-tools) is subject to the [Android SDK License Agreement](https://developer.android.com/studio/terms). Sections 2 and 3 limit the general grant to app development for compatible Android implementations. Section 3.5 leaves open-source components under their own licences. For Windows Platform-Tools 37.0.1 the package notices identify ADB and both USB DLLs match the [Apache-licensed AOSP files](https://android.googlesource.com/platform/development/+/88f7870b2c652922dc2afb01c076737e8bc50130/host/windows/Android.bp) outside signing data and checksums. This supports local use for authorised device maintenance. The finding is specific to those components and revision. [Detailed audit in Russian](adb-licensing.ru.md).

The [standalone Androbolic skill](../skills/androbolic/) ships with a copy of the Apache 2.0 text in its own folder.

## When adding external material

- Record the source, revision, applicable licence and required credit for each imported file. Check code, data, graphics and fonts individually. Keep the copyright and permission notices for MIT material and follow any separate terms for data or fonts.
- Apache 2.0 code can be included in a GPLv3-covered combined work. Importing GPLv3 code into a combined work does not let us distribute the whole as Apache 2.0 alone. Review LGPL, AGPL, GPL-2.0-only and share-alike data terms for the specific use before any import. [Apache licence compatibility](https://www.apache.org/licenses/GPL-compatibility.html)
- Apply the relevant file-level licences to future kernel changes. [Linux kernel licensing](https://docs.kernel.org/process/license-rules.html)
