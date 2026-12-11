import json
import unittest

from androbolic.adb_tools import CheckupError
from androbolic.optimization_lab import plan


PACKAGE = "org.example.reader"
ART = {"kind": "art", "package": PACKAGE, "filter": "speed-profile"}
FREEZER = {"kind": "freezer", "enabled": True}
MEMORY = {"kind": "swappiness", "value": 30}
SCHEDULER = {"kind": "io-scheduler", "device": "mmcblk0", "scheduler": "mq-deadline"}
REQUESTS = [ART, FREEZER, MEMORY, SCHEDULER]
CAPABILITIES = dict.fromkeys((item["kind"] for item in REQUESTS), True)
IDS = [f"art:{PACKAGE}", "freezer", "swappiness", "io-scheduler:mmcblk0"]


def original_state():
    return {
        IDS[0]: {"filter": "verify", "artifacts": {"vdex": "a" * 64, "profile": "b" * 64}},
        IDS[1]: {"global_setting": "device_default", "device_config": False},
        IDS[2]: 60,
        IDS[3]: {"scheduler": "none", "available": ["none", "mq-deadline"]},
    }


class OptimizationLabTests(unittest.TestCase):
    def test_art_freezer_swappiness_and_io_plan_are_exact_and_json_safe(self):
        state = original_state()
        read_ids = []

        def read(key):
            read_ids.append(key)
            return state[key]

        steps = plan(34, REQUESTS, CAPABILITIES, read)
        self.assertEqual(read_ids, IDS)
        self.assertEqual([step["id"] for step in steps], IDS)
        self.assertEqual([step["before"] for step in steps], list(state.values()))
        after = [step["after"] for step in steps]
        self.assertEqual(after[0]["filter"], "speed-profile")
        self.assertEqual(set(after[0]["artifacts"]), {"oat", "vdex", "art", "profile"})
        self.assertEqual(after[0]["artifacts"]["profile"], "b" * 64)
        self.assertNotEqual(after[0]["artifacts"]["vdex"], "a" * 64)
        self.assertTrue(all(len(item) == 64 for item in after[0]["artifacts"].values()))
        self.assertEqual(after[1:], [{"global_setting": "enabled", "device_config": False},
                                     30, {"scheduler": "mq-deadline", "available": ["none", "mq-deadline"]}])
        self.assertEqual(json.loads(json.dumps(steps)), steps)
        self.assertEqual(state, original_state())

    def test_plan_detaches_artifacts_and_schedulers_from_backend_state(self):
        state = original_state()
        steps = plan(34, REQUESTS, CAPABILITIES, state.__getitem__)
        state[IDS[0]]["artifacts"]["vdex"] = "c" * 64
        state[IDS[3]]["available"].append("kyber")
        self.assertEqual(steps[0]["before"], original_state()[IDS[0]])
        self.assertEqual(steps[3]["after"]["available"], ["none", "mq-deadline"])
        self.assertEqual(steps[3]["before"]["available"], ["none", "mq-deadline"])

    def test_validates_all_requested_operations_before_reading_any_state(self):
        for api, requests, capabilities in (
            (True, [ART], CAPABILITIES), (37, [ART], CAPABILITIES), (29, [FREEZER], CAPABILITIES),
            (30, [], CAPABILITIES), (30, [ART, ART], CAPABILITIES), (30, [ART, FREEZER], {"art": True}),
            (30, [ART], {"art": "true"}), (30, [{"kind": "lost"}], CAPABILITIES),
            (30, [{**ART, "package": "../example.app"}], CAPABILITIES),
            (30, [{**ART, "filter": ["speed"]}], CAPABILITIES), (30, [{**ART, "attempt": 2}], CAPABILITIES),
            (30, [{**FREEZER, "enabled": 1}], CAPABILITIES), (30, [{**MEMORY, "value": True}], CAPABILITIES),
            (30, [{**MEMORY, "value": 101}], CAPABILITIES), (30, [{**SCHEDULER, "device": "dm-0"}], CAPABILITIES),
            (30, [{**SCHEDULER, "device": "mmcblk0p1"}], CAPABILITIES),
            (30, [{**SCHEDULER, "scheduler": "../mq-deadline"}], CAPABILITIES),
        ):
            with self.subTest(api=api, requests=requests, capabilities=capabilities):
                with self.assertRaises(CheckupError):
                    plan(api, requests, capabilities, lambda _: self.fail("An invalid plan must not read state."))

    def test_refuses_unavailable_or_malformed_current_values(self):
        for request, current in (
            (ART, {"filter": "verify", "artifacts": {"vdex": "a" * 64}}),
            (ART, {"filter": "verify", "artifacts": {"/private/secret": "a" * 64, "profile": "b" * 64}}),
            (ART, {"filter": "verify", "artifacts": {"vdex": "/private/secret", "profile": "b" * 64}}),
            (FREEZER, {"global_setting": "device_default", "device_config": "false"}),
            (FREEZER, {"global_setting": "/private/secret", "device_config": False}),
            (MEMORY, True), (MEMORY, "60"),
            (SCHEDULER, {"scheduler": "none", "available": ["none", "none", "mq-deadline"]}),
            (SCHEDULER, {"scheduler": "none", "available": ["none", "kyber"]}),
            (SCHEDULER, {"scheduler": "none", "available": ["mq-deadline"]}),
        ):
            with self.subTest(request=request, current=current):
                with self.assertRaises(CheckupError):
                    plan(34, [request], CAPABILITIES, lambda _: current)
        with self.assertRaises(CheckupError):
            plan(34, [MEMORY], CAPABILITIES, {}.__getitem__)

    def test_rejects_unchanged_requests_and_retains_absent_freezer_override(self):
        state = original_state()
        for request in ({**ART, "filter": "verify"}, {**MEMORY, "value": 60},
                        {**SCHEDULER, "scheduler": "none"}):
            with self.subTest(request=request), self.assertRaises(CheckupError):
                plan(34, [request], CAPABILITIES, state.__getitem__)
        state[IDS[1]] = {"global_setting": None, "device_config": True}
        step, = plan(30, [{**FREEZER, "enabled": False}], CAPABILITIES, state.__getitem__)
        self.assertIsNone(step["before"]["global_setting"])
        self.assertEqual(step["after"], {"global_setting": "disabled", "device_config": True})


if __name__ == "__main__":
    unittest.main()
