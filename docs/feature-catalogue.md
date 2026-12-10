# Optimization feature catalogue

[← Androbolic](../README.md) · [Русский](feature-catalogue.ru.md)

Use this reference to see what Androbolic can check on your Android version and what still needs evidence from the device.

The [JSON catalogue](../features.json) is the source of truth for feature IDs, categories, requirements, version bounds, and implementation status. [Optimization and rollback policy](optimization-policy.md) explains the reasoning and the release gate.

Run commands from the repository root with Python 3.9+. On Windows replace **python3** with **py -3** or **python**.

~~~text
python3 features.py catalog
python3 features.py probe --output device.snapshot.json
python3 features.py plan --profile device.snapshot.json --symptom startup
~~~

**catalog** and **plan** run offline. Use the [synthetic profile](../examples/device-profile.json) to try the planner without a device. For a real profile, pass the output of `features.py probe`. This read-only command requires just one authorised entry in the ADB list. It records the Android API level, firmware and kernel separately. Where readable, it detects PSI, active zRAM swap, CPU governors, cgroup v2 and a storage-pressure hint. The presence of cgroup v2 is one input to checking whether the firmware supports the app freezer. A `checkup.py snapshot` contains resource readings in a separate file format.

The symptom selector accepts **startup**, **home**, **app**, **storage**, **heat**, **streaming** and **memory**. Omit it for all researched features. A missing input remains unknown. Version mismatches and explicitly unavailable capabilities remain visible with their status.

| Field | Meaning |
| --- | --- |
| **tier** | Baseline observation, future automatic action, explicit opt-in, expert review, or excluded. |
| **status** | Available read-only workflow, simulated change, planned feature, or excluded feature. |
| **availability** | Requirements satisfied from input, unverified, unsupported, or excluded. A profile-supplied feature flag is planning evidence only. |
| **live_writes** | Always false for the offline catalogue. The [guided cleanup](maintenance.md) uses its own device-specific plan. |

Use `start.py cleanup-plan ID` to see apps for live cleanup review, then request a plan for the exact package. The separate `debloat.py plan` command flags package names for investigation and marks them `review_only`. For memory and storage readings use `checkup.py snapshot`. After a firmware change, collect a new profile. [Live cleanup and offline demo](maintenance.md)
