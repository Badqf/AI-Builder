"""Display-only checks: player-facing material names and correction notes."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import palette
import web_app


class DisplayNameTests(unittest.TestCase):
    def test_common_vanilla_materials_have_chinese_names(self):
        expected = {
            "stone_bricks": "石砖", "quartz": "石英块", "quartz_pillar": "石英柱",
            "grass": "草方块", "lapis_block": "青金石块", "gold_block": "金块",
            "prismarine": "海晶石", "prismarine_bricks": "海晶石砖", "podzol": "灰化土",
            "planks_oak": "橡木木板", "log_spruce": "云杉木原木", "glass_red": "红色染色玻璃",
        }
        for name, label in expected.items():
            self.assertEqual(palette.display_name(name), label, name)

    def test_mod_materials_keep_their_catalog_names(self):
        self.assertEqual(palette.display_name("deepslate_tiles"), "深板岩瓦")
        self.assertEqual(palette.display_name("tuff_bricks"), "凝灰岩砖")

    def test_unknown_name_falls_back_to_internal_id(self):
        self.assertEqual(palette.display_name("not_a_material"), "not_a_material")


class FriendlyWarningTests(unittest.TestCase):
    def test_roof_clamp_becomes_an_explanation_not_a_raw_log(self):
        notes = web_app._friendly_warnings(["roof_height=0 out of range [6,14], clamped to 6"])
        self.assertEqual(len(notes), 1)
        self.assertIn("屋顶高度", notes[0])
        self.assertIn("已自动调整为 6", notes[0])
        self.assertNotIn("out of range", notes[0])
        self.assertNotIn("roof_height", notes[0])

    def test_other_designer_notes_are_translated(self):
        raw = [
            "wall_height=99 out of range [12,18], clamped to 18",
            "hall_width=18 not supported, using 17",
            "unknown style 'foo'; using celestial_temple",
            "unknown roof_style 'foo'; using dome",
            "unknown towers.roof 'foo'; using cone",
            "portico omitted because twin towers occupy the front facade",
            "palette.tower was empty; using default stone_bricks",
        ]
        notes = web_app._friendly_warnings(raw)
        self.assertEqual(len(notes), len(raw))
        joined = "\n".join(notes)
        for raw_token in ("wall_height", "out of range", "not supported", "unknown", "omitted", "palette.tower"):
            self.assertNotIn(raw_token, joined)
        self.assertIn("已自动调整为 18", joined)
        self.assertIn("已自动采用最接近的 17", joined)
        self.assertIn("星穹圣殿", joined)
        self.assertIn("正门柱廊", joined)
        self.assertIn("石砖", joined)

    def test_duplicate_notes_are_merged_and_unknown_notes_survive(self):
        raw = ["roof_height=0 out of range [6,14], clamped to 6",
               "roof_height=0 out of range [6,14], clamped to 6", "something new"]
        self.assertEqual(web_app._friendly_warnings(raw)[-1], "something new")
        self.assertEqual(len(web_app._friendly_warnings(raw)), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
