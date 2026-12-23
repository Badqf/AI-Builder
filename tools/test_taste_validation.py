"""Tests for controlled taste diagnostic sensitivity/invariance fixtures."""
from __future__ import annotations

import contextlib
import io
import json
import unittest

import taste_validate
from taste_score import DIMENSIONS, MEASUREMENT_VERSION


class TasteValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = taste_validate.run_validation()
        cls.cases = {case["id"]: case for case in cls.report["cases"]}

    def test_validation_report_is_diagnostic_only(self):
        report = self.report
        self.assertEqual(report["schema"], "mc-builder.taste-validation/0")
        self.assertEqual(report["measurement_version"], MEASUREMENT_VERSION)
        self.assertEqual(MEASUREMENT_VERSION, "taste-v0.2")
        self.assertFalse(report["calibrated"])
        self.assertFalse(report["ranking_eligible"])
        self.assertNotIn("total", report)
        self.assertNotIn("overall", report)
        self.assertIn("not evidence of human preference calibration", report["note"])
        for baseline in report["baselines"].values():
            self.assertEqual(set(baseline["dims"]), set(DIMENSIONS))
            self.assertIsInstance(baseline["style_descriptors"], dict)
        self.assertEqual(set(report["summary"]), {"total", "passed", "failed", "failed_ids", "all_passed"})

    def test_all_controlled_cases_pass(self):
        self.assertEqual(self.report["summary"]["total"], 8)
        self.assertTrue(self.report["summary"]["all_passed"], self.report["summary"]["failed_ids"])
        self.assertEqual(self.report["summary"]["failed"], 0)

    def test_title_comment_and_blank_line_invariance(self):
        for base in ("oak", "star"):
            case = self.cases[f"invariance_{base}_title_comment_blank"]
            self.assertTrue(case["passed"], case)
            self.assertEqual(case["observed"]["changed_dimensions"], [])
            self.assertTrue(case["observed"]["dims_equal"])
            self.assertTrue(case["observed"]["style_equal"])
            self.assertNotEqual(case["observed"]["title_before"], case["observed"]["title_after"])

    def test_dense_framed_windows_lower_rhythm_with_density_note(self):
        for base in ("oak", "star"):
            case = self.cases[f"{base}_dense_framed_windows"]
            self.assertTrue(case["passed"], case)
            observed = case["observed"]
            self.assertLess(observed["rhythm_after"], observed["rhythm_before"])
            hall = observed["hall_window_group"]
            self.assertEqual(hall["spacing"], 5)
            self.assertEqual(hall["width"], 3)
            self.assertEqual(hall["rhythm_unit_width"], 5)
            self.assertTrue(hall["framed"])
            self.assertEqual(hall["spacing_to_width"], 1.0)
            self.assertEqual(hall["horizontal_score"], 0.0)
            self.assertTrue(any("节奏偏密" in n and "含框宽" in n for n in observed["rhythm_notes"]))
            self.assertIn("ornamentation", observed["changed_dimensions"])

    def test_saturated_color_pileup_lowers_color_itself(self):
        for base in ("oak", "star"):
            case = self.cases[f"{base}_color_pileup"]
            self.assertTrue(case["passed"], case)
            observed = case["observed"]
            self.assertIn("color", observed["changed_dimensions"])
            self.assertEqual(observed["color_before"], 1.0)
            self.assertEqual(observed["color_after"], 0.75)
            self.assertEqual(observed["saturation_restraint_score"], 0.0)
            self.assertEqual(observed["high_chroma_face_share"], 1.0)
            self.assertGreater(observed["mean_saturation"], 0.7)
            self.assertTrue(any("高饱和材料" in n for n in observed["color_notes"]))

    def test_plain_variant_lowers_ornamentation_and_changes_descriptor(self):
        case = self.cases["oak_plain_undecorated"]
        self.assertTrue(case["passed"], case)
        observed = case["observed"]
        self.assertLess(observed["ornamentation_after"], observed["ornamentation_before"])
        self.assertEqual(observed["ornament_types"], ["buttresses"])
        self.assertEqual(observed["ornamentation_style"], "素净克制")
        self.assertIn("ornamentation", observed["changed_dimensions"])

    def test_removing_accent_lowers_color_through_accent_term(self):
        case = self.cases["oak_no_accent_hierarchy"]
        self.assertTrue(case["passed"], case)
        observed = case["observed"]
        self.assertLess(observed["color_after"], observed["color_before"])
        self.assertLess(observed["accent_score"], 0.7)
        self.assertLess(observed["accent_role_face_share"], 0.015)
        self.assertTrue(any("强调色" in n for n in observed["color_notes"]))

    def test_cli_json_is_deterministic_and_exit_code_zero(self):
        first, second = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(first):
            self.assertEqual(taste_validate.main(["--json"]), 0)
        with contextlib.redirect_stdout(second):
            self.assertEqual(taste_validate.main(["--json"]), 0)
        self.assertEqual(first.getvalue(), second.getvalue())
        parsed = json.loads(first.getvalue())
        self.assertTrue(parsed["summary"]["all_passed"])


if __name__ == "__main__":
    unittest.main()
