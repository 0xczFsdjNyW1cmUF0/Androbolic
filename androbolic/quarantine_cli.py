"""Quarantine CLI orchestration and trusted helper selection."""

import re

from . import cleanup
from .adb_tools import CheckupError
from .android_quarantine import AndroidQuarantineBackend, run_helper
from .quarantine import Identity, Quarantine


def run(device, directory, args):
    helper = None

    def invoke(*command):
        checksum, provisioned = helper
        return run_helper(device, checksum, *command, provisioned=provisioned)

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    backend = AndroidQuarantineBackend(
        read_identity=lambda: Identity(device.key, device.build), verified_helper=invoke,
    )
    workflow = Quarantine(backend, directory / "quarantine.sqlite3")
    active = workflow.active()
    if args.command == "quarantine-archive":
        if args.confirm != args.receipt:
            raise CheckupError("Confirm the exact quarantine receipt to archive after a firmware change.")
        if device.shell("getprop", "ro.build.fingerprint") != device.build:
            raise CheckupError("Could not verify the current firmware.")
        return workflow.archive(args.receipt, args.backup)
    if args.command == "quarantine-status":
        return active or {"status": "idle"}
    if active and args.command == "quarantine-plan":
        return active
    if active and args.command == "quarantine":
        raise CheckupError("An active receipt blocks this move. Run quarantine-status to find it.")
    checksum = args.helper_sha256
    if checksum is not None and not re.fullmatch(r"[a-f0-9]{64}", checksum):
        raise CheckupError("Use the SHA-256 of the reviewed quarantine helper.")
    if args.command == "quarantine-rollback":
        helper = workflow.recovery_helper(args.receipt)
        if helper is None:
            if checksum is None:
                raise CheckupError("Supply the original helper SHA-256 to restore this older receipt.")
            helper = (checksum, False)
        elif checksum is not None and checksum != helper[0]:
            raise CheckupError("The helper differs from the original quarantine receipt.")
        if args.ndk is not None:
            if not helper[1]:
                raise CheckupError("Reinstall the original manually managed helper before restoring.")
            from .quarantine_provision import ensure_helper

            ensure_helper(device, args.ndk, expected_checksum=helper[0])
        return workflow.rollback(args.receipt)
    if checksum is None:
        from .quarantine_provision import ensure_helper

        checksum = ensure_helper(device, args.ndk, install=args.command == "quarantine-plan")
        helper = (checksum, True)
    else:
        helper = (checksum, False)
    workflow.inventory([args.name])
    proposed = workflow.plan(args.name, args.backup)
    binding = cleanup.digest(args.choice, device.transport, helper, proposed["plan_id"])
    if args.command == "quarantine-plan":
        return workflow.publish(binding)
    return workflow.apply(proposed["plan_id"], approval=(binding, args.confirm), helper=helper)
