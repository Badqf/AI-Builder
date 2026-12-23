"""Tests for true multi-direction isometric previews (run from tools/)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

import dsl_compile
import render_preview
from blueprint import Blueprint
from render_view_board import compose_view_board, default_subtitle, default_title


ROOT = Path(__file__).resolve().parents[1]


def _red_pixels(image) -> int:
    arr = np.asarray(image)
    red = ((arr[:, :, 3] > 0) & (arr[:, :, 0] > arr[:, :, 1] + 30)
           & (arr[:, :, 0] > arr[:, :, 2] + 30))
    return int(np.count_nonzero(red))


class RenderViewTests(unittest.TestCase):
    def test_back_view_reveals_rear_face_hidden_from_front(self):
        bp = Blueprint(4, 4, 4)
        bp.fill(0, 0, 2, 2, 2, 2, "stone_bricks")
        bp.set(1, 1, 1, "wool_red")
        front = render_preview.render_transparent(bp, supersample=1, padding=8, view="front")
        back = render_preview.render_transparent(bp, supersample=1, padding=8, view="back")
        self.assertEqual(front.size, back.size)
        self.assertEqual(_red_pixels(front), 0)
        self.assertGreater(_red_pixels(back), 0)
        self.assertNotEqual(front.tobytes(), back.tobytes())

    def test_all_four_views_render_and_invalid_view_rejected(self):
        bp = Blueprint(5, 5, 5)
        bp.fill(0, 0, 0, 2, 2, 2, "stone_bricks")
        bp.set(2, 2, 2, "gold_block")
        layers = {}
        for view in ("front", "right", "back", "left"):
            image = render_preview.render_transparent(bp, supersample=1, padding=8, view=view)
            self.assertEqual(image.mode, "RGBA")
            self.assertGreater(image.getbbox()[2] - image.getbbox()[0], 0)
            layers[view] = image.tobytes()
        self.assertEqual(len(set(layers.values())), 4)
        with self.assertRaises(ValueError):
            render_preview.render_transparent(bp, supersample=1, padding=8, view="rear")

    def test_cli_accepts_view_and_writes_reverse_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "reverse.png"
            showcase = Path(tmp) / "reverse_showcase.png"
            rc = dsl_compile.main([
                str(ROOT / "examples" / "dsl" / "twilight_belltower.mcdsl"),
                "--preview", str(png), "--showcase", str(showcase), "--view", "back",
            ])
            self.assertEqual(rc, 0)
            self.assertGreater(png.stat().st_size, 5000)
            self.assertGreater(showcase.stat().st_size, 5000)

    def test_view_board_composes_four_directional_frames(self):
        colors = {
            "front": (220, 30, 30),
            "right": (30, 200, 30),
            "back": (30, 30, 220),
            "left": (230, 200, 30),
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            frames = {}
            for view, color in colors.items():
                path = tmp_path / f"{view}.png"
                Image.new("RGB", (1000, 700), color).save(path)
                frames[view] = path
            board_path = compose_view_board(
                frames,
                tmp_path / "board.png",
                "测试展板 · 四向等轴预览",
                "同一份 70×47×60 蓝图 · 真实旋转",
            )
            self.assertTrue(board_path.exists())
            with Image.open(board_path) as board:
                self.assertEqual(board.size, (1760, 1560))
                self.assertEqual(board.mode, "RGB")
                # Each 1000x700 frame scales to 764x534 and is centred in its card.
                self.assertEqual(board.getpixel((78, 247)), colors["front"])
                self.assertEqual(board.getpixel((918, 247)), colors["right"])
                self.assertEqual(board.getpixel((78, 923)), colors["back"])
                self.assertEqual(board.getpixel((918, 923)), colors["left"])
                # Space around the frame keeps the navy card fill.
                self.assertEqual(board.getpixel((70, 180)), (16, 25, 45))

    def test_view_board_validates_frames_and_builds_default_captions(self):
        with tempfile.TemporaryDirectory() as tmp:
            frame = Path(tmp) / "one.png"
            Image.new("RGB", (40, 30), (1, 2, 3)).save(frame)
            with self.assertRaises(ValueError):
                compose_view_board({"front": frame}, Path(tmp) / "board.png", "t", "s")
            with self.assertRaises(ValueError):
                compose_view_board(
                    {key: frame for key in ("front", "right", "back", "left", "rear")},
                    Path(tmp) / "board.png", "t", "s",
                )
        report = {"name": "示例建筑", "blueprint": {"size": [70, 47, 60]}}
        self.assertEqual(default_title(report), "示例建筑 · 四向等轴预览")
        self.assertEqual(
            default_subtitle(report),
            "同一份 70×47×60 蓝图 · 由真实体素分别旋转渲染，非镜像翻转",
        )


if __name__ == "__main__":
    unittest.main()
