import unittest

from androbolic import debloat
from androbolic import simulator
from androbolic.checkup import CheckupError


class BatchRollbackTests(unittest.TestCase):
    def test_synthetic_batch_restores_changes_in_reverse_order(self):
        outcome = simulator.simulate(debloat.disable, debloat.tune_animations, debloat.restore, False)
        self.assertEqual(list(outcome["rollback"]), ["package", "animation"])
        self.assertEqual(outcome["final_state"], {
            "package_state": 0, "window_animation_scale": "1.0", "launcher_restored": True
        })

    def test_failed_later_action_restores_earlier_animation_and_home(self):
        outcome = simulator.simulate(debloat.disable, debloat.tune_animations, debloat.restore, True)
        self.assertIn("restored", outcome["launcher_failure"])
        self.assertEqual(outcome["rollback"]["animation"]["status"], "restored")
        self.assertEqual(outcome["final_state"], {
            "package_state": 0, "window_animation_scale": "1.0", "launcher_restored": True
        })

    def test_rollback_attempts_earlier_changes_even_when_one_restore_fails(self):
        calls = []

        def restore(_device, receipt):
            calls.append(receipt)
            if receipt == "last.json":
                raise CheckupError("synthetic reconnect failure")
            return {"status": "restored"}

        results = simulator.rollback_all(restore, object(), [
            ("first", "first.json"), ("last", "last.json")
        ])
        self.assertEqual(calls, ["last.json", "first.json"])
        self.assertEqual(results["last"]["status"], "failed")
        self.assertEqual(results["first"]["status"], "restored")


    def test_batch_recovers_a_receipt_written_by_a_step_that_then_raises(self):
        calls = []

        def disable_then_fail(device, package, confirmation, receipt):
            debloat.disable(device, package, confirmation, receipt)
            raise CheckupError("synthetic failure after successful package write")

        def restore(device, receipt):
            calls.append(receipt.name)
            return debloat.restore(device, receipt)

        with self.assertRaisesRegex(CheckupError, "synthetic failure after"):
            simulator.simulate(disable_then_fail, debloat.tune_animations, restore, False)
        self.assertEqual(calls, ["package.receipt.json", "animation.receipt.json"])

    def test_preflight_failure_is_not_reported_as_successful_launcher_recovery(self):
        def fail_preflight(*_args):
            raise CheckupError("synthetic preflight failure")

        with self.assertRaisesRegex(CheckupError, "synthetic preflight failure"):
            simulator.simulate(fail_preflight, debloat.tune_animations, debloat.restore, True)
