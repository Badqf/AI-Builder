"""Tests for optional TeamYtz Building Blocks materials (run from tools/)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import nbtlib

import architect
import palette
import render_preview
import world_writer as ww
from blueprint import Blueprint


class ModPaletteTests(unittest.TestCase):
    def test_high_version_cubes_are_available_and_priced(self):
        self.assertEqual(len(palette.MOD_BLOCKS), 323)
        for name in ("bamboo_planks", "cherry_planks", "calcite", "tuff_bricks",
                     "deepslate_bricks", "oxidized_copper", "cinnabar", "sulfur",
                     "blackstone", "basalt", "cherry_log", "stripped_cherry_log"):
            self.assertIn(name, palette.MOD_CUBES)
            self.assertIn(name, architect._SOLID_CUBES)
            packed = palette.state(name)
            self.assertEqual(packed >> 4, palette.MOD_BLOCKS[name]["numeric_id"])
            self.assertNotEqual(palette.rgb(packed), (200, 60, 200))
        # Shape-dependent variants exist in the catalog but are not offered as cubes.
        for name in ("bamboo_stairs", "cherry_slab", "bamboo_door", "cherry_fence"):
            self.assertIn(name, palette.MOD_BLOCKS)
            self.assertNotIn(name, architect._SOLID_CUBES)

    def test_solid_cube_count_includes_mod_cubes(self):
        self.assertEqual(len(palette.MOD_CUBES), 91)
        self.assertEqual(len(architect._SOLID_CUBES), 250)
        self.assertTrue(set(palette.MOD_CUBES) <= architect._SOLID_CUBES)
        self.assertNotIn("bamboo_stairs", architect._SOLID_CUBES)

    def test_empty_unused_tower_slot_falls_back_instead_of_failing(self):
        raw = {
            "name": "樱花林间圣所", "style": "forest_sanctuary",
            "palette": {"wall": "cherry_planks", "pillar": "cherry_log",
                        "trim": "oxidized_copper", "floor": "bamboo_mosaic", "tower": ""},
            "layout": {"towers": {"enabled": False}},
        }
        design, warnings = architect.normalize_design(raw)
        self.assertEqual(design["palette"]["tower"], "stone_bricks")
        self.assertEqual(design["palette"]["pillar"], "cherry_log")
        self.assertTrue(any("palette.tower was empty" in w for w in warnings))


class ModWorldWriterTests(unittest.TestCase):
    def test_add_nibble_round_trip_and_opaque_skylight(self):
        bp = Blueprint()
        # World x=96..103 -> chunk 6, local z=8..15 -> chunk 6.
        bp.fill(0, 1, 0, 7, 1, 7, "calcite")       # id 297 (>255)
        bp.set(1, 2, 1, "oxidized_copper")          # id 331
        bp.set(2, 2, 2, "bamboo_planks")            # id 256
        bp.set(3, 2, 3, "bamboo_block")             # id 253 (<256 but modded)
        blocks, meta = ww._chunk_arrays(bp, 6, 6, ww.BASE_Y)
        self.assertEqual(blocks.dtype, __import__("numpy").uint16)
        sky = ww._sky_light_region({(6, 6): blocks})[(6, 6)]

        def sky_at(wx, wy, wz):
            idx = ((wy & 15) << 8) | ((wz & 15) << 4) | (wx & 15)
            return int(sky[wy >> 4, idx])

        # Air above the calcite roof is sunlit; directly below it is opaque.
        self.assertEqual(sky_at(96 + 3, ww.BASE_Y + 2, 96 + 1), 15)
        self.assertEqual(sky_at(96 + 3, ww.BASE_Y + 1, 96 + 3), 0)
        self.assertEqual(sky_at(96 + 1, ww.BASE_Y + 2, 96 + 1), 0)
        nbt = ww._chunk_nbt(bp, 6, 6, 1, ww.BASE_Y)
        sec = next(s for s in nbt["Level"]["Sections"] if int(s["Y"]) == 0)
        raw_low = bytes(int(v) & 255 for v in sec["Blocks"])
        raw_add = bytes(int(v) & 255 for v in sec["Add"])

        def block_at(wx, wy, wz):
            idx = ((wy & 15) << 8) | ((wz & 15) << 4) | (wx & 15)
            add = (raw_add[idx >> 1] >> (4 * (idx & 1))) & 15
            return raw_low[idx] + 256 * add

        self.assertEqual(block_at(96 + 3, ww.BASE_Y + 1, 96 + 3), 297)
        self.assertEqual(block_at(96 + 1, ww.BASE_Y + 2, 96 + 1), 331)
        self.assertEqual(block_at(96 + 2, ww.BASE_Y + 2, 96 + 2), 256)
        self.assertEqual(block_at(96 + 3, ww.BASE_Y + 2, 96 + 3), 253)
        # Vanilla-only sections keep the compact original layout (no Add).
        vanilla = Blueprint()
        vsec = next(s for s in ww._chunk_nbt(vanilla, 0, 0, 1, ww.BASE_Y)["Level"]["Sections"] if int(s["Y"]) == 0)
        self.assertNotIn("Add", vsec)

    def test_compile_render_and_write_world_with_mod_materials(self):
        design = {
            "name": "铜樱小筑", "style": "forest_sanctuary", "concept": "模组材质集成测试",
            "palette": {
                "foundation": "deepslate_bricks", "wall": "calcite", "wall_accent": "chiseled_cinnabar",
                "pillar": "stripped_cherry_log", "trim": "tuff_bricks", "floor": "polished_tuff",
                "roof": "oxidized_copper", "roof_accent": "copper_block", "tower": "tuff_bricks",
                "path": "polished_tuff", "glass": "glass_cyan", "glass_accent": "glass_white",
                "light": "sea_lantern", "flower": "allium", "tree_leaves": "leaves_birch",
                "garden_ground": "grass", "carpet": "carpet_cyan",
            },
            "layout": {
                "hall_width": 19, "hall_length": 25, "wall_height": 14, "roof_style": "dome",
                "dome": {"radius": 8, "height": 12}, "towers": {"enabled": False},
                "portico": True, "garden": {"trees": 2, "flowers": 2, "lanterns": 2},
            },
            "interior": {"enabled": True, "furniture": True, "decor": True, "lighting": True},
            "crypt": {"enabled": False},
        }
        bp, stats = architect.compile_design(design)
        used = [m for m in stats["materials"] if m in palette.MOD_BLOCKS]
        for expected in ("calcite", "oxidized_copper", "tuff_bricks", "stripped_cherry_log"):
            self.assertIn(expected, used)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            png = render_preview.render_preview(bp, tmp / "preview.png")
            self.assertGreater(png.stat().st_size, 5000)
            out = tmp / "铜樱小筑-AI建筑"
            report = ww.write_world(bp, out, "铜樱小筑-AI建筑", chunks=range(6, 10))
            self.assertGreater(report["mod_blocks_total"], 1000)
            self.assertEqual(report["requires_mods"], ["teamytzbuildingblocks 0.2.4 (异天庄的建筑方块)"])
            lv = nbtlib.load(out / "level.dat")
            self.assertIn("FML", lv)
            self.assertIn("forge", lv)
            ids = {str(e["K"]): int(e["V"]) for e in lv["FML"]["Registries"]["minecraft:blocks"]["ids"]}
            self.assertEqual(ids["teamytzbuildingblocks:calcite"], palette.MOD_BLOCKS["calcite"]["numeric_id"])
            # A vanilla-only world does not acquire a Forge registry dependency.
            plain = Blueprint()
            plain.fill(0, 1, 0, 2, 1, 2, "stone_bricks")
            out2 = tmp / "Vanilla"
            r2 = ww.write_world(plain, out2, "Vanilla", chunks=range(6, 8))
            self.assertEqual(r2["mod_blocks_total"], 0)
            self.assertEqual(r2["requires_mods"], [])
            self.assertNotIn("FML", nbtlib.load(out2 / "level.dat"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
