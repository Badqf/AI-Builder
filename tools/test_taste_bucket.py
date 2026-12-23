"""Tests for descriptive style buckets and non-ranking candidate grouping."""
from __future__ import annotations

import json
import unittest

from blueprint_dsl import compile_file, compile_script
from taste_score import STYLE_BUCKET_LABELS, STYLE_BUCKET_ORDER, score, style_bucket_key
from taste_select import group_by_style_bucket, report_bucket
import taste_validate
from dsl_generate import _fallback_script


OAK_PATH = taste_validate.OAK_PATH
STAR_PATH = taste_validate.STAR_PATH


class PathAlignmentMeasurementTests(unittest.TestCase):
    def _door(self, script):
        report = score(compile_script(script)).to_dict()
        doors = report["dims"]["site"]["measurements"]["doors"]
        self.assertEqual(len(doors), 1)
        return doors[0], report["dims"]["site"]["notes"]

    def test_aligned_center_is_reported_as_aligned(self):
        door, _notes = self._door(_fallback_script())
        self.assertTrue(door["aligned"])
        self.assertEqual(door["path_centers"], [16.0])
        self.assertEqual(door["aligned_path_centers"], [16.0])

    def test_misaligned_parallel_path_is_not_called_aligned(self):
        script = _fallback_script().replace(
            "path from (16, 0, 43) to (16, 0, 38)", "path from (4, 0, 43) to (4, 0, 38)"
        )
        door, notes = self._door(script)
        self.assertFalse(door["aligned"])
        self.assertEqual(door["path_centers"], [4.0])
        self.assertEqual(door["aligned_path_centers"], [])
        self.assertTrue(any("改为 16" in note for note in notes))

    def test_half_integer_door_center_suggestion_is_actually_aligned(self):
        script = _fallback_script().replace("site 32 x 44", "site 40 x 54").replace(
            "at (4, 0, 4) size (24, 10, 36)", "at (5, 0, 6) size (28, 11, 34)"
        ).replace(
            "path from (16, 0, 43) to (16, 0, 38)", "path from (20, 0, 53) to (20, 0, 46)"
        ).replace("staircase nave_stair at 22 14", "staircase nave_stair at 23 16")
        door, notes = self._door(script)
        self.assertEqual(door["door_center"], 18.5)
        self.assertFalse(door["aligned"])
        self.assertEqual(door["path_centers"], [20.0])
        self.assertEqual(door["aligned_path_centers"], [])
        self.assertTrue(any("改为 18" in note for note in notes))
        fixed = script.replace("(20, 0, 53) to (20, 0, 46)", "(18, 0, 53) to (18, 0, 46)")
        aligned_door, aligned_notes = self._door(fixed)
        self.assertTrue(aligned_door["aligned"])
        self.assertEqual(aligned_door["aligned_path_centers"], [18.0])
        self.assertEqual(aligned_notes, [])


class StyleBucketTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.oak = score(compile_file(OAK_PATH))
        cls.star = score(compile_file(STAR_PATH))
        cls.plain = score(compile_script(taste_validate._oak_plain()))
        cls.pileup = score(compile_script(taste_validate._oak_color_pileup()))

    def test_bucket_key_is_deterministic_and_machine_readable(self):
        self.assertEqual(STYLE_BUCKET_ORDER, ("symmetry", "verticality", "ornamentation", "temperature", "idiom"))
        self.assertEqual(self.oak.style_bucket, "symmetric/horizontal/ornate/warm/classical")
        self.assertEqual(self.star.style_bucket, "symmetric/horizontal/ornate/cool/classical")
        self.assertEqual(score(compile_file(OAK_PATH)).style_bucket, self.oak.style_bucket)
        for axis in STYLE_BUCKET_ORDER:
            self.assertIn(self.oak.style_descriptors[axis], STYLE_BUCKET_LABELS[axis])

    def test_bucket_tracks_style_not_quality(self):
        self.assertEqual(self.plain.style_bucket, "symmetric/horizontal/plain/warm/functional")
        self.assertEqual(self.pileup.style_bucket, "symmetric/horizontal/ornate/balanced/classical")
        self.assertNotEqual(self.plain.style_bucket, self.oak.style_bucket)
        self.assertNotEqual(self.pileup.style_bucket, self.oak.style_bucket)
        # Neither descriptor changes are presented as an overall verdict.
        self.assertFalse(self.oak.calibrated)
        self.assertFalse(self.plain.calibrated)
        self.assertIsNone(self.oak.total)
        self.assertIsNone(self.plain.total)

    def test_unknown_descriptor_degrades_to_unknown_code(self):
        key = style_bucket_key({"symmetry": "新标签", "verticality": "高耸"})
        self.assertEqual(key, "unknown/tall/unknown/unknown/unknown")

    def test_serialized_report_round_trips_to_same_bucket(self):
        data = json.loads(json.dumps(self.star.to_dict(), ensure_ascii=False))
        self.assertEqual(data["style_bucket"], self.star.style_bucket)
        self.assertEqual(report_bucket(data), self.star.style_bucket)
        # Even a legacy report without the cached field derives the same key.
        legacy = dict(data)
        legacy.pop("style_bucket")
        self.assertEqual(report_bucket(legacy), self.star.style_bucket)

    def test_grouping_keeps_buckets_separate_and_preserves_order(self):
        renamed_oak = score(compile_script(taste_validate._reformatted(taste_validate._oak(), "白橡小礼堂", "另一个名字")))
        star_pileup = score(compile_script(taste_validate._star_color_pileup()))
        self.assertEqual(renamed_oak.style_bucket, self.oak.style_bucket)
        self.assertNotEqual(star_pileup.style_bucket, self.star.style_bucket)
        grouped = group_by_style_bucket(
            [
                ("oak_a", self.oak),
                ("star_a", self.star),
                ("oak_b", renamed_oak),
                ("plain", self.plain),
                ("star_pileup", star_pileup),
            ]
        )
        self.assertEqual(
            list(grouped),
            [
                self.oak.style_bucket,
                self.star.style_bucket,
                self.plain.style_bucket,
                star_pileup.style_bucket,
            ],
        )
        self.assertEqual(grouped[self.oak.style_bucket], ["oak_a", "oak_b"])
        self.assertEqual(grouped[self.star.style_bucket], ["star_a"])
        self.assertEqual(grouped[self.plain.style_bucket], ["plain"])
        self.assertEqual(grouped[star_pileup.style_bucket], ["star_pileup"])
        self.assertEqual(sum(len(ids) for ids in grouped.values()), 5)

    def test_grouping_accepts_serialized_reports_and_rejects_bad_input(self):
        grouped = group_by_style_bucket([("oak", self.oak.to_dict()), ("star", self.star.to_dict())])
        self.assertEqual(grouped[self.oak.style_bucket], ["oak"])
        self.assertEqual(grouped[self.star.style_bucket], ["star"])
        with self.assertRaises(ValueError):
            group_by_style_bucket([("dup", self.oak), ("dup", self.star)])
        with self.assertRaises(ValueError):
            report_bucket({"dims": {}})


if __name__ == "__main__":
    unittest.main()
