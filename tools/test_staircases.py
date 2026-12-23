"""Parser, geometry, collision and reachability tests for straight staircases."""
from __future__ import annotations

import unittest
from dataclasses import replace

from blueprint import Blueprint
from blueprint_dsl import compile_file, compile_script
from dsl_core import DSLBudgets, DSLCompileError
from dsl_materials import MATERIAL_CATEGORIES, ROLE_CATEGORIES, STAIR_MATERIALS
from dsl_navigation import JAVA_1_12_2, EntrancePoint, StaircaseAccess, validate_navigation
from dsl_parser import RouteAST
import palette


PALETTE = """\
palette {
    ground = grass
    path = stone
    wall = sandstone
    trim = stone_bricks
    accent = gold_block
    floor = planks_oak
    roof = planks_oak
    glass = glass
    stair = stairs_oak
    furniture = planks_dark_oak
    lamp = glowstone
}
"""

HALL_HEAD = """\
script "楼梯测试" version 1
""" + PALETTE + """\
site 30 x 28 {
    ground = ground
    path from (10, 0, 27) to (10, 0, 18) width 3 material path
}
module hall a at (2, 0, 2) size (16, 12, 16) {
    walls material wall thickness 2 cornice trim cornice_height 1
    roof flat material roof
    door south center width 3 height 5 material trim
"""


def hall(body: str = "", route: str = "") -> str:
    return HALL_HEAD + body + "}\n" + route


def packed(name: str) -> int:
    return int(palette.state(name))


def diagnostics(source: str) -> list:
    try:
        compile_script(source)
    except DSLCompileError as exc:
        return list(exc.diagnostics)
    raise AssertionError("expected DSLCompileError")


class StaircaseMaterialTests(unittest.TestCase):
    def test_stair_material_category_is_separate_from_structural_blocks(self) -> None:
        self.assertIn("stairs_oak", STAIR_MATERIALS)
        self.assertNotIn("planks_oak", STAIR_MATERIALS)
        self.assertEqual(MATERIAL_CATEGORIES["stair"], STAIR_MATERIALS)
        self.assertEqual(ROLE_CATEGORIES["stair"], "stair")
        self.assertEqual(palette.describe(packed("stairs_oak") | 2), "stairs_oak[south]")
        self.assertEqual(palette.describe(packed("stairs_stone_brick") | 1), "stairs_stone_brick[west]")
        self.assertEqual(palette.display_name("stairs_oak[south]"), "橡木楼梯（朝南）")
        self.assertEqual(palette.display_name("stairs_stone_brick[east]"), "石砖楼梯（朝东）")

    def test_staircase_requires_a_stair_role(self) -> None:
        bad = diagnostics(
            hall("    staircase s at 8 8 facing east rise 2 material wall\n")
        )
        self.assertEqual(bad[0].code, "DSL021")
        self.assertIn("stair", bad[0].message.lower())


class StaircaseGeometryTests(unittest.TestCase):
    def test_east_wide_stair_geometry_support_headroom_and_route(self) -> None:
        result = compile_script(
            hall(
                "    staircase wide_stair at 8 8 facing east rise 3 material stair width 2 landing 2\n",
                "route tour from entrance to wide_stair\n",
            )
        )
        bp = result.blueprint
        nav = result.report["navigation"]
        self.assertEqual(nav["status"], "passed")
        self.assertEqual(nav["profile"]["collision_model"], "full_cube_blocks_and_straight_stairs")
        self.assertEqual(len(nav["routes"]), 1)
        target = nav["routes"][0]["targets"][0]
        self.assertEqual((target["id"], target["kind"], target["reachable"]), ("wide_stair", "staircase", True))
        self.assertTrue(any(y == 4 for _x, y, _z in target["path"]))

        module = next(mod for mod in result.report["modules"] if mod["id"] == "a")
        stair = module["staircases"][0]
        self.assertEqual(
            {key: stair[key] for key in ("id", "module", "facing", "at", "rise", "width", "landing", "material")},
            {
                "id": "wide_stair",
                "module": "a",
                "facing": "east",
                "at": [8, 8],
                "rise": 3,
                "width": 2,
                "landing": 2,
                "material": "stairs_oak",
            },
        )
        self.assertEqual(
            stair["top_feet"],
            [[11, 4, 8], [12, 4, 8], [11, 4, 9], [12, 4, 9]],
        )
        self.assertIn(target["path"][-1], stair["top_feet"])
        # Both lanes rise one block per tread and carry the east-facing metadata.
        self.assertEqual(
            stair["stairs"][:3],
            [[8, 1, 8], [9, 2, 8], [10, 3, 8]],
        )
        self.assertEqual(
            stair["stairs"][3:],
            [[8, 1, 9], [9, 2, 9], [10, 3, 9]],
        )
        tread = packed("stairs_oak")
        floor = packed("planks_oak")
        self.assertEqual(stair["block_count"], 24)
        for x, y, z in stair["stairs"]:
            self.assertEqual(bp.get(x, y, z), tread)
        for x, y, z in stair["landing_blocks"]:
            self.assertEqual((x, y, z)[1], 3)
            self.assertEqual(bp.get(x, y, z), floor)
        # Every raised block is supported solidly down to the original floor.
        for lane_z in (8, 9):
            for x, top_support_y in ((9, 1), (10, 2), (11, 2), (12, 2)):
                for y in range(1, top_support_y + 1):
                    self.assertEqual(bp.get(x, y, lane_z), floor)
        # Feet/head clearance is air on every top-feet cell and along approach.
        for x, y, z in stair["top_feet"]:
            self.assertEqual(bp.get(x, y, z), 0)
            self.assertEqual(bp.get(x, y + 1, z), 0)
        for z in (8, 9):
            self.assertEqual(bp.get(7, 1, z), 0)
            self.assertEqual(bp.get(7, 2, z), 0)
            self.assertEqual(bp.get(10, 4, z), 0)
        mats = {entry["name"]: entry for entry in result.report["materials"]}
        self.assertEqual(mats["stairs_oak[east]"]["count"], 6)
        self.assertEqual(mats["stairs_oak[east]"]["display"], "橡木楼梯（朝东）")

    def test_all_four_facings_and_orientation_metadata(self) -> None:
        expected = {
            "east": (8, 8, 0, [[11, 4, 8], [12, 4, 8], [13, 4, 8]]),
            "west": (12, 8, 1, [[9, 4, 8], [8, 4, 8], [7, 4, 8]]),
            "south": (8, 8, 2, [[8, 4, 11], [8, 4, 12], [8, 4, 13]]),
            "north": (8, 12, 3, [[8, 4, 9], [8, 4, 8], [8, 4, 7]]),
        }
        for facing, (sx, sz, meta, expected_top) in expected.items():
            with self.subTest(facing=facing):
                source = hall(
                    f"    staircase stairs at {sx} {sz} facing {facing} rise 3 material stair\n",
                    "route climb from entrance to stairs\n",
                )
                result = compile_script(source)
                bp = result.blueprint
                module = next(mod for mod in result.report["modules"] if mod["id"] == "a")
                stair = module["staircases"][0]
                self.assertEqual((stair["facing"], stair["width"], stair["landing"]), (facing, 1, 3))
                self.assertEqual(stair["first_tread"], [sx, 1, sz])
                self.assertEqual(stair["top_feet"], expected_top)
                for x, y, z in stair["stairs"]:
                    self.assertEqual(bp.get(x, y, z), packed("stairs_oak") | meta)
                nav_target = result.report["navigation"]["routes"][0]["targets"][0]
                self.assertEqual(nav_target["kind"], "staircase")
                self.assertTrue(nav_target["reachable"])
                self.assertEqual(nav_target["path"][-1], expected_top[0])

    def test_tower_accepts_staircase_and_routes_to_its_upper_landing(self) -> None:
        source = (
            'script "塔梯" version 1\n'
            + PALETTE
            + """\
site 24 x 24 {
    ground = ground
}
module tower bell at (4, 0, 4) size (10, 14, 10) {
    walls material wall thickness 2 cornice trim cornice_height 1
    roof dome material roof height 4
    door south center width 3 height 5 material trim
    staircase tower_stair at 7 8 facing east rise 2 material stair landing 3
}
route ascend from entrance to bell tower_stair
"""
        )
        result = compile_script(source)
        module = next(mod for mod in result.report["modules"] if mod["id"] == "bell")
        stair = module["staircases"][0]
        self.assertEqual(stair["module"], "bell")
        self.assertEqual(stair["top_feet"], [[9, 3, 8], [10, 3, 8], [11, 3, 8]])
        targets = {t["id"]: t for t in result.report["navigation"]["routes"][0]["targets"]}
        self.assertEqual(targets["bell"]["kind"], "module")
        self.assertEqual(targets["tower_stair"]["kind"], "staircase")
        self.assertTrue(targets["bell"]["reachable"] and targets["tower_stair"]["reachable"])
        bp = result.blueprint
        # Tower supports use the palette's floor material.
        self.assertEqual(bp.get(8, 1, 8), packed("planks_oak"))
        self.assertEqual(bp.get(8, 2, 8), packed("stairs_oak") | 0)

    def test_example_stair_is_not_overwritten_by_furniture(self) -> None:
        result = compile_file("examples/dsl/twilight_belltower.mcdsl")
        module = next(mod for mod in result.report["modules"] if mod["id"] == "chapel")
        stair = module["staircases"][0]
        bp = result.blueprint
        self.assertEqual((stair["id"], stair["block_count"]), ("gallery_stair", 120))
        for x, y, z in stair["stairs"]:
            self.assertEqual(bp.get(x, y, z), packed("stairs_stone_brick") | 2)
        for x, y, z in stair["landing_blocks"]:
            self.assertEqual(bp.get(x, y, z), packed("planks_oak"))
        for x, y, z in stair["top_feet"]:
            self.assertEqual(bp.get(x, y, z), 0)

    def test_furniture_keeps_stair_approach_and_headroom_air(self) -> None:
        # A full-height stair reaches the ceiling at its approach.  Chandeliers
        # must not be hung in that reserved column or float in climb headroom.
        source_head = HALL_HEAD.replace("size (16, 12, 16)", "size (24, 12, 12)")
        body = "    staircase tall at 6 8 facing east rise 10 material stair landing 1\n"
        depth = 8  # Interior z=4..11 in this hall.
        too_many = diagnostics(
            hall(body + f"    chandeliers count {depth} material lamp\n").replace(HALL_HEAD, source_head)
        )
        self.assertEqual(too_many[0].code, "DSL042")
        self.assertIn("顶棚中线", too_many[0].message)
        self.assertIn(str(depth - 1), too_many[0].message)

        result = compile_script(
            hall(
                body + f"    chandeliers count {depth - 1} material lamp\n",
                "route climb from entrance to tall\n",
            ).replace(HALL_HEAD, source_head)
        )
        bp = result.blueprint
        xc, ceiling = 13, 12
        lamps = [
            z for z in range(4, 12) if bp.get(xc, ceiling, z) == packed("glowstone")
        ]
        self.assertEqual(len(lamps), depth - 1)
        self.assertNotIn(8, lamps)
        self.assertEqual(bp.get(xc, ceiling, 8), 0)
        self.assertTrue(result.report["navigation"]["routes"][0]["targets"][0]["reachable"])

    def test_another_staircase_cannot_take_reserved_climb_air(self) -> None:
        diags = diagnostics(
            hall(
                "    staircase lower at 6 8 facing east rise 3 material stair landing 1\n"
                "    staircase intruder at 5 6 facing south rise 3 material stair landing 1\n"
            )
        )
        self.assertEqual(diags[0].code, "DSL042")
        self.assertIn("intruder", diags[0].message)
        self.assertIn("重叠", diags[0].message)


class StaircaseErrorTests(unittest.TestCase):
    def test_stair_count_obeys_the_configured_budget(self) -> None:
        source = hall(
            "".join(
                f"    staircase s{i} at 8 {6 + i} facing east rise 1 material stair landing 1\n"
                for i in range(3)
            )
        )
        budgets = replace(DSLBudgets(), max_staircases=2)
        with self.assertRaises(DSLCompileError) as caught:
            compile_script(source, budgets)
        self.assertEqual([d.code for d in caught.exception.diagnostics], ["DSL060"])
        self.assertIn("楼梯总数 3", caught.exception.diagnostics[0].message)
        self.assertIn("预算 2", caught.exception.diagnostics[0].message)

    def test_parser_rejects_out_of_range_fields(self) -> None:
        cases = [
            "facing up rise 2 material stair",
            "facing east rise 0 material stair",
            "facing east rise 17 material stair",
            "facing east rise 2 material stair width 0",
            "facing east rise 2 material stair width 4",
            "facing east rise 2 material stair landing 0",
            "facing east rise 2 material stair landing 9",
        ]
        for arguments in cases:
            with self.subTest(arguments=arguments):
                diags = diagnostics(hall(f"    staircase s at 8 8 {arguments}\n"))
                self.assertEqual([d.code for d in diags], ["DSL012"])
        long_name = "x" * 33
        diags = diagnostics(hall(f"    staircase {long_name} at 8 8 facing east rise 2 material stair\n"))
        self.assertEqual(diags[0].code, "DSL012")
        self.assertIn("32", diags[0].message)

    def test_duplicate_or_module_shadowing_names_are_rejected(self) -> None:
        duplicate = diagnostics(
            hall(
                "    staircase s at 8 8 facing east rise 2 material stair\n"
                "    staircase s at 8 12 facing east rise 2 material stair\n"
            )
        )
        self.assertIn("DSL041", [d.code for d in duplicate])
        self.assertTrue(any("重复" in d.message for d in duplicate))

        shadow = diagnostics(
            hall("    staircase a at 8 8 facing east rise 2 material stair\n")
        )
        self.assertEqual(shadow[0].code, "DSL041")
        self.assertIn("同名", shadow[0].message)

        missing = diagnostics(
            hall(
                "    staircase s at 8 8 facing east rise 2 material stair\n",
                "route tour from entrance to missing\n",
            )
        )
        self.assertEqual(missing[0].code, "DSL041")
        self.assertIn("staircase", missing[0].message)

    def test_geometry_errors_identify_the_staircase_and_exact_cell(self) -> None:
        overlap = diagnostics(
            hall(
                "    staircase lower at 8 8 facing east rise 2 material stair landing 1\n"
                "    staircase upper at 9 8 facing north rise 1 material stair landing 1\n"
            )
        )
        self.assertEqual(overlap[0].code, "DSL042")
        self.assertIn("upper", overlap[0].message)
        self.assertIn("重叠", overlap[0].message)

        outside = diagnostics(
            hall("    staircase edge at 8 12 facing south rise 4 material stair landing 1\n")
        )
        self.assertEqual(outside[0].code, "DSL042")
        self.assertIn("edge", outside[0].message)
        self.assertIn("越出", outside[0].message)

        blocked_approach = diagnostics(
            hall("    staircase edge at 4 8 facing west rise 1 material stair landing 1\n")
        )
        self.assertEqual(blocked_approach[0].code, "DSL042")
        self.assertIn("edge", blocked_approach[0].message)

    def test_bench_conflict_is_reported_instead_of_overwriting_treads(self) -> None:
        diags = diagnostics(
            hall(
                "    benches rows 4 length 11 material furniture\n"
                "    staircase blocked at 8 8 facing east rise 1 material stair landing 1\n"
            )
        )
        self.assertEqual(diags[0].code, "DSL042")
        self.assertIn("长椅位置", diags[0].message)

    def test_navigation_reports_unreachable_staircase_kind_and_hint(self) -> None:
        bp = Blueprint(8, 7, 8, y_min=0)
        bp.fill(0, 0, 0, 7, 0, 7, packed("sandstone"))
        bp.fill(3, 1, 0, 3, 3, 7, packed("stone_bricks"))
        stairs = [StaircaseAccess("upper", "hall", ((5, 1, 2),))]
        route = RouteAST("tour", "entrance", ("upper",), 1)
        entrance = EntrancePoint("hall", "south", (1, 1, 1))
        report, diags = validate_navigation(
            bp, JAVA_1_12_2, [], [], [route], entrance, staircases=stairs
        )
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["routes"][0]["targets"][0]["kind"], "staircase")
        self.assertFalse(report["routes"][0]["targets"][0]["reachable"])
        self.assertEqual([d.code for d in diags], ["DSL044"])
        self.assertIn("楼梯 'upper' 的上层平台", diags[0].message)
        self.assertIn("家具", diags[0].hint)

        # Removing the barrier makes the same declared landing reachable.
        bp.fill(3, 1, 0, 3, 3, 7, None)
        report, diags = validate_navigation(
            bp, JAVA_1_12_2, [], [], [route], entrance, staircases=stairs
        )
        self.assertEqual((report["status"], diags), ("passed", []))
        self.assertEqual(report["routes"][0]["targets"][0]["kind"], "staircase")
        self.assertTrue(report["routes"][0]["targets"][0]["reachable"])


if __name__ == "__main__":
    unittest.main()
