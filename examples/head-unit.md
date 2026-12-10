# Example report for an Android car stereo

[← Androbolic](../README.md) · [Русский](head-unit.ru.md)

> [!NOTE]
> This is a fictional example of a trial on a parked vehicle. It does not establish support or a speed gain on real hardware.

The owner wanted to see whether disabling an old game made a slow map app quicker to open.

| What we recorded | Result |
| --- | --- |
| Device | Demo XY-10 aftermarket car stereo |
| Android | Android 11 (API 30), fictional build `XY10-DEMO` |
| Connection | Windows computer over USB |
| Task | Open the same map app until the controls respond, five times in each phase |
| Before | Median 4.2 seconds, range 4.0–4.5 seconds |
| Change | Disabled one owner-approved game. Marked navigation and media as required. |
| After | Median 4.1 seconds, range 3.9–4.4 seconds |
| Functions checked | Home opened, the map loaded and media played. |
| Rollback | Restored the game and confirmed it opened again. |

## Decision

The ranges overlapped, so the owner could not establish a speed gain and chose to restore the game.

[Use this report template](../docs/device-report.md) · [Checks for slow Android devices](../docs/optimization-policy.md)
