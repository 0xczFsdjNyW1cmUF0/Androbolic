import unittest

from androbolic.adb_tools import CheckupError
from androbolic.privacy_lab import plan


PACKAGE = "com.example.promotions"
BUILD = "fixture/build"


class PrivacyLabTests(unittest.TestCase):
    def setUp(self):
        self.capabilities = {"private-dns": True, "build": BUILD,
                             "oem-disable": [PACKAGE], "vendor-ads": ["recommendations"]}
        self.state = {
            "private-dns": {"mode": "hostname", "hostname": "Old.example.test"},
            f"oem-disable:{PACKAGE}": {"build": BUILD, "enabled": 0, "system": True,
                                       "roles": [], "protected": False},
            "vendor-ads:recommendations": {"build": BUILD, "enabled": True},
        }

    def plan(self, *requests, api=32):
        return plan(api, list(requests), self.capabilities, self.state.get)

    def test_plans_dns_oem_disable_and_vendor_setting_with_exact_old_values(self):
        steps = self.plan(
            {"kind": "private-dns", "hostname": "NEW.example.test"},
            {"kind": "oem-disable", "package": PACKAGE},
            {"kind": "vendor-ads", "setting": "recommendations", "enabled": False},
        )
        self.assertEqual(steps, [
            {"id": "private-dns", "before": self.state["private-dns"],
             "after": {"mode": "hostname", "hostname": "new.example.test"}},
            {"id": f"oem-disable:{PACKAGE}", "before": self.state[f"oem-disable:{PACKAGE}"],
             "after": {"build": BUILD, "enabled": 3, "system": True, "roles": [], "protected": False}},
            {"id": "vendor-ads:recommendations", "before": self.state["vendor-ads:recommendations"],
             "after": {"build": BUILD, "enabled": False}},
        ])
        self.assertEqual(self.state["private-dns"]["hostname"], "Old.example.test")
        self.assertEqual(self.state[f"oem-disable:{PACKAGE}"]["enabled"], 0)

    def test_dns_rejects_non_host_address_no_op_and_old_android(self):
        for value in ("127.0.0.1", "::1", "localhost", "https://next.example.test", "n.example.test:853",
                      "a.-example.test", "a.example.test\n", "old.EXAMPLE.test", "a..test"):
            with self.subTest(value=value), self.assertRaises(CheckupError):
                self.plan({"kind": "private-dns", "hostname": value})
        with self.assertRaises(CheckupError):
            self.plan({"kind": "private-dns", "hostname": "new.example.test"}, api=27)

    def test_dns_requires_observed_strict_mode_and_explicit_capability(self):
        request = {"kind": "private-dns", "hostname": "new.example.test"}
        self.state["private-dns"]["mode"] = "opportunistic"
        with self.assertRaises(CheckupError):
            self.plan(request)
        self.state["private-dns"]["mode"] = "hostname"
        self.capabilities["private-dns"] = 1
        with self.assertRaises(CheckupError):
            self.plan(request)

    def test_package_rejects_wrong_build_type_roles_and_protection(self):
        request = {"kind": "oem-disable", "package": PACKAGE}
        key = f"oem-disable:{PACKAGE}"
        baseline = self.state[key]
        for failed in ({"build": "other/build"}, {"system": False}, {"protected": True},
                       {"roles": ["android.app.role.HOME"]}, {"enabled": False},
                       {"enabled": 3}, {"roles": None}):
            self.state[key] = {**baseline, **failed}
            with self.subTest(failed=failed), self.assertRaises(CheckupError):
                self.plan(request)
        self.state[key] = baseline
        self.capabilities["oem-disable"] = ["com.example.other"]
        with self.assertRaises(CheckupError):
            self.plan(request)

    def test_consent_profile_cannot_unlock_protected_package_names(self):
        for package in ("com.android.systemui", "com.google.android.gms", "com.vendor.navigation",
                        "com.syu.vendor", "com.vendor.car_navigation", "com.android.launcher3"):
            self.capabilities["oem-disable"] = [package]
            self.state[f"oem-disable:{package}"] = self.state[f"oem-disable:{PACKAGE}"].copy()
            with self.subTest(package=package), self.assertRaises(CheckupError):
                self.plan({"kind": "oem-disable", "package": package})

    def test_vendor_changes_require_exact_build_and_boolean_with_same_mode_rejected(self):
        for value in ("false", 0, True):
            with self.subTest(value=value), self.assertRaises(CheckupError):
                self.plan({"kind": "vendor-ads", "setting": "recommendations", "enabled": value})
        self.state["vendor-ads:recommendations"]["build"] = "other/build"
        with self.assertRaises(CheckupError):
            self.plan({"kind": "vendor-ads", "setting": "recommendations", "enabled": False})

    def test_invalid_or_duplicate_requests_are_rejected(self):
        for request in (None, {}, {"kind": "unsupported"}, {"kind": []},
                        {"kind": "private-dns", "hostname": "new.example.test", "force": True}):
            with self.subTest(request=request), self.assertRaises(CheckupError):
                self.plan(request)
        dns = {"kind": "private-dns", "hostname": "new.example.test"}
        with self.assertRaises(CheckupError):
            self.plan(dns, dns)


if __name__ == "__main__":
    unittest.main()
