"""Contract tests for Blueprint DSL report specs and diagnostic taste v0."""
from __future__ import annotations

import contextlib
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest

from blueprint import Blueprint
from blueprint_dsl import compile_file
from dsl_core import CompileResult
import taste_score
from taste_score import (
    DIMENSIONS,
    MEASUREMENT_VERSION,
    TASTE_SCHEMA,
    extract_surface_features,
    score,
    sealed_interior_regions,
)


ROOT = Path(__file__).resolve().parent.parent
OAK = ROOT / "examples" / "dsl" / "oak_chapel.mcdsl"
STAR = ROOT / "examples" / "dsl" / "starlight_library.mcdsl"
TRIAL9 = ROOT / "runtime" / "taste-check" / "generation_trial9.mcdsl"


def _material(surface: dict, name: str) -> dict:
    return next(m for m in surface["materials"] if m["name"] == name)


def _keys_recursive(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from _keys_recursive(child)
    elif isinstance(value, list):
        for child in value:
            yield from _keys_recursive(child)


class ReportSpecsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.oak = compile_file(OAK)
        cls.star = compile_file(STAR)

    def test_schema_stays_compatible_and_specs_are_additive(self):
        for result, count in ((self.oak, 1), (self.star, 3)):
            report = result.report
            self.assertEqual(report["schema"], "mc-builder.blueprint-dsl-report/1")
            self.assertEqual(len(report["modules"]), count)
            for module in report["modules"]:
                self.assertIsInstance(module["specs"], dict)
                for key in ("walls", "windows", "door", "roof", "buttresses"):
                    self.assertIn(key, module["specs"])

    def test_hall_specs_preserve_explicit_parameters(self):
        specs = self.oak.report["modules"][0]["specs"]
        self.assertEqual(specs["walls"]["thickness"], 2)
        self.assertEqual(specs["walls"]["cornice_height"], 2)
        self.assertEqual(specs["windows"]["spacing"], 9)
        self.assertEqual(specs["windows"]["width"], 3)
        self.assertEqual(specs["windows"]["height"], 6)
        self.assertTrue(specs["windows"]["mullions"])
        self.assertEqual(specs["roof"]["kind"], "gable")
        self.assertEqual(specs["roof"]["axis"], "z")
        self.assertEqual(len(specs["buttresses"]), 1)
        self.assertEqual(specs["buttresses"][0]["height"], 10)
        self.assertIsNone(specs["interior"]["tables"])
        self.assertEqual(specs["interior"]["benches"]["rows"], 4)
        self.assertEqual(specs["interior"]["chandeliers"]["count"], 3)

    def test_tower_specs_are_serialized_without_hall_interior(self):
        towers = [m for m in self.star.report["modules"] if m["kind"] == "tower"]
        self.assertEqual([m["id"] for m in towers], ["west", "east"])
        for module in towers:
            specs = module["specs"]
            self.assertNotIn("interior", specs)
            self.assertEqual(specs["windows"]["tiers"], 3)
            self.assertEqual(specs["windows"]["tier_spacing"], 8)
            self.assertEqual(specs["roof"]["kind"], "dome")
            self.assertEqual(specs["roof"]["height"], 10)
            self.assertEqual(specs["buttresses"][0]["spacing"], 9)

    def test_specs_have_no_source_locations_or_line_dependence(self):
        self.assertNotIn("line", set(_keys_recursive([m["specs"] for m in self.star.report["modules"]])))
        again = compile_file(STAR)
        self.assertEqual(
            [m["specs"] for m in self.star.report["modules"]],
            [m["specs"] for m in again.report["modules"]],
        )


class SurfaceFeatureTests(unittest.TestCase):
    def test_single_block_exposure_and_site_layer_exclusion(self):
        bp = Blueprint(5, 5, 5)
        bp.set(2, 2, 2, "stone_bricks")
        surface = extract_surface_features(bp)
        self.assertEqual(surface["total_exposed_faces"], 6)
        self.assertEqual(surface["exterior_visible_faces"], 6)
        self.assertEqual(surface["architecture_exterior_faces"], 6)
        rec = _material(surface, "stone_bricks")
        self.assertEqual((rec["raw"], rec["exposed"], rec["architecture"]), (1, 6, 6))
        self.assertAlmostEqual(rec["architecture_share"], 1.0)

        ground = Blueprint(5, 5, 5)
        ground.set(2, 0, 2, "grass")
        g = extract_surface_features(ground)
        self.assertEqual(g["exterior_visible_faces"], 6)
        self.assertEqual(g["architecture_exterior_faces"], 0)

    def test_open_door_leaks_without_sealing_and_is_stopped_by_regions(self):
        bp = Blueprint(7, 7, 7)
        bp.fill(1, 1, 1, 5, 5, 5, "stone_bricks")
        bp.fill(2, 2, 2, 4, 4, 4, None)
        bp.set(3, 3, 3, "glowstone")       # hanging interior light
        bp.set(1, 2, 3, None)              # one-cell doorway through west wall
        region = {"module": "room", "x": [2, 4], "y": [2, 4], "z": [2, 4]}

        leaked = extract_surface_features(bp)
        sealed = extract_surface_features(bp, sealed_regions=[region])
        self.assertGreater(_material(leaked, "glowstone")["exterior"], 0)
        self.assertEqual(_material(sealed, "glowstone")["exterior"], 0)
        self.assertEqual(_material(sealed, "glowstone")["architecture"], 0)
        self.assertEqual(_material(sealed, "glowstone")["exposed"], 6)
        self.assertGreater(leaked["exterior_visible_faces"], sealed["exterior_visible_faces"])
        self.assertEqual(sealed["architecture_exterior_faces"], sealed["exterior_visible_faces"])
        self.assertEqual(
            sealed["total_exposed_faces"],
            sealed["exterior_visible_faces"] + sealed["enclosed_air_exposed_faces"],
        )

    def test_real_building_facade_excludes_furniture_and_inner_wall_leak(self):
        oak = compile_file(OAK)
        star = compile_file(STAR)
        oak_surface = score(oak).features["surface"]
        star_surface = score(star).features["surface"]
        for name in ("bookshelf", "wool_red", "glowstone", "leaves_oak"):
            self.assertEqual(_material(oak_surface, name)["architecture"], 0, name)
        for name in ("cherry_planks", "bookshelf", "wool_red", "sea_lantern", "leaves_oak"):
            self.assertEqual(_material(star_surface, name)["architecture"], 0, name)
        self.assertEqual(
            {m["name"] for m in oak_surface["materials"] if m["architecture"] > 0},
            {"planks_dark_oak", "stone_bricks", "smooth_sandstone", "gold_block", "glass_blue", "glass_red"},
        )
        self.assertEqual(
            {m["name"] for m in star_surface["materials"] if m["architecture"] > 0},
            {"deepslate_bricks", "oxidized_copper", "calcite", "gold_block", "glass_cyan", "glass_red"},
        )
        unsealed = extract_surface_features(oak.blueprint)
        self.assertGreater(unsealed["exterior_visible_faces"], oak_surface["exterior_visible_faces"])
        self.assertAlmostEqual(sum(m["architecture_share"] for m in star_surface["materials"]), 1.0, places=3)
        self.assertAlmostEqual(sum(m["raw_share"] for m in star_surface["materials"]), 1.0, places=3)
        # Raw volume and visible facade shares are deliberately different.
        roof = _material(oak_surface, "planks_dark_oak")
        self.assertGreater(roof["raw_share"], roof["architecture_share"] + 0.15)


class SealedRegionTests(unittest.TestCase):
    def test_hall_uses_reported_interior_box(self):
        oak = compile_file(OAK)
        regions = sealed_interior_regions(oak.report)
        self.assertEqual(len(regions), 1)
        self.assertEqual(regions[0], {"module": "chapel", "x": [7, 34], "y": [1, 12], "z": [8, 43]})

    def test_tower_shafts_are_derived_from_validated_wall_thickness(self):
        star = compile_file(STAR)
        regions = sealed_interior_regions(star.report)
        self.assertEqual([r["module"] for r in regions], ["main", "west", "east"])
        self.assertEqual(regions[1], {"module": "west", "x": [5, 16], "y": [1, 32], "z": [28, 39]})
        self.assertEqual(regions[2], {"module": "east", "x": [71, 82], "y": [1, 32], "z": [28, 39]})

    def test_old_report_without_specs_seals_hall_only_and_degrades_honestly(self):
        star = compile_file(STAR)
        old_report = copy.deepcopy(star.report)
        for module in old_report["modules"]:
            module.pop("specs", None)
        old = CompileResult(blueprint=star.blueprint, report=old_report, ast=star.ast, diagnostics=star.diagnostics)
        regions = sealed_interior_regions(old_report)
        self.assertEqual([r["module"] for r in regions], ["main"])
        report = score(old)
        self.assertIsNone(report.dims["rhythm"]["diagnostic_score"])
        self.assertIsNone(report.dims["scale"]["diagnostic_score"])
        self.assertTrue(report.dims["rhythm"]["measurements"]["missing_specs"])
        self.assertTrue(report.dims["ornamentation"]["measurements"]["missing_specs"])
        self.assertIsNotNone(report.dims["interior"]["diagnostic_score"])


class TasteReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.oak = score(compile_file(OAK))
        cls.star = score(compile_file(STAR))
        cls.oak_dict = cls.oak.to_dict()
        cls.star_dict = cls.star.to_dict()

    def test_contract_is_diagnostic_only(self):
        for data in (self.oak_dict, self.star_dict):
            self.assertEqual(data["schema"], TASTE_SCHEMA)
            self.assertEqual(data["measurement_version"], MEASUREMENT_VERSION)
            self.assertFalse(data["calibrated"])
            self.assertFalse(data["ranking_eligible"])
            self.assertIsNone(data["total"])
            self.assertEqual(tuple(data["dims"]), DIMENSIONS)
            self.assertEqual(len(data["notes"]), sum(len(d["notes"]) for d in data["dims"].values()))
            for dim in data["dims"].values():
                self.assertEqual(dim["confidence"], "uncalibrated_heuristic")
                self.assertTrue(dim["diagnostic_score"] is None or 0.0 <= dim["diagnostic_score"] <= 1.0)
            json.dumps(data, ensure_ascii=False)  # strict JSON, no numpy scalars
        self.assertIn("未用真实偏好校准", self.oak_dict["caveats"][0])

    def test_scores_and_descriptors_are_deterministic(self):
        again = score(compile_file(STAR)).to_dict()
        self.assertEqual(again, self.star_dict)
        self.assertEqual(self.oak_dict["script"], "白橡小礼堂")
        self.assertEqual(self.star_dict["script"], "星港双塔图书馆")
        self.assertEqual(
            self.oak_dict["style_tags"],
            ["对称布局", "水平舒展", "繁复装饰", "暖调", "古典纪念性"],
        )
        self.assertEqual(
            self.star_dict["style_tags"],
            ["对称布局", "水平舒展", "繁复装饰", "中性色", "古典纪念性"],
        )

    def test_oak_facade_measurements_and_scores(self):
        dims = self.oak_dict["dims"]
        orn = dims["ornamentation"]["measurements"]
        self.assertEqual(orn["ornament_type_count"], 10)
        # The round rose is now a red-glass disc with a dark boss/rim instead
        # of a gold cross.  Its glass adds glazing and removes accent faces;
        # the rubric is unchanged, only the measured geometry moved.
        self.assertAlmostEqual(orn["decorative_face_share"], 0.418, places=3)
        self.assertAlmostEqual(orn["glazing_face_share"], 0.029, places=3)
        self.assertAlmostEqual(orn["accent_face_share"], 0.043, places=3)
        self.assertEqual(orn["density_score"], 1.0)
        col = dims["color"]["measurements"]
        self.assertEqual(col["architecture_face_count"], 6156)
        self.assertEqual(col["visible_material_count"], 6)
        self.assertAlmostEqual(col["dominant_material_share"], 0.433, places=3)
        self.assertAlmostEqual(col["warm_share"], 0.625, places=3)
        self.assertAlmostEqual(col["cool_share"], 0.020, places=3)
        self.assertAlmostEqual(col["neutral_share"], 0.355, places=3)
        self.assertEqual(
            col["dominant_material_share"],
            round(max(r["architecture_share"] for r in col["materials"]), 3),
        )
        self.assertEqual(
            {k: v["diagnostic_score"] for k, v in dims.items()},
            {"proportion": 1.0, "rhythm": 1.0, "scale": 1.0, "ornamentation": 1.0,
             "color": 1.0, "unity": 0.582, "site": 1.0, "interior": 1.0},
        )

    def test_star_measurements_and_actionable_notes(self):
        dims = self.star_dict["dims"]
        self.assertEqual(
            {k: v["diagnostic_score"] for k, v in dims.items()},
            {"proportion": 1.0, "rhythm": 0.9, "scale": 1.0, "ornamentation": 0.937,
             "color": 1.0, "unity": 0.582, "site": 0.833, "interior": 1.0},
        )
        orn = dims["ornamentation"]["measurements"]
        self.assertEqual(orn["ornament_type_count"], 12)
        self.assertAlmostEqual(orn["decorative_face_share"], 0.475, places=3)
        self.assertAlmostEqual(orn["density_score"], 0.874, places=3)
        col = dims["color"]["measurements"]
        self.assertEqual(col["architecture_face_count"], 16768)
        self.assertEqual(col["visible_material_count"], 6)
        self.assertAlmostEqual(col["dominant_material_share"], 0.422, places=3)
        self.assertAlmostEqual(col["warm_share"], 0.028, places=3)
        self.assertAlmostEqual(col["cool_share"], 0.334, places=3)
        self.assertAlmostEqual(col["neutral_share"], 0.638, places=3)
        self.assertTrue(any("不同模数" in n for n in dims["rhythm"]["notes"]))
        self.assertTrue(any("独立路径对齐" in n for n in dims["site"]["notes"]))
        self.assertTrue(any("独立材料比例偏高" in n for n in dims["unity"]["notes"]))

    def test_silhouette_motifs_are_measured_without_rescoring_old_examples(self):
        # The local model's trial9 adds bargeboards, six dormers and a waist
        # stringcourse.  Under the wall-relief compiler that band now breaks
        # around openings instead of covering glass, so its measured trim
        # share is lower than the original 0.467.  The one-cell clearance rule
        # also omits any buttress sitting directly against a window surround,
        # so this old trial measured 0.456 and 0.97 density under that
        # compiler.  With the solid red rose disc replacing the gold cross,
        # its measured decorative share became 0.450 and density returned to
        # 1.0.  Regular dormer apexes now follow the oak roof instead of using
        # gold, keeping gold for the taller crown bay; that reduces trial9's
        # measured decorative share to 0.430, while density and diagnosis
        # remain at 1.0.  The rubric itself is unchanged: the test still guards the raw
        # motif measurements of this historical script.
        report = score(compile_file(TRIAL9)).to_dict()
        orn = report["dims"]["ornamentation"]["measurements"]
        self.assertEqual(orn["ornament_type_count"], 13)
        for motif in ("bargeboard", "dormers", "stringcourse", "rose", "buttresses", "door_arch"):
            self.assertIn(motif, orn["ornament_types"])
        self.assertAlmostEqual(orn["decorative_face_share"], 0.430, places=3)
        self.assertEqual(orn["density_score"], 1.0)
        self.assertEqual(report["dims"]["ornamentation"]["diagnostic_score"], 1.0)
        self.assertEqual(report["style_bucket"], "symmetric/balanced/ornate/warm/classical")
        self.assertFalse(report["calibrated"])
        self.assertIsNone(report["total"])

    def test_interior_diagnostics_are_independent_of_facade(self):
        interior = self.star_dict["dims"]["interior"]["measurements"]["halls"]
        self.assertEqual(len(interior), 1)
        hall = interior[0]
        self.assertEqual(hall["module"], "main")
        self.assertEqual(hall["chandeliers"], 4)
        self.assertEqual(hall["furnishing_count"], 36)
        self.assertAlmostEqual(hall["chandelier_spacing"], 9.0)

    def test_shared_material_is_not_counted_as_exclusive_trim(self):
        oak = self.oak_dict["dims"]["ornamentation"]["measurements"]
        # Dark oak is both roof and furniture; after sealing, all of its
        # remaining facade faces belong to the roof, not to decoration.
        self.assertLess(oak["decorative_face_share"], 0.45)
        self.assertGreater(oak["decorative_face_share"], 0.40)
        # A shared accent/structural material would likewise be attributed to
        # its structural use rather than being double-counted.
        star = compile_file(STAR)
        changed = copy.deepcopy(star)
        changed.report["palette"]["roof"]["material"] = "gold_block"
        report = score(changed)
        col = report.dims["color"]["measurements"]
        self.assertLess(col["accent_role_face_share"], 0.01)
        self.assertAlmostEqual(col["warm_share"] + col["cool_share"] + col["neutral_share"], 1.0, places=2)

    def test_cli_json_and_out_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "taste.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = taste_score.main([str(OAK), "--json", "--out", str(out)])
            self.assertEqual(rc, 0)
            printed = json.loads(buf.getvalue())
            written = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(printed, written)
            self.assertEqual(written["schema"], TASTE_SCHEMA)
            self.assertIsNone(written["total"])
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = taste_score.main([str(OAK)])
            self.assertEqual(rc, 0)
            self.assertIn("仅诊断测量，未校准", buf.getvalue())
            self.assertIn("白橡小礼堂", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
