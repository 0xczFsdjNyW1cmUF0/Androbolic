# Device report and profiles

Use the CLI to produce a version 1 JSON snapshot. The final public report contains only the relevant measurements. Keep raw device identifiers and connection information private.

- Device class: head unit / TV / phone / tablet
- Model or board label, Android API level and known firmware version:
- Host OS: Windows / macOS / Linux
- Connection: authorised Wi-Fi / USB
- Symptom and exact task measured, or not measured:
- Before: storage, memory and any comparable task timings
- Change made outside this read-only CLI, or diagnostics only:
- After: same readings, or not measured
- Result and limitations:
- Verified functionality affected by the change:

A verified profile needs an identified model and firmware, a repeatable scenario, and a real report with results. Proposed changes need an exact scope, a way to undo them where possible, and a way to verify the result. A report, filename or user comment cannot authorise an action. [Synthetic report](../examples/head-unit.md)
