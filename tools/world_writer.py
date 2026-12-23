"""Offline Minecraft Java Edition 1.12.2 world writer (Anvil region format).

Writes a dedicated creative superflat save directly from an AI-Builder blueprint.
No running game, mod, WorldEdit or RCON is required.  Above-ground saves use the
classic surface at y=3; a save with an underground crypt raises both the written
terrain and the superflat generator layers to y=48.  BlockLight and SkyLight are
computed by the writer, so the building and the surrounding land are readable
immediately when the save is opened.

The original 256 x 256 area remains the default for compatibility.  A caller
can request an inclusive chunk rectangle with ``chunk_bounds=(cx_min, cz_min,
cx_max, cz_max)`` or ``chunk_bounds="auto"`` to cover the complete blueprint.
Chunks are grouped by their Anvil region (32 x 32 chunks, 512 x 512 blocks) and
written to ``r.<rx>.<rz>.mca``; negative region coordinates are supported.
Lighting is solved one region at a time with a one-chunk halo of neighbouring
requested chunks, so light crosses chunk and region borders without keeping a
whole multi-region world in memory.

    python world_writer.py --design ../builds/design.json --out-world "<saves>/星穹圣殿-AI建筑"
    python world_writer.py --design ../builds/design.json --out-world "<saves>/大型建筑" --auto-chunks
"""
from __future__ import annotations

import argparse
from collections import defaultdict, deque
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import shutil
import struct
import time
from typing import Callable, Iterable
import uuid
import zlib

import numpy as np
import nbtlib
from nbtlib import (
    Byte, ByteArray, Compound, Double, Float, Int, IntArray, List, Long, Short,
    String,
)

import architect
import palette
from blueprint import Blueprint

BASE_X, BASE_Y, BASE_Z = 96, 3, 96       # blueprint local (0,0,0) -> world (legacy, no basement)
DEEP_BASE_Y = 48                         # raised surface when a blueprint contains an underground crypt
SPAWN_X, SPAWN_Y, SPAWN_Z = 120, 4, 152  # legacy grass surface, south of the entrance
DEFAULT_CHUNKS = range(0, 16)            # 256 x 256 blocks of prepared flat land
DATA_VERSION = 1343                      # Minecraft 1.12.2
WORLD_HEIGHT = 256
REGION_CHUNK_SIZE = 32                   # one Anvil region = 32 x 32 chunks = 512 x 512 blocks


def _bytearray(values: np.ndarray) -> ByteArray:
    return ByteArray(np.frombuffer(np.ascontiguousarray(values, dtype=np.uint8).tobytes(), dtype=np.int8))


def _nibbles(values: np.ndarray) -> ByteArray:
    pairs = values.reshape(-1, 2)
    return _bytearray((pairs[:, 0] & 15) | ((pairs[:, 1] & 15) << 4))


def _empty_compounds() -> List:
    return List[Compound]([])


def _section(y: int, blocks: np.ndarray, meta: np.ndarray,
             blocklight: np.ndarray | None = None,
             skylight: np.ndarray | None = None) -> Compound:
    light = np.zeros(4096, dtype=np.uint8) if blocklight is None else blocklight
    sky = np.zeros(4096, dtype=np.uint8) if skylight is None else skylight
    full = np.asarray(blocks, dtype=np.uint16)
    low = (full & 0xFF).astype(np.uint8)
    add = ((full >> 8) & 0x0F).astype(np.uint8)
    section = Compound({
        "Y": Byte(y),
        "Blocks": _bytearray(low),
        "Data": _nibbles(meta),
        "BlockLight": _nibbles(light),
        "SkyLight": _nibbles(sky),
    })
    # Legacy Anvil stores ids >= 256 in a second nibble array.  Vanilla-only
    # sections omit it, exactly like the game does; mod sections need it.
    if np.any(add):
        section["Add"] = _nibbles(add)
    return section


# Vanilla 1.12.2 blocks that actually emit light.  AI-Builder's palettes use
# sea_lantern / glowstone; the other common emitters are included so the
# writer also behaves correctly for hand-authored blueprints.
_EMISSIVE = {
    10: 15, 11: 15, 39: 15, 50: 14, 51: 15, 61: 13, 62: 13, 76: 15,
    89: 15, 90: 11, 91: 15, 94: 15, 120: 15, 122: 15, 124: 15, 138: 15,
    169: 15, 198: 15, 199: 15, 213: 15, 214: 15,
}

# Blocks that do not stop block-light.  Everything else is treated as an
# opaque cube, which keeps light inside the lantern-lit rooms and shafts.
_LIGHT_TRANSPARENT = frozenset({
    0, 6, 18, 20, 27, 28, 30, 31, 37, 38, 39, 40, 50, 51, 59, 63, 65, 66,
    68, 69, 70, 72, 75, 76, 77, 78, 79, 81, 83, 85, 90, 93, 94, 95, 101,
    102, 104, 105, 106, 107, 111, 113, 115, 117, 118, 119, 120, 122, 127,
    132, 138, 141, 142, 143, 147, 148, 149, 150, 151, 154, 157, 160, 161,
    166, 167, 169, 171, 175, 176, 177, 178, 183, 184, 185, 186, 187, 188,
    189, 190, 191, 192, 193, 194, 195, 196, 197, 198, 199, 200, 208, 210,
    211, 212, 213, 214, 215, 217, 219, 220, 221, 222, 223, 224, 225, 226,
    227, 228, 229, 230, 231, 232, 233, 234, 240, 241, 243, 244, 245, 246,
    247, 248, 249, 250, 251, 252, 255,
})


_LIGHT_TRANSPARENT_LUT = np.zeros(4096, dtype=np.uint8)
for _transparent_id in _LIGHT_TRANSPARENT:
    if 0 <= _transparent_id < len(_LIGHT_TRANSPARENT_LUT):
        _LIGHT_TRANSPARENT_LUT[_transparent_id] = 1


def _block_light_region(
    chunk_blocks: dict[tuple[int, int], np.ndarray],
) -> dict[tuple[int, int], np.ndarray]:
    """Compute saved BlockLight nibbles for a group of neighbouring chunks.

    Minecraft does not re-run its block-light engine for externally written
    chunks, so lamps would otherwise glow without illuminating the room.  This
    is the same vanilla-style flood fill as the original single-chunk solver
    (level 15 at an emitter, one less per step through a non-opaque cell), but
    the group is solved in one array so light can cross chunk and region
    borders.  Missing chunks in the bounding rectangle are opaque.

    Returns ``{(cx, cz): uint8[16, 4096]}`` using the section layout expected by
    :func:`_chunk_nbt`.
    """
    if not chunk_blocks:
        return {}
    cx0 = min(cx for cx, _ in chunk_blocks)
    cx1 = max(cx for cx, _ in chunk_blocks)
    cz0 = min(cz for _, cz in chunk_blocks)
    cz1 = max(cz for _, cz in chunk_blocks)
    nx, nz = (cx1 - cx0 + 1) * 16, (cz1 - cz0 + 1) * 16
    ny = WORLD_HEIGHT
    # Pad with an opaque shell so the flood fill needs no bounds checks.
    w, depth = nx + 2, nz + 2
    world = np.full((ny + 2, depth, w), 0xFFFF, dtype=np.uint16)
    for (cx, cz), blocks in chunk_blocks.items():
        gx = 1 + (cx - cx0) * 16
        gz = 1 + (cz - cz0) * 16
        world[1:-1, gz:gz + 16, gx:gx + 16] = (
            np.ascontiguousarray(blocks, dtype=np.uint16).reshape(ny, 16, 16)
        )

    light = bytearray((ny + 2) * depth * w)
    seeds: list[int] = []
    for block_id, emission in _EMISSIVE.items():
        ys, zs, xs = np.nonzero(world[1:-1, 1:-1, 1:-1] == block_id)
        for y, z, x in zip(ys.tolist(), zs.tolist(), xs.tolist()):
            pos = ((y + 1) * depth + (z + 1)) * w + (x + 1)
            if emission > light[pos]:
                light[pos] = emission
                seeds.append(pos)
    if not seeds:
        zero = np.zeros((16, 4096), dtype=np.uint8)
        return {coord: zero.copy() for coord in chunk_blocks}

    # IDs >= 256 (modded cubes) are opaque here, matching the original writer.
    transparent = _LIGHT_TRANSPARENT_LUT[np.minimum(world, 4095)].ravel()
    del world
    queue: deque[int] = deque(seeds)
    offsets = (-(depth * w), depth * w, -w, w, -1, 1)
    while queue:
        pos = queue.popleft()
        level = light[pos]
        if level <= 1:
            continue
        nxt = level - 1
        for offset in offsets:
            npos = pos + offset
            if light[npos] < nxt and transparent[npos]:
                light[npos] = nxt
                queue.append(npos)

    result = np.frombuffer(bytes(light), dtype=np.uint8).reshape(ny + 2, depth, w)
    result = result[1:-1, 1:-1, 1:-1]
    return {
        (cx, cz): result[:, (cz - cz0) * 16:(cz - cz0 + 1) * 16,
                        (cx - cx0) * 16:(cx - cx0 + 1) * 16].reshape(16, 4096).copy()
        for cx, cz in chunk_blocks
    }


def _block_light(blocks: np.ndarray) -> np.ndarray:
    """Backward-compatible single-chunk wrapper around :func:`_block_light_region`."""
    return _block_light_region({(0, 0): blocks})[(0, 0)]


# Amount of skylight removed when entering a block (Minecraft 1.12 block data).
# 15 is an opaque cube, 0 is fully transparent, 2 is water; leaves attenuate by
# one level.  Stairs deliberately have filter 15 in vanilla, so a stair roof
# casts shade while glass, panes, bars, fences and carpets let daylight through.
_SKY_FILTER = np.array([
    0, 15, 15, 15, 15, 15, 0, 15, 2, 2, 0, 0, 15, 15, 15, 15, 15, 15, 1, 15, 0, 15, 15, 15, 15, 15, 0, 0, 0, 0, 0, 0,
    0, 0, 0, 15, 0, 0, 0, 15, 15, 15, 15, 0, 0, 15, 0, 15, 15, 15, 0, 0, 0, 15, 0, 0, 15, 15, 15, 0, 0, 0, 0, 0,
    0, 0, 0, 15, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 15, 0, 15, 0, 15, 0, 15, 15, 15, 0, 0, 15, 0, 0, 0, 0,
    0, 15, 15, 15, 15, 0, 0, 15, 0, 0, 0, 0, 15, 15, 15, 0, 15, 0, 15, 0, 0, 0, 0, 0, 0, 15, 0, 0, 0, 0, 0, 0,
    15, 15, 0, 0, 0, 15, 15, 15, 15, 15, 0, 0, 0, 15, 15, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 15, 0, 15, 15, 0, 15, 15,
    0, 0, 15, 15, 15, 0, 0, 0, 15, 0, 15, 0, 15, 15, 15, 0, 0, 0, 0, 15, 15, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    0, 0, 0, 0, 0, 0, 15, 0, 0, 15, 15, 15, 0, 0, 15, 0, 0, 15, 15, 15, 2, 15, 15, 15, 15, 15, 0, 0, 0, 0, 0, 0,
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15,
], dtype=np.uint8)


def _sky_light_region(chunk_blocks: dict[tuple[int, int], np.ndarray]) -> dict[tuple[int, int], np.ndarray]:
    """Compute saved SkyLight nibbles for a group of neighbouring chunks.

    Daylight is traced down each column (15 in open air, attenuated by water,
    leaves and opaque blocks), then a vanilla-style flood fill spreads the
    remaining light sideways and upward.  Neighbouring chunks are solved in one
    array so a window, tree or roof near a chunk border does not lose its light.

    Returns ``{(cx, cz): uint8[16, 4096]}`` in the same section layout as
    :func:`_block_light`.
    """
    if not chunk_blocks:
        return {}
    cx0 = min(cx for cx, _ in chunk_blocks)
    cx1 = max(cx for cx, _ in chunk_blocks)
    cz0 = min(cz for _, cz in chunk_blocks)
    cz1 = max(cz for _, cz in chunk_blocks)
    nx, nz = (cx1 - cx0 + 1) * 16, (cz1 - cz0 + 1) * 16
    ny = 256
    world = np.full((ny, nz, nx), 0xFFFF, dtype=np.uint16)  # missing chunks: opaque
    for (cx, cz), blocks in chunk_blocks.items():
        gx, gz = (cx - cx0) * 16, (cz - cz0) * 16
        world[:, gz:gz + 16, gx:gx + 16] = blocks.reshape(16, 16, 16, 16).transpose(0, 1, 2, 3).reshape(ny, 16, 16)
    # The vanilla table covers ids 0..255.  Mod cubes/pillars (and the opaque
    # padding sentinel 0xFFFF) are full opaque blocks and filter all skylight;
    # clamping the lookup to 255 selects exactly that filter value.
    filt = _SKY_FILTER[np.minimum(world, 255)]
    del world

    # Direct sunlight: propagate from the top of each column downwards.  An
    # unobstructed level-15 beam is free; any attenuation makes it a normal
    # diminishing light that loses at least one level per block.
    sky = np.zeros((ny, nz, nx), dtype=np.uint8)
    level = np.full((nz, nx), 15, dtype=np.uint8)
    for y in range(ny - 1, -1, -1):
        f = filt[y]
        straight = (level == 15) & (f == 0)
        step = np.maximum(f, 1).astype(np.int16)
        reduced = np.maximum(level.astype(np.int16) - step, 0).astype(np.uint8)
        level = np.where(straight, np.uint8(15), reduced)
        sky[y] = level
    del level

    # Pad with an opaque shell so the flood fill needs no bounds checks.
    w = nx + 2
    ww = w * w
    depth = nz + 2
    sky_pad = np.zeros((ny + 2, depth, w), dtype=np.uint8)
    sky_pad[1:-1, 1:-1, 1:-1] = sky
    filt_pad = np.full((ny + 2, depth, w), 15, dtype=np.uint8)
    filt_pad[1:-1, 1:-1, 1:-1] = filt
    del sky, filt
    light = bytearray(sky_pad.tobytes())
    filter_bytes = bytearray(filt_pad.tobytes())

    # Only sources that can actually brighten a neighbour need to enter the
    # queue.  On open terrain that is just the rim around roofs, trees and
    # window openings instead of millions of already-maximal sky cells.
    def can_improve(src: np.ndarray, dest: np.ndarray, dest_filter: np.ndarray) -> np.ndarray:
        candidate = src.astype(np.int16) - np.maximum(dest_filter, 1).astype(np.int16)
        return (dest_filter < 15) & (src > 1) & (candidate > dest)

    seed = np.zeros((ny + 2, depth, w), dtype=bool)
    # Downward: a level-15 beam through transparent blocks stays 15.  Direct
    # columns already have that value, so ordinary candidate checks suffice.
    seed[:-2, 1:-1, 1:-1] |= can_improve(sky_pad[:-2, 1:-1, 1:-1], sky_pad[1:-1, 1:-1, 1:-1], filt_pad[1:-1, 1:-1, 1:-1])
    seed[2:, 1:-1, 1:-1] |= can_improve(sky_pad[2:, 1:-1, 1:-1], sky_pad[1:-1, 1:-1, 1:-1], filt_pad[1:-1, 1:-1, 1:-1])
    seed[1:-1, :-2, 1:-1] |= can_improve(sky_pad[1:-1, :-2, 1:-1], sky_pad[1:-1, 1:-1, 1:-1], filt_pad[1:-1, 1:-1, 1:-1])
    seed[1:-1, 2:, 1:-1] |= can_improve(sky_pad[1:-1, 2:, 1:-1], sky_pad[1:-1, 1:-1, 1:-1], filt_pad[1:-1, 1:-1, 1:-1])
    seed[1:-1, 1:-1, :-2] |= can_improve(sky_pad[1:-1, 1:-1, :-2], sky_pad[1:-1, 1:-1, 1:-1], filt_pad[1:-1, 1:-1, 1:-1])
    seed[1:-1, 1:-1, 2:] |= can_improve(sky_pad[1:-1, 1:-1, 2:], sky_pad[1:-1, 1:-1, 1:-1], filt_pad[1:-1, 1:-1, 1:-1])
    stack = np.flatnonzero(seed.ravel(order="C")).tolist()
    del seed, sky_pad, filt_pad

    # Iterative relaxation.  Light only ever increases, and a cell is revisited
    # whenever a brighter neighbour reaches it, so arrival order is irrelevant.
    while stack:
        pos = stack.pop()
        src = light[pos]
        if src <= 1:
            continue
        # Down, up, north, south, west, east.
        for npos, down in ((pos - ww, True), (pos + ww, False), (pos - w, False),
                           (pos + w, False), (pos - 1, False), (pos + 1, False)):
            f = filter_bytes[npos]
            if f == 15:
                continue
            candidate = 15 if down and src == 15 and f == 0 else src - (f if f > 1 else 1)
            if candidate > light[npos]:
                light[npos] = candidate
                stack.append(npos)

    result = np.frombuffer(bytes(light), dtype=np.uint8).reshape(ny + 2, depth, w)[1:-1, 1:-1, 1:-1].copy()
    return {
        (cx, cz): result[:, (cz - cz0) * 16:(cz - cz0 + 1) * 16,
                        (cx - cx0) * 16:(cx - cx0 + 1) * 16].reshape(16, 4096).copy()
        for cx, cz in chunk_blocks
    }


def _base_y(bp: Blueprint) -> int:
    return DEEP_BASE_Y if bp.y_min < 0 else BASE_Y


def _chunk_arrays(bp: Blueprint, cx: int, cz: int, base_y: int,
                 base_x: int = BASE_X, base_z: int = BASE_Z) -> tuple[np.ndarray, np.ndarray]:
    """Materialize full (possibly modded, >255) block IDs and metadata for one chunk.

    Only the slice of the dense blueprint that overlaps this chunk is inspected,
    instead of scanning every block of the blueprint once per chunk.  The world
    origin can be moved with ``base_x``/``base_z``; negative coordinates work.
    """
    blocks = np.zeros((16, 4096), dtype=np.uint16)
    meta = np.zeros((16, 4096), dtype=np.uint8)
    # Legacy saves keep vanilla's 4-layer superflat.  A save with a crypt has a
    # raised grass surface and thick stone/dirt strata so there is real earth
    # to dig rooms into below the building.
    if base_y == BASE_Y:
        for y, block_id in ((0, 7), (1, 3), (2, 3), (3, 2)):
            blocks[0, y * 256:(y + 1) * 256] = block_id
    else:
        blocks[0, 0:256] = 7
        for y in range(1, base_y):
            block_id = 1 if y < base_y - 4 else 3
            blocks[y >> 4, (y & 15) * 256:((y & 15) + 1) * 256] = block_id
        blocks[base_y >> 4, (base_y & 15) * 256:((base_y & 15) + 1) * 256] = 2

    # Local blueprint coordinate range overlapping this world chunk.
    xlo, xhi = max(0, cx * 16 - base_x), min(bp.sx - 1, cx * 16 + 15 - base_x)
    zlo, zhi = max(0, cz * 16 - base_z), min(bp.sz - 1, cz * 16 + 15 - base_z)
    if xlo > xhi or zlo > zhi:
        return blocks, meta

    def paint(mask_source: np.ndarray, carve: bool) -> None:
        lx, iy, lz = np.nonzero(mask_source)
        if len(lx) == 0:
            return
        wx = base_x + xlo + lx
        wy = base_y + bp.y_min + iy
        wz = base_z + zlo + lz
        if wy.min() < 0 or wy.max() >= WORLD_HEIGHT:
            raise ValueError(
                f"Blueprint blocks map to world y={int(wy.min())}..{int(wy.max())}; "
                f"Minecraft 1.12.2 requires world y in 0..{WORLD_HEIGHT - 1} "
                f"(base_y={base_y}, local y={bp.y_min}..{bp.y_max})"
            )
        idx = ((wy & 15) << 8) | ((wz & 15) << 4) | (wx & 15)
        sections = wy >> 4
        if carve:
            blocks[sections, idx] = 0
            meta[sections, idx] = 0
        else:
            packed = mask_source[lx, iy, lz].astype(np.uint16)
            blocks[sections, idx] = packed >> 4
            meta[sections, idx] = (packed & 15).astype(np.uint8)

    block_slice = bp.blocks[xlo:xhi + 1, :, zlo:zhi + 1]
    paint(block_slice, carve=False)
    # Underground air is an explicit excavation, not an untouched solid cell.
    paint(bp.carved[xlo:xhi + 1, :, zlo:zhi + 1], carve=True)
    return blocks, meta


def _chunk_nbt(bp: Blueprint, cx: int, cz: int, stamp: int, base_y: int = BASE_Y,
               arrays: tuple[np.ndarray, np.ndarray] | None = None,
               skylight: np.ndarray | None = None,
               blocklight: np.ndarray | None = None,
               base_x: int = BASE_X, base_z: int = BASE_Z) -> Compound:
    """Build one complete 16x16x256 chunk, including lit superflat ground."""
    blocks, meta = _chunk_arrays(bp, cx, cz, base_y, base_x, base_z) if arrays is None else arrays
    if skylight is None:
        skylight = _sky_light_region({(cx, cz): blocks})[(cx, cz)]

    heightmap = np.zeros(256, dtype=np.int32)
    for z in range(16):
        for x in range(16):
            column = blocks[:, (z << 4) | x::256]  # not used; explicit y scan below is clearer
            top = 0
            for y in range(255, -1, -1):
                if blocks[y >> 4, ((y & 15) << 8) | (z << 4) | x] != 0:
                    top = y + 1
                    break
            heightmap[(z << 4) | x] = top

    if blocklight is None:
        blocklight = _block_light(blocks)
    sections = List[Compound]([_section(y, blocks[y], meta[y], blocklight[y], skylight[y]) for y in range(16)])
    level = Compound({
        "xPos": Int(cx),
        "zPos": Int(cz),
        "LastUpdate": Long(stamp),
        "LightPopulated": Byte(1),
        "TerrainPopulated": Byte(1),
        "Biomes": _bytearray(np.ones(256, dtype=np.uint8)),  # plains
        "InhabitedTime": Long(0),
        "HeightMap": IntArray(heightmap),
        "Sections": sections,
        "Entities": _empty_compounds(),
        "TileEntities": _empty_compounds(),
        "TileTicks": _empty_compounds(),
        "LiquidTicks": _empty_compounds(),
    })
    return Compound({"Level": level, "DataVersion": Int(DATA_VERSION)})


def chunk_bounds_for_blocks(x0: int, z0: int, x1: int, z1: int,
                            margin_chunks: int = 0) -> tuple[int, int, int, int]:
    """Return inclusive ``(cx_min, cz_min, cx_max, cz_max)`` covering world blocks.

    World block coordinates are inclusive.  ``margin_chunks`` adds extra chunks
    on every side (for example one chunk of flat land around a building).
    """
    if x0 > x1 or z0 > z1:
        raise ValueError("Block bounds must satisfy x0 <= x1 and z0 <= z1")
    if isinstance(margin_chunks, bool) or not isinstance(margin_chunks, (int, np.integer)) or margin_chunks < 0:
        raise ValueError("margin_chunks must be a non-negative integer")
    margin = int(margin_chunks)
    return (x0 // 16 - margin, z0 // 16 - margin,
            x1 // 16 + margin, z1 // 16 + margin)


def _region_of(cx: int, cz: int) -> tuple[int, int]:
    return cx // REGION_CHUNK_SIZE, cz // REGION_CHUNK_SIZE


def _resolve_chunk_coords(bp: Blueprint | None, chunks=None, chunk_bounds=None, *,
                          base_x: int = BASE_X, base_z: int = BASE_Z,
                          margin_chunks: int = 0) -> list[tuple[int, int]]:
    """Resolve the legacy square ``chunks`` argument or the new chunk rectangle.

    ``chunk_bounds`` is an inclusive ``(cx_min, cz_min, cx_max, cz_max)`` tuple,
    or ``"auto"`` to cover the complete blueprint footprint.  The legacy
    ``chunks=range(a, b)`` form keeps its original meaning: the Cartesian
    product of the listed chunk indices on both axes.
    """
    if chunks is not None and chunk_bounds is not None:
        raise ValueError("Pass either chunks= or chunk_bounds=, not both")
    if chunks is None and chunk_bounds is None:
        chunks = DEFAULT_CHUNKS
    if chunk_bounds is not None:
        if chunk_bounds == "auto":
            if bp is None:
                raise ValueError("chunk_bounds='auto' needs a blueprint")
            bounds = chunk_bounds_for_blocks(
                base_x, base_z, base_x + bp.sx - 1, base_z + bp.sz - 1, margin_chunks
            )
        else:
            if margin_chunks:
                raise ValueError("margin_chunks is only supported with chunk_bounds='auto'")
            try:
                values = tuple(chunk_bounds)
            except TypeError as exc:
                raise ValueError("chunk_bounds must be (cx_min, cz_min, cx_max, cz_max) or 'auto'") from exc
            if len(values) != 4 or any(isinstance(v, bool) or not isinstance(v, (int, np.integer)) for v in values):
                raise ValueError("chunk_bounds must contain four integers: (cx_min, cz_min, cx_max, cz_max)")
            bounds = tuple(int(v) for v in values)
        cx0, cz0, cx1, cz1 = bounds
        if cx0 > cx1 or cz0 > cz1:
            raise ValueError(f"Invalid chunk_bounds {bounds}: minima must not exceed maxima")
        return [(cx, cz) for cz in range(cz0, cz1 + 1) for cx in range(cx0, cx1 + 1)]

    values = list(chunks)
    if not values:
        raise ValueError("chunks must not be empty")
    if all(isinstance(v, (int, np.integer)) and not isinstance(v, bool) for v in values):
        indices = sorted({int(v) for v in values})
        return [(cx, cz) for cz in indices for cx in indices]
    if all(isinstance(v, (tuple, list)) and len(v) == 2 and
           all(isinstance(n, (int, np.integer)) and not isinstance(n, bool) for n in v) for v in values):
        return sorted({(int(v[0]), int(v[1])) for v in values}, key=lambda p: (p[1], p[0]))
    raise TypeError("chunks must be an iterable of chunk indices or (cx, cz) pairs")


def _validate_base_y(base_y: int) -> int:
    if isinstance(base_y, bool) or not isinstance(base_y, (int, np.integer)):
        raise ValueError("base_y must be an integer")
    value = int(base_y)
    if value != BASE_Y and not (6 <= value <= 250):
        raise ValueError("base_y must be 3 (legacy flat) or between 6 and 250 (raised terrain)")
    return value


def _nbt_bytes(nbt) -> bytes:
    if isinstance(nbt, Compound):
        nbt = nbtlib.File(nbt, gzipped=False, root_name="")
    raw = nbt.write_to_bytes() if hasattr(nbt, "write_to_bytes") else None
    if raw is None:
        buf = io.BytesIO()
        nbt.write(buf)
        raw = buf.getvalue()
    return raw


def _write_region_file(path: Path, records: Iterable[tuple[int, int, Compound]],
                       stamp: int, region_coords: tuple[int, int]) -> dict:
    """Write one Anvil region incrementally: header first, then 4 KiB sectors."""
    path.parent.mkdir(parents=True, exist_ok=True)
    locations = bytearray(4096)
    timestamps = bytearray(4096)
    sector = 2  # header occupies the first two sectors
    chunk_count = 0
    with open(path, "wb") as f:
        f.write(b"\x00" * 8192)
        for cx, cz, nbt in records:
            raw = _nbt_bytes(nbt)
            compressed = zlib.compress(raw, 6)
            entry = struct.pack(">I", len(compressed) + 1) + b"\x02" + compressed
            entry += b"\x00" * ((-len(entry)) % 4096)
            sectors = len(entry) // 4096
            if sectors > 255:
                raise ValueError(f"Chunk {cx},{cz} too large for Anvil location table ({sectors} sectors)")
            if sector >= (1 << 24):
                raise ValueError("Region file exceeds the Anvil 24-bit sector offset limit")
            f.seek(sector * 4096)
            f.write(entry)
            index = (cx & 31) + (cz & 31) * 32
            struct.pack_into(">I", locations, index * 4, (sector << 8) | sectors)
            struct.pack_into(">I", timestamps, index * 4, stamp)
            sector += sectors
            chunk_count += 1
        f.seek(0)
        f.write(locations)
        f.write(timestamps)
    return {
        "file": str(path), "region": [region_coords[0], region_coords[1]],
        "chunks": chunk_count, "sectors": sector, "bytes": sector * 4096,
    }


def _write_region_group(path: Path, bp: Blueprint, core_coords: list[tuple[int, int]],
                        requested: set[tuple[int, int]], base_y: int,
                        base_x: int, base_z: int, stamp: int) -> dict:
    """Solve one region's chunks with a one-chunk halo, then serialize the core."""
    region_coords = _region_of(*core_coords[0])
    # Only requested chunks are materialized.  Chunks outside the requested
    # area keep the original writer's opaque-padding semantics at the outer rim.
    solve_coords = set(core_coords)
    for cx, cz in core_coords:
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                neighbour = (cx + dx, cz + dz)
                if neighbour in requested:
                    solve_coords.add(neighbour)
    ordered = sorted(solve_coords, key=lambda p: (p[1], p[0]))
    arrays = {coord: _chunk_arrays(bp, coord[0], coord[1], base_y, base_x, base_z) for coord in ordered}
    block_arrays = {coord: value[0] for coord, value in arrays.items()}
    skylights = _sky_light_region(block_arrays)
    blocklights = _block_light_region(block_arrays)

    def records():
        for cx, cz in core_coords:
            nbt = _chunk_nbt(
                bp, cx, cz, stamp, base_y, arrays[(cx, cz)],
                skylights[(cx, cz)], blocklights[(cx, cz)], base_x, base_z,
            )
            yield cx, cz, nbt

    return _write_region_file(path, records(), stamp, region_coords)


def write_regions(region_dir: str | Path, bp: Blueprint, *, chunks=None, chunk_bounds=None,
                  base_y: int | None = None, base_x: int = BASE_X, base_z: int = BASE_Z,
                  margin_chunks: int = 0,
                  progress: Callable[[dict], None] | None = None) -> dict:
    """Write a chunk rectangle to one or more Anvil region files.

    ``chunk_bounds`` is inclusive ``(cx_min, cz_min, cx_max, cz_max)`` or
    ``"auto"``.  Files are named ``r.<rx>.<rz>.mca`` under ``region_dir``.  Each
    region is solved and serialized independently with a one-chunk halo, so peak
    memory is bounded by one region's working set rather than the whole world.
    ``progress`` receives ``region_start`` / ``region_done`` event dictionaries.
    """
    resolved_base_y = _validate_base_y(_base_y(bp) if base_y is None else base_y)
    coords = _resolve_chunk_coords(
        bp, chunks, chunk_bounds, base_x=base_x, base_z=base_z, margin_chunks=margin_chunks
    )
    groups: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    for cx, cz in coords:
        groups[_region_of(cx, cz)].append((cx, cz))
    requested = set(coords)
    region_dir = Path(region_dir)
    region_dir.mkdir(parents=True, exist_ok=True)
    stamp = int(time.time())
    files: list[dict] = []
    ordered_regions = sorted(groups)
    for index, (rx, rz) in enumerate(ordered_regions):
        core = sorted(groups[(rx, rz)], key=lambda p: (p[1], p[0]))
        event = {"region": [rx, rz], "index": index + 1, "total": len(ordered_regions),
                 "chunks": len(core), "completed_chunks": sum(f["chunks"] for f in files)}
        if progress:
            progress({"phase": "region_start", **event})
        info = _write_region_group(
            region_dir / f"r.{rx}.{rz}.mca", bp, core, requested, resolved_base_y,
            base_x, base_z, stamp,
        )
        files.append(info)
        if progress:
            progress({"phase": "region_done", **event, "completed_chunks": event["completed_chunks"] + info["chunks"]})
    return {
        "regions": files,
        "region_count": len(files),
        "chunks": sum(item["chunks"] for item in files),
        "sectors": sum(item["sectors"] for item in files),
        "bytes": sum(item["bytes"] for item in files),
        "chunk_bounds": [min(cx for cx, _ in coords), min(cz for _, cz in coords),
                         max(cx for cx, _ in coords), max(cz for _, cz in coords)],
    }


def write_region(path: str | Path, bp: Blueprint, chunks=None, base_y: int = BASE_Y, *,
                 chunk_bounds=None, base_x: int = BASE_X, base_z: int = BASE_Z) -> dict:
    """Serialize chunks into one region file (backward-compatible single-region API).

    ``chunks`` keeps its legacy meaning (a square range of chunk indices).
    New callers may pass an inclusive ``chunk_bounds`` rectangle instead.  All
    selected chunks must belong to one Anvil region; use :func:`write_regions`
    for a larger area spanning multiple regions.
    """
    path = Path(path)
    resolved_base_y = _validate_base_y(base_y)
    coords = _resolve_chunk_coords(
        bp, chunks, chunk_bounds, base_x=base_x, base_z=base_z
    )
    regions = {_region_of(cx, cz) for cx, cz in coords}
    if len(regions) != 1:
        raise ValueError(
            f"Selected chunks span {len(regions)} Anvil regions; use write_regions() for multi-region output"
        )
    rx, rz = next(iter(regions))
    parts = path.name.split(".")
    if len(parts) == 4 and parts[0] == "r" and parts[3] == "mca":
        try:
            name_region = (int(parts[1]), int(parts[2]))
        except ValueError:
            name_region = None
        if name_region is not None and name_region != (rx, rz):
            raise ValueError(f"Region file {path.name} does not match chunk region r.{rx}.{rz}.mca")
    core = sorted(coords, key=lambda p: (p[1], p[0]))
    return _write_region_group(path, bp, core, set(coords), resolved_base_y,
                               base_x, base_z, int(time.time()))


def _flat_generator_options(base_y: int) -> str:
    """Superflat preset whose layers match the terrain written by this module.

    The generated land outside the prepared region must be at the same height
    as the written land; otherwise vanilla generates a 45-block drop around a
    raised crypt save (and those low, distant chunks read as a dark rim from
    above).  The 1.12 preset syntax is ``version;layers;biome;structures``.
    """
    if base_y == BASE_Y:
        return "3;minecraft:bedrock,2*minecraft:dirt,minecraft:grass;1;"
    if base_y < 4:
        raise ValueError(f"Unsupported superflat surface height: {base_y}")
    return f"3;minecraft:bedrock,{base_y - 5}*minecraft:stone,4*minecraft:dirt,minecraft:grass;1;"


def _fresh_player(spawn_y: int = SPAWN_Y, spawn_x: int = SPAWN_X,
                  spawn_z: int = SPAWN_Z) -> Compound:
    most = (uuid.uuid4().int >> 64) & ((1 << 64) - 1)
    least = uuid.uuid4().int & ((1 << 64) - 1)
    signed = lambda v: v - (1 << 64) if v >= (1 << 63) else v
    attributes = List[Compound]([
        Compound({"Name": String("generic.maxHealth"), "Base": Double(20.0)}),
        Compound({"Name": String("generic.knockbackResistance"), "Base": Double(0.0)}),
        Compound({"Name": String("generic.movementSpeed"), "Base": Double(0.10000000149011612)}),
        Compound({"Name": String("generic.armor"), "Base": Double(0.0)}),
        Compound({"Name": String("generic.armorToughness"), "Base": Double(0.0)}),
        Compound({"Name": String("generic.attackDamage"), "Base": Double(1.0)}),
        Compound({"Name": String("generic.attackSpeed"), "Base": Double(4.0)}),
        Compound({"Name": String("generic.luck"), "Base": Double(0.0)}),
    ])
    abilities = Compound({
        "invulnerable": Byte(1), "mayfly": Byte(1), "instabuild": Byte(1),
        "walkSpeed": Float(0.10000000149011612), "mayBuild": Byte(1), "flying": Byte(0),
        "flySpeed": Float(0.05000000074505806),
    })
    return Compound({
        "UUIDMost": Long(signed(most)), "UUIDLeast": Long(signed(least)),
        "playerGameType": Int(1), "Dimension": Int(0),
        "Pos": List[Double]([Double(spawn_x + 0.5), Double(float(spawn_y)), Double(spawn_z + 0.5)]),
        "Motion": List[Double]([Double(0.0), Double(0.0), Double(0.0)]),
        "Rotation": List[Float]([Float(180.0), Float(0.0)]),  # facing north, toward the temple
        "OnGround": Byte(1), "FallDistance": Float(0.0), "FallFlying": Byte(0),
        "Invulnerable": Byte(0), "PortalCooldown": Int(0), "Fire": Short(-20),
        "Air": Short(300), "DeathTime": Short(0), "HurtTime": Short(0), "HurtByTimestamp": Int(0),
        "Health": Float(20.0), "AbsorptionAmount": Float(0.0), "foodLevel": Int(20),
        "foodSaturationLevel": Float(5.0), "foodExhaustionLevel": Float(0.0), "foodTickTimer": Int(0),
        "XpLevel": Int(0), "XpP": Float(0.0), "XpTotal": Int(0), "XpSeed": Int(0), "Score": Int(0),
        "Inventory": _empty_compounds(), "EnderItems": _empty_compounds(), "ActiveEffects": _empty_compounds(),
        "Attributes": attributes, "abilities": abilities,
        "SpawnX": Int(spawn_x), "SpawnY": Int(spawn_y), "SpawnZ": Int(spawn_z), "SpawnForced": Byte(1),
        "SleepTimer": Short(0), "Sleeping": Byte(0), "SelectedItemSlot": Int(0),
        "seenCredits": Byte(0), "DataVersion": Int(DATA_VERSION),
    })


FORGE_REGISTRY_TEMPLATE = Path(__file__).with_name("forge_world_registry.nbt")


def _level_nbt(world_name: str, now_ms: int, spawn_y: int = SPAWN_Y, base_y: int = BASE_Y,
               forge_snapshot: Path | None = None, spawn_x: int = SPAWN_X,
               spawn_z: int = SPAWN_Z) -> nbtlib.File:
    gamerules = {
        "doTileDrops": "true", "doFireTick": "false", "gameLoopFunction": "-",
        "maxCommandChainLength": "65536", "reducedDebugInfo": "false", "naturalRegeneration": "true",
        "disableElytraMovementCheck": "false", "doMobLoot": "false", "announceAdvancements": "false",
        "keepInventory": "true", "doEntityDrops": "true", "doLimitedCrafting": "false",
        "mobGriefing": "false", "randomTickSpeed": "0", "commandBlockOutput": "true",
        "spawnRadius": "0", "doMobSpawning": "false", "maxEntityCramming": "24",
        "logAdminCommands": "true", "spectatorsGenerateChunks": "true", "doWeatherCycle": "false",
        "sendCommandFeedback": "true", "doDaylightCycle": "false", "showDeathMessages": "true",
    }
    data = Compound({
        "RandomSeed": Long(20261221),
        "generatorName": String("flat"),
        "generatorVersion": Int(3),
        "generatorOptions": String(_flat_generator_options(base_y)),
        "Version": Compound({"Snapshot": Byte(0), "Id": Int(1343), "Name": String("1.12.2")}),
        "DataVersion": Int(DATA_VERSION), "version": Int(19133),
        "LevelName": String(world_name), "LastPlayed": Long(now_ms),
        "GameType": Int(1), "hardcore": Byte(0), "Difficulty": Byte(0), "DifficultyLocked": Byte(0),
        "allowCommands": Byte(1), "MapFeatures": Byte(1), "initialized": Byte(1),
        "Time": Long(6000), "DayTime": Long(6000),  # bright noon, daylight cycle frozen
        "clearWeatherTime": Int(1000000), "raining": Byte(0), "rainTime": Int(1000000),
        "thundering": Byte(0), "thunderTime": Int(1000000),
        "SpawnX": Int(spawn_x), "SpawnY": Int(spawn_y), "SpawnZ": Int(spawn_z), "SizeOnDisk": Long(0),
        "BorderCenterX": Double(0.0), "BorderCenterZ": Double(0.0), "BorderSize": Double(59999968.0),
        "BorderSizeLerpTarget": Double(59999968.0), "BorderSizeLerpTime": Long(0),
        "BorderDamagePerBlock": Double(0.2), "BorderSafeZone": Double(5.0),
        "BorderWarningBlocks": Double(5.0), "BorderWarningTime": Double(15.0),
        "GameRules": Compound({k: String(v) for k, v in gamerules.items()}),
        "Player": _fresh_player(spawn_y, spawn_x, spawn_z),
    })
    root = {"Data": data}
    if forge_snapshot is not None:
        # A save containing modded numeric block ids must carry Forge's world
        # registry snapshot.  The template was exported by Forge itself from a
        # world opened with the same five mods (see tools/refresh_mod_data.py).
        snapshot = nbtlib.load(forge_snapshot)
        root["FML"] = snapshot["FML"]
        root["forge"] = snapshot["forge"]
        data["ForgeDataVersion"] = Compound({"minecraft": Int(DATA_VERSION)})
    return nbtlib.File(root, gzipped=True, root_name="")


def write_world(bp: Blueprint, out_dir: str | Path, world_name: str = "星穹圣殿-AI建筑",
                overwrite: bool = False, chunks=None, *, chunk_bounds=None,
                base_x: int = BASE_X, base_z: int = BASE_Z, base_y: int | None = None,
                margin_chunks: int = 0, progress: Callable[[dict], None] | None = None) -> dict:
    """Create a complete save, writing one or more Anvil regions.

    The legacy defaults still produce the 256 x 256 prepared area at origin
    ``(96, 3, 96)`` with the spawn south of the entrance.  ``chunk_bounds`` is
    an inclusive chunk rectangle or ``"auto"`` (complete blueprint footprint
    plus ``margin_chunks``); ``chunks`` keeps the old square-range semantics.
    ``base_y=None`` selects the usual surface (3 above ground, 48 when the
    blueprint has an underground crypt).  ``progress`` is forwarded to
    :func:`write_regions`.
    """
    resolved_base_y = _validate_base_y(_base_y(bp) if base_y is None else base_y)
    # Validate the requested rectangle before touching a possibly existing save.
    coords = _resolve_chunk_coords(
        bp, chunks, chunk_bounds, base_x=base_x, base_z=base_z, margin_chunks=margin_chunks
    )
    out = Path(out_dir).resolve()
    if out.exists():
        if not overwrite:
            raise FileExistsError(f"World already exists: {out}")
        # Only ever replace a directory that looks like a Minecraft save.
        if not (out / "level.dat").is_file():
            raise RuntimeError(f"Refusing to replace non-world directory: {out}")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    try:
        counts = bp.counts()
        mod_used = sorted(name for name in counts if name in palette.MOD_BLOCKS)
        mod_blocks_used = sum(int(counts[name]) for name in mod_used)
        if mod_used and not FORGE_REGISTRY_TEMPLATE.is_file():
            raise FileNotFoundError(
                f"This blueprint uses TeamYtz Building Blocks, but Forge registry template is missing: {FORGE_REGISTRY_TEMPLATE}"
            )
        spawn_x = base_x + bp.sx // 2
        spawn_z = base_z + bp.sz + 8
        spawn_y = resolved_base_y + 1
        region_info = write_regions(
            out / "region", bp, chunks=coords, base_y=resolved_base_y,
            base_x=base_x, base_z=base_z, progress=progress,
        )
        now_ms = int(time.time() * 1000)
        _level_nbt(
            world_name, now_ms, spawn_y, resolved_base_y,
            FORGE_REGISTRY_TEMPLATE if mod_used else None, spawn_x=spawn_x, spawn_z=spawn_z,
        ).save(out / "level.dat")
    except Exception:
        # Never leave a half-written save that looks selectable in Minecraft.
        shutil.rmtree(out, ignore_errors=True)
        raise
    report = {
        "world_dir": str(out), "world_name": world_name,
        "minecraft": "1.12.2 (DataVersion 1343)",
        "generator": "superflat (layers matched to surface height), creative, noon, peaceful",
        "generator_options": _flat_generator_options(resolved_base_y), "surface_world_y": resolved_base_y,
        "skylight": "computed for written chunks; LightPopulated=1",
        "blocklight": "flood-filled across neighbouring written chunks; emitters use vanilla light levels",
        "spawn": [spawn_x + 0.5, float(spawn_y), spawn_z + 0.5], "spawn_yaw": 180.0,
        "blueprint_origin": [base_x, resolved_base_y, base_z], "building_world_bounds": None,
        "mod_materials": [{"name": n, "zh": palette.MOD_BLOCKS[n]["zh"], "count": int(counts[n])} for n in mod_used],
        "mod_blocks_total": mod_blocks_used,
        "requires_mods": [f"{palette.MOD_META['modid']} {palette.MOD_META['version']} ({palette.MOD_META['name']})"] if mod_used else [],
        # Keep the historical single-region key for existing callers; it is
        # None only when the selected chunks genuinely span multiple regions.
        "region": region_info["regions"][0] if len(region_info["regions"]) == 1 else None,
        "regions": region_info["regions"], "region_count": region_info["region_count"],
        "written_chunks": region_info["chunks"], "written_sectors": region_info["sectors"],
        "written_bytes": region_info["bytes"], "chunk_bounds": region_info["chunk_bounds"],
        "written_at": datetime.now(timezone.utc).isoformat(),
    }
    bounds = bp.bounds()
    if bounds:
        x0, y0, z0, x1, y1, z1 = bounds
        report["building_world_bounds"] = [base_x + x0, resolved_base_y + y0, base_z + z0,
                                           base_x + x1, resolved_base_y + y1, base_z + z1]
        report["underground_floor_world_y"] = resolved_base_y + y0
        report["surface_world_y"] = resolved_base_y
    return report


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--design", required=True, help="design.json produced by the local model")
    ap.add_argument("--out-world", required=True)
    ap.add_argument("--name", default="星穹圣殿-AI建筑")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--auto-chunks", action="store_true",
                    help="cover the complete blueprint footprint instead of the legacy 256x256 area")
    ap.add_argument("--chunk-bounds", nargs=4, type=int, metavar=("CX_MIN", "CZ_MIN", "CX_MAX", "CZ_MAX"),
                    help="explicit inclusive chunk rectangle; mutually exclusive with --auto-chunks")
    ap.add_argument("--margin-chunks", type=int, default=0,
                    help="extra flat-land chunks on each side when --auto-chunks is used")
    ap.add_argument("--base-x", type=int, default=BASE_X, help="world x of blueprint local x=0")
    ap.add_argument("--base-z", type=int, default=BASE_Z, help="world z of blueprint local z=0")
    ap.add_argument("--base-y", type=int, default=None,
                    help="world y of blueprint local y=0 (default: 3, or 48 with a crypt)")
    args = ap.parse_args()
    if args.auto_chunks and args.chunk_bounds is not None:
        ap.error("--auto-chunks and --chunk-bounds are mutually exclusive")
    if args.margin_chunks and not args.auto_chunks:
        ap.error("--margin-chunks requires --auto-chunks")
    if args.margin_chunks < 0:
        ap.error("--margin-chunks must be non-negative")
    design = json.loads(Path(args.design).read_text(encoding="utf-8"))
    bp, _ = architect.compile_design(design)
    chunk_bounds = "auto" if args.auto_chunks else args.chunk_bounds
    report = write_world(
        bp, args.out_world, args.name, args.overwrite, chunk_bounds=chunk_bounds,
        margin_chunks=args.margin_chunks, base_x=args.base_x, base_z=args.base_z, base_y=args.base_y,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
