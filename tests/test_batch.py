import importlib
import importlib.util
import unittest

from androbolic.checkup import CheckupError


class AndroidBatchTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec("androbolic.batch"), "version batch CLI is missing")
        return importlib.import_module("androbolic.batch")

    def test_explicit_matrix_covers_android_1_through_17(self):
        tool = self.module()
        matrix = tool.load_matrix()
        self.assertEqual(set(matrix), set(range(1, 38)))
        for api in range(1, 38):
            with self.subTest(api=api):
                plan = tool.build_batch({"api_level": api, "capabilities": {}}, matrix)
                self.assertEqual(plan["api_level"], api)
                self.assertFalse(plan["live_writes"])
                self.assertTrue(plan["checks"])
                self.assertTrue(plan["stages"])

    def test_dexopt_and_wireless_assumptions_follow_android_version(self):
        tool = self.module()
        matrix = tool.load_matrix()
        plans = {n: tool.build_batch({"api_level": n, "capabilities": {}}, matrix)
                 for n in (25, 30, 32, 33, 34, 36)}
        self.assertNotIn("cached_app_freezer", plans[25]["feature_ids"])
        self.assertIn("cached_app_freezer", plans[30]["feature_ids"])
        self.assertNotIn("android_tv_wireless_debugging", plans[32]["checks"])
        self.assertIn("android_tv_wireless_debugging", plans[33]["checks"])
        self.assertIn("dexopt_legacy", plans[33]["feature_ids"])
        self.assertNotIn("dexopt_legacy", plans[34]["feature_ids"])
        self.assertIn("art_service", plans[34]["feature_ids"])
        self.assertIn("android_16_job_quotas", plans[36]["checks"])

    def test_reuse_and_recovery_profiles_preserve_the_same_checks_across_generations(self):
        from itertools import product
        from androbolic import cleanup, reuse

        self.assertFalse(reuse.review_checks())
        matrix = self.module().load_matrix()
        for device_type, purpose in product(reuse.DEVICE_CHECKS, reuse.WORKLOADS):
            expected = {"home", *reuse.DEVICE_CHECKS[device_type], *reuse.WORKLOADS[purpose][0]}
            self.assertLessEqual(expected, set(cleanup.OWNER_FUNCTIONS))
            self.assertEqual(set(reuse.review_checks(device_type=device_type, purpose=purpose)), expected)
            for api in matrix:
                with self.subTest(api=api, device_type=device_type, purpose=purpose):
                    plan = reuse.plan({"api_level": api}, purpose, device_type)
                    self.assertEqual(set(plan["keep_functions"]), expected)
                    self.assertFalse(plan["live_writes"] or plan["speedup_measured"])
                    actions = {r["action"] for r in plan["recommendations"]}
                    self.assertEqual("cleanup-plan" in actions, 24 <= api <= 36)
                    self.assertEqual("manual_review" in actions, not 24 <= api <= 36)

    def test_real_writes_are_unavailable_even_with_asserted_capabilities(self):
        tool = self.module()
        check = {"verified_profile": True, "known_roles": True, "transactional_rollback": True}
        for api in (None, 23, 24, 36, 37, 38):
            with self.subTest(api=api):
                plan = tool.build_batch({"api_level": api, "capabilities": check})
                self.assertFalse(plan["live_writes"])
                self.assertTrue(all(stage["device_writes"] is False for stage in plan["stages"]))
        for api in (23, 37, 38):
            with self.assertRaises(CheckupError):
                tool.simulate_batch(api, False)

    def test_old_and_new_simulations_restore_their_own_baselines(self):
        tool = self.module()
        for api in range(24, 37):
            value = "null" if api < 30 else "1.0"
            with self.subTest(api=api):
                normal = tool.simulate_batch(api, False)
                fault = tool.simulate_batch(api, True)
                self.assertEqual(normal["final_state"]["window_animation_scale"], value)
                self.assertEqual(list(normal["rollback"]), ["package", "animation"])
                self.assertEqual(fault["final_state"], normal["final_state"])
                self.assertTrue(fault["final_state"]["launcher_restored"])
                self.assertIn("restored", fault["launcher_failure"])

    def test_batch_inspection_rejects_replaced_device_without_writes(self):
        tool = self.module()
        seen = []

        def adb(*args, transport_id=None):
            if args == ("devices", "-l"):
                seen.append(args)
                transport = "7" if len(seen) == 1 else "8"
                return f"List of devices attached\nfixture\tdevice transport_id:{transport}\n"
            self.assertEqual(args[:3], ("-s", "fixture", "shell"))
            self.assertEqual(transport_id, "7")
            cmd = args[3:]
            if cmd == ("getprop", "ro.build.version.sdk"):
                return "34"
            if cmd == ("am", "get-current-user"):
                return "0"
            if cmd[:3] == ("pm", "list", "packages"):
                return "package:com.android.egg"
            if cmd[:2] == ("cmd", "package") and cmd[2] in ("resolve-activity", "query-activities"):
                return "com.demo.launcher/.Home"
            self.assertIn(cmd[0], ("getprop", "cat", "df", "uname"))
            return ""

        with self.assertRaisesRegex(CheckupError, "changed during"):
            tool.inspect(adb)

    def test_partial_sdk_read_uses_the_other_read_and_disagreement_stops(self):
        for values in (("", "34"), ("34", ""), ("33", "34")):
            reads = iter(values)

            def adb(*args, transport_id=None):
                if args == ("devices", "-l"):
                    return "List of devices attached\nfixture device transport_id:7\n"
                if args[3:] == ("getprop", "ro.build.version.sdk"):
                    return next(reads)
                return {"ro.product.model": "Example", "ro.build.fingerprint": "sample/build"}.get(args[-1], "")

            with self.subTest(values=values):
                if all(values):
                    with self.assertRaisesRegex(CheckupError, "API level changed"):
                        self.module().inspect(adb)
                else:
                    inspection = self.module().inspect(adb)
                    self.assertEqual(inspection["batch"]["api_level"], 34)
                    self.assertIn("art_service", inspection["batch"]["feature_ids"])
