# How often does Android evict an app?

[Русский](retention.ru.md) · [Choose a trial](guide.md) · [Recovery](maintenance.md) · [Android 14 results in Russian](retention-active.ru.md)

Count main-process restarts when returning to the same page in a book. During recording Androbolic reads Android state while you switch apps. A new process might restore the previous screen. A surviving process can still reload content. Use a [separate timing trial](repeatable-trials.md) for responsiveness.

**Android 1–6 and 17 (API 1–23 and 37), unknown version or missing system data.** Use the same launcher and [count visible reloads manually](guide.md#compare-workloads-on-older-android). The guide suggests a lighter workload and a way to restore the original. This report leaves the cause unknown.

**Android 7–10 (API 24–29).** Record the first 20 returns to count restarts. The cause stays unknown. The guide cannot recommend disabling an app on the strength of this record. Stop after the baseline.

**Android 11–16 (API 30–36).** The full cycle requires Android to report a low-memory exit and the further checks below to pass.

## Find a background app

Reproduce the problem, protect both apps and check which package occupies memory in the background.

~~~text
python3 start.py guide ID --symptom reload --keep-package com.example.reader --keep-package com.example.notes --format en
~~~

A “Review only” entry indicates sustained memory use. Find out what the app does and whether you need it. Two high PSS readings alone cannot establish that this app causes restarts. Stop at observation unless the owner confirms the package is unnecessary.

## One cycle

These examples require Android user 0. Substitute a local ID from the latest `discover` and your actual package names. Protect every required app. The target needs a dedicated UID and a main process named after its package. Start with [diagnostics](guide.md#if-the-app-reloads-on-return). Park before working on a car head unit.

1. Pick two distinct apps. Keep the same screens, power source, background workload and usage pattern. Never swipe away a task or force a process to stop. Follow the prompts in the terminal. First show the target screen. Then open the other app and return through Recents 20 times. Wait for the intended screen and press Enter at every prompt. If the task or focus changes unexpectedly, repeat the complete phase.

Report `works` only after testing that function in the current phase. Use `unchecked` for unknown results and `fails` for failures. Include the functions requested by `guide` and repeat them throughout. The example assumes the owner has confirmed that `com.example.optional` is unnecessary.

~~~text
python3 start.py retention-record ID before b1.json --target com.example.reader --partner com.example.notes --conditions "Offline note and book, same pages and background work" --check-function home=works --check-function notifications=works --check-function sync=works
python3 start.py guide ID --symptom reload --keep-package com.example.reader --keep-package com.example.notes --keep-function home --keep-function notifications --keep-function sync --unused-package com.example.optional --trial b1.json --format en
~~~

2. Review the recommendation. With a retention baseline the guide checks for confirmed low-memory exits and compares them with current load measurements. Investigate low storage, missing evidence or unchecked functions first. Stop if the guide withholds the recommendation. Include any additional protected apps with `--keep-package` in the recording commands as well.

~~~text
python3 start.py cleanup-plan ID com.example.optional --keep-package com.example.reader --keep-package com.example.notes --keep-function home --keep-function notifications --keep-function sync --trial b1.json
~~~

3. Apply the fresh plan only after explicit approval. Disabling the optional app stops its work and notifications. Save the receipt locally. After a disconnect or interruption, inspect `cleanup-plan ID` first.

~~~text
python3 start.py cleanup ID com.example.optional --keep-package com.example.reader --keep-package com.example.notes --keep-function home --keep-function notifications --keep-function sync --trial b1.json --confirm PLAN_ID
~~~

4. Test required functions and repeat the 20 returns. If a function failed, skip recording, stop further changes and discuss rollback.

~~~text
python3 start.py retention-record ID after a1.json --target com.example.reader --partner com.example.notes --baseline b1.json --same-conditions --check-function home=works --check-function notifications=works --check-function sync=works
~~~

5. With approval, restore the original state, test the functions and read back the package and Home separately.

~~~text
python3 start.py rollback ID RECEIPT
python3 start.py rollback-check ID RECEIPT --check-function home=works --check-function notifications=works --check-function sync=works
~~~

Read the `result` field. A value of `state_verified: true` confirms technical recovery. If you see `function_failed`, stop and investigate the failure. For `check_required_functions`, test the remaining functions. The `restored` record does not inherit answers from `rollback-check`. Enter the actual result for each function again.

6. Start the original background work again. Enabling the package alone does not replay the workload. Supply `--same-conditions` only if the conditions really match.

~~~text
python3 start.py retention-record ID restored r1.json --target com.example.reader --partner com.example.notes --baseline b1.json --same-conditions --check-function home=works --check-function notifications=works --check-function sync=works
~~~

## Read the comparison

Repeat with fresh files `b2.json`, `a2.json`, `r2.json`, a new plan and receipt. Repeat the conditions description exactly. Use the same Android boot, build, installations and screens without intervening operations. Keep these records separate from `*.trial.json`. The comparison runs offline.

~~~text
python3 start.py retention-report --cycle b1.json a1.json r1.json --cycle b2.json a2.json r2.json --format en
~~~

Read each count as restarts per 20 returns. On API 30–36 confirmation requires a fresh [Android LOW_MEMORY event](https://developer.android.com/reference/android/app/ApplicationExitInfo#REASON_LOW_MEMORY) for the previous main process. Android 7–10, restricted readings, gaps in history and ambiguous events leave the cause unknown. Other reasons are counted separately. The recorder compares the PID and start time, task, screen and current window. It saves no raw dumps, PIDs or package names. Keep the local records private because they contain device bindings and receipts.

Each of at least two consecutive cycles must reduce restarts by at least 30% against **both** loaded references. For example, 10 → 7 → 11 passes the numerical test, while 10 → 7 → 9 falls short. A reference with zero restarts cannot establish a reduction. Unexplained or unrelated exits, inconsistent conditions or thermal mitigation prevent a positive result. Owner-reported function checks are separate. A report never applies a change automatically or establishes launch speed.

The report also shows whether **every** return before the change and after rollback recorded memory pressure in every cycle. In JSON this is `all_reference_returns_under_pressure`. Each sample needs at most 20% of RAM available or memory PSI `some avg10` of at least 1%. A missing reading needs the other signal to qualify. The restart count target (`goal_met`) and function checks remain separate.

The guide separates pressure during 20 returns from two fresh readings. A short scan can miss brief pressure. With the same workload, run an unnamed scan when background work begins and again during the slow switch. In the [emulator experiment](retention-trial.ru.md#сверка-с-отдельной-сводкой-процесса) the same service's share of physical memory fell while it continued using CPU. If the latest reading does not confirm the issue, avoid disabling an app on the strength of the older result. If any function failed, keep the restored state and check the function again even if fewer restarts were measured.

Each phase shows medians for available RAM, swap in use and CPU utilisation. Memory is read with the partner app in front. Overall CPU busy time covers the interval from the switch prompt through verification of the second screen. It includes the time spent waiting for input, so keep the pace consistent. The optional package's CPU share in `guide` uses one core as its unit. Swap usage alone cannot identify the type of swap. A question mark means there were too few valid readings for a median.

If Android denies access to pressure stall information (PSI), the file records those values as unknown. Free space is checked separately using `df` or available block counts on `/data`. If storage is low, inspect it before the next trial. See the [Debian rehearsal](../tools/retention/README.md) for a disposable lab test.
