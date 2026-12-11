import unittest

from androbolic.adb_tools import CheckupError


PACKAGE = "example.optional.app"
OP = "RUN_ANY_IN_BACKGROUND"
UID = 10234
INVENTORY = f"package:android uid:1000\npackage:{PACKAGE} uid:{UID}\npackage:example.other uid:12345"
NO_OVERRIDE = "No operations.\nDefault mode: allow"


class AndroidFixture:
    def __init__(self):
        self.inventory = INVENTORY
        self.override = NO_OVERRIDE
        self.mode = f"{OP}: allow; time=+2s5ms ago"
        self.reads = []
        self.writes = []

    def read(self, *args):
        self.reads.append(args)
        if args == ("pm", "list", "packages", "--user", "0", "-U"):
            return self.inventory
        if args == ("cmd", "appops", "get", "--user", "0", str(UID), OP):
            return self.override
        if args == ("cmd", "appops", "get", "--user", "0", PACKAGE, OP):
            return self.mode
        raise AssertionError(f"Unexpected command {args!r}")

    def write(self, package, uid, expected, target):
        self.writes.append((package, uid, expected, target))
        self.mode = f"{OP}: {target}"


class AppOpsTrialTests(unittest.TestCase):
    def test_prepare_apply_and_restore_change_only_the_exact_package_mode(self):
        from androbolic.background_trial import apply, matches, prepare, restore

        android = AndroidFixture()
        plan = prepare(android.read, 28, PACKAGE)
        self.assertEqual(plan, {"uid": UID, "previous": "allow", "value": "ignore"})
        self.assertEqual(android.writes, [])
        self.assertTrue(matches(android.read, 28, PACKAGE, plan, applied=False))
        apply(android.read, android.write, 28, PACKAGE, plan)
        self.assertTrue(matches(android.read, 28, PACKAGE, plan, applied=True))
        restore(android.read, android.write, 28, PACKAGE, plan)
        restore(android.read, android.write, 28, PACKAGE, plan)
        self.assertTrue(matches(android.read, 28, PACKAGE, plan, applied=False))
        self.assertEqual(android.writes, [(PACKAGE, UID, "allow", "ignore"), (PACKAGE, UID, "ignore", "allow")])

    def test_unsupported_version_or_invalid_exact_name_requires_no_device_reads(self):
        from androbolic.background_trial import prepare

        for api, package in ((27, PACKAGE), (37, PACKAGE), ("28", PACKAGE), (28, PACKAGE + " && x")):
            with self.subTest(api=api, package=package):
                android = AndroidFixture()
                with self.assertRaises(CheckupError):
                    prepare(android.read, api, package)
                self.assertEqual(android.reads, [])

    def test_uid_override_and_ambiguous_uid_read_are_rejected(self):
        from androbolic.background_trial import prepare

        for override in ("", "No operations.", "No operations.\nDefault mode: ignore",
                         f"Uid mode: {OP}: allow", f"Uid mode: {OP}: ignore"):
            with self.subTest(override=override):
                android = AndroidFixture()
                android.override = override
                with self.assertRaises(CheckupError):
                    prepare(android.read, 30, PACKAGE)

    def test_verify_entire_user_zero_inventory_and_require_unshared_application_uid(self):
        from androbolic.background_trial import prepare

        for inventory in (INVENTORY + f"\npackage:example.peer uid:{UID}", INVENTORY + "\nunknown-line",
                          INVENTORY.replace("10234", "1000"), "package:example.optional.app.extra uid:10234",
                          INVENTORY + "\npackage:example.other uid:12345"):
            with self.subTest(inventory=inventory):
                android = AndroidFixture()
                android.inventory = inventory
                with self.assertRaises(CheckupError):
                    prepare(android.read, 30, PACKAGE)

    def test_implicit_default_or_ambiguous_package_mode_is_ineligible(self):
        from androbolic.background_trial import prepare

        for mode in (NO_OVERRIDE, f"{OP}: default", f"{OP}: ignore", f"{OP}: foreground", f"{OP}: allow; injected",
                     f"Uid mode: {OP}: allow\n{OP}: allow", f"{OP}: allow\n{OP}: allow"):
            with self.subTest(mode=mode):
                android = AndroidFixture()
                android.mode = mode
                with self.assertRaises(CheckupError):
                    prepare(android.read, 36, PACKAGE)

    def test_apply_refuses_to_mutate_changed_or_tampered_preflight(self):
        from androbolic.background_trial import PreconditionChanged, apply, prepare

        android = AndroidFixture()
        plan = prepare(android.read, 30, PACKAGE)
        with self.assertRaises(PreconditionChanged):
            apply(android.read, android.write, 30, PACKAGE, {**plan, "value": "default"})
        android.mode = f"{OP}: ignore"
        with self.assertRaises(PreconditionChanged):
            apply(android.read, android.write, 30, PACKAGE, plan)
        android.mode = NO_OVERRIDE
        with self.assertRaises(PreconditionChanged):
            apply(android.read, android.write, 30, PACKAGE, plan)
        self.assertEqual(android.writes, [])

    def test_apply_and_rollback_fail_when_the_write_cannot_be_verified(self):
        from androbolic.background_trial import PreconditionChanged, apply, prepare, restore

        android = AndroidFixture()
        plan = prepare(android.read, 30, PACKAGE)
        with self.assertRaises(CheckupError) as failure:
            apply(android.read, lambda *args: None, 30, PACKAGE, plan)
        self.assertNotIsInstance(failure.exception, PreconditionChanged)
        android.mode = f"{OP}: ignore"
        with self.assertRaises(CheckupError):
            restore(android.read, lambda *args: None, 30, PACKAGE, plan)

    def test_rollback_verifies_the_original_mode_when_android_prunes_the_package_entry(self):
        from androbolic.background_trial import apply, matches, prepare, restore

        android = AndroidFixture()
        android.mode = f"{OP}: allow"
        plan = prepare(android.read, 28, PACKAGE)
        apply(android.read, android.write, 28, PACKAGE, plan)

        def write_and_prune(package, uid, expected, target):
            android.write(package, uid, expected, target)
            if target == "allow":
                android.mode = NO_OVERRIDE

        restore(android.read, write_and_prune, 28, PACKAGE, plan)
        restore(android.read, write_and_prune, 28, PACKAGE, plan)
        self.assertTrue(matches(android.read, 28, PACKAGE, plan, applied=False))
        self.assertEqual(android.writes, [(PACKAGE, UID, "allow", "ignore"), (PACKAGE, UID, "ignore", "allow")])

    def test_rollback_preserves_independent_changes_and_requires_uncertain_confirmation(self):
        from androbolic.background_trial import prepare, restore

        android = AndroidFixture()
        plan = prepare(android.read, 30, PACKAGE)
        android.mode = f"{OP}: ignore"
        with self.assertRaises(CheckupError):
            restore(android.read, android.write, 30, PACKAGE, plan, allow_restore=False)
        android.mode = f"{OP}: deny"
        with self.assertRaises(CheckupError):
            restore(android.read, android.write, 30, PACKAGE, plan)
        android.override = f"Uid mode: {OP}: ignore"
        with self.assertRaises(CheckupError):
            restore(android.read, android.write, 30, PACKAGE, plan)
        self.assertEqual(android.writes, [])
