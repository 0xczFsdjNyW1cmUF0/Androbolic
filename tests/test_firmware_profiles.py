import json
import tempfile
import unittest
from pathlib import Path

from androbolic.firmware_profiles import evaluate_profile


IDENTITY = {
    "manufacturer": "Example OEM",
    "device": "example-tv",
    "fingerprint": "example/example-tv/example-tv:11/R1/42:user/release-keys",
    "sdk": 30,
    "kernel": "4.14.190-example",
}
PACKAGE = "example.oem.optional"


def reviewed_profile():
    return {
        "schema_version": 1,
        "identity": IDENTITY.copy(),
        "package": PACKAGE,
        "review_ref": "local-review-001",
        "purpose": "Optional news surface on this build",
        "dependencies_ref": "inspected-receivers-jobs-and-bindings-001",
        "trial": {
            "hardware": "physical",
            "evidence_ref": "physical-trial-001",
            "package_state": {"baseline": 0, "after": 3, "recovered": 0},
            "functions": {
                "home": {"baseline": "works", "after": "works", "recovered": "works"},
                "media": {"baseline": "works", "after": "works", "recovered": "works"},
            },
        },
        "benefit": {
            "kind": "responsiveness",
            "metric": "task_ready_ms",
            "scenario_ref": "repeat-same-task-001",
            "baseline": [1220, 1250, 1280],
            "after": [720, 750, 780],
            "recovered": [1200, 1230, 1260],
        },
    }


class FirmwareProfileTests(unittest.TestCase):
    def test_library_needs_one_exact_match_and_cannot_grant_writes(self):
        from androbolic import firmware_profiles
        with tempfile.TemporaryDirectory() as work:
            library = Path(work)
            for name in ("first", "second"):
                (library / (name + ".json")).write_text(json.dumps(reviewed_profile()), encoding="utf-8")
                report = firmware_profiles.evaluate_library(library, IDENTITY, PACKAGE, ("media",))
                self.assertFalse(report["write_authorized"])
                if name == "first":
                    self.assertEqual(report["status"], "evidence_matched")
                    self.assertNotIn(PACKAGE, str(report))
                else:
                    self.assertEqual(report["reason"], "multiple_matching_profiles")
            unmatched = firmware_profiles.evaluate_library(library, {**IDENTITY, "sdk": 12}, PACKAGE)
            self.assertEqual(unmatched["status"], "review_only")
            failure = reviewed_profile()
            failure["trial"]["functions"]["media"]["after"] = "fails"
            (library / "second.json").write_text(json.dumps(failure), encoding="utf-8")
            conflict = firmware_profiles.evaluate_library(library, IDENTITY, PACKAGE, ("media",))
            self.assertEqual(conflict["status"], "review_only")

    def evaluate(self, profile=None, *, identity=IDENTITY, package=PACKAGE, required=("media",)):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profile.json"
            if profile is not None:
                path.write_text(profile if isinstance(profile, str) else json.dumps(profile), encoding="utf-8")
            return evaluate_profile(path, identity, package, required)

    def test_exact_reviewed_physical_evidence_matches_without_authorizing_write(self):
        report = self.evaluate(reviewed_profile())
        self.assertEqual(report, {
            "status": "evidence_matched", "reason": "reviewed_physical_evidence_matches", "write_authorized": False,
            "benefit": {"kind": "responsiveness", "metric": "task_ready_ms", "baseline": 1250,
                        "after": 750, "recovered": 1230},
        })

    def test_every_identity_dimension_and_the_package_must_match_exactly(self):
        mutations = {"manufacturer": "Other OEM", "device": "example-tv-plus", "fingerprint": "other:build",
                     "sdk": 31, "kernel": "4.14.191-example"}
        for field, value in mutations.items():
            with self.subTest(field=field):
                self.assertEqual(self.evaluate(reviewed_profile(), identity={**IDENTITY, field: value})["status"],
                                 "review_only")
        self.assertEqual(self.evaluate(reviewed_profile(), package=PACKAGE + ".v2")["status"], "review_only")
        self.assertEqual(self.evaluate(reviewed_profile(), identity={**IDENTITY, "kernel": None})["status"],
                         "review_only")

    def test_missing_invalid_or_duplicate_record_does_not_match(self):
        valid = json.dumps(reviewed_profile())
        duplicate = valid[:-1] + f', "package": "{PACKAGE}"}}'
        oversized = valid.ljust(65_537)
        for candidate in (None, "[]", duplicate, "[" * 1000, oversized):
            with self.subTest(kind=type(candidate).__name__):
                self.assertEqual(self.evaluate(candidate)["status"], "review_only")
        self.assertEqual(evaluate_profile(None, IDENTITY, PACKAGE)["status"], "review_only")

    def test_manual_review_purpose_dependencies_and_physical_trial_are_required(self):
        for field in ("review_ref", "purpose", "dependencies_ref", "trial"):
            with self.subTest(field=field):
                profile = reviewed_profile()
                del profile[field]
                self.assertEqual(self.evaluate(profile)["status"], "review_only")
        profile = reviewed_profile()
        profile["trial"]["hardware"] = "simulator"
        self.assertEqual(self.evaluate(profile)["status"], "review_only")

    def test_each_checked_function_and_exact_original_state_must_recover(self):
        self.assertEqual(self.evaluate(reviewed_profile(), required=("bluetooth",))["status"], "review_only")
        for phase in ("baseline", "after", "recovered"):
            with self.subTest(phase=phase):
                profile = reviewed_profile()
                profile["trial"]["functions"]["home"][phase] = "unchecked"
                self.assertEqual(self.evaluate(profile)["status"], "review_only")
        profile = reviewed_profile()
        profile["trial"]["package_state"]["recovered"] = 1
        self.assertEqual(self.evaluate(profile)["status"], "review_only")

    def test_benefits_preserve_distinct_metrics(self):
        for kind, metric in (("ads", "ad_impressions"), ("privacy", "tracker_requests")):
            with self.subTest(kind=kind):
                profile = reviewed_profile()
                profile["benefit"].update(kind=kind, metric=metric, baseline=[4, 5, 6], after=[0, 1, 2],
                                          recovered=[3, 4, 5])
                self.assertEqual(self.evaluate(profile)["benefit"],
                                 {"kind": kind, "metric": metric, "baseline": 5, "after": 1, "recovered": 4})
                profile["benefit"]["metric"] = "task_ready_ms"
                self.assertEqual(self.evaluate(profile)["status"], "review_only")

    def test_benefit_requires_comparable_bounded_repeated_measurements(self):
        for field, samples in (("after", [0, 10, 11]), ("after", [True, 1, 2]), ("after", [720, 750]),
                               ("after", [720, 750, 1220]), ("after", [720, 750, 780, 790]),
                               ("baseline", [600001, 600002, 600003]), ("recovered", [730, 780, 800])):
            with self.subTest(field=field, samples=samples):
                profile = reviewed_profile()
                profile["benefit"][field] = samples
                self.assertEqual(self.evaluate(profile)["status"], "review_only")

    def test_untrusted_fields_are_rejected_and_never_appear_in_the_report(self):
        profile = reviewed_profile()
        profile["purpose"] = "Private local purpose"
        self.assertNotIn(profile["purpose"], json.dumps(self.evaluate(profile)))
        profile["command"] = "untrusted-command"
        report = self.evaluate(profile)
        self.assertEqual(report["status"], "review_only")
        self.assertFalse(report["write_authorized"])
        self.assertNotIn("untrusted-command", json.dumps(report))
