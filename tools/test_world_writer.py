"""Regression tests for the offline world writer (run: python tools/test_world_writer.py)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

import world_writer as ww
from blueprint import Blueprint


def _value(array: np.ndarray, wx: int, wy: int, wz: int) -> int:
    """Read one nibble from a per-chunk sky array at world coordinates."""
    cx, cz = wx // 16, wz // 16
    lx, lz = wx % 16, wz % 16
    return int(array[cx, cz][wy >> 4, ((wy & 15) << 8) | (lz << 4) | lx])


class SkyLightTests(unittest.TestCase):
    def test_open_land_is_lit_and_earth_is_dark(self):
        bp = Blueprint()
        blocks, _ = ww._chunk_arrays(bp, 0, 0, ww.DEEP_BASE_Y)
        sky = ww._sky_light_region({(0, 0): blocks})[(0, 0)]
        self.assertEqual(int(sky[15, 4095]), 15)        # top of the world (y=255, x=z=15)
        self.assertEqual(_value({(0, 0): sky}, 8, 49, 8), 15)   # air above grass
        self.assertEqual(_value({(0, 0): sky}, 8, 48, 8), 0)    # opaque grass block
        self.assertEqual(_value({(0, 0): sky}, 8, 40, 8), 0)    # solid underground
        self.assertTrue(np.all(sky <= 15))

    def test_roof_shadow_crosses_chunk_border(self):
        bp = Blueprint()
        # World x=124..135 crosses the x=127/128 border between chunks 7 and 8.
        # World z=112..143 keeps the north/south roof edges far enough away
        # that the shadow at z=127 is controlled by the east/west edges.
        bp.fill(28, 10, 16, 39, 10, 47, "stone")
        arrays = {coord: ww._chunk_arrays(bp, *coord, ww.DEEP_BASE_Y)[0]
                  for coord in ((7, 7), (8, 7), (7, 8), (8, 8))}
        skies = ww._sky_light_region(arrays)
        self.assertEqual(_value(skies, 127, 59, 127), 15)   # above the roof
        self.assertEqual(_value(skies, 127, 58, 127), 0)    # roof stone
        # Under the roof, light walks in one level per block from the open
        # edges at x=123 and x=136.  Chunk 7 receives 15-4=11 at x=127; chunk 8
        # at x=128 can only reach 10 by accepting light across the border.
        self.assertEqual(_value(skies, 127, 57, 127), 11)
        self.assertEqual(_value(skies, 128, 57, 127), 10)
        self.assertEqual(_value(skies, 130, 57, 127), 9)  # right edge is closer here

    def test_generator_preset_matches_written_surface(self):
        self.assertEqual(ww._flat_generator_options(3),
                         "3;minecraft:bedrock,2*minecraft:dirt,minecraft:grass;1;")
        preset = ww._flat_generator_options(48)
        self.assertEqual(preset, "3;minecraft:bedrock,43*minecraft:stone,4*minecraft:dirt,minecraft:grass;1;")
        layers = preset.split(";")[1].split(",")
        total = sum(int(item.split("*")[0]) if "*" in item else 1 for item in layers)
        self.assertEqual(total, 49)  # y=0..48, grass on top at y=48
        bp = Blueprint()
        blocks, _ = ww._chunk_arrays(bp, 0, 0, 48)
        for y in range(49):
            expected = 2 if y == 48 else 3 if y >= 44 else 7 if y == 0 else 1
            self.assertEqual(int(blocks[y >> 4, (y & 15) << 8]), expected, f"y={y}")

    def test_saved_chunk_has_skylight_and_populated_flag(self):
        bp = Blueprint()
        stamp = 1
        nbt = ww._chunk_nbt(bp, 0, 0, stamp, ww.DEEP_BASE_Y)
        level = nbt["Level"]
        self.assertEqual(int(level["LightPopulated"]), 1)
        self.assertEqual(int(level["TerrainPopulated"]), 1)
        section = next(s for s in level["Sections"] if int(s["Y"]) == 3)
        raw = bytes(int(v) & 255 for v in section["SkyLight"])
        self.assertEqual(len(raw), 2048)
        def nibble(wx: int, wy: int, wz: int) -> int:
            idx = ((wy & 15) << 8) | ((wz & 15) << 4) | (wx & 15)
            return (raw[idx >> 1] >> 4) if idx & 1 else (raw[idx >> 1] & 15)
        self.assertEqual(nibble(4, 60, 4), 15)
        self.assertEqual(nibble(4, 48, 4), 0)
        # BlockLight remains independent and still carries the sea lantern.
        self.assertEqual(int(level["HeightMap"][0]), 49)

    def test_region_writer_persists_lit_chunks(self):
        bp = Blueprint()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.0.0.mca"
            info = ww.write_region(path, bp, chunks=range(2), base_y=ww.DEEP_BASE_Y)
            self.assertEqual(info["chunks"], 4)
            raw = path.read_bytes()
            import io, zlib, nbtlib
            for idx in range(1024):
                entry = int.from_bytes(raw[idx * 4:idx * 4 + 4], "big")
                if not entry:
                    continue
                offset, sectors = entry >> 8, entry & 255
                start = offset * 4096
                length = int.from_bytes(raw[start:start + 4], "big")
                nbt = nbtlib.File.from_fileobj(io.BytesIO(zlib.decompress(raw[start + 5:start + 4 + length])),
                                               byteorder="big")
                level = nbt["Level"]
                self.assertEqual(int(level["LightPopulated"]), 1)
                self.assertTrue(any(any(int(v) for v in s["SkyLight"]) for s in level["Sections"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
