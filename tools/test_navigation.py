"""Unit and integration tests for shared-wall openings and route reachability."""
from __future__ import annotations

from contextlib import redirect_stdout
import io
from pathlib import Path
import unittest

from blueprint import Blueprint
from blueprint_dsl import compile_file, compile_script
from dsl_compile import main as compile_main
from dsl_core import DSLBudgets, DSLCompileError
from dsl_navigation import (
    JAVA_1_12_2,
    EntrancePoint,
    ModuleAccess,
    OpeningGeometry,
    _explore,
    validate_navigation,
)
from dsl_parser import parse_script
import palette


ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples" / "dsl"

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
}
"""

TWO_HALLS = (
    'script "连廊测试" version 1\n'
    + PALETTE
    + """\
site 30 x 24 {
    ground = ground
    path from (7, 0, 22) to (7, 0, 16) width 3 material path
}
module hall a at (2, 0, 4) size (12, 10, 12) {
    walls material wall thickness 2 cornice trim cornice_height 1
    roof flat material roof
    door south center width 3 height 5 material trim
}
module hall b at (14, 0, 4) size (12, 10, 12) {
    walls material wall thickness 2 cornice trim cornice_height 1
    roof flat material roof
}
"""
)


def packed(name: str) -> int:
    return int(palette.state(name))


def diagnostics(source: str, budgets: DSLBudgets | None = None) -> list:
    try:
        compile_script(source, budgets)
    except DSLCompileError as exc:
        return list(exc.diagnostics)
    raise AssertionError("expected DSLCompileError")


class OpeningParserTests(unittest.TestCase):
    def test_opening_and_route_parse_into_ast(self) -> None:
        source = TWO_HALLS + (
            "opening link from a to b center 9 width 5 height 6 arch trim trim\n"
            "route tour from entrance to a b\n"
        )
        ast = parse_script(source)
        self.assertEqual(len(ast.openings), 1)
        opening = ast.openings[0]
        self.assertEqual(
            (opening.id, opening.a, opening.b, opening.center, opening.width, opening.height,
             opening.arch, opening.trim_role),
            ("link", "a", "b", 9, 5, 6, True, "trim"),
        )
        self.assertEqual(opening.to_dict()["id"], "link")
        self.assertEqual(len(ast.routes), 1)
        route = ast.routes[0]
        self.assertEqual((route.id, route.start, route.targets), ("tour", "entrance", ("a", "b")))
        self.assertEqual(route.to_dict()["targets"], ["a", "b"])

    def test_defaults_are_resolved_by_compiler(self) -> None:
        ast = parse_script(TWO_HALLS + "opening link from a to b\n")
        opening = ast.openings[0]
        self.assertIsNone(opening.center)
        self.assertIsNone(opening.width)
        self.assertIsNone(opening.height)
        self.assertFalse(opening.arch)
        self.assertIsNone(opening.trim_role)
        self.assertEqual(ast.routes, [])
        self.assertEqual(ast.to_dict()["openings"][0]["width"], None)

    def test_opening_parser_rejects_even_width_and_low_arch(self) -> None:
        even = diagnostics(TWO_HALLS + "opening link from a to b width 4 height 6\n")
        self.assertEqual(even[0].code, "DSL012")
        low_arch = diagnostics(TWO_HALLS + "opening link from a to b width 9 height 5 arch\n")
        self.assertEqual(low_arch[0].code, "DSL012")
        self.assertIn("至少为 6", low_arch[0].message)

    def test_opening_parser_rejects_duplicate_and_over_budget(self) -> None:
        duplicate = diagnostics(
            TWO_HALLS + "opening link from a to b\nopening link from a to b center 8\n"
        )
        self.assertEqual(duplicate[0].code, "DSL011")
        over = diagnostics(TWO_HALLS + "opening link from a to b\n", DSLBudgets(max_openings=0))
        self.assertEqual(over[0].code, "DSL060")
        self.assertIn("opening", over[0].message)

    def test_route_parser_validation(self) -> None:
        bad_start = diagnostics(TWO_HALLS + "route tour from a to b\n")
        self.assertEqual(bad_start[0].code, "DSL012")
        duplicate = diagnostics(TWO_HALLS + "route tour from entrance to b b\n")
        self.assertEqual(duplicate[0].code, "DSL012")
        over = diagnostics(
            TWO_HALLS + "route tour from entrance to a b\n", DSLBudgets(max_routes=0)
        )
        self.assertEqual(over[0].code, "DSL060")
        self.assertIn("route", over[0].message)


class OpeningGeometryTests(unittest.TestCase):
    def test_arch_rows_step_inward(self) -> None:
        opening = OpeningGeometry(
            "arch", "a", "b", "x", 12, 15, 7, 11, 1, 6, True, "trim", 1
        )
        self.assertEqual(
            [(y, hi - lo + 1) for y, lo, hi in opening.rows()],
            [(1, 5), (2, 5), (3, 5), (4, 5), (5, 3), (6, 1)],
        )
        self.assertEqual(opening.center_cell(1), (12, 1, 9))

    def test_opening_carves_both_wall_thicknesses_and_adds_trim(self) -> None:
        result = compile_script(
            TWO_HALLS + "opening link from a to b width 5 height 5 arch trim trim\n"
        )
        nav = result.report["navigation"]
        self.assertEqual(nav["status"], "not_requested")
        self.assertEqual(
            nav["profile"],
            {
                "id": "minecraft-java-1.12.2-vanilla",
                "minecraft_version": "1.12.2",
                "scope": "vanilla",
                "collision_model": "full_cube_blocks_and_straight_stairs",
                "player_width": 0.6,
                "player_height": 1.8,
                "required_headroom": 2,
                "max_step_up": 1,
                "max_drop": 3,
            },
        )
        opening = nav["openings"][0]
        self.assertEqual(opening["id"], "link")
        self.assertEqual(opening["from"], "a")
        self.assertEqual(opening["to"], "b")
        self.assertEqual(opening["wall_axis"], "x")
        self.assertEqual(opening["wall_range"], [12, 15])
        self.assertEqual(opening["span"], [7, 11])
        self.assertEqual(opening["width"], 5)
        self.assertEqual(opening["floor_y"], 0)
        self.assertEqual(opening["base_y"], 1)
        self.assertEqual(opening["height"], 5)
        self.assertTrue(opening["arch"])
        self.assertEqual(opening["trim"], "trim")
        self.assertEqual(opening["clearance"], "passed")
        self.assertIsNone(opening["blocked_at"])
        self.assertEqual(opening["cleared_blocks"], 76)

        bp = result.blueprint
        for layer in (12, 13, 14, 15):
            for y in range(1, 6):
                self.assertEqual(bp.get(layer, y, 9), 0)
        self.assertEqual(bp.get(12, 1, 6), packed("stone_bricks"))
        self.assertEqual(bp.get(15, 1, 12), packed("stone_bricks"))
        self.assertEqual(bp.get(12, 6, 9), packed("stone_bricks"))
        self.assertEqual(bp.get(15, 6, 9), packed("stone_bricks"))
        # Only the two room-facing wall skins receive trim; the inner wall
        # layers remain the original structural material.
        self.assertEqual(bp.get(13, 1, 6), packed("sandstone"))
        self.assertEqual(bp.get(14, 1, 6), packed("sandstone"))

    def test_tower_and_hall_can_share_an_opening(self) -> None:
        tower_source = (
            'script "塔厅开口" version 1\n'
            + PALETTE
            + """\
site 30 x 24 {
    ground = ground
}
module hall a at (2, 0, 4) size (12, 10, 12) {
    walls material wall thickness 2 cornice trim cornice_height 1
    roof flat material roof
    door south center width 3 height 5 material trim
}
module tower b at (14, 0, 4) size (10, 16, 10) {
    walls material wall thickness 2 cornice trim cornice_height 1
    roof dome material roof height 4
}
opening link from a to b width 3 height 4 trim trim
route to_tower from entrance to a b
"""
        )
        result = compile_script(tower_source)
        opening = result.report["navigation"]["openings"][0]
        self.assertEqual(opening["wall_range"], [12, 15])
        self.assertEqual(opening["span"], [7, 9])
        self.assertEqual(result.report["navigation"]["status"], "passed")


class RouteReachabilityTests(unittest.TestCase):
    def test_route_passes_through_shared_wall_opening(self) -> None:
        result = compile_script(
            TWO_HALLS
            + "opening link from a to b width 5 height 5 arch trim trim\n"
            + "route tour from entrance to a b\n"
        )
        nav = result.report["navigation"]
        self.assertEqual(nav["status"], "passed")
        self.assertEqual(nav["entrance"], {"module": "a", "side": "south", "feet": [7, 1, 16]})
        self.assertEqual(len(nav["routes"]), 1)
        route = nav["routes"][0]
        self.assertEqual((route["id"], route["from"]), ("tour", "entrance"))
        targets = {target["id"]: target for target in route["targets"]}
        self.assertEqual(set(targets), {"a", "b"})
        for target in targets.values():
            self.assertTrue(target["reachable"])
            self.assertGreater(target["steps"], 0)
            self.assertEqual(target["steps"], len(target["path"]) - 1)
            self.assertEqual(target["path"][0], [7, 1, 16])
        # To enter b the walk must cross the carved four-layer shared wall.
        self.assertTrue(any(12 <= x <= 15 for x, _, _ in targets["b"]["path"]))
        self.assertGreaterEqual(targets["b"]["path"][-1][0], 16)
        self.assertEqual(targets["b"]["path"][-1][1], 1)

    def test_route_without_opening_is_unreachable(self) -> None:
        diags = diagnostics(TWO_HALLS + "route tour from entrance to a b\n")
        self.assertEqual([d.code for d in diags], ["DSL044"])
        self.assertIn("无法到达模块 'b'", diags[0].message)
        self.assertIn("opening", diags[0].hint)

    def test_route_requires_existing_targets_and_an_entrance(self) -> None:
        missing = diagnostics(TWO_HALLS + "route tour from entrance to a missing\n")
        self.assertEqual(missing[0].code, "DSL041")
        no_door = TWO_HALLS.replace("    door south center width 3 height 5 material trim\n", "")
        no_entrance = diagnostics(no_door + "route tour from entrance to a b\n")
        self.assertEqual(no_entrance[0].code, "DSL041")
        self.assertIn("entrance", no_entrance[0].message)

    def test_one_wide_corridor_fits_player_width(self) -> None:
        bp = Blueprint(8, 7, 5, y_min=0)
        bp.fill(1, 0, 1, 6, 0, 3, packed("sandstone"))
        bp.fill(1, 1, 1, 6, 3, 1, packed("stone_bricks"))
        bp.fill(1, 1, 3, 6, 3, 3, packed("stone_bricks"))
        pred, _ = _explore(bp, JAVA_1_12_2, (1, 1, 2))
        self.assertIn((5, 1, 2), pred)

    def test_one_air_block_headroom_blocks_walk(self) -> None:
        bp = Blueprint(8, 7, 5, y_min=0)
        bp.fill(1, 0, 1, 6, 0, 3, packed("sandstone"))
        bp.fill(1, 1, 1, 6, 3, 1, packed("stone_bricks"))
        bp.fill(1, 1, 3, 6, 3, 3, packed("stone_bricks"))
        # One-wide corridor with exactly two air blocks (feet y=1, head y=2).
        bp.fill(1, 3, 2, 6, 3, 2, packed("stone_bricks"))
        pred, _ = _explore(bp, JAVA_1_12_2, (1, 1, 2))
        self.assertIn((5, 1, 2), pred)
        # A single block intruding into the head cell at x=3 blocks the walk.
        bp.set(3, 2, 2, packed("stone_bricks"))
        pred, _ = _explore(bp, JAVA_1_12_2, (1, 1, 2))
        self.assertNotIn((5, 1, 2), pred)
        # Removing the intrusion restores the two-air-block passage.
        bp.set(3, 2, 2, None)
        pred, _ = _explore(bp, JAVA_1_12_2, (1, 1, 2))
        self.assertIn((5, 1, 2), pred)

    def test_player_can_jump_up_one_block(self) -> None:
        bp = Blueprint(8, 8, 5, y_min=0)
        bp.fill(1, 0, 1, 6, 0, 3, packed("sandstone"))
        bp.set(4, 1, 2, packed("stone_bricks"))
        pred, _ = _explore(bp, JAVA_1_12_2, (1, 1, 2))
        self.assertIn((4, 2, 2), pred)
        self.assertEqual(pred[(4, 2, 2)], (3, 1, 2))

    def test_player_can_drop_three_but_not_four_blocks(self) -> None:
        def platform(floor_y: int) -> Blueprint:
            bp = Blueprint(8, 9, 5, y_min=0)
            bp.fill(1, floor_y, 2, 2, floor_y, 2, packed("stone_bricks"))
            bp.fill(3, 0, 1, 6, 0, 3, packed("sandstone"))
            return bp

        drop3, _ = _explore(platform(3), JAVA_1_12_2, (2, 4, 2))
        self.assertIn((3, 1, 2), drop3)
        drop4, _ = _explore(platform(4), JAVA_1_12_2, (2, 5, 2))
        self.assertNotIn((3, 1, 2), drop4)

    def test_blocked_and_unsupported_openings_report_exact_coordinates(self) -> None:
        opening = OpeningGeometry(
            "gate", "a", "b", "x", 1, 2, 2, 4, 1, 2, False, None, 1
        )
        bp = Blueprint(8, 6, 8, y_min=0)
        bp.fill(0, 0, 0, 7, 0, 7, packed("sandstone"))
        bp.fill(1, 1, 0, 2, 3, 7, packed("stone_bricks"))
        report, diags = validate_navigation(bp, JAVA_1_12_2, [], [opening], [], None)
        self.assertEqual(report["openings"][0]["clearance"], "blocked")
        self.assertEqual(report["openings"][0]["blocked_at"], [1, 1, 3])
        self.assertEqual([d.code for d in diags], ["DSL043"])

        bp.set(1, 1, 3, None)
        bp.set(1, 0, 3, None)
        report, diags = validate_navigation(bp, JAVA_1_12_2, [], [opening], [], None)
        self.assertEqual(report["openings"][0]["clearance"], "missing_support")
        self.assertEqual(report["openings"][0]["blocked_at"], [1, 0, 3])
        self.assertEqual([d.code for d in diags], ["DSL043"])

    def test_low_opening_fails_clearance_with_dedicated_code(self) -> None:
        diags = diagnostics(TWO_HALLS + "opening link from a to b width 3 height 1\n")
        self.assertEqual([d.code for d in diags], ["DSL043"])
        self.assertIn("净空不足", diags[0].message)
        self.assertIn("至少 2", diags[0].message)

    def test_unreachable_target_diagnostic_reports_explored_count(self) -> None:
        bp = Blueprint(8, 6, 8, y_min=0)
        bp.fill(0, 0, 0, 7, 0, 7, packed("sandstone"))
        bp.fill(3, 1, 0, 3, 3, 7, packed("stone_bricks"))
        module = ModuleAccess("sealed", "hall", (4, 6, 1, 4, 1, 6))
        entrance = EntrancePoint("a", "south", (1, 1, 1))
        report, diags = validate_navigation(
            bp, JAVA_1_12_2, [module], [], [type("R", (), {"id": "tour", "start": "entrance",
                                                               "targets": ("sealed",), "line": 1})()],
            entrance,
        )
        self.assertEqual(report["status"], "failed")
        self.assertEqual([d.code for d in diags], ["DSL044"])
        self.assertIn("已探索", diags[0].message)


class OpeningGeometryErrorTests(unittest.TestCase):
    def test_non_adjacent_modules_are_rejected(self) -> None:
        source = TWO_HALLS.replace(
            "at (14, 0, 4) size (12, 10, 12)", "at (16, 0, 4) size (12, 10, 12)"
        )
        diags = diagnostics(source + "opening link from a to b\n")
        self.assertEqual(diags[0].code, "DSL041")
        self.assertIn("直接贴合", diags[0].message)

    def test_opening_must_leave_one_pier_on_each_side(self) -> None:
        diags = diagnostics(TWO_HALLS + "opening link from a to b center 6 width 5 height 5\n")
        self.assertEqual(diags[0].code, "DSL041")
        self.assertIn("墙垛", diags[0].message)

    def test_opening_height_cannot_exceed_either_usable_wall(self) -> None:
        diags = diagnostics(TWO_HALLS + "opening link from a to b height 10\n")
        self.assertEqual(diags[0].code, "DSL041")
        self.assertIn("超过共享墙可用净高 9", diags[0].message)

    def test_opening_trim_must_be_structural(self) -> None:
        diags = diagnostics(TWO_HALLS + "opening link from a to b height 5 trim glass\n")
        self.assertEqual(diags[0].code, "DSL021")
        self.assertIn("glass", diags[0].message)

    def test_twilight_example_connects_all_three_volumes(self) -> None:
        example = EXAMPLES / "twilight_belltower.mcdsl"
        with_opening = compile_file(example)
        nav = with_opening.report["navigation"]
        self.assertEqual(nav["status"], "passed")
        self.assertEqual([opening["id"] for opening in nav["openings"]], ["gallery_chapel", "gallery_tower"])
        first, second = nav["openings"]
        self.assertEqual((first["wall_range"], first["span"]), ([30, 33], [28, 32]))
        self.assertEqual((second["wall_range"], second["span"]), ([16, 19], [38, 40]))
        self.assertTrue(all(opening["clearance"] == "passed" for opening in nav["openings"]))
        targets = {t["id"]: t for t in nav["routes"][0]["targets"]}
        self.assertEqual(list(targets), ["chapel", "gallery", "belltower", "gallery_stair"])
        self.assertTrue(all(target["reachable"] for target in targets.values()))
        self.assertEqual(targets["gallery_stair"]["kind"], "staircase")
        self.assertEqual(targets["gallery_stair"]["path"][-1], [55, 9, 30])
        self.assertTrue(any(16 <= x <= 19 for x, _, _ in targets["belltower"]["path"]))
        # The gallery is enclosed behind its own walls; without the opening it
        # cannot be reached from the chapel entrance even though the volumes touch.
        source = example.read_text(encoding="utf-8")
        base = "\n".join(
            line for line in source.splitlines() if not line.startswith(("opening ", "route "))
        )
        with self.assertRaises(DSLCompileError) as ctx:
            compile_script(base + "\nroute sanctuary from entrance to gallery chapel belltower\n")
        self.assertIn("DSL044", [d.code for d in ctx.exception.diagnostics])

    def test_compile_file_exposes_navigation_report(self) -> None:
        result = compile_file(EXAMPLES / "oak_chapel.mcdsl")
        self.assertEqual(result.report["navigation"]["status"], "not_requested")
        self.assertEqual(result.report["navigation"]["openings"], [])
        self.assertEqual(result.report["navigation"]["routes"], [])

    def test_cli_summary_reports_openings_and_reachable_targets(self) -> None:
        output = io.StringIO()
        with redirect_stdout(output):
            code = compile_main([str(EXAMPLES / "twilight_belltower.mcdsl")])
        self.assertEqual(code, 0)
        text = output.getvalue()
        self.assertIn("共享墙开口 gallery_chapel", text)
        self.assertIn("共享墙开口 gallery_tower", text)
        self.assertIn("可达性 procession", text)
        self.assertIn("belltower（56 步）", text)
        self.assertIn("gallery_stair（上层平台，44 步）", text)


if __name__ == "__main__":
    unittest.main()
