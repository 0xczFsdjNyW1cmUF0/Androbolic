# Optimization feature catalogue

The [JSON catalogue](../features.json) is the source of truth for feature IDs, categories, requirements, version bounds, and implementation status. [Optimization and rollback policy](optimization-policy.md) explains the reasoning and the release gate.

Run commands from the repository root with Python 3.9+. On Windows replace **python3** with **py -3** or **python**.

~~~text
python3 features.py catalog
python3 features.py probe --output device.snapshot.json
python3 features.py plan --profile device.snapshot.json --symptom startup
~~~

**catalog** and **plan** run offline. Use the [synthetic profile](../examples/device-profile.json) to try the planner without a device. For a real profile, pass the output of **features.py probe**. A regular **checkup.py snapshot** is a different file type. **probe** uses one authorised ADB device and only read commands. It records the device-reported Android API level, firmware and kernel separately. Where readable, it detects PSI visibility, the active zRAM swap entry, CPU governor visibility, a cgroup v2 mount and a storage-pressure hint. A visible feature does not imply it can or should be changed: cgroup v2 alone does not establish that the freezer is active or supported by the firmware.

The symptom selector accepts **startup**, **home**, **app**, **storage**, **heat**, **streaming** and **memory**. Omit it for all researched features. A missing input remains unknown. Version mismatches and explicitly unavailable capabilities remain visible with their status.

| Field | Meaning |
| --- | --- |
| **tier** | Baseline observation, future automatic action, explicit opt-in, expert review, or excluded. |
| **status** | Available read-only workflow, simulated change, planned feature, or excluded feature. |
| **availability** | Requirements satisfied from input, unverified, unsupported, or excluded. A profile-supplied feature flag is planning evidence only. |
| **live_writes** | Always false in this preview. A plan cannot apply a change. |

Use **debloat.py plan** for actual package candidates and **checkup.py snapshot** for memory and storage measurements. Simulated disabling and rollback remain separate, using **debloat.py simulate**. Support claims for hardware require a named device and build, evidence and exact recovery. After a firmware change, collect a new profile.
