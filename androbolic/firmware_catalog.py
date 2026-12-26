"""Evidence from individual public AVD jobs, never a firmware allowlist."""

from .adb_tools import CheckupError


_LINK = "https://github.com/0xczFsdjNyW1cmUF0/Androbolic/actions/runs/{}/job/{}"
# Keep negative and limited results. A job link pins the harness revision and its exact image setup.
_JOBS = (
    (10, 50321950431, 155226831768, "settings_reopen_per_launch_flag", "no_persistent_change",
     "Measure a reopen separately from a cold start. Confirm Settings focus and Home after each run."),
    (19, 50304586515, 155166943594, "settings_force_stop_per_launch_flag", "no_persistent_change",
     "The flag affected one disposable Settings launch. Check all three timing distributions."),
    (21, 50318840676, 155215985357, "scale_stored_runtime_unconfirmed", "restored_before_fallback",
     "Read WindowManager separately. Restore the scale before testing a single launch flag."),
    (23, 50304586515, 155166944250, "scale_stored_runtime_unconfirmed", "restored_before_fallback",
     "A settings readback did not confirm the runtime change. Verify exact restoration first."),
    (25, 50380022319, 155429864484, "free_plus_file_pages_lab_estimate", "package_and_home_verified",
     "Missing MemAvailable stays unknown. Keep the emulator file-page estimate separate."),
    (34, 51872933698, 160374165200, "more_available_memory_timing_inconclusive", "package_and_home_verified",
     "Compare timing independently of the memory change. Keep negative outcomes."),
    (36, 50318840676, 155215985292, "group_scale_package_recovered", "package_scale_home_journal_verified",
     "Recheck the original scale, package, Home and idle journal. Timing ranges overlapped."),
)


def catalogue(api=None):
    if api is not None and (type(api) is not int or not 1 <= api <= 999):
        raise CheckupError("Use an Android API level between 1 and 999.")
    rows = [{"api_level": sdk, "observation": note, "recovery": recovery, "next_check": check,
             "emulator_only": True, "write_authorized": False, "firmware_match": False,
             "source": _LINK.format(run, job)}
            for sdk, run, job, note, recovery, check in _JOBS if api is None or api == sdk]
    return {"observations": rows, "physical_builds": 0, "live_writes": False,
            "match_policy": "api_context_only", "local_evidence_command": "firmware-review"}
