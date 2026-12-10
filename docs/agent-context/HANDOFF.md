# Androbolic handoff

## Current goal

Make older Android devices more responsive through reversible cleanup. Diagnostic reads prepare the change and provide a baseline. The English and Russian README and setup guides describe the first cleanup flow.

## Workflow

The public launch instructions guide the assistant through discovery, device selection and a read-only checkup. After first-time Wi-Fi pairing, refresh the list for the connected device. The owner approves one optional third-party app before live cleanup.

Use `start.py cleanup-plan ID [PACKAGE]`, `start.py cleanup ID PACKAGE --confirm PLAN_ID` and `start.py rollback ID RECEIPT`. The selected transport, device identifiers, build, foreground user, app installation and enabled state are checked at the write boundary. A local SQLite journal stores the pre-change values before writes. An interrupted or uncertain change leaves an active receipt. Verified rollback closes the receipt and retains the most recent restored plan for diagnosis. System and manufacturer packages flagged by diagnostics remain under review for their exact firmware. Offline batch planning and simulation retain their original scope.

## Verification

On Windows with Python 3.13.17, `python -B -m unittest discover -s tests -v` passed 60 tests. CLI coverage includes exact default and explicit-enabled recovery, Home check failure, transport loss after the write, reconnecting to the same hardware, rejecting a different device or changed app, protecting a role holder, and refusing to replay a closed receipt. `python -B start.py discover --wait 0` reached the local ADB server and returned an empty device list. The code review findings were checked against the revised implementation and tests.

## Acceptance still open

- On a physical older device, exercise USB and Wi-Fi discovery, app selection, disabling, rollback after reconnect, and verification after Android power cycling. Capture a sanitised before/after timing on a repeatable task to see whether cleanup improves responsiveness.
- Establish and test per-build rules for the first optional preinstalled package. A package name or a community report alone does not qualify it.
- Test starting from the bare public link in a clean workspace with a connected device, after publishing the local changes.
