# Androbolic handoff

## Preview

Androbolic diagnoses Android over USB or Wi-Fi from a Windows, macOS or Linux computer. The public README files and seven user guides and examples have English and Russian editions. The direct link to [AGENTS.md](../../AGENTS.md) starts device discovery. The repository URL also works when an Androbolic checkout is already open.

The launcher and standalone commands use the same local ADB lookup. Discovery waits across the configured window and preserves ambiguous USB entries for a rescan with only the intended device. The device report checks the resolved Home component against the actual HOME candidates.

Each batch read uses a smart socket bound to the selected serial and transport ID, then checks the exact serial before running a command. An ADB transport can still reconnect between reads. Hardware diagnostics remain read-only. The Android API 24–36 rollback drills run against a synthetic device. API 37 and unknown versions remain read-only.

## Verification

On Windows with Python 3.12.14, `python -B -m unittest discover -s tests -v` passed 52 tests. The local ADB discovery command returned an empty device list. The API 24 failure simulation restored Home, and the API 37 plan reported `live_writes: false`. A separate loopback fixture exercised binding, exact serial lookup and the read on the bound connection.

GitHub Markdown rendered both README editions. Local validation covered 16 public Markdown pages, 91 links, 12 linked headings and seven offline command examples. The shared cover is a 1536 × 512 WebP. The setup section keeps the `local-agent-workflow` anchor used by launch instructions.

## Acceptance still open

- Give the public launch link to a fresh local agent in an empty workspace and verify that it clones Androbolic and reaches the device list. The draft already worked from an open checkout. The root repository URL from an empty workspace previously led to a GitHub metadata lookup.
- With a physical TV or car stereo, verify USB and Wi-Fi discovery, first-time authorisation, selection with multiple visible devices, and the read-only report. Save a sanitised report for the first device profile.
- Before enabling live mutations, verify physical identity after reconnect, a durable one-use transaction record and recovery on the exact build.
