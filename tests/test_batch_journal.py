import tempfile
import unittest
from pathlib import Path

from androbolic.adb_tools import CheckupError, TransportError
from androbolic.batch_journal import BatchJournal, ChangeRejected


class Fixture:
    def __init__(self):
        self.state = {"one": 1, "two": {"value": 2}, "three": "default"}
        self.identity = "fixture/build/a"
        self.trace = []
        self.reject = None
        self.disconnect = None

    def read(self, key):
        return self.state[key]

    def change(self, key, expected, target):
        if self.reject == (key, target) or self.state[key] != expected:
            raise ChangeRejected("The backend did not apply this action.")
        self.state[key] = target
        self.trace.append(key)
        if key == self.disconnect:
            raise TransportError("Connection lost after the write.")


class BatchJournalTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "batch.sqlite3"
        self.device = Fixture()
        self.journal = BatchJournal(self.path, self.device)
        self.steps = [
            {"id": "one", "before": 1, "after": 2},
            {"id": "two", "before": {"value": 2}, "after": {"value": 3}},
            {"id": "three", "before": "default", "after": "trial"},
        ]

    def apply(self):
        plan = self.journal.plan(self.steps)
        return self.journal.apply(self.steps, plan["plan_id"])

    def test_group_rolls_back_exact_state_in_reverse_order(self):
        original = self.device.state.copy()
        receipt = self.apply()
        self.assertEqual(receipt["status"], "applied")
        restored = self.journal.rollback(receipt["receipt"])
        self.assertEqual(restored["status"], "restored")
        self.assertIsNone(self.journal.active())
        self.assertEqual(self.device.state, original)
        self.assertEqual(self.device.trace, ["one", "two", "three", "three", "two", "one"])

    def test_definitive_rejection_undoes_only_already_applied_actions(self):
        self.device.reject = ("two", {"value": 3})
        result = self.apply()
        self.assertEqual(result["status"], "restored")
        self.assertEqual(self.device.trace, ["one", "one"])
        self.assertIsNone(self.journal.active())

    def test_definitive_rejection_keeps_receipt_if_an_unwritten_step_drifted(self):
        change = self.device.change

        def coupled(key, expected, target):
            change(key, expected, target)
            if key == "one" and target == 2:
                self.device.state["two"] = {"value": 3}

        self.device.change = coupled
        pending = self.apply()
        self.assertEqual(pending["status"], "pending")
        self.assertEqual(pending["blocked_step"], "two")
        self.assertEqual(self.device.trace, ["one", "one"])
        self.assertEqual(self.journal.rollback(pending["receipt"], confirm_uncertain=True)["status"], "pending")
        self.device.state["two"] = {"value": 2}
        self.assertEqual(self.journal.rollback(pending["receipt"])["status"], "restored")

    def test_uncertain_write_requires_confirmation_and_preserves_receipt(self):
        self.device.disconnect = "two"
        result = self.apply()
        self.assertEqual(result["status"], "pending")
        fresh = BatchJournal(self.path, self.device)
        self.assertEqual(fresh.active()["receipt"], result["receipt"])
        self.device.disconnect = None
        self.assertEqual(fresh.rollback(result["receipt"])["status"], "pending")
        self.assertEqual(self.device.trace, ["one", "two"])
        self.assertEqual(fresh.rollback(result["receipt"], confirm_uncertain=True)["status"], "restored")
        self.assertEqual(self.device.trace, ["one", "two", "two", "one"])

    def test_rollback_stops_at_conflict_then_can_be_retried(self):
        result = self.apply()
        self.device.state["two"] = {"value": 7}
        recovery = self.journal.rollback(result["receipt"])
        self.assertEqual(recovery["status"], "pending")
        self.assertEqual(recovery["blocked_step"], "two")
        self.assertEqual(self.device.state, {"one": 2, "two": {"value": 7}, "three": "default"})
        self.device.state["two"] = {"value": 3}
        self.assertEqual(self.journal.rollback(result["receipt"])["status"], "restored")

    def test_new_build_and_stale_or_duplicate_plan_are_refused(self):
        plan = self.journal.plan(self.steps)
        self.device.identity = "fixture/build/b"
        with self.assertRaises(CheckupError):
            self.journal.apply(self.steps, plan["plan_id"])
        self.device.identity = "fixture/build/a"
        with self.assertRaises(CheckupError):
            self.journal.plan([self.steps[0], self.steps[0]])
        self.device.state["one"] = 4
        with self.assertRaises(CheckupError):
            self.journal.apply(self.steps, plan["plan_id"])
        self.assertEqual(self.device.trace, [])

    def test_lossy_state_shapes_cannot_enter_the_recovery_plan(self):
        for value in ((1, 2), {1: "not a JSON key"}, float("nan")):
            with self.subTest(value=value), self.assertRaises(CheckupError):
                self.journal.plan([{"id": "one", "before": value, "after": 2}])

    def test_final_pass_keeps_receipt_if_one_write_undoes_another(self):
        change = self.device.change

        def coupled(key, expected, target):
            change(key, expected, target)
            if key == "one" and target == 1:
                self.device.state["three"] = "trial"

        self.device.change = coupled
        applied = self.apply()
        result = self.journal.rollback(applied["receipt"])
        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["blocked_step"], "three")
        self.assertIsNotNone(self.journal.active())

    def test_build_change_during_preflight_cannot_rebind_approval(self):
        approval = self.journal.plan(self.steps)["plan_id"]
        read = self.device.read

        def reconnect(key):
            self.device.identity = "fixture/build/b"
            return read(key)

        self.device.read = reconnect
        with self.assertRaises(CheckupError):
            self.journal.apply(self.steps, approval)
        self.assertEqual(self.device.trace, [])

    def test_io_error_after_a_possible_write_keeps_recoverable_receipt(self):
        change = self.device.change

        def interrupted(key, expected, target):
            change(key, expected, target)
            if target == 2:
                raise OSError("Connection lost after possible change.")

        self.device.change = interrupted
        pending = self.apply()
        self.assertEqual(pending["status"], "pending")
        restored = self.journal.rollback(pending["receipt"], confirm_uncertain=True)
        self.assertEqual(restored["status"], "restored")
