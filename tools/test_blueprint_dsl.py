"""Unit tests for the constrained Blueprint DSL v1 compiler."""
from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import textwrap
import unittest

import numpy as np

from blueprint_dsl import compile_script, compile_file
from dsl_compile import main as cli_main
from dsl_core import DSLBudgets, DSLCompileError
import palette


ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples" / "dsl"


BASE_PALETTE = """\
palette {
    ground = grass
    path = stone
    wall = sandstone
    trim = stone_bricks
    accent = gold_block
    floor = planks_oak
    roof = planks_oak
    glass = glass
    lamp = glowstone
    furniture = planks_spruce
    bookshelf = bookshelf
    cloth = wool_red
    plant = leaves_oak
}
"""


def make_script(
    commands: str,
    *,
    size: tuple[int, int, int] = (24, 10, 24),
    at: tuple[int, int, int] = (2, 0, 2),
    site: tuple[int, int] = (40, 40),
    kind: str = "hall",
    palette_text: str = BASE_PALETTE,
    extra_modules: str = "",
    site_body: str = "    ground = ground\n",
) -> str:
    w, h, d = size
    x, y, z = at
    body = textwrap.indent(textwrap.dedent(commands).strip(), "    ")
    extra = textwrap.indent(textwrap.dedent(extra_modules).strip(), "    ") if extra_modules.strip() else ""
    return (
        'script "测试建筑" version 1\n'
        + palette_text
        + f"site {site[0]} x {site[1]} {{\n{site_body}}}\n"
        + f"module {kind} test at ({x}, {y}, {z}) size ({w}, {h}, {d}) {{\n{body}\n}}\n"
        + (extra + "\n" if extra else "")
    )


def err_codes(source: str, budgets: DSLBudgets | None = None) -> list[str]:
    try:
        compile_script(source, budgets)
    except DSLCompileError as exc:
        return [d.code for d in exc.diagnostics]
    raise AssertionError("expected DSLCompileError")


def compile_diagnostics(source: str) -> list:
    try:
        compile_script(source)
    except DSLCompileError as exc:
        return exc.diagnostics
    raise AssertionError("expected DSLCompileError")


def packed(name: str) -> int:
    return int(palette.state(name))


class ParserTests(unittest.TestCase):
    def test_minimal_script_parses_comments_and_strings(self) -> None:
        src = make_script(
            """
            # 注释不会进入 AST
            walls material wall thickness 1
            roof flat material roof
            """,
        ).replace('"测试建筑"', '"测试 \\"建筑\\""')
        result = compile_script(src)
        self.assertEqual(result.report["script"]["name"], '测试 "建筑"')
        self.assertEqual(result.report["dsl_version"], 1)
        self.assertEqual(result.report["schema"], "mc-builder.blueprint-dsl-report/1")
        self.assertEqual(result.ast.modules[0].id, "test")

    def test_wrong_dsl_version(self) -> None:
        src = make_script("walls material wall thickness 1\nroof flat material roof").replace("version 1", "version 2")
        self.assertIn("DSL003", err_codes(src))

    def test_unclosed_block_is_reported_with_line(self) -> None:
        src = 'script "坏" version 1\npalette {\n    wall = sandstone\n'
        with self.assertRaises(DSLCompileError) as cm:
            compile_script(src)
        self.assertEqual(cm.exception.diagnostics[0].code, "DSL001")
        self.assertIn("没有闭合", cm.exception.diagnostics[0].message)

    def test_unknown_top_level_command(self) -> None:
        src = make_script("walls material wall thickness 1\nroof flat material roof\nexplode everything")
        self.assertIn("DSL002", err_codes(src))

    def test_script_char_budget(self) -> None:
        src = make_script("walls material wall thickness 1\nroof flat material roof")
        self.assertIn("DSL060", err_codes(src, DSLBudgets(max_script_chars=40)))

    def test_statement_budget(self) -> None:
        src = make_script("walls material wall thickness 1\nroof flat material roof")
        self.assertIn("DSL060", err_codes(src, DSLBudgets(max_statements=10)))

    def test_module_and_path_budgets(self) -> None:
        src = make_script("walls material wall thickness 1\nroof flat material roof", size=(12, 6, 12), at=(2, 0, 2))
        self.assertIn("DSL060", err_codes(src, DSLBudgets(max_modules=0)))
        site_body = (
            "    ground = ground\n"
            "    path from (35, 0, 38) to (35, 0, 30) width 1 material path\n"
        )
        src2 = make_script("walls material wall thickness 1\nroof flat material roof", size=(12, 6, 12), at=(2, 0, 2), site_body=site_body)
        self.assertIn("DSL060", err_codes(src2, DSLBudgets(max_paths=0)))

    def test_diagonal_or_even_width_path_rejected(self) -> None:
        base = "    ground = ground\n"
        bad = [
            "    path from (30, 0, 35) to (35, 0, 30) width 1 material path\n",
            "    path from (30, 0, 35) to (30, 0, 30) width 2 material path\n",
            "    path from (30, 1, 35) to (30, 1, 30) width 1 material path\n",
        ]
        for line in bad:
            with self.subTest(line=line):
                src = make_script("walls material wall thickness 1\nroof flat material roof", size=(12, 6, 12), at=(2, 0, 2), site_body=base + line)
                self.assertIn("DSL012", err_codes(src))


class PaletteValidationTests(unittest.TestCase):
    def _with_role(self, role: str, material: str) -> str:
        # Replace the original line in place rather than adding a duplicate.
        lines = []
        for line in BASE_PALETTE.splitlines():
            if line.strip().startswith(role + " = "):
                lines.append(f"    {role} = {material}")
            else:
                lines.append(line)
        return make_script("walls material wall thickness 1\nroof flat material roof", palette_text="\n".join(lines) + "\n")

    def test_unknown_material_has_code_and_hint(self) -> None:
        src = self._with_role("wall", "sandstne")
        with self.assertRaises(DSLCompileError) as cm:
            compile_script(src)
        diag = cm.exception.diagnostics[0]
        self.assertEqual(diag.code, "DSL020")
        self.assertIn("sandstone", diag.hint or "")

    def test_role_category_mismatches(self) -> None:
        for role, material in [
            ("wall", "glass"),
            ("wall", "wool_red"),
            ("wall", "bookshelf"),
            ("glass", "sandstone"),
            ("lamp", "glass"),
            ("plant", "glowstone"),
            ("cloth", "sandstone"),
            ("furniture", "glass"),
        ]:
            with self.subTest(role=role, material=material):
                self.assertIn("DSL021", err_codes(self._with_role(role, material)))

    def test_valid_specialised_roles(self) -> None:
        # Wool is cloth, bookshelf is furniture, and structural blocks may also be furniture.
        for role, material in [("cloth", "wool_red"), ("furniture", "bookshelf"), ("furniture", "planks_spruce")]:
            with self.subTest(role=role, material=material):
                result = compile_script(self._with_role(role, material))
                self.assertEqual(result.report["palette"][role]["material"], material)

    def test_unknown_role_rejected(self) -> None:
        src = make_script("walls material wall thickness 1\nroof flat material roof").replace(
            "    plant = leaves_oak", "    plant = leaves_oak\n    lava = stone"
        )
        self.assertIn("DSL012", err_codes(src))

    def test_undefined_role_reference(self) -> None:
        src = make_script("walls material missing\nroof flat material roof")
        self.assertIn("DSL013", err_codes(src))


class HallGeometryTests(unittest.TestCase):
    def test_gable_hall_walls_plinth_door_roof(self) -> None:
        src = make_script(
            """
            walls material wall thickness 1 plinth trim plinth_height 2
            door south center width 3 height 6 material trim
            roof gable material roof height 8 ridge accent axis z
            """
        )
        result = compile_script(src)
        bp = result.blueprint
        self.assertEqual(bp.get(2, 0, 2), packed("planks_oak"))
        self.assertEqual(bp.get(2, 1, 2), packed("stone_bricks"))
        self.assertEqual(bp.get(2, 2, 2), packed("stone_bricks"))
        self.assertEqual(bp.get(2, 3, 2), packed("sandstone"))
        self.assertEqual(bp.get(3, 3, 3), 0)  # interior air
        # South door opening and stone-brick frame.
        for xx in range(12, 15):
            for yy in range(1, 7):
                self.assertEqual(bp.get(xx, yy, 25), 0)
        self.assertEqual(bp.get(15, 1, 25), packed("stone_bricks"))
        self.assertEqual(bp.get(11, 7, 25), packed("stone_bricks"))
        # Gable axis z: ridge accent runs north-south around the top centre.
        self.assertEqual(bp.get(14, 18, 10), packed("gold_block"))
        self.assertEqual(bp.get(14, 17, 10), packed("planks_oak"))
        self.assertEqual(bp.get(8, 18, 10), 0)
        mod = result.report["modules"][0]
        self.assertEqual(mod["top_y"], 18)
        self.assertEqual(mod["roof"], "gable")
        self.assertEqual(mod["roof_axis"], "z")
        self.assertEqual(result.report["blueprint"]["size"], [40, 19, 40])
        self.assertEqual(result.report["blueprint"]["non_air"], bp.non_air())

    def test_gable_axis_x_changes_ridge_orientation(self) -> None:
        src = make_script(
            """
            walls material wall thickness 1
            roof gable material roof height 8 ridge accent axis x
            """
        )
        bp = compile_script(src).blueprint
        self.assertEqual(bp.get(3, 18, 14), packed("gold_block"))
        self.assertEqual(bp.get(14, 18, 3), 0)
        self.assertEqual(bp.get(14, 17, 14), packed("planks_oak"))

    def test_flat_hall_thick_wall_plinth_glass_windows(self) -> None:
        src = make_script(
            """
            walls material wall thickness 2 plinth trim plinth_height 3
            windows along east west every 5 width 3 height 4 material glass
            roof flat material roof trim accent
            """,
            size=(20, 8, 20),
            at=(1, 0, 1),
        )
        result = compile_script(src)
        bp = result.blueprint
        trim, wall, glass = packed("stone_bricks"), packed("sandstone"), packed("glass")
        # Plinth covers y=1..3 on both wall layers; y=4 returns to the wall material.
        self.assertEqual(bp.get(1, 3, 1), trim)
        self.assertEqual(bp.get(1, 4, 1), wall)
        self.assertEqual(bp.get(2, 4, 1), wall)
        self.assertEqual(bp.get(3, 4, 3), 0)
        # Flat roof at y=9 with an accent border.
        self.assertEqual(bp.get(1, 9, 1), packed("gold_block"))
        self.assertEqual(bp.get(5, 9, 5), packed("planks_oak"))
        self.assertEqual(result.report["modules"][0]["top_y"], 9)
        # East and west windows are filled with glass through both wall layers.
        for xx in (1, 2, 19, 20):
            for yy in (3, 4, 5, 6):
                for zz in (4, 5, 6, 9, 10, 11, 14, 15, 16):
                    self.assertEqual(bp.get(xx, yy, zz), glass)
        self.assertEqual(bp.get(20, 7, 4), wall)
        self.assertEqual(bp.get(20, 4, 3), wall)
        self.assertEqual(int(np.count_nonzero(bp.blocks == glass)), 144)
        self.assertEqual(bp.get(1, 3, 1), trim)  # corners remain masonry

    def test_windows_skip_shelf_and_tapestry_placement(self) -> None:
        src = make_script(
            """
            walls material wall thickness 1 plinth trim plinth_height 2
            windows along west every 6 width 3 height 6 material glass
            roof gable material roof height 10
            bookshelves along west height 5 material bookshelf
            tapestries along north count 3 material cloth
            """,
            size=(40, 14, 36),
            at=(4, 0, 4),
            site=(60, 60),
        )
        result = compile_script(src)
        bp = result.blueprint
        decor = result.report["modules"][0]["decor"]
        shelf, glass = packed("bookshelf"), packed("glass")
        self.assertEqual(decor["bookshelves_columns"], 19)
        self.assertEqual(int(np.count_nonzero(bp.blocks == shelf)), 19 * 5)
        # No bookshelf may be backed by a glass window.
        for xx, yy, zz in np.argwhere(bp.blocks == shelf):
            self.assertIn(bp.get(int(xx) - 1, int(yy), int(zz)), {packed("sandstone"), packed("stone_bricks")})
        self.assertEqual(decor["tapestries"], 3)
        self.assertEqual(int(np.count_nonzero(bp.blocks == packed("wool_red"))), 9)
        self.assertGreater(int(np.count_nonzero(bp.blocks == glass)), 0)

    def test_hall_decor_counts_and_actual_blocks(self) -> None:
        src = make_script(
            """
            walls material wall thickness 1 plinth trim plinth_height 2
            windows along west every 6 width 3 height 6 material glass
            roof gable material roof height 10
            bookshelves along west height 5 material bookshelf
            tables count 2 material furniture
            chandeliers count 3 material lamp
            planters along east count 2 material plant
            tapestries along north count 3 material cloth
            """,
            size=(40, 14, 36),
            at=(4, 0, 4),
            site=(60, 60),
        )
        result = compile_script(src)
        bp = result.blueprint
        decor = result.report["modules"][0]["decor"]
        self.assertEqual(
            decor,
            {
                "bookshelves_columns": 19,
                "tables": 2,
                "benches_rows": 0,
                "chandeliers": 3,
                "planters": 2,
                "tapestries": 3,
            },
        )
        self.assertEqual(int(np.count_nonzero(bp.blocks == packed("planks_spruce"))), 2 * 5)
        self.assertEqual(int(np.count_nonzero(bp.blocks == packed("glowstone"))), 3)
        self.assertEqual(int(np.count_nonzero(bp.blocks == packed("leaves_oak"))), 2)
        self.assertEqual(int(np.count_nonzero(bp.blocks == packed("wool_red"))), 9)
        self.assertEqual(int(np.count_nonzero(bp.blocks == packed("bookshelf"))), 19 * 5)
        # Interior stays walkable between the furnishings.
        self.assertEqual(bp.get(23, 3, 25), 0)

    def test_benches_rows_are_placed_as_blocks(self) -> None:
        src = make_script(
            """
            walls material wall thickness 1
            roof flat material roof
            benches rows 4 length 11 material furniture
            """,
            size=(30, 10, 30),
            at=(3, 0, 3),
            site=(50, 50),
        )
        result = compile_script(src)
        bp = result.blueprint
        self.assertEqual(result.report["modules"][0]["decor"]["benches_rows"], 4)
        self.assertEqual(int(np.count_nonzero(bp.blocks == packed("planks_spruce"))), 44)
        # Four rows at z = start_z + 0, 3, 6, 9 with the same 11-wide x span.
        positions = [(int(x), int(y), int(z)) for x, y, z in np.argwhere(bp.blocks == packed("planks_spruce"))]
        self.assertEqual(sorted({p[2] for p in positions}), [13, 16, 19, 22])
        self.assertEqual(len({p[0] for p in positions}), 11)
        self.assertTrue(all(p[1] == 1 for p in positions))

    def test_bench_conflict_with_bookshelf_is_dsl042(self) -> None:
        src = make_script(
            """
            walls material wall thickness 1
            roof flat material roof
            bookshelves along west height 3 material bookshelf
            benches rows 4 length 21 material furniture
            """,
            size=(24, 10, 24),
        )
        self.assertIn("DSL042", err_codes(src))

    def test_too_many_tables_is_dsl042(self) -> None:
        src = make_script(
            """
            walls material wall thickness 2
            roof flat material roof
            tables count 7 material furniture
            """,
            size=(12, 6, 12),
        )
        self.assertIn("DSL042", err_codes(src))

    def test_windows_taller_than_wall_is_dsl050(self) -> None:
        src = make_script(
            """
            walls material wall thickness 1
            windows along east west every 6 width 3 height 8 material glass tiers 2 tier_spacing 9
            roof flat material roof
            """
        )
        self.assertIn("DSL050", err_codes(src))

    def test_tier_spacing_must_exceed_window_height(self) -> None:
        src = make_script(
            """
            walls material wall thickness 1
            windows along east west every 6 width 3 height 4 material glass tiers 2 tier_spacing 4
            roof flat material roof
            """
        )
        self.assertIn("DSL012", err_codes(src))

    def test_duplicate_and_missing_commands(self) -> None:
        duplicate = make_script(
            """
            walls material wall thickness 1
            walls material wall thickness 1
            roof flat material roof
            """
        )
        self.assertIn("DSL011", err_codes(duplicate))
        missing = make_script("walls material wall thickness 1")
        self.assertIn("DSL010", err_codes(missing))

    def test_unknown_hall_command(self) -> None:
        src = make_script("walls material wall thickness 1\nroof flat material roof\nfountains count 3")
        self.assertIn("DSL002", err_codes(src))


class TowerGeometryTests(unittest.TestCase):
    TOWER_COMMANDS = """
        walls material wall thickness 1 plinth trim plinth_height 2
        windows along north east west every 5 width 2 height 4 material glass tiers 3 tier_spacing 6
        door south center width 3 height 6 material trim
        roof dome material roof height 6 finial accent
    """

    def test_dome_tower_windows_tiers_and_door(self) -> None:
        result = compile_script(make_script(self.TOWER_COMMANDS, kind="tower", size=(14, 20, 14), at=(4, 0, 4)))
        bp = result.blueprint
        mod = result.report["modules"][0]
        self.assertEqual(mod["kind"], "tower")
        self.assertEqual(mod["roof"], "dome")
        self.assertEqual(mod["top_y"], 26)
        # Square dome base is full width; intermediate layers shrink; finial is at the top.
        self.assertEqual(bp.get(4, 21, 4), packed("planks_oak"))
        self.assertEqual(bp.get(4, 22, 4), 0)
        self.assertEqual(bp.get(11, 22, 11), packed("planks_oak"))
        self.assertEqual(bp.get(11, 26, 11), packed("gold_block"))
        self.assertEqual(bp.get(11, 25, 11), packed("planks_oak"))
        # Three tiers of glass on three sides, with stone/sandstone between tiers.
        glass, wall = packed("glass"), packed("sandstone")
        for yy in (3, 9, 15):
            for dy in range(4):
                self.assertEqual(bp.get(17, yy + dy, 7), glass)
                self.assertEqual(bp.get(4, yy + dy, 7), glass)
                self.assertEqual(bp.get(7, yy + dy, 4), glass)
        for yy in (7, 8, 13, 14, 19):
            self.assertEqual(bp.get(17, yy, 7), wall)
        # South door opening + frame.
        for xx in range(9, 12):
            for yy in range(1, 7):
                self.assertEqual(bp.get(xx, yy, 17), 0)
        self.assertEqual(bp.get(8, 1, 17), packed("stone_bricks"))
        self.assertEqual(bp.get(8, 7, 17), packed("stone_bricks"))
        self.assertGreater(int(np.count_nonzero(bp.blocks == glass)), 0)

    def test_flat_tower_and_default_floor(self) -> None:
        src = make_script(
            """
            walls material wall thickness 1
            roof flat material roof
            """,
            kind="tower",
            size=(10, 10, 10),
            at=(2, 0, 2),
        )
        result = compile_script(src)
        self.assertEqual(result.report["modules"][0]["roof"], "flat")
        self.assertEqual(result.report["modules"][0]["top_y"], 11)
        self.assertEqual(result.blueprint.get(5, 11, 5), packed("planks_oak"))
        self.assertEqual(result.blueprint.get(2, 0, 2), packed("planks_oak"))

    def test_tower_rejects_non_square_and_gable_and_decor(self) -> None:
        non_square = make_script("walls material wall thickness 1\nroof flat material roof", kind="tower", size=(12, 12, 14))
        self.assertIn("DSL012", err_codes(non_square))
        gable = make_script("walls material wall thickness 1\nroof gable material roof height 4", kind="tower", size=(12, 12, 12))
        self.assertIn("DSL002", err_codes(gable))
        decor = make_script(
            "walls material wall thickness 1\nroof flat material roof\nchandeliers count 2 material lamp",
            kind="tower",
            size=(12, 12, 12),
        )
        self.assertIn("DSL002", err_codes(decor))

    def test_hall_rejects_dome(self) -> None:
        src = make_script("walls material wall thickness 1\nroof dome material roof height 5")
        self.assertIn("DSL002", err_codes(src))


class SiteAndModuleTests(unittest.TestCase):
    def test_ground_path_width_and_material(self) -> None:
        site_body = (
            "    ground = ground\n"
            "    path from (35, 0, 38) to (35, 0, 30) width 5 material path\n"
        )
        src = make_script(
            "walls material wall thickness 1\nroof flat material roof",
            size=(12, 6, 12),
            at=(2, 0, 2),
            site_body=site_body,
        )
        result = compile_script(src)
        bp = result.blueprint
        stone, grass = packed("stone"), packed("grass")
        self.assertEqual(bp.get(35, 0, 30), stone)
        self.assertEqual(bp.get(33, 0, 35), stone)
        self.assertEqual(bp.get(37, 0, 35), stone)
        self.assertEqual(bp.get(32, 0, 35), grass)
        self.assertEqual(bp.get(38, 0, 35), grass)
        self.assertEqual(bp.get(35, 0, 29), grass)
        self.assertEqual(result.report["site"]["paths"][0]["material"], "path")

    def test_path_out_of_site_is_dsl030(self) -> None:
        site_body = (
            "    ground = ground\n"
            "    path from (1, 0, 38) to (1, 0, 30) width 5 material path\n"
        )
        src = make_script("walls material wall thickness 1\nroof flat material roof", size=(12, 6, 12), at=(2, 0, 2), site_body=site_body)
        self.assertIn("DSL030", err_codes(src))

    def test_module_outside_site_and_overlap(self) -> None:
        outside = make_script("walls material wall thickness 1\nroof flat material roof", size=(12, 6, 12), at=(30, 0, 30))
        self.assertIn("DSL030", err_codes(outside))
        second = """
            module hall other at (8, 0, 8) size (12, 6, 12) {
                walls material wall thickness 1
                roof flat material roof
            }
        """
        overlap = make_script("walls material wall thickness 1\nroof flat material roof", size=(12, 6, 12), at=(2, 0, 2), extra_modules=second)
        self.assertIn("DSL040", err_codes(overlap))

    def test_non_air_budget(self) -> None:
        src = make_script("walls material wall thickness 1\nroof flat material roof")
        self.assertIn("DSL060", err_codes(src, DSLBudgets(max_non_air=100)))

    def test_report_is_deterministic_and_json_serialisable(self) -> None:
        src = make_script(
            """
            walls material wall thickness 1
            roof flat material roof
            chandeliers count 2 material lamp
            """
        )
        one = compile_script(src)
        two = compile_script(src)
        self.assertEqual(one.report, two.report)
        self.assertTrue(np.array_equal(one.blueprint.blocks, two.blueprint.blocks))
        dumped = json.dumps(one.report, ensure_ascii=False)
        self.assertEqual(json.loads(dumped), one.report)
        self.assertEqual(sum(m["count"] for m in one.report["materials"]), one.report["blueprint"]["non_air"])


class OrnamentTests(unittest.TestCase):
    """The opt-in ornament primitives keep old scripts valid while adding real relief."""

    def test_cornice_bands_quoins_and_roof_cap(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 1 plinth trim plinth_height 2 cornice accent cornice_height 2 quoins trim
                roof flat material roof
                """,
                size=(12, 8, 12),
                at=(6, 0, 6),
            )
        )
        bp = result.blueprint
        wall, trim, accent = packed("sandstone"), packed("stone_bricks"), packed("gold_block")
        # Two upper wall courses are recoloured, and only the top one projects as a ring.
        self.assertEqual(bp.get(8, 7, 6), accent)
        self.assertEqual(bp.get(8, 8, 6), accent)
        self.assertEqual(bp.get(5, 7, 6), 0)
        self.assertEqual(bp.get(5, 8, 6), accent)
        self.assertEqual(bp.get(6, 8, 5), accent)
        self.assertEqual(bp.get(6, 8, 6), trim)  # corner quoin wins on the wall cell
        # Alternating corner arms: long on odd wall courses, corner-only on even.
        self.assertEqual(bp.get(7, 3, 6), trim)
        self.assertEqual(bp.get(6, 3, 7), trim)
        self.assertEqual(bp.get(7, 4, 6), wall)
        self.assertEqual(bp.get(6, 4, 6), trim)

    def test_arched_trimmed_window_has_mullions_sill_hood_and_relief(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 1
                windows along east every 8 width 3 height 5 material glass trim trim mullions arch
                roof flat material roof
                """,
                size=(24, 12, 24),
                at=(8, 0, 8),
                site=(48, 48),
            )
        )
        bp = result.blueprint
        glass, trim = packed("glass"), packed("stone_bricks")
        # First east window: outer face x=31, projecting trim x=32; local z cols 2..4.
        self.assertEqual(bp.get(31, 4, 10), glass)
        self.assertEqual(bp.get(31, 4, 11), trim)
        self.assertEqual(bp.get(32, 4, 11), trim)
        self.assertEqual(bp.get(31, 4, 12), glass)
        self.assertEqual(bp.get(31, 4, 9), trim)
        self.assertEqual(bp.get(32, 4, 9), trim)
        # Sill below, arch narrowing at the top row, and a hood above it.
        self.assertEqual(bp.get(32, 3, 10), trim)
        self.assertEqual(bp.get(31, 8, 11), glass)
        self.assertEqual(bp.get(31, 8, 10), trim)
        self.assertEqual(bp.get(31, 8, 12), trim)
        self.assertEqual(bp.get(32, 9, 10), trim)
        self.assertEqual(bp.get(32, 9, 11), trim)
        self.assertTrue(result.report["modules"][0]["ornaments"]["window_arches"])

    def test_arched_portal_carves_pointed_opening_with_protruding_stone_frame(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 1
                door south center width 7 height 9 material trim arch
                roof flat material roof
                """,
                size=(24, 12, 24),
                at=(8, 0, 8),
                site=(48, 48),
            )
        )
        bp = result.blueprint
        trim = packed("stone_bricks")
        # South outer face z=31, projecting trim z=32, interior face z=30.
        self.assertEqual(bp.get(16, 1, 31), 0)
        self.assertEqual(bp.get(16, 1, 30), 0)
        self.assertEqual(bp.get(15, 1, 31), trim)
        self.assertEqual(bp.get(15, 1, 32), trim)
        self.assertEqual(bp.get(17, 7, 31), 0)
        self.assertEqual(bp.get(16, 7, 31), trim)
        self.assertEqual(bp.get(16, 7, 32), trim)
        self.assertEqual(bp.get(19, 9, 31), 0)
        self.assertEqual(bp.get(18, 9, 31), trim)
        self.assertEqual(bp.get(18, 9, 32), trim)
        self.assertEqual(bp.get(18, 10, 32), trim)
        self.assertEqual(bp.get(20, 10, 32), trim)
        self.assertTrue(result.report["modules"][0]["ornaments"]["door_arch"])

    def test_buttresses_are_counted_capped_and_do_not_leak_to_other_sides(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 1
                roof flat material roof
                buttresses along north west every 6 offset 4 material trim width 2 height 7 cap accent
                """,
                size=(20, 10, 20),
                at=(10, 0, 10),
                site=(60, 60),
            )
        )
        bp = result.blueprint
        trim, accent = packed("stone_bricks"), packed("gold_block")
        self.assertEqual(result.report["modules"][0]["ornaments"]["buttresses"], 6)
        # North wall pillars stand at z=9 on local x cols 4,10,16; width 2.
        self.assertEqual(bp.get(14, 1, 9), trim)
        self.assertEqual(bp.get(15, 1, 9), trim)
        self.assertEqual(bp.get(14, 7, 9), accent)
        self.assertEqual(bp.get(16, 1, 9), 0)
        # West wall pillars stand at x=9 on local z cols 4,10,16.
        self.assertEqual(bp.get(9, 1, 14), trim)
        self.assertEqual(bp.get(9, 7, 15), accent)
        self.assertEqual(bp.get(30, 1, 14), 0)
        self.assertEqual(bp.get(14, 1, 30), 0)

    def test_ornament_syntax_and_placement_errors_are_explicit(self) -> None:
        cases = {
            "mullions without trim": (
                "walls material wall thickness 1\nwindows along east every 6 width 3 height 4 material glass mullions\nroof flat material roof",
                "DSL001",
            ),
            "even arch window": (
                "walls material wall thickness 1\nwindows along east every 6 width 4 height 6 material glass arch\nroof flat material roof",
                "DSL012",
            ),
            "trimmed windows too close": (
                "walls material wall thickness 1\nwindows along east every 4 width 3 height 4 material glass trim trim\nroof flat material roof",
                "DSL050",
            ),
            "even arch door": (
                "walls material wall thickness 1\ndoor south center width 4 height 8 material trim arch\nroof flat material roof",
                "DSL012",
            ),
            "cornice too tall": (
                "walls material wall thickness 1 cornice trim cornice_height 5\nroof flat material roof",
                "DSL012",
            ),
            "buttress taller than wall": (
                "walls material wall thickness 1\nroof flat material roof\nbuttresses along north every 5 offset 1 material trim width 1 height 11",
                "DSL050",
            ),
            "buttress never fits": (
                "walls material wall thickness 1\nroof flat material roof\nbuttresses along north every 16 offset 22 material trim width 3 height 6",
                "DSL050",
            ),
        }
        for label, (commands, code) in cases.items():
            with self.subTest(label=label):
                src = make_script(commands, size=(24, 10, 24), at=(8, 0, 8), site=(48, 48))
                self.assertIn(code, err_codes(src))

    def test_cornice_or_buttress_outside_site_is_dsl030(self) -> None:
        plain = "walls material wall thickness 1\nroof flat material roof"
        self.assertEqual(compile_script(make_script(plain, size=(24, 10, 24), at=(0, 0, 0), site=(24, 24))).report["modules"][0]["ornaments"]["cornice_height"], 0)
        for commands in (
            plain.replace("thickness 1", "thickness 1 cornice trim"),
            plain + "\nbuttresses along west every 6 offset 2 material trim width 1 height 6",
        ):
            with self.subTest(commands=commands):
                self.assertIn("DSL030", err_codes(make_script(commands, size=(24, 10, 24), at=(0, 0, 0), site=(24, 24))))

    def test_gable_eaves_recolour_wall_triangle_and_rose_window(self) -> None:
        rose_palette = BASE_PALETTE.replace("    glass = glass\n", "    glass = glass\n    rose = glass_red\n")
        result = compile_script(
            make_script(
                """
                walls material wall thickness 1
                roof gable material roof height 12 ridge accent axis z eaves 1 rose rose
                """,
                size=(24, 10, 24),
                at=(8, 0, 8),
                site=(48, 48),
                palette_text=rose_palette,
            )
        )
        bp = result.blueprint
        wall, roof, accent = packed("sandstone"), packed("planks_oak"), packed("gold_block")
        red = packed("glass_red")
        # Base layer protrudes one cell for eaves; the wall triangle starts one cell inside.
        self.assertEqual(bp.get(7, 11, 8), roof)
        self.assertEqual(bp.get(8, 11, 8), wall)
        self.assertEqual(bp.get(32, 11, 8), roof)
        self.assertEqual(bp.get(9, 12, 8), wall)
        self.assertEqual(bp.get(8, 12, 8), roof)
        # The accent ridge caps the gable; the gable ends behind it remain wall-coloured.
        self.assertEqual(bp.get(18, 22, 8), accent)
        self.assertEqual(bp.get(19, 21, 8), wall)
        # Rose window at cx=20, centre layer k=5 -> y=15.  The rosette is a
        # solid ruby disc with one dark centre boss and a roof-coloured rim;
        # the old ridge-coloured cross is gone, so it reads as a round emblem.
        for zz in (8, 31):
            self.assertEqual(bp.get(20, 15, zz), roof)  # single centre boss
            self.assertEqual(bp.get(20, 16, zz), red)   # vertical spoke is now glass
            self.assertEqual(bp.get(21, 15, zz), red)
            self.assertEqual(bp.get(22, 15, zz), red)
            self.assertEqual(bp.get(23, 15, zz), red)   # red disc reaches dx=3
            self.assertEqual(bp.get(24, 15, zz), roof)  # dark rim at dx=4
            self.assertEqual(bp.get(21, 16, zz), red)
            self.assertEqual(bp.get(22, 16, zz), red)
            self.assertEqual(bp.get(22, 17, zz), red)   # inside radius-3 disc
            self.assertEqual(bp.get(23, 16, zz), roof)  # dark rim outside radius-3
            self.assertEqual(bp.get(23, 18, zz), wall)
        self.assertTrue(result.report["modules"][0]["ornaments"]["rose"])
        self.assertEqual(result.report["modules"][0]["ornaments"]["roof_eaves"], 1)
        # A rose needs enough triangular wall to fit its radius-4 disc.
        too_small = make_script(
            "walls material wall thickness 1\nroof gable material roof height 9 ridge accent axis z rose rose",
            size=(24, 10, 24), at=(8, 0, 8), site=(48, 48), palette_text=rose_palette,
        )
        self.assertIn("DSL050", err_codes(too_small))

    def test_dome_eaves_and_gold_ribs_and_finial(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 1
                roof dome material roof height 8 finial accent ribs accent eaves 1
                """,
                size=(12, 16, 12),
                at=(8, 0, 8),
                site=(48, 48),
                kind="tower",
            )
        )
        bp = result.blueprint
        roof, accent = packed("planks_oak"), packed("gold_block")
        # First dome layer is a full overhanging square brim at y=17.
        self.assertEqual(bp.get(7, 17, 7), roof)
        self.assertEqual(bp.get(20, 17, 20), roof)
        # Higher rings carry the gold cross ribs through the dome centre.
        self.assertEqual(bp.get(14, 18, 14), accent)
        self.assertEqual(bp.get(14, 18, 10), accent)
        self.assertEqual(bp.get(10, 18, 10), roof)
        self.assertEqual(bp.get(14, 24, 14), accent)
        self.assertEqual(result.report["modules"][0]["top_y"], 24)
        orn = result.report["modules"][0]["ornaments"]
        self.assertTrue(orn["ribs"])
        self.assertEqual(orn["roof_eaves"], 1)


class RoofAndWallEnrichmentTests(unittest.TestCase):
    """New opt-in silhouette layers: dormers, bargeboards and a stringcourse."""

    def test_gable_dormers_build_on_both_slopes_for_both_axes(self) -> None:
        wall, roof, accent, glass = (
            packed("sandstone"),
            packed("planks_oak"),
            packed("gold_block"),
            packed("glass"),
        )
        for axis in ("z", "x"):
            with self.subTest(axis=axis):
                result = compile_script(
                    make_script(
                        f"""
                        walls material wall thickness 1
                        roof gable material roof height 12 ridge accent axis {axis} eaves 1 dormers 2 material roof glass glass
                        """,
                        size=(24, 10, 24),
                        at=(8, 0, 8),
                        site=(48, 48),
                    )
                )
                bp = result.blueprint

                def at(across: int, yy: int, along: int) -> int:
                    # ``across`` is x for axis z and z for axis x; ``along`` is the other horizontal axis.
                    return bp.get(across, yy, along) if axis == "z" else bp.get(along, yy, across)

                # H=12 -> dormer base roof layer k0=4, y=14. Two centres per slope: u=15 and u=24.
                for center in (15, 24):
                    for across in (9, 30):
                        # Sandstone front bay, recessed blue glazing, oak gable and matching apex.
                        self.assertEqual(at(across, 14, center - 2), wall)
                        self.assertEqual(at(across, 15, center - 1), glass)
                        self.assertEqual(at(across, 15, center), glass)
                        self.assertEqual(at(across, 15, center + 1), glass)
                        self.assertEqual(at(across, 15, center - 2), wall)
                        self.assertEqual(at(across, 17, center - 3), roof)  # overhanging mini-eaves
                        self.assertEqual(at(across, 17, center), roof)
                        self.assertEqual(at(across, 18, center - 2), roof)
                        self.assertEqual(at(across, 19, center - 1), roof)
                        self.assertEqual(at(across, 20, center), roof)
                        # The prism runs seven cells into the roof and meets the main slope.
                        self.assertEqual(at(across, 20, center), roof)
                # High slope front is v=30 with rear v=24; low slope front is v=9 with rear v=15.
                self.assertEqual(at(30, 20, 15), roof)
                self.assertEqual(at(24, 20, 15), roof)
                self.assertEqual(at(23, 20, 15), roof)  # main roof just inside the attachment
                self.assertEqual(at(9, 20, 15), roof)
                self.assertEqual(at(15, 20, 15), roof)
                self.assertEqual(at(16, 20, 15), roof)
                orn = result.report["modules"][0]["ornaments"]
                self.assertEqual(orn["dormers"], 4)
                self.assertEqual(result.report["modules"][0]["top_y"], 22)
                spec_roof = result.report["modules"][0]["specs"]["roof"]
                self.assertEqual(spec_roof["dormers"], 2)
                self.assertEqual(spec_roof["dormer_role"], "roof")
                self.assertEqual(spec_roof["dormer_glass_role"], "glass")

    def test_bargeboard_recolours_only_gable_slope_rims(self) -> None:
        for axis in ("z", "x"):
            with self.subTest(axis=axis):
                result = compile_script(
                    make_script(
                        f"""
                        walls material wall thickness 1
                        roof gable material roof height 12 ridge accent axis {axis} eaves 1 bargeboard accent
                        """,
                        size=(24, 10, 24),
                        at=(8, 0, 8),
                        site=(48, 48),
                    )
                )
                bp = result.blueprint
                accent, roof = packed("gold_block"), packed("planks_oak")
                if axis == "z":
                    # Layer k=1: rim x=7/32; layer k=2: rim x=8/31, on both gable faces z=8/31.
                    self.assertEqual(bp.get(7, 11, 8), accent)
                    self.assertEqual(bp.get(32, 11, 31), accent)
                    self.assertEqual(bp.get(8, 12, 8), accent)
                    self.assertEqual(bp.get(31, 12, 31), accent)
                    self.assertEqual(bp.get(7, 11, 9), roof)  # side roof stays oak
                else:
                    self.assertEqual(bp.get(8, 11, 7), accent)
                    self.assertEqual(bp.get(31, 11, 32), accent)
                    self.assertEqual(bp.get(8, 12, 8), accent)
                    self.assertEqual(bp.get(31, 12, 31), accent)
                    self.assertEqual(bp.get(9, 11, 7), roof)
                self.assertTrue(result.report["modules"][0]["ornaments"]["bargeboard"])
                self.assertEqual(result.report["modules"][0]["specs"]["roof"]["bargeboard_role"], "accent")

    def test_stringcourse_band_recolours_outer_course_and_projects(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 2 plinth trim plinth_height 2 cornice trim cornice_height 2 quoins trim
                roof flat material roof
                stringcourse accent at 5
                """,
                size=(24, 10, 24),
                at=(8, 0, 8),
                site=(48, 48),
            )
        )
        bp = result.blueprint
        wall, accent = packed("sandstone"), packed("gold_block")
        # Wall course 5 is y=5. Outer voxels are gold; the second thickness layer stays sandstone.
        self.assertEqual(bp.get(8, 5, 15), accent)
        self.assertEqual(bp.get(9, 5, 15), wall)
        self.assertEqual(bp.get(31, 5, 15), accent)
        self.assertEqual(bp.get(15, 5, 8), accent)
        self.assertEqual(bp.get(15, 5, 31), accent)
        # One-block belt on every side, including outside the module footprint.
        self.assertEqual(bp.get(7, 5, 15), accent)
        self.assertEqual(bp.get(32, 5, 15), accent)
        self.assertEqual(bp.get(15, 5, 7), accent)
        self.assertEqual(bp.get(15, 5, 32), accent)
        # Courses directly above/below are untouched.
        self.assertEqual(bp.get(8, 4, 15), wall)
        self.assertEqual(bp.get(8, 6, 15), wall)
        orn = result.report["modules"][0]["ornaments"]
        self.assertTrue(orn["stringcourse"])
        self.assertEqual(orn["stringcourse_level"], 5)
        walls = result.report["modules"][0]["specs"]["walls"]
        self.assertEqual(walls["stringcourse_role"], "accent")
        self.assertEqual(walls["stringcourse_level"], 5)

    def test_roof_and_wall_enrichment_validation_is_explicit(self) -> None:
        cases = {
            "dormers need a tall gable": (
                "walls material wall thickness 1\nroof gable material roof height 7 dormers 1 material roof glass glass",
                (24, 10, 24),
                (8, 0, 8),
                (48, 48),
                "DSL050",
            ),
            "dormers cannot overlap": (
                "walls material wall thickness 1\nroof gable material roof height 10 axis z dormers 3 material roof glass glass",
                (12, 10, 14),
                (8, 0, 8),
                (48, 48),
                "DSL050",
            ),
            "stringcourse inside plinth": (
                "walls material wall thickness 1 plinth trim plinth_height 3\nroof flat material roof\nstringcourse accent at 3",
                (24, 10, 24),
                (8, 0, 8),
                (48, 48),
                "DSL012",
            ),
            "stringcourse inside cornice": (
                "walls material wall thickness 1 cornice trim cornice_height 2\nroof flat material roof\nstringcourse accent at 9",
                (24, 10, 24),
                (8, 0, 8),
                (48, 48),
                "DSL012",
            ),
            "stringcourse above wall": (
                "walls material wall thickness 1\nroof flat material roof\nstringcourse accent at 11",
                (24, 10, 24),
                (8, 0, 8),
                (48, 48),
                "DSL050",
            ),
            "stringcourse cannot project outside site": (
                "walls material wall thickness 1\nroof flat material roof\nstringcourse accent at 5",
                (24, 10, 24),
                (0, 0, 0),
                (24, 24),
                "DSL030",
            ),
        }
        for label, (commands, size, at, site, code) in cases.items():
            with self.subTest(label=label):
                self.assertIn(code, err_codes(make_script(commands, size=size, at=at, site=site)))


class OculusAndCrownTests(unittest.TestCase):
    """Round oculi on either module kind, plus a focal crown dormer."""

    def test_hall_oculi_are_round_glass_with_a_projected_trim_ring(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 2
                oculi along north every 8 size 5 at 5 material glass trim trim
                roof flat material roof
                """,
                size=(24, 12, 24),
                at=(8, 0, 8),
                site=(48, 48),
            )
        )
        bp = result.blueprint
        wall, trim, glass = packed("sandstone"), packed("stone_bricks"), packed("glass")
        # Size 5 has a radius-2 glass disk and a radius-3 trim ring. On a
        # 24-wide north wall two centres sit at local columns 7 and 15.
        for xx in (15, 23):
            self.assertEqual(bp.get(xx, 5, 8), glass)
            self.assertEqual(bp.get(xx, 5, 9), glass)  # full two-voxel wall depth
            self.assertEqual(bp.get(xx, 5, 10), 0)
            self.assertEqual(bp.get(xx, 3, 8), glass)  # top of the radius-2 disk
            self.assertEqual(bp.get(xx, 2, 8), trim)  # top of the radius-3 ring
            self.assertEqual(bp.get(xx, 2, 7), trim)  # one-voxel relief
            self.assertEqual(bp.get(xx, 7, 8), glass)  # bottom of the disk
            self.assertEqual(bp.get(xx, 8, 8), trim)  # bottom of the ring
            self.assertEqual(bp.get(xx, 8, 9), wall)  # inner course is not painted
        # Rim at the leftmost glass edge and its outward relief.
        self.assertEqual(bp.get(12, 5, 8), trim)
        self.assertEqual(bp.get(12, 5, 7), trim)
        self.assertEqual(bp.get(12, 5, 9), wall)
        # Diagonal (dx=2, dy=2) is outside the glass disk but inside the ring.
        self.assertEqual(bp.get(17, 7, 8), trim)
        self.assertEqual(bp.get(17, 7, 7), trim)
        # The corner outside the round surround keeps its wall intact.
        self.assertEqual(bp.get(11, 3, 8), wall)
        self.assertEqual(bp.get(11, 3, 7), 0)
        orn = result.report["modules"][0]["ornaments"]
        self.assertEqual(orn["oculi"], 2)
        self.assertEqual(
            result.report["modules"][0]["specs"]["oculi"],
            {
                "sides": ["north"],
                "spacing": 8,
                "size": 5,
                "at": 5,
                "role": "glass",
                "trim_role": "trim",
                "count": 2,
            },
        )

    def test_tower_accepts_small_oculi_and_reports_them(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 1
                oculi along east every 8 size 3 at 6 material glass trim trim
                roof dome material roof height 4
                """,
                kind="tower",
                size=(20, 12, 20),
                at=(8, 0, 8),
                site=(48, 48),
            )
        )
        bp = result.blueprint
        wall, trim, glass = packed("sandstone"), packed("stone_bricks"), packed("glass")
        # Two centres on the 20-long east wall: world z=13 and z=21, x=27.
        self.assertEqual(bp.get(27, 6, 13), glass)
        self.assertEqual(bp.get(27, 6, 12), glass)
        self.assertEqual(bp.get(27, 5, 13), glass)
        self.assertEqual(bp.get(27, 6, 11), trim)  # radius-2 ring
        self.assertEqual(bp.get(28, 6, 11), trim)  # relief outside the tower
        self.assertEqual(bp.get(27, 6, 10), wall)
        self.assertEqual(bp.get(28, 6, 10), 0)
        self.assertEqual(bp.get(27, 6, 21), glass)
        self.assertEqual(bp.get(28, 6, 19), trim)
        orn = result.report["modules"][0]["ornaments"]
        self.assertEqual(orn["oculi"], 2)
        specs = result.report["modules"][0]["specs"]["oculi"]
        self.assertEqual((specs["size"], specs["count"], specs["trim_role"]), (3, 2, "trim"))

    def test_crown_dormers_enlarge_only_the_middle_bay_on_both_slopes(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 1
                roof gable material roof height 16 ridge accent axis z eaves 1 dormers 3 material roof glass glass crown
                """,
                size=(32, 10, 32),
                at=(8, 0, 8),
                site=(56, 56),
            )
        )
        bp = result.blueprint
        wall, roof, accent, glass = (
            packed("sandstone"),
            packed("planks_oak"),
            packed("gold_block"),
            packed("glass"),
        )
        # High slope front is x=37, low slope front is x=10. Along z the row
        # centres are 15, 24, 32; the middle one is promoted to the crown bay.
        for across in (10, 37):
            with self.subTest(across=across):
                # Crown: seven-wide wall base, five-wide three-high glazing,
                # nine-wide overhanging roof, then a taller roof-coloured gable.
                self.assertEqual(bp.get(across, 15, 21), wall)
                self.assertEqual(bp.get(across, 15, 27), wall)
                self.assertEqual(bp.get(across, 16, 24), glass)
                self.assertEqual(bp.get(across, 18, 22), glass)
                self.assertEqual(bp.get(across, 18, 21), wall)
                self.assertEqual(bp.get(across, 19, 20), roof)
                self.assertEqual(bp.get(across, 19, 28), roof)
                self.assertEqual(bp.get(across, 20, 21), roof)
                self.assertEqual(bp.get(across, 22, 23), roof)
                self.assertEqual(bp.get(across, 23, 24), accent)
                # Regular side bays keep the original three-wide glazing and
                # seven-layer gable; their oak apex is two layers lower and
                # uses the roof colour, leaving gold for the crown bay only.
                for center in (15, 32):
                    self.assertEqual(bp.get(across, 15, center - 2), wall)
                    self.assertEqual(bp.get(across, 16, center), glass)
                    self.assertEqual(bp.get(across, 16, center - 2), wall)
                    self.assertEqual(bp.get(across, 18, center - 3), roof)
                    self.assertEqual(bp.get(across, 18, center + 3), roof)
                    self.assertEqual(bp.get(across, 21, center), roof)
                self.assertEqual(bp.get(across, 22, 15), 0)
        mod = result.report["modules"][0]
        self.assertEqual(mod["top_y"], 26)
        self.assertEqual(mod["ornaments"]["dormers"], 6)
        self.assertTrue(mod["ornaments"]["dormer_crown"])
        self.assertEqual(mod["specs"]["roof"]["dormers"], 3)
        self.assertTrue(mod["specs"]["roof"]["dormer_crown"])

    def test_oculus_and_crown_validation_is_explicit(self) -> None:
        hall = "walls material wall thickness 1\n"
        cases = {
            "oculus size is only 3 or 5": (
                hall + "oculi along north every 8 size 4 at 5 material glass trim trim\nroof flat material roof",
                (24, 10, 24),
                (8, 0, 8),
                (48, 48),
                "DSL012",
            ),
            "oculus surrounds need a gap": (
                hall + "oculi along north every 7 size 5 at 5 material glass trim trim\nroof flat material roof",
                (24, 10, 24),
                (8, 0, 8),
                (48, 48),
                "DSL050",
            ),
            "oculus shares a facade with windows": (
                hall
                + "windows along north every 8 width 3 height 4 material glass\n"
                + "oculi along north every 8 size 5 at 6 material glass trim trim\nroof flat material roof",
                (24, 12, 24),
                (8, 0, 8),
                (48, 48),
                "DSL012",
            ),
            "oculus intersects stringcourse": (
                hall
                + "oculi along north every 8 size 5 at 5 material glass trim trim\n"
                + "stringcourse accent at 6\nroof flat material roof",
                (24, 10, 24),
                (8, 0, 8),
                (48, 48),
                "DSL012",
            ),
            "oculus sits inside plinth": (
                "walls material wall thickness 1 plinth trim plinth_height 2\n"
                + "oculi along north every 8 size 5 at 4 material glass trim trim\nroof flat material roof",
                (24, 10, 24),
                (8, 0, 8),
                (48, 48),
                "DSL050",
            ),
            "oculus collides with door lintel": (
                hall
                + "door south center width 3 height 5 material trim\n"
                + "oculi along south every 8 size 5 at 7 material glass trim trim\nroof flat material roof",
                (24, 12, 24),
                (8, 0, 8),
                (48, 48),
                "DSL012",
            ),
            "oculus facade too short": (
                hall + "oculi along north every 8 size 5 at 5 material glass trim trim\nroof flat material roof",
                (10, 10, 24),
                (8, 0, 8),
                (48, 48),
                "DSL050",
            ),
            "crown requires exactly three dormers": (
                hall + "roof gable material roof height 12 dormers 2 material roof glass glass crown",
                (24, 10, 24),
                (8, 0, 8),
                (48, 48),
                "DSL012",
            ),
            "crown needs a taller gable": (
                hall + "roof gable material roof height 9 dormers 3 material roof glass glass crown",
                (32, 10, 32),
                (8, 0, 8),
                (56, 56),
                "DSL050",
            ),
            "crown bays need extra spacing": (
                hall + "roof gable material roof height 12 dormers 3 material roof glass glass crown",
                (24, 10, 24),
                (8, 0, 8),
                (48, 48),
                "DSL050",
            ),
        }
        for label, (commands, size, at, site, code) in cases.items():
            with self.subTest(label=label):
                self.assertIn(code, err_codes(make_script(commands, size=size, at=at, site=site)))


class WallReliefTests(unittest.TestCase):
    """Repeatable wall relief: belt courses, engaged pilasters and gablets."""

    def test_multiple_stringcourses_keep_order_colours_and_report_levels(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 2 plinth trim plinth_height 2 cornice trim cornice_height 2 quoins trim
                roof flat material roof
                stringcourse accent at 8
                stringcourse trim at 4
                """,
                size=(24, 12, 24),
                at=(8, 0, 8),
                site=(48, 48),
            )
        )
        bp = result.blueprint
        wall, trim, accent = packed("sandstone"), packed("stone_bricks"), packed("gold_block")
        # Each belt recolours only the outer voxel of its course and projects one block.
        for level, colour in ((4, trim), (8, accent)):
            with self.subTest(level=level):
                self.assertEqual(bp.get(8, level, 15), colour)
                self.assertEqual(bp.get(9, level, 15), wall)
                self.assertEqual(bp.get(7, level, 15), colour)
                self.assertEqual(bp.get(32, level, 15), colour)
                self.assertEqual(bp.get(15, level, 7), colour)
                self.assertEqual(bp.get(15, level, 32), colour)
        self.assertEqual(bp.get(8, 5, 15), wall)
        self.assertEqual(bp.get(8, 9, 15), wall)
        mod = result.report["modules"][0]
        orn = mod["ornaments"]
        self.assertTrue(orn["stringcourse"])
        self.assertEqual(orn["stringcourse_level"], 8)  # declaration order is preserved
        self.assertEqual(orn["stringcourses"], 2)
        self.assertEqual(orn["stringcourse_levels"], [8, 4])
        walls = mod["specs"]["walls"]
        self.assertEqual(walls["stringcourse_role"], "accent")
        self.assertEqual(walls["stringcourse_level"], 8)
        self.assertEqual(
            walls["stringcourses"],
            [{"role": "accent", "level": 8}, {"role": "trim", "level": 4}],
        )

    def test_pilasters_project_one_voxel_with_distinct_base_cap_and_pillar_count(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 1
                roof flat material roof
                pilasters along north west every 8 offset 4 material trim width 2 height 7 base accent cap roof
                """,
                size=(24, 10, 24),
                at=(8, 0, 8),
                site=(48, 48),
            )
        )
        bp = result.blueprint
        trim, accent, roof = packed("stone_bricks"), packed("gold_block"), packed("planks_oak")
        # North pillars start at local x cols 4, 12, 20 and are two blocks wide.
        for col in (4, 12, 20):
            with self.subTest(side="north", col=col):
                for dx in (0, 1):
                    self.assertEqual(bp.get(8 + col + dx, 1, 7), accent)  # projecting base
                    self.assertEqual(bp.get(8 + col + dx, 1, 8), accent)  # outer wall face
                    self.assertEqual(bp.get(8 + col + dx, 4, 7), trim)
                    self.assertEqual(bp.get(8 + col + dx, 4, 8), trim)
                    self.assertEqual(bp.get(8 + col + dx, 7, 7), roof)  # projecting cap
                    self.assertEqual(bp.get(8 + col + dx, 7, 8), roof)
        # West pillars start at local z cols 4, 12, 20; only the outer face and projection change.
        self.assertEqual(bp.get(7, 1, 12), accent)
        self.assertEqual(bp.get(8, 1, 12), accent)
        self.assertEqual(bp.get(7, 4, 13), trim)
        self.assertEqual(bp.get(8, 4, 13), trim)
        self.assertEqual(bp.get(9, 4, 12), 0)
        self.assertEqual(bp.get(7, 7, 13), roof)
        self.assertEqual(bp.get(8, 7, 13), roof)
        self.assertEqual(bp.get(16, 4, 32), 0)  # nothing on south
        self.assertEqual(bp.get(32, 4, 12), 0)  # nothing on east
        mod = result.report["modules"][0]
        self.assertEqual(mod["ornaments"]["pilasters"], 6)  # six two-wide pillars, not twelve columns
        self.assertEqual(
            mod["specs"]["pilasters"],
            [
                {
                    "sides": ["north", "west"],
                    "spacing": 8,
                    "offset": 4,
                    "role": "trim",
                    "width": 2,
                    "height": 7,
                    "base_role": "accent",
                    "cap_role": "roof",
                }
            ],
        )

    def test_tower_supports_multiple_stringcourses_and_all_sided_pilasters(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 1 plinth trim plinth_height 2 cornice trim cornice_height 2
                stringcourse accent at 3
                stringcourse trim at 8
                pilasters along north south east west every 8 offset 2 material trim width 1 height 10 base accent cap roof
                roof dome material roof height 6
                """,
                size=(12, 14, 12),
                at=(8, 0, 8),
                site=(40, 40),
                kind="tower",
            )
        )
        bp = result.blueprint
        wall, trim, accent, roof = (
            packed("sandstone"),
            packed("stone_bricks"),
            packed("gold_block"),
            packed("planks_oak"),
        )
        # North pillar at local x col 2: base y=1, shaft y=5, cap y=10, outer face + projection.
        self.assertEqual(bp.get(10, 1, 7), accent)
        self.assertEqual(bp.get(10, 1, 8), accent)
        self.assertEqual(bp.get(10, 5, 7), trim)
        self.assertEqual(bp.get(10, 5, 8), trim)
        self.assertEqual(bp.get(10, 10, 7), roof)
        self.assertEqual(bp.get(10, 10, 8), roof)
        # Second belt at y=8 uses trim and shows on a north wall column away from the pillars.
        self.assertEqual(bp.get(13, 8, 8), trim)
        self.assertEqual(bp.get(13, 8, 7), trim)
        self.assertEqual(bp.get(13, 7, 8), wall)
        self.assertEqual(bp.get(13, 9, 8), wall)
        # Each side contributes two pillars (cols 2 and 10).
        self.assertEqual(bp.get(7, 5, 10), trim)   # west projection
        self.assertEqual(bp.get(20, 5, 10), trim)  # east projection
        self.assertEqual(bp.get(10, 5, 20), trim)  # south projection
        mod = result.report["modules"][0]
        self.assertEqual(mod["ornaments"]["pilasters"], 8)
        self.assertEqual(mod["ornaments"]["stringcourses"], 2)
        self.assertEqual(mod["ornaments"]["stringcourse_levels"], [3, 8])
        self.assertEqual(mod["specs"]["walls"]["stringcourses"], [{"role": "accent", "level": 3}, {"role": "trim", "level": 8}])
        self.assertEqual(mod["specs"]["pilasters"][0]["sides"], ["north", "south", "east", "west"])
        self.assertEqual(mod["specs"]["pilasters"][0]["cap_role"], "roof")

    def test_window_hood_builds_three_course_gable_on_outer_face_and_projection(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 1
                windows along east every 8 width 3 height 5 material glass trim trim mullions arch hood accent
                roof flat material roof
                """,
                size=(24, 12, 24),
                at=(8, 0, 8),
                site=(48, 48),
            )
        )
        bp = result.blueprint
        wall, accent = packed("sandstone"), packed("gold_block")
        # Three east windows, first centered on local z col 3 -> world z=11. East outer x=31, projection x=32.
        # Glass sits y=4..8; hood rows are y=9 (width 5), y=10 (width 3), y=11 (apex).
        for x in (31, 32):
            for z in range(9, 14):
                self.assertEqual(bp.get(x, 9, z), accent)
            for z in (10, 11, 12):
                self.assertEqual(bp.get(x, 10, z), accent)
            self.assertEqual(bp.get(x, 11, 11), accent)
        self.assertEqual(bp.get(31, 10, 9), wall)  # outer face outside the hood
        self.assertEqual(bp.get(32, 10, 9), 0)  # only relief voxels project; plain wall does not
        self.assertEqual(bp.get(31, 11, 10), wall)
        self.assertEqual(bp.get(31, 11, 12), wall)
        self.assertEqual(bp.get(32, 11, 12), 0)
        # Three copies of the hood are counted and serialized.
        mod = result.report["modules"][0]
        self.assertEqual(mod["ornaments"]["window_hoods"], 3)
        self.assertEqual(mod["specs"]["windows"]["hood_role"], "accent")
        self.assertEqual(mod["specs"]["windows"]["trim_role"], "trim")

    def test_wall_relief_syntax_and_placement_errors_are_explicit(self) -> None:
        hall = "walls material wall thickness 1\nroof flat material roof\n"
        cases = {
            "hood without trim": (
                "walls material wall thickness 1\nwindows along east every 8 width 3 height 5 material glass arch hood accent\nroof flat material roof",
                (24, 12, 24), (8, 0, 8), (48, 48), "hall", "DSL001",
            ),
            "hood needs odd width": (
                "walls material wall thickness 1\nwindows along east every 8 width 4 height 6 material glass trim trim hood accent\nroof flat material roof",
                (24, 12, 24), (8, 0, 8), (48, 48), "hall", "DSL012",
            ),
            "tier spacing leaves no gap for hood": (
                "walls material wall thickness 1\nwindows along east every 8 width 3 height 5 material glass tiers 2 tier_spacing 8 trim trim arch hood accent\nroof flat material roof",
                (24, 18, 24), (8, 0, 8), (48, 48), "hall", "DSL050",
            ),
            "hood apex enters cornice": (
                "walls material wall thickness 1 cornice trim cornice_height 2\nwindows along east every 8 width 3 height 5 material glass trim trim arch hood accent\nroof flat material roof",
                (24, 10, 24), (8, 0, 8), (48, 48), "hall", "DSL050",
            ),
            "duplicate stringcourse level": (
                hall + "stringcourse trim at 5\nstringcourse accent at 5",
                (24, 10, 24), (8, 0, 8), (48, 48), "hall", "DSL012",
            ),
            "pilaster taller than wall": (
                hall + "pilasters along north every 8 offset 2 material trim width 1 height 11",
                (24, 10, 24), (8, 0, 8), (48, 48), "hall", "DSL050",
            ),
            "pilaster never fits": (
                hall + "pilasters along north every 8 offset 23 material trim width 2 height 6",
                (24, 10, 24), (8, 0, 8), (48, 48), "hall", "DSL050",
            ),
            "tower pilaster taller than wall": (
                "walls material wall thickness 1\nroof dome material roof height 6\npilasters along north every 8 offset 2 material trim width 1 height 15",
                (12, 14, 12), (8, 0, 8), (40, 40), "tower", "DSL050",
            ),
        }
        for label, (commands, size, at, site, kind, code) in cases.items():
            with self.subTest(label=label):
                self.assertIn(code, err_codes(make_script(commands, size=size, at=at, site=site, kind=kind)))

    def test_pilasters_and_buttresses_skip_whole_pillars_that_touch_openings(self) -> None:
        base = "walls material wall thickness 1\nroof flat material roof\n"
        cases = {
            "hall pilaster at arched entrance": (
                base + "door south center width 5 height 9 material trim arch\n"
                "pilasters along south every 8 offset 4 material trim width 1 height 8 base trim cap accent",
                (24, 10, 24),
                "hall",
                (2, 1, 0, 0),
            ),
            "hall pilasters all collide with windows and hoods": (
                base + "windows along east every 8 width 3 height 5 material glass trim trim mullions arch hood accent\n"
                "pilasters along east every 8 offset 4 material trim width 1 height 10 base trim cap accent",
                (24, 12, 24),
                "hall",
                (0, 3, 0, 0),
            ),
            "hall pilasters partly collide with oculus surrounds": (
                base + "oculi along north every 8 size 5 at 9 material glass trim trim\n"
                "pilasters along north every 8 offset 7 material trim width 1 height 12",
                (24, 14, 24),
                "hall",
                (1, 2, 0, 0),
            ),
            "hall buttresses all collide with windows": (
                base + "windows along east every 8 width 3 height 5 material glass trim trim mullions arch hood accent\n"
                "buttresses along east every 8 offset 4 material trim width 1 height 8 cap accent",
                (24, 12, 24),
                "hall",
                (0, 0, 0, 3),
            ),
            "tower pilaster collides with tower window": (
                "walls material wall thickness 1\nroof dome material roof height 6\n"
                "windows along south every 10 width 3 height 5 material glass trim trim mullions arch\n"
                "pilasters along south every 10 offset 4 material trim width 1 height 12",
                (14, 20, 14),
                "tower",
                (0, 1, 0, 0),
            ),
        }
        results = {}
        for label, (commands, size, kind, counts) in cases.items():
            with self.subTest(label=label):
                result = compile_script(
                    make_script(commands, size=size, at=(8, 0, 8), site=(48, 48), kind=kind)
                )
                results[label] = result
                orn = result.report["modules"][0]["ornaments"]
                self.assertEqual(
                    (
                        orn["pilasters"],
                        orn["pilasters_skipped"],
                        orn["buttresses"],
                        orn["buttresses_skipped"],
                    ),
                    counts,
                )
                # Declared specs stay intact for audit; only the built counts drop.
                specs = result.report["modules"][0]["specs"]
                self.assertEqual(len(specs["pilasters"]) + len(specs["buttresses"]), 1)

        trim, accent = packed("stone_bricks"), packed("gold_block")
        # The centre pillar would cut the entrance in half.  It is omitted in
        # full: its projecting cell stays air at every wall layer, while the two
        # flanking pillars keep their base and cap.
        bp = results["hall pilaster at arched entrance"].blueprint
        self.assertEqual([bp.get(20, yy, 32) for yy in range(1, 9)], [0] * 8)
        for wx in (12, 28):
            self.assertEqual(bp.get(wx, 1, 32), trim)
            self.assertEqual(bp.get(wx, 8, 32), accent)
        # A pillar colliding with a window is not even started at its base:
        # layer 1 of the east projection is air, not an orphaned pillar foot.
        bp = results["hall pilasters all collide with windows and hoods"].blueprint
        self.assertEqual([bp.get(32, 1, z) for z in (12, 20, 28)], [0, 0, 0])

        # A wide hall keeps the two clear buttresses per side and drops only
        # the one that would cross a window/hood.
        partial = compile_script(
            make_script(
                base
                + "windows along east west every 24 width 7 height 9 material glass trim trim mullions arch hood accent\n"
                "buttresses along west east every 14 offset 10 material trim width 1 height 12 cap accent",
                size=(32, 18, 40),
                at=(8, 0, 8),
                site=(80, 80),
            )
        )
        orn = partial.report["modules"][0]["ornaments"]
        self.assertEqual((orn["buttresses"], orn["buttresses_skipped"]), (4, 2))
        bp = partial.blueprint
        # East projection is x=40; local columns 10, 24, 38 map to z=18, 32, 46.
        self.assertEqual([bp.get(40, yy, 18) for yy in (1, 6, 12)], [0, 0, 0])
        for wz in (32, 46):
            self.assertEqual([bp.get(40, yy, wz) for yy in (1, 6, 12)], [trim, trim, accent])

        # A hall-wide no-door wall can still carry buttresses at the old spacing.
        no_door = compile_script(
            make_script(
                base + "buttresses along east every 8 offset 4 material trim width 1 height 8 cap accent",
                size=(24, 10, 24),
                at=(8, 0, 8),
                site=(48, 48),
            )
        )
        self.assertEqual(no_door.report["modules"][0]["ornaments"]["buttresses"], 3)
        # Two pilasters frame a central entrance when both sit on solid wall.
        flanking = compile_script(
            make_script(
                base + "door south center width 7 height 9 material trim arch\n"
                "pilasters along south every 12 offset 8 material trim width 1 height 8 base trim cap accent",
                size=(30, 10, 30),
                at=(8, 0, 8),
                site=(56, 56),
            )
        )
        self.assertEqual(flanking.report["modules"][0]["ornaments"]["pilasters"], 2)
        self.assertEqual(flanking.report["modules"][0]["ornaments"]["pilasters_skipped"], 0)

    def test_pillars_keep_one_solid_cell_clearance_from_window_surrounds(self) -> None:
        base = "walls material wall thickness 1\nroof flat material roof\n"
        windows = "windows along east every 8 width 3 height 5 material glass trim trim mullions arch\n"
        trim, accent = packed("stone_bricks"), packed("gold_block")

        def one_pillar(kind: str, col: int) -> tuple[Any, Any]:
            commands = (
                base
                + windows
                + f"{kind} along east every 16 offset {col} material trim width 1 height 10 cap accent"
            )
            result = compile_script(
                make_script(commands, size=(24, 12, 24), at=(8, 0, 8), site=(48, 48))
            )
            return result, result.report["modules"][0]["ornaments"]

        # These windows occupy local columns 1..5, 9..13 and 17..21 (frames
        # included).  Column 5 overlaps a frame; columns 6 and 8 are
        # immediately beside frames on either side.  Every candidate on those
        # columns is dropped whole.  Only columns 7, 15 and 23 keep a complete
        # wall cell between the pillar and the nearest surround.  With
        # every 16, offset 5/6/7 also places a second pillar at column +16.
        for kind, placed_key, skipped_key in (
            ("pilasters", "pilasters", "pilasters_skipped"),
            ("buttresses", "buttresses", "buttresses_skipped"),
        ):
            layout_key = "pilaster_layouts" if kind == "pilasters" else "buttress_layouts"
            for blocked_col, counts in ((5, (0, 2)), (6, (0, 2)), (8, (0, 1))):
                with self.subTest(kind=kind, col=blocked_col):
                    result, orn = one_pillar(kind, blocked_col)
                    self.assertEqual((orn[placed_key], orn[skipped_key]), counts)
                    layout = orn[layout_key][0]
                    self.assertEqual((layout["placed"], layout["skipped"]), counts)
                    self.assertTrue(layout["suggestions"])
                    if blocked_col == 8:
                        self.assertEqual(
                            layout["suggestions"],
                            [
                                {"spacing": 16, "offset": 7, "placed": 2},
                                {"spacing": 16, "offset": 15, "placed": 1},
                            ],
                        )
                    bp = result.blueprint
                    # East outer wall is x=31; the pillar would project at x=32.
                    # For columns 6/8 that projection stays empty; column 5
                    # belongs to the window's own frame, which is not a pillar.
                    if blocked_col in (6, 8):
                        self.assertEqual([bp.get(32, yy, 8 + blocked_col) for yy in range(1, 11)], [0] * 10)
                    # Dropping the relief never punches a hole in the wall behind it.
                    self.assertNotEqual(bp.get(31, 5, 8 + blocked_col), 0)

            for safe_col, counts in ((7, (2, 0)), (23, (1, 0))):
                with self.subTest(kind=kind, col=safe_col):
                    result, orn = one_pillar(kind, safe_col)
                    self.assertEqual((orn[placed_key], orn[skipped_key]), counts)
                    self.assertEqual(
                        orn[layout_key],
                        [
                            {
                                "sides": ["east"],
                                "spacing": 16,
                                "offset": safe_col,
                                "width": 1,
                                "height": 10,
                                "placed": counts[0],
                                "skipped": 0,
                                "suggestions": [],
                            }
                        ],
                    )
                    bp = result.blueprint
                    self.assertEqual(
                        [bp.get(32, yy, 8 + safe_col) for yy in range(1, 11)],
                        [trim] * 9 + [accent],
                    )

    def test_skipped_pillars_do_not_reserve_site_margin(self) -> None:
        # Non-arch doors do not project.  The only declared pilaster would hit
        # this entrance, so it is skipped and nothing protrudes beyond site.
        result = compile_script(
            make_script(
                "walls material wall thickness 1\nroof flat material roof\n"
                "door south center width 5 height 9 material trim\n"
                "pilasters along south every 16 offset 12 material trim width 1 height 8 base trim cap accent",
                size=(24, 10, 24),
                at=(0, 0, 0),
                site=(24, 24),
            )
        )
        orn = result.report["modules"][0]["ornaments"]
        self.assertEqual((orn["pilasters"], orn["pilasters_skipped"]), (0, 1))

    def test_stringcourses_break_at_door_window_frames_and_hoods(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 2 plinth trim plinth_height 2 cornice trim cornice_height 2
                windows along east every 8 width 3 height 5 material glass trim trim mullions arch hood accent
                door south center width 5 height 9 material trim arch
                roof flat material roof
                stringcourse accent at 8
                stringcourse trim at 11
                """,
                size=(24, 14, 24),
                at=(8, 0, 8),
                site=(48, 48),
            )
        )
        bp = result.blueprint
        wall, trim, accent = packed("sandstone"), packed("stone_bricks"), packed("gold_block")
        glass = packed("glass")
        # East outer face is x=31, relief layer x=32. First window is centered on world z=11.
        # At wall layer 8 the accent belt stops at the first window's glass, frame and mullion footprint (z=9..13).
        for z in (8, 14):
            self.assertEqual(bp.get(31, 8, z), accent, z)
            self.assertEqual(bp.get(32, 8, z), accent, z)
        for z in range(9, 14):
            self.assertNotEqual(bp.get(31, 8, z), accent, z)
            self.assertNotEqual(bp.get(32, 8, z), accent, z)
        self.assertEqual([bp.get(31, 8, z) for z in range(9, 14)], [trim, glass, trim, glass, trim])
        self.assertEqual([bp.get(32, 8, z) for z in range(9, 14)], [trim, 0, trim, 0, trim])
        # South outer face z=31, relief layer z=32. Door opening is x=18..20 with jambs at 17/21.
        for x in range(18, 21):
            self.assertEqual(bp.get(x, 8, 31), 0, x)
            self.assertEqual(bp.get(x, 8, 32), 0, x)
        for x in (17, 21):
            self.assertEqual(bp.get(x, 8, 31), trim, x)
            self.assertEqual(bp.get(x, 8, 32), trim, x)
        for x in (16, 22):
            self.assertEqual(bp.get(x, 8, 31), accent, x)
            self.assertEqual(bp.get(x, 8, 32), accent, x)
        # The trim belt at layer 11 yields to the second row of the accent hood (z=10..12),
        # then resumes immediately outside it; the wall face is not painted over by the belt.
        for z in (10, 11, 12):
            self.assertEqual(bp.get(31, 11, z), accent, z)
            self.assertEqual(bp.get(32, 11, z), accent, z)
        for z in (9, 13):
            self.assertEqual(bp.get(31, 11, z), trim, z)
            self.assertEqual(bp.get(32, 11, z), trim, z)
        orn = result.report["modules"][0]["ornaments"]
        self.assertEqual(orn["stringcourse_levels"], [8, 11])
        self.assertEqual(orn["window_hoods"], 3)
        self.assertEqual(orn["pilasters"], 0)

    def test_pilaster_projection_outside_site_is_dsl030(self) -> None:
        plain = "walls material wall thickness 1\nroof flat material roof"
        self.assertEqual(
            compile_script(make_script(plain, size=(24, 10, 24), at=(0, 0, 0), site=(24, 24))).report["modules"][0]["ornaments"]["pilasters"],
            0,
        )
        with_pilasters = plain + "\npilasters along west every 8 offset 4 material trim width 1 height 6"
        self.assertIn("DSL030", err_codes(make_script(with_pilasters, size=(24, 10, 24), at=(0, 0, 0), site=(24, 24))))
        moved_in = make_script(with_pilasters, size=(24, 10, 24), at=(1, 0, 0), site=(40, 40))
        self.assertEqual(compile_script(moved_in).report["modules"][0]["ornaments"]["pilasters"], 3)

    def test_quoin_base_adds_grounded_corner_feet_and_reports_role(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 2 plinth trim plinth_height 3 cornice trim cornice_height 2 quoins trim quoin_base accent
                roof flat material roof
                """,
                size=(24, 10, 24),
                at=(8, 0, 8),
                site=(48, 48),
            )
        )
        bp = result.blueprint
        trim, accent = packed("stone_bricks"), packed("gold_block")
        # Each corner gets a grounded 2x2 pad projecting one block on both outer faces.
        feet = (
            {(8, 8), (7, 8), (8, 7), (7, 7)},       # north-west
            {(31, 8), (32, 8), (31, 7), (32, 7)},   # north-east
            {(8, 31), (7, 31), (8, 32), (7, 32)},   # south-west
            {(31, 31), (32, 31), (31, 32), (32, 32)},  # south-east
        )
        for cells in feet:
            with self.subTest(corner=sorted(cells)[0]):
                for x, z in cells:
                    self.assertEqual(bp.get(x, 1, z), accent, (x, z))
        # The foot is grounded only: no projected pads on the next course.
        for x, z in ((7, 7), (32, 7), (7, 32), (32, 32)):
            self.assertEqual(bp.get(x, 2, z), 0)
        self.assertEqual(bp.get(8, 2, 8), trim)
        self.assertEqual(bp.get(31, 2, 8), trim)
        self.assertEqual(bp.get(8, 2, 31), trim)
        self.assertEqual(bp.get(31, 2, 31), trim)
        self.assertEqual(bp.get(9, 1, 8), trim)  # inward quoin arm is not part of the foot
        self.assertEqual(bp.get(8, 1, 9), trim)
        mod = result.report["modules"][0]
        self.assertTrue(mod["ornaments"]["quoins"])
        self.assertTrue(mod["ornaments"]["quoin_base"])
        self.assertEqual(mod["specs"]["walls"]["quoin_role"], "trim")
        self.assertEqual(mod["specs"]["walls"]["quoin_base_role"], "accent")

    def test_quoin_base_is_opt_in_and_validated(self) -> None:
        walls = "walls material wall thickness 1 quoins trim"
        roof = "\nroof flat material roof"
        plain = make_script(walls + roof, size=(24, 10, 24), at=(8, 0, 8), site=(48, 48))
        legacy = compile_script(plain)
        self.assertTrue(legacy.report["modules"][0]["ornaments"]["quoins"])
        self.assertFalse(legacy.report["modules"][0]["ornaments"]["quoin_base"])
        self.assertIsNone(legacy.report["modules"][0]["specs"]["walls"]["quoin_base_role"])
        for x, z in ((7, 7), (32, 7), (7, 32), (32, 32)):
            self.assertEqual(legacy.blueprint.get(x, 1, z), 0)
        self.assertEqual(legacy.blueprint.get(8, 1, 8), packed("stone_bricks"))
        # quoin_base only makes sense directly after a quoins declaration and
        # takes a structural role.
        for commands, code in (
            ("walls material wall thickness 1 quoin_base accent" + roof, "DSL001"),
            ("walls material wall thickness 1 quoin_base accent quoins trim" + roof, "DSL001"),
            ("walls material wall thickness 1 quoins trim quoin_base" + roof, "DSL001"),
            ("walls material wall thickness 1 quoins trim quoin_base lamp" + roof, "DSL021"),
        ):
            with self.subTest(commands=commands):
                self.assertIn(code, err_codes(make_script(commands, size=(24, 10, 24), at=(8, 0, 8), site=(48, 48))))
        grounded = walls + " quoin_base accent" + roof
        self.assertIn("DSL030", err_codes(make_script(grounded, size=(24, 10, 24), at=(0, 0, 0), site=(24, 24))))
        moved_in = compile_script(make_script(grounded, size=(24, 10, 24), at=(1, 0, 1), site=(48, 48)))
        self.assertEqual(moved_in.blueprint.get(0, 1, 0), packed("gold_block"))


class GableReliefTests(unittest.TestCase):
    PALETTE = BASE_PALETTE.replace("    plant = leaves_oak\n}", "    plant = leaves_oak\n    rose = glass_red\n}")
    WALLS = "walls material wall thickness 2 plinth trim plinth_height 3 cornice trim cornice_height 2"

    def test_gable_relief_bands_arches_ring_and_finial_land_on_both_ends(self) -> None:
        result = compile_script(
            make_script(
                f"""
                {self.WALLS}
                roof gable material roof height 16 ridge accent axis z eaves 3 rose rose bargeboard accent
                gable bands trim ring trim arches trim finial accent
                """,
                size=(30, 18, 36),
                at=(8, 0, 8),
                site=(64, 64),
                palette_text=self.PALETTE,
            )
        )
        bp = result.blueprint
        wall, roof, trim, accent, rose = (packed(n) for n in ("sandstone", "planks_oak", "stone_bricks", "gold_block", "glass_red"))
        # The span is 30 along z: centre x=23, roof base y=19, kc=6.
        # Bands: lower course projects on both gable ends, upper course stays flush.
        for face, outside in ((8, 7), (43, 44)):
            with self.subTest(face=face):
                self.assertEqual(bp.get(11, 19, face), trim)
                self.assertEqual(bp.get(11, 19, outside), trim)
                self.assertEqual(bp.get(11, 20, face), trim)
                self.assertEqual(bp.get(11, 20, outside), 0)
        # Ring at dx=3, dy=-4 (distance 5) surrounds the rose on both ends.
        for face, outside in ((8, 7), (43, 44)):
            self.assertEqual(bp.get(26, 20, face), trim)
            self.assertEqual(bp.get(26, 20, outside), trim)
        # The rose is a red-glass rosette split by a stone cross; pick a petal.
        self.assertEqual(bp.get(24, 25, 8), rose)
        self.assertEqual(bp.get(24, 25, 43), rose)
        # A 30-wide gable fits width-4 blind arches: solid sill, jambs, two-cell crown.
        for face, outside in ((8, 7), (43, 44)):
            with self.subTest(arch_face=face):
                for x in range(29, 33):
                    self.assertEqual(bp.get(x, 21, face), trim, x)
                    self.assertEqual(bp.get(x, 21, outside), trim, x)
                for x in (29, 32):
                    self.assertEqual(bp.get(x, 22, face), trim, x)
                    self.assertEqual(bp.get(x, 22, outside), trim, x)
                for x in (30, 31):
                    self.assertEqual(bp.get(x, 22, face), wall, x)
                    self.assertEqual(bp.get(x, 22, outside), 0, x)
                    self.assertEqual(bp.get(x, 25, face), trim, x)
                    self.assertEqual(bp.get(x, 25, outside), trim, x)
                # The even-width gable narrows to x=30 at k8; x=31 is roof rim.
                self.assertEqual(bp.get(31, 26, face), roof)
                self.assertEqual(bp.get(31, 26, outside), 0)
                # Left arch is the mirror around the gable centre.
                self.assertEqual(bp.get(14, 21, face), trim)
                self.assertEqual(bp.get(14, 21, outside), trim)
                self.assertEqual(bp.get(16, 25, face), trim)
                self.assertEqual(bp.get(16, 25, outside), trim)
        # Even span 30, height 16: gold lozenge widths 2/4/4/2 at the apex.
        for face, outside in ((8, 7), (43, 44)):
            for x, y in ((22, 30), (23, 30), (21, 31), (24, 31), (21, 32), (24, 32), (22, 33), (23, 33)):
                self.assertEqual(bp.get(x, y, face), accent, (x, y))
                self.assertEqual(bp.get(x, y, outside), accent, (x, y))
            self.assertEqual(bp.get(20, 31, face), wall)
            self.assertEqual(bp.get(20, 31, outside), 0)
        module = result.report["modules"][0]
        orn = module["ornaments"]
        self.assertTrue(orn["gable_relief"])
        self.assertEqual(orn["gable_bands"], 2)
        self.assertTrue(orn["gable_rose_frame"])
        self.assertEqual(orn["gable_arches"], 4)
        self.assertTrue(orn["gable_finial"])
        self.assertEqual(
            module["specs"]["gable"],
            {"bands_role": "trim", "ring_role": "trim", "arches_role": "trim", "finial_role": "accent"},
        )

    def test_gable_relief_supports_axis_x_odd_span_and_wide_blind_arches(self) -> None:
        result = compile_script(
            make_script(
                f"""
                {self.WALLS}
                roof gable material roof height 15 ridge accent axis x eaves 3 rose rose bargeboard accent
                gable bands trim ring trim arches trim finial accent
                """,
                size=(27, 18, 31),
                at=(8, 0, 8),
                site=(64, 64),
                palette_text=self.PALETTE,
            )
        )
        bp = result.blueprint
        wall, trim, accent = (packed(n) for n in ("sandstone", "stone_bricks", "gold_block"))
        # Axis x, span 31 along z: centre z=23, gable ends at x=8 and x=34.
        for face, outside in ((8, 7), (34, 35)):
            with self.subTest(face=face):
                self.assertEqual(bp.get(face, 19, 11), trim)
                self.assertEqual(bp.get(outside, 19, 11), trim)
                self.assertEqual(bp.get(outside, 20, 11), 0)
                self.assertEqual(bp.get(face, 20, 26), trim)  # ring dx=3, dy=-4
                self.assertEqual(bp.get(outside, 20, 26), trim)
                # Width 5 gives two arches with a single-cell pointed apex at k8.
                for z in range(29, 34):
                    self.assertEqual(bp.get(face, 21, z), trim, z)
                    self.assertEqual(bp.get(outside, 21, z), trim, z)
                for z in (29, 33):
                    self.assertEqual(bp.get(face, 22, z), trim, z)
                self.assertEqual(bp.get(face, 22, 30), wall)
                self.assertEqual(bp.get(face, 22, 31), wall)
                self.assertEqual(bp.get(face, 26, 31), trim)
                self.assertEqual(bp.get(outside, 26, 31), trim)
                self.assertEqual(bp.get(face, 26, 30), wall)
                self.assertEqual(bp.get(outside, 26, 30), 0)
                # Odd span 31, height 15: gold lozenge widths 1/3/5/3 around z=23.
                for z, y in ((23, 29), (22, 30), (24, 30), (21, 31), (25, 31), (22, 32), (24, 32)):
                    self.assertEqual(bp.get(face, y, z), accent, (z, y))
                    self.assertEqual(bp.get(outside, y, z), accent, (z, y))
                self.assertEqual(bp.get(face, 29, 22), wall)
                self.assertEqual(bp.get(outside, 29, 22), 0)
        self.assertEqual(result.report["modules"][0]["top_y"], 33)

    def test_gable_relief_syntax_and_placement_errors_are_explicit(self) -> None:
        base = f"{self.WALLS}\nroof gable material roof height 15 ridge accent axis z eaves 3 rose rose bargeboard accent\n"
        # Only hall gable roofs with a rose window can carry this relief.
        for name, commands, expected in (
            ("flat", "walls material wall thickness 1\nroof flat material roof\ngable bands trim", "DSL050"),
            ("no rose", f"{self.WALLS}\nroof gable material roof height 16 ridge accent axis z eaves 3 bargeboard accent\ngable bands trim", "DSL050"),
            ("too low", f"{self.WALLS}\nroof gable material roof height 12 ridge accent axis z eaves 1 rose rose\ngable bands trim", "DSL050"),
            ("narrow arches", base + "gable bands trim arches trim", "DSL050"),
            ("bad role", base + "gable bands lamp", "DSL021"),
            ("wrong order", base + "gable ring trim bands trim", "DSL001"),
            ("missing bands", base + "gable finial accent", "DSL001"),
            ("duplicate", base + "gable bands trim\ngable bands trim", "DSL011"),
        ):
            with self.subTest(name=name):
                size = (24, 18, 36) if name == "narrow arches" else (30, 18, 36)
                source = make_script(commands, size=size, at=(8, 0, 8), site=(64, 64), palette_text=self.PALETTE)
                self.assertIn(expected, err_codes(source))
        # Narrow spans without arches still compile; optional features report off.
        minimal = compile_script(
            make_script(base + "gable bands trim", size=(24, 18, 36), at=(8, 0, 8), site=(64, 64), palette_text=self.PALETTE)
        )
        orn = minimal.report["modules"][0]["ornaments"]
        self.assertTrue(orn["gable_relief"])
        self.assertEqual(orn["gable_bands"], 2)
        self.assertFalse(orn["gable_rose_frame"])
        self.assertEqual(orn["gable_arches"], 0)
        self.assertFalse(orn["gable_finial"])
        self.assertEqual(
            minimal.report["modules"][0]["specs"]["gable"],
            {"bands_role": "trim", "ring_role": None, "arches_role": None, "finial_role": None},
        )
        # Projected relief on a gable end needs one block of site margin.
        flush = make_script(base + "gable bands trim", size=(30, 18, 36), at=(8, 0, 0), site=(64, 64), palette_text=self.PALETTE)
        self.assertIn("DSL030", err_codes(flush))
        moved_in = compile_script(
            make_script(base + "gable bands trim", size=(30, 18, 36), at=(8, 0, 1), site=(64, 64), palette_text=self.PALETTE)
        )
        self.assertEqual(moved_in.blueprint.get(11, 19, 0), packed("stone_bricks"))


class WindowGroupTests(unittest.TestCase):
    def test_hall_window_groups_keep_independent_spacing_height_and_frames(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 1 cornice trim cornice_height 1
                windows along north every 8 width 3 height 5 material glass trim trim arch
                windows along east west every 10 width 1 height 3 material glass trim trim
                roof flat material roof
                """,
                size=(24, 12, 24),
            )
        )
        bp = result.blueprint
        wall, trim, glass = packed("sandstone"), packed("stone_bricks"), packed("glass")
        # First group: three tall pointed north lancets, centred at x=13.
        self.assertEqual(bp.get(13, 4, 2), glass)
        self.assertEqual(bp.get(11, 4, 1), trim)
        # Second group: east/west use short narrow slits at a different height.
        self.assertEqual(bp.get(2, 5, 8), glass)
        self.assertEqual(bp.get(1, 5, 7), trim)
        self.assertEqual(bp.get(25, 5, 8), glass)
        self.assertEqual(bp.get(26, 5, 7), trim)
        # A facade omitted from every group stays solid.
        self.assertEqual(bp.get(12, 6, 25), wall)
        mod = result.report["modules"][0]
        self.assertEqual(mod["ornaments"]["window_groups"], 2)
        self.assertTrue(mod["ornaments"]["window_trim"])
        self.assertTrue(mod["ornaments"]["window_arches"])
        self.assertEqual(mod["specs"]["windows"]["sides"], ["north"])
        self.assertEqual(
            [(g["sides"], g["spacing"], g["width"], g["height"], g["arch"])
             for g in mod["specs"]["windows_groups"]],
            [(["north"], 8, 3, 5, True), (["east", "west"], 10, 1, 3, False)],
        )

    def test_tower_also_accepts_distinct_window_groups_per_facade(self) -> None:
        result = compile_script(
            make_script(
                """
                walls material wall thickness 1 cornice trim cornice_height 1 quoins trim
                windows along south every 8 width 3 height 5 material glass trim trim arch
                windows along east every 8 width 1 height 3 material glass trim trim
                roof flat material roof
                """,
                size=(16, 24, 16),
                kind="tower",
            )
        )
        bp = result.blueprint
        glass = packed("glass")
        self.assertEqual(bp.get(5, 10, 17), glass)
        self.assertEqual(bp.get(17, 11, 5), glass)
        mod = result.report["modules"][0]
        self.assertEqual(mod["ornaments"]["window_groups"], 2)
        self.assertEqual(len(mod["specs"]["windows_groups"]), 2)

    def test_window_groups_and_oculi_reject_shared_facades(self) -> None:
        walls = "walls material wall thickness 1\n"
        roof = "roof flat material roof\n"
        overlap = make_script(
            walls
            + "windows along south every 8 width 3 height 4 material glass trim trim\n"
            + "windows along south west every 8 width 3 height 4 material glass trim trim\n"
            + roof
        )
        self.assertEqual(err_codes(overlap), ["DSL012"])
        oculus_overlap = make_script(
            walls
            + "windows along south every 8 width 3 height 4 material glass trim trim\n"
            + "windows along west every 8 width 3 height 4 material glass trim trim\n"
            + "oculi along west every 8 size 3 at 6 material glass trim trim\n"
            + roof
        )
        self.assertEqual(err_codes(oculus_overlap), ["DSL012"])
        # A round window on a facade not claimed by any window group still works.
        beside = compile_script(
            make_script(
                walls
                + "windows along south every 8 width 3 height 4 material glass trim trim\n"
                + "windows along west every 8 width 3 height 4 material glass trim trim\n"
                + "oculi along north every 8 size 3 at 6 material glass trim trim\n"
                + roof
            )
        )
        self.assertEqual(beside.report["modules"][0]["ornaments"]["window_groups"], 2)
        self.assertGreater(beside.report["modules"][0]["ornaments"]["oculi"], 0)


class ExamplesAndCliTests(unittest.TestCase):
    def test_main_example_compiles_with_towers_interior_and_crypt_free_fantasy(self) -> None:
        result = compile_file(EXAMPLES / "starlight_library.mcdsl")
        report = result.report
        self.assertEqual(report["script"]["name"], "星港双塔图书馆")
        self.assertEqual(report["blueprint"]["size"], [88, 43, 72])
        self.assertEqual(report["blueprint"]["non_air"], 45472)
        self.assertEqual([m["kind"] for m in report["modules"]], ["hall", "tower", "tower"])
        self.assertEqual([m["roof"] for m in report["modules"]], ["gable", "dome", "dome"])
        self.assertEqual(report["modules"][0]["decor"]["bookshelves_columns"], 21)
        self.assertEqual(report["modules"][0]["decor"]["tables"], 4)
        self.assertEqual(report["modules"][0]["decor"]["chandeliers"], 4)
        self.assertEqual(report["modules"][0]["ornaments"]["buttresses"], 16)
        self.assertEqual(report["modules"][0]["ornaments"]["buttresses_skipped"], 0)
        self.assertTrue(report["modules"][0]["ornaments"]["rose"])
        self.assertEqual(report["modules"][1]["ornaments"]["buttresses"], 6)
        self.assertTrue(report["modules"][1]["ornaments"]["ribs"])
        self.assertEqual([m["top_y"] for m in report["modules"]], [39, 42, 42])
        materials = {m["name"]: m["count"] for m in report["materials"]}
        self.assertEqual(materials["glass_cyan"], 1041)
        self.assertEqual(materials["glass_red"], 56)
        self.assertEqual(materials["bookshelf"], 105)
        self.assertEqual(materials["sea_lantern"], 4)
        self.assertEqual(materials["gold_block"], 526)
        self.assertEqual(len(materials), 13)

    def test_vanilla_example_uses_flat_roof_and_benches(self) -> None:
        result = compile_file(EXAMPLES / "oak_chapel.mcdsl")
        report = result.report
        self.assertEqual(report["script"]["name"], "白橡小礼堂")
        self.assertEqual(report["blueprint"]["size"], [40, 30, 54])
        self.assertEqual(report["blueprint"]["non_air"], 18241)
        mod = report["modules"][0]
        self.assertEqual(mod["roof"], "gable")
        self.assertEqual(mod["top_y"], 29)
        self.assertEqual(mod["decor"]["benches_rows"], 4)
        self.assertEqual(mod["decor"]["bookshelves_columns"], 24)
        self.assertEqual(mod["decor"]["chandeliers"], 3)
        self.assertEqual(mod["ornaments"]["buttresses"], 11)
        self.assertTrue(mod["ornaments"]["rose"])
        materials = {m["name"]: m["count"] for m in report["materials"]}
        self.assertEqual(materials["glass_blue"], 297)
        self.assertEqual(materials["glass_red"], 56)
        self.assertEqual(materials["bookshelf"], 96)
        self.assertEqual(materials["wool_red"], 6)
        self.assertEqual(materials["gold_block"], 91)
        self.assertEqual(len(materials), 13)

    def test_belltower_example_combines_oculi_crown_tower_and_long_side_aisle(self) -> None:
        result = compile_file(EXAMPLES / "twilight_belltower.mcdsl")
        report = result.report
        self.assertEqual(report["script"]["name"], "赤枫礼拜堂·暮钟版")
        self.assertEqual(report["blueprint"]["size"], [70, 47, 60])
        self.assertEqual(report["blueprint"]["non_air"], 36352)
        self.assertEqual([m["kind"] for m in report["modules"]], ["hall", "tower", "hall"])
        self.assertEqual([m["roof"] for m in report["modules"]], ["gable", "dome", "gable"])
        self.assertEqual([m["top_y"] for m in report["modules"]], [37, 46, 16])
        hall, tower, gallery = report["modules"]
        self.assertEqual(hall["ornaments"]["oculi"], 3)
        self.assertEqual(hall["ornaments"]["dormers"], 6)
        self.assertTrue(hall["ornaments"]["dormer_crown"])
        self.assertTrue(hall["ornaments"]["rose"])
        self.assertTrue(hall["ornaments"]["bargeboard"])
        self.assertTrue(hall["ornaments"]["stringcourse"])
        self.assertEqual(hall["ornaments"]["stringcourses"], 2)
        self.assertEqual(hall["ornaments"]["stringcourse_levels"], [4, 13])
        self.assertEqual(hall["ornaments"]["window_hoods"], 4)
        self.assertEqual(hall["ornaments"]["pilasters"], 2)
        self.assertEqual(hall["ornaments"]["buttresses"], 6)
        self.assertEqual(hall["ornaments"]["buttresses_skipped"], 0)
        self.assertEqual(hall["ornaments"]["pilasters_skipped"], 0)
        self.assertTrue(hall["ornaments"]["quoin_base"])
        self.assertTrue(hall["ornaments"]["gable_relief"])
        self.assertEqual(hall["ornaments"]["gable_bands"], 2)
        self.assertTrue(hall["ornaments"]["gable_rose_frame"])
        self.assertEqual(hall["ornaments"]["gable_arches"], 4)
        self.assertTrue(hall["ornaments"]["gable_finial"])
        self.assertEqual(
            hall["specs"]["gable"],
            {"bands_role": "trim", "ring_role": "trim", "arches_role": "trim", "finial_role": "accent"},
        )
        self.assertEqual(hall["specs"]["walls"]["quoin_base_role"], "trim")
        self.assertEqual(hall["specs"]["oculi"]["size"], 5)
        self.assertEqual(hall["specs"]["oculi"]["sides"], ["north"])
        self.assertTrue(hall["specs"]["roof"]["dormer_crown"])
        self.assertEqual(hall["specs"]["roof"]["height"], 19)
        self.assertEqual(hall["specs"]["roof"]["eaves"], 3)
        self.assertEqual(hall["specs"]["roof"]["bargeboard_role"], "trim")
        self.assertEqual(hall["specs"]["windows"]["hood_role"], "accent")
        self.assertEqual(len(hall["staircases"]), 1)
        stair = hall["staircases"][0]
        self.assertEqual(stair["id"], "gallery_stair")
        self.assertEqual((stair["module"], stair["facing"], stair["at"]), ("chapel", "south", [55, 22]))
        self.assertEqual((stair["rise"], stair["width"], stair["landing"]), (8, 2, 3))
        self.assertEqual(stair["material"], "stairs_stone_brick")
        self.assertEqual(stair["first_tread"], [55, 1, 22])
        self.assertEqual(stair["stairs"][0], [55, 1, 22])
        self.assertEqual(stair["stairs"][-1], [56, 8, 29])
        self.assertEqual(stair["landing_blocks"][0], [55, 8, 30])
        self.assertEqual(stair["landing_blocks"][-1], [56, 8, 32])
        self.assertEqual(stair["top_feet"][0], [55, 9, 30])
        self.assertEqual(stair["block_count"], 120)
        self.assertEqual(
            hall["specs"]["walls"]["stringcourses"],
            [{"role": "trim", "level": 4}, {"role": "roof", "level": 13}],
        )
        self.assertEqual(
            hall["specs"]["pilasters"][0],
            {
                "sides": ["south"],
                "spacing": 12,
                "offset": 9,
                "role": "trim",
                "width": 1,
                "height": 15,
                "base_role": "trim",
                "cap_role": "accent",
            },
        )
        self.assertEqual(tower["ornaments"]["oculi"], 2)
        self.assertTrue(tower["ornaments"]["ribs"])
        self.assertEqual(tower["ornaments"]["window_hoods"], 6)
        self.assertEqual(tower["ornaments"]["stringcourses"], 2)
        self.assertEqual(tower["ornaments"]["stringcourse_levels"], [4, 13])
        self.assertEqual(tower["ornaments"]["pilasters"], 8)
        self.assertTrue(tower["ornaments"]["quoin_base"])
        self.assertEqual(tower["specs"]["walls"]["quoin_base_role"], "trim")
        self.assertEqual(
            tower["specs"]["walls"]["stringcourses"],
            [{"role": "trim", "level": 4}, {"role": "roof", "level": 13}],
        )
        self.assertEqual(tower["specs"]["oculi"]["sides"], ["east", "north"])
        self.assertEqual(tower["specs"]["oculi"]["role"], "rose")
        self.assertEqual(tower["specs"]["windows"]["hood_role"], "trim")
        self.assertEqual(tower["specs"]["pilasters"][0]["sides"], ["north", "south", "east", "west"])
        self.assertEqual(tower["specs"]["pilasters"][0]["height"], 32)
        self.assertIsNone(tower["specs"]["gable"])
        # The third module is a deliberately low, full-length side aisle that
        # links tower and hall; its ornament is limited to small blue lancets,
        # with no buttress, pilaster, oculus, rose, interior or gold of its own.
        self.assertEqual(gallery["at"], [18, 0, 10])
        self.assertEqual(gallery["size"], [14, 10, 40])
        self.assertFalse(gallery["ornaments"]["rose"])
        self.assertFalse(gallery["ornaments"]["gable_relief"])
        self.assertEqual(gallery["ornaments"]["buttresses"], 0)
        self.assertEqual(gallery["ornaments"]["pilasters"], 0)
        self.assertEqual(gallery["ornaments"]["oculi"], 0)
        self.assertEqual(gallery["ornaments"]["stringcourses"], 0)
        self.assertIsNone(gallery["specs"]["gable"])
        self.assertEqual(gallery["specs"]["roof"]["height"], 6)
        self.assertEqual(gallery["specs"]["roof"]["axis"], "x")
        self.assertEqual(gallery["specs"]["roof"]["eaves"], 0)
        self.assertIsNone(gallery["specs"]["roof"]["accent_role"])
        self.assertEqual(gallery["specs"]["windows"]["sides"], ["south", "north"])
        self.assertEqual(gallery["specs"]["windows"]["spacing"], 6)
        self.assertEqual(gallery["specs"]["windows"]["width"], 3)
        self.assertEqual(gallery["specs"]["windows"]["height"], 4)
        self.assertEqual(gallery["ornaments"]["window_groups"], 2)
        self.assertTrue(gallery["ornaments"]["window_trim"])
        self.assertTrue(gallery["ornaments"]["window_arches"])
        self.assertEqual(gallery["ornaments"]["window_hoods"], 0)
        self.assertEqual(
            gallery["specs"]["windows_groups"],
            [
                {
                    "sides": ["south", "north"],
                    "spacing": 6,
                    "width": 3,
                    "height": 4,
                    "role": "glass",
                    "tiers": 1,
                    "tier_spacing": 0,
                    "trim_role": "trim",
                    "mullions": True,
                    "arch": True,
                    "hood_role": None,
                },
                {
                    "sides": ["west"],
                    "spacing": 11,
                    "width": 3,
                    "height": 5,
                    "role": "glass",
                    "tiers": 1,
                    "tier_spacing": 0,
                    "trim_role": "trim",
                    "mullions": False,
                    "arch": True,
                    "hood_role": None,
                },
            ],
        )
        self.assertEqual(gallery["decor"]["benches_rows"], 0)
        self.assertEqual(gallery["decor"]["bookshelves_columns"], 0)
        self.assertEqual(tower["staircases"], [])
        self.assertEqual(gallery["staircases"], [])
        self.assertEqual(len(report["materials"]), 14)
        materials = {m["name"]: m["count"] for m in report["materials"]}
        self.assertEqual(materials["gold_block"], 486)
        self.assertEqual(materials["glass_red"], 108)
        self.assertEqual(materials["glass_blue"], 1184)
        self.assertEqual(materials["planks_dark_oak"], 18666)
        self.assertEqual(materials["smooth_sandstone"], 6176)
        self.assertEqual(materials["stone_bricks"], 5256)
        self.assertEqual(materials["planks_oak"], 2140)
        self.assertEqual(materials["stairs_stone_brick[south]"], 16)
        self.assertEqual(report["navigation"]["status"], "passed")
        self.assertEqual(len(report["navigation"]["openings"]), 2)
        targets = report["navigation"]["routes"][0]["targets"]
        self.assertEqual(
            [(target["id"], target["kind"], target["reachable"], target["steps"]) for target in targets],
            [
                ("chapel", "module", True, 3),
                ("gallery", "module", True, 36),
                ("belltower", "module", True, 56),
                ("gallery_stair", "staircase", True, 44),
            ],
        )
        self.assertEqual(targets[-1]["path"][-1], [55, 9, 30])

    def test_cli_writes_report_and_returns_clean_error_codes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            report_path = Path(td) / "report.json"
            showcase_path = Path(td) / "showcase.png"
            world_path = Path(td) / "world"
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli_main([
                    str(EXAMPLES / "oak_chapel.mcdsl"), "--report", str(report_path),
                    "--showcase", str(showcase_path), "--world", str(world_path),
                ])
            self.assertEqual(code, 0)
            self.assertIn("编译成功", out.getvalue())
            self.assertIn("测试存档", out.getvalue())
            self.assertEqual(json.loads(report_path.read_text(encoding="utf-8"))["script"]["name"], "白橡小礼堂")
            self.assertGreater(showcase_path.stat().st_size, 10000)
            self.assertTrue((world_path / "level.dat").is_file())
            self.assertTrue((world_path / "region" / "r.0.0.mca").is_file())
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli_main([str(EXAMPLES / "oak_chapel.mcdsl"), "--world", str(world_path)])
            self.assertEqual(code, 2)
            self.assertIn("写盘失败", err.getvalue())
            bad = Path(td) / "bad.mcdsl"
            bad.write_text(
                'script "坏" version 1\n'
                "palette {\n    wall = stonee\n}\n"
                "site 40 x 40 {\n    ground = wall\n}\n"
                "module hall h at (2, 0, 2) size (12, 6, 12) {\n"
                "    walls material wall thickness 1\n"
                "    roof flat material wall\n"
                "}\n",
                encoding="utf-8",
            )
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli_main([str(bad)])
            self.assertEqual(code, 2)
            self.assertIn("DSL020", err.getvalue())
            self.assertIn("编译失败", err.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
