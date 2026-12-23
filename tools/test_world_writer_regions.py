"""Tests for large-area and multi-region Anvil writing.

Run from the project root:  tools\\.venv\\Scripts\\python.exe tools\\test_world_writer_regions.py
"""
from __future__ import annotations

import io
from pathlib import Path
import tempfile
import unittest
import zlib

import nbtlib
import numpy as np

import world_writer as ww
from blueprint import Blueprint


def _raw(byte_array) -> bytes:
    return bytes(int(v) & 255 for v in byte_array)


def _read_region(path: Path) -> dict[tuple[int, int], nbtlib.Compound]:
    """Independently parse an Anvil region and verify its location table."""
    raw = path.read_bytes()
    self_check = len(raw) % 4096 == 0 and len(raw) >= 8192
    if not self_check:
        raise AssertionError(f"{path.name}: file size {len(raw)} is not sector aligned")
    chunks: dict[tuple[int, int], nbtlib.Compound] = {}
    for idx in range(1024):
        entry = int.from_bytes(raw[idx * 4:idx * 4 + 4], "big")
        if not entry:
            continue
        offset, sectors = entry >> 8, entry & 255
        if offset < 2 or sectors < 1 or (offset + sectors) * 4096 > len(raw):
            raise AssertionError(f"{path.name}: bad location entry {entry:#x} at {idx}")
        start = offset * 4096
        length = int.from_bytes(raw[start:start + 4], "big")
        if length < 1 or length > sectors * 4096 - 4 or raw[start + 4] != 2:
            raise AssertionError(f"{path.name}: bad zlib payload at {idx}")
        data = zlib.decompress(raw[start + 5:start + 4 + length])
        nbt = nbtlib.File.from_fileobj(io.BytesIO(data), byteorder="big")
        level = nbt["Level"]
        cx, cz = int(level["xPos"]), int(level["zPos"])
        if (cx & 31) + (cz & 31) * 32 != idx:
            raise AssertionError(f"{path.name}: chunk {cx},{cz} stored at wrong table index {idx}")
        chunks[(cx, cz)] = level
    return chunks


def _nibble(level: nbtlib.Compound, kind: str, wx: int, wy: int, wz: int) -> int:
    section = next(s for s in level["Sections"] if int(s["Y"]) == (wy >> 4))
    raw = _raw(section[kind])
    idx = ((wy & 15) << 8) | ((wz & 15) << 4) | (wx & 15)
    return (raw[idx >> 1] >> 4) if idx & 1 else (raw[idx >> 1] & 15)


def _block_id(level: nbtlib.Compound, wx: int, wy: int, wz: int) -> int:
    section = next(s for s in level["Sections"] if int(s["Y"]) == (wy >> 4))
    idx = ((wy & 15) << 8) | ((wz & 15) << 4) | (wx & 15)
    low = _raw(section["Blocks"])[idx]
    add = _raw(section["Add"])[idx] if "Add" in section else 0
    return low | (add << 8)


class RegionRangeTests(unittest.TestCase):
    def test_chunk_bounds_for_blocks_is_inclusive_and_handles_negatives(self):
        self.assertEqual(ww.chunk_bounds_for_blocks(0, 0, 511, 511), (0, 0, 31, 31))
        self.assertEqual(ww.chunk_bounds_for_blocks(512, 16, 1023, 31), (32, 1, 63, 1))
        self.assertEqual(ww.chunk_bounds_for_blocks(-16, -16, -1, -1), (-1, -1, -1, -1))
        self.assertEqual(ww.chunk_bounds_for_blocks(-17, -17, -17, -17), (-2, -2, -2, -2))
        self.assertEqual(ww.chunk_bounds_for_blocks(0, 0, 511, 511, margin_chunks=1), (-1, -1, 32, 32))
        with self.assertRaises(ValueError):
            ww.chunk_bounds_for_blocks(5, 0, 4, 0)
        with self.assertRaises(ValueError):
            ww.chunk_bounds_for_blocks(0, 0, 1, 1, margin_chunks=-1)

    def test_auto_bounds_cover_large_blueprint_and_margin(self):
        bp = Blueprint(size_x=300, size_y=64, size_z=300)
        coords = ww._resolve_chunk_coords(bp, chunk_bounds="auto")
        # World footprint 96..395 -> chunks 6..24 inclusive on both axes.
        self.assertEqual(len(coords), 19 * 19)
        self.assertEqual((min(c[0] for c in coords), max(c[0] for c in coords)), (6, 24))
        with_margin = ww._resolve_chunk_coords(bp, chunk_bounds="auto", margin_chunks=1)
        self.assertEqual(len(with_margin), 21 * 21)
        self.assertEqual((min(c[0] for c in with_margin), max(c[0] for c in with_margin)), (5, 25))

    def test_legacy_chunks_argument_unchanged(self):
        legacy = ww._resolve_chunk_coords(Blueprint(), chunks=range(6, 10))
        self.assertEqual(len(legacy), 16)
        self.assertEqual((min(c[0] for c in legacy), max(c[0] for c in legacy)), (6, 9))
        default = ww._resolve_chunk_coords(Blueprint())
        self.assertEqual(len(default), 256)
        self.assertEqual((min(c[0] for c in default), max(c[0] for c in default)), (0, 15))

    def test_invalid_bounds_are_rejected(self):
        bp = Blueprint()
        with self.assertRaises(ValueError):
            ww._resolve_chunk_coords(bp, chunks=[0], chunk_bounds=(0, 0, 1, 1))
        with self.assertRaises(ValueError):
            ww._resolve_chunk_coords(bp, chunk_bounds=(2, 0, 1, 1))
        with self.assertRaises(ValueError):
            ww._resolve_chunk_coords(bp, chunk_bounds=(0, 0, 1))
        with self.assertRaises(ValueError):
            ww._resolve_chunk_coords(bp, chunk_bounds=(0, 0, 1, 1), margin_chunks=1)
        with self.assertRaises(ValueError):
            ww._resolve_chunk_coords(bp, chunk_bounds="auto", margin_chunks=-1)
        with self.assertRaises(ValueError):
            ww._resolve_chunk_coords(bp, chunks=[])


class MultiRegionWriterTests(unittest.TestCase):
    def test_four_regions_keep_blocks_and_cross_border_light(self):
        # World origin (500, 48, 500), footprint 28 x 28 crosses x=511/512 and
        # z=511/512, so its four chunks land in four different region files.
        bp = Blueprint(size_x=28, size_y=64, size_z=28)
        bp.set(11, 5, 11, "glowstone")       # world (511, 53, 511)
        bp.fill(9, 10, 9, 18, 10, 18, "stone")  # roof spanning both borders
        events: list[dict] = []
        with tempfile.TemporaryDirectory() as tmp:
            region_dir = Path(tmp) / "region"
            info = ww.write_regions(region_dir, bp, chunk_bounds="auto", base_y=48,
                                    base_x=500, base_z=500, progress=events.append)
            self.assertEqual(info["region_count"], 4)
            self.assertEqual(info["chunks"], 4)
            self.assertEqual(info["chunk_bounds"], [31, 31, 32, 32])
            expected_names = ["r.0.0.mca", "r.0.1.mca", "r.1.0.mca", "r.1.1.mca"]
            self.assertEqual(sorted(p.name for p in region_dir.iterdir()), expected_names)
            self.assertEqual(sum(1 for e in events if e["phase"] == "region_start"), 4)
            self.assertEqual(sum(1 for e in events if e["phase"] == "region_done"), 4)
            self.assertEqual(events[-1]["completed_chunks"], 4)
            self.assertEqual(events[-1]["index"], 4)

            saved: dict[tuple[int, int], nbtlib.Compound] = {}
            for name in expected_names:
                path = region_dir / name
                saved.update(_read_region(path))
                entry = next(r for r in info["regions"] if Path(r["file"]).name == name)
                self.assertEqual(path.stat().st_size, entry["bytes"])
                self.assertEqual(entry["sectors"] * 4096, entry["bytes"])
            coords = [(31, 31), (31, 32), (32, 31), (32, 32)]
            self.assertEqual(sorted(saved), coords)
            self.assertEqual(sum(1 for r in info["regions"] if r["chunks"] == 1), 4)

            # Independent whole-group light solve as ground truth.
            arrays = {c: ww._chunk_arrays(bp, c[0], c[1], 48, 500, 500)[0] for c in coords}
            ref_sky = ww._sky_light_region(arrays)
            ref_block = ww._block_light_region(arrays)
            for coord in coords:
                level = saved[coord]
                for section in level["Sections"]:
                    y = int(section["Y"])
                    self.assertEqual(_raw(section["SkyLight"]), _raw(ww._nibbles(ref_sky[coord][y])))
                    self.assertEqual(_raw(section["BlockLight"]), _raw(ww._nibbles(ref_block[coord][y])))

            self.assertEqual(_block_id(saved[(31, 31)], 511, 53, 511), 89)
            # The lantern at x=511,z=511 lights the adjacent region at 14 and
            # reaches the diagonally neighbouring region at 13.
            self.assertEqual(_nibble(saved[(32, 31)], "BlockLight", 512, 53, 511), 14)
            self.assertEqual(_nibble(saved[(32, 31)], "BlockLight", 513, 53, 511), 13)
            self.assertEqual(_nibble(saved[(31, 32)], "BlockLight", 511, 53, 512), 14)
            self.assertEqual(_nibble(saved[(32, 32)], "BlockLight", 512, 53, 512), 13)
            # The roof across x=511/512 is opaque and shades both regions.
            self.assertEqual(_block_id(saved[(32, 31)], 512, 58, 511), 1)
            sky_west = _nibble(saved[(31, 31)], "SkyLight", 511, 57, 511)
            sky_east = _nibble(saved[(32, 31)], "SkyLight", 512, 57, 511)
            self.assertLess(sky_west, 15)
            self.assertLess(sky_east, 15)
            self.assertGreater(sky_west, 0)
            self.assertEqual(sky_west, int(ref_sky[(31, 31)][57 >> 4, ((57 & 15) << 8) | ((511 & 15) << 4) | (511 & 15)]))

    def test_negative_world_and_region_coordinates(self):
        bp = Blueprint(size_x=20, size_y=32, size_z=20)
        bp.fill(0, 1, 0, 19, 1, 19, "stone_bricks")
        with tempfile.TemporaryDirectory() as tmp:
            region_dir = Path(tmp) / "region"
            info = ww.write_regions(region_dir, bp, chunk_bounds="auto", base_y=48,
                                    base_x=-10, base_z=-10)
            self.assertEqual(info["region_count"], 4)
            self.assertEqual(info["chunk_bounds"], [-1, -1, 0, 0])
            expected_files = {"r.-1.-1.mca", "r.-1.0.mca", "r.0.-1.mca", "r.0.0.mca"}
            self.assertEqual({p.name for p in region_dir.iterdir()}, expected_files)
            saved: dict[tuple[int, int], nbtlib.Compound] = {}
            for name in expected_files:
                saved.update(_read_region(region_dir / name))
            self.assertEqual(sorted(saved), [(-1, -1), (-1, 0), (0, -1), (0, 0)])
            self.assertEqual(_block_id(saved[(-1, -1)], -10, 49, -10), 98)
            self.assertEqual(_block_id(saved[(0, 0)], 9, 49, 9), 98)

    def test_write_world_auto_regions_custom_origin_and_spawn(self):
        bp = Blueprint(size_x=40, size_y=32, size_z=40)
        bp.set(5, 1, 5, "stone_bricks")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "CustomOrigin"
            report = ww.write_world(bp, out, "CustomOrigin", chunk_bounds="auto",
                                    base_x=1000, base_z=-40)
            self.assertEqual(report["region"], None)
            self.assertEqual(report["region_count"], 2)
            self.assertEqual(report["written_chunks"], 9)
            self.assertEqual(report["chunk_bounds"], [62, -3, 64, -1])
            self.assertEqual(sorted(Path(r["file"]).name for r in report["regions"]),
                             ["r.1.-1.mca", "r.2.-1.mca"])
            self.assertEqual(sum(r["chunks"] for r in report["regions"]), 9)
            self.assertEqual(report["blueprint_origin"], [1000, 3, -40])
            self.assertEqual(report["spawn"], [1020.5, 4.0, 8.5])
            self.assertEqual(report["building_world_bounds"], [1005, 4, -35, 1005, 4, -35])
            self.assertEqual(report["surface_world_y"], 3)
            self.assertEqual(report["written_bytes"], sum((out / "region" / name).stat().st_size
                                                          for name in ("r.1.-1.mca", "r.2.-1.mca")))
            level = nbtlib.load(out / "level.dat")["Data"]
            self.assertEqual(int(level["SpawnX"]), 1020)
            self.assertEqual(int(level["SpawnY"]), 4)
            self.assertEqual(int(level["SpawnZ"]), 8)
            self.assertEqual([float(v) for v in level["Player"]["Pos"]], [1020.5, 4.0, 8.5])
            self.assertEqual(int(level["Player"]["SpawnX"]), 1020)
            self.assertEqual(int(level["Player"]["SpawnZ"]), 8)
            saved = _read_region(out / "region" / "r.1.-1.mca")
            self.assertEqual(_block_id(saved[(62, -3)], 1005, 4, -35), 98)

    def test_write_world_legacy_defaults_report_single_region(self):
        bp = Blueprint()
        bp.set(0, 1, 0, "stone_bricks")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "Legacy"
            report = ww.write_world(bp, out, "Legacy", chunks=range(2))
            self.assertEqual(report["region_count"], 1)
            self.assertEqual(report["region"]["file"], str((out / "region" / "r.0.0.mca").resolve()))
            self.assertEqual(report["spawn"], [120.5, 4.0, 152.5])
            self.assertEqual(report["blueprint_origin"], [96, 3, 96])
            self.assertEqual(report["chunk_bounds"], [0, 0, 1, 1])
            self.assertEqual(report["written_chunks"], 4)
            self.assertEqual(len(report["regions"]), 1)

    def test_failed_write_does_not_leave_partial_save(self):
        bp = Blueprint(size_x=8, size_y=8, size_z=8)
        bp.set(0, 7, 0, "stone")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "BadHeight"
            with self.assertRaises(ValueError):
                ww.write_world(bp, out, "BadHeight", chunk_bounds=(0, 0, 0, 0),
                               base_y=250, base_x=0, base_z=0)
            self.assertFalse(out.exists())

if __name__ == "__main__":
    unittest.main(verbosity=2)
