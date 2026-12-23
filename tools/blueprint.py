"""Dense voxel blueprint in legacy 1.12.2 block states."""
from __future__ import annotations

from collections import Counter
import numpy as np

import palette


class Blueprint:
    def __init__(self, size_x: int = 48, size_y: int = 64, size_z: int = 48, y_min: int = 0):
        self.sx, self.sy, self.sz = size_x, size_y, size_z
        # Local Y may be negative for underground rooms.  The dense array stays
        # zero-based; y_min maps local Y to its array index.
        self.y_min = int(y_min)
        self.y_max = self.y_min + size_y - 1
        # Packed legacy state: (numeric id << 4) | metadata
        self.blocks = np.zeros((size_x, size_y, size_z), dtype=np.uint16)
        # Cells below local y=0 that were explicitly dug out (air).  Above-ground
        # air is already air in a new world, but underground air has to carve the
        # solid earth layers when the save is written.
        self.carved = np.zeros((size_x, size_y, size_z), dtype=bool)
        self.origin = (8, 4, 8)  # world coordinate of local (0, 0, 0)
        self.stats: Counter[str] = Counter()

    def inside(self, x: int, y: int, z: int) -> bool:
        return 0 <= x < self.sx and self.y_min <= y <= self.y_max and 0 <= z < self.sz

    def set(self, x: int, y: int, z: int, material: str | int | None, overwrite: bool = True) -> bool:
        """Place a material. material=None or 'air' clears the cell.
        Returns True when the cell was modified (or would be for overwrite=False checks)."""
        if not self.inside(x, y, z):
            return False
        yi = y - self.y_min
        packed = 0 if material is None or material == "air" else (
            material if isinstance(material, (int, np.integer)) else palette.state(material)
        )
        if not overwrite and self.blocks[x, yi, z] != 0:
            return False
        # Local y=0 is the natural grass layer of a raised crypt world, so
        # clearing it must also be recorded as an excavation.
        if y <= 0:
            self.carved[x, yi, z] = packed == 0
        if self.blocks[x, yi, z] != packed:
            self.blocks[x, yi, z] = packed
            return True
        return False

    def get(self, x: int, y: int, z: int) -> int:
        if not self.inside(x, y, z):
            return 0
        return int(self.blocks[x, y - self.y_min, z])

    def fill(self, x0: int, y0: int, z0: int, x1: int, y1: int, z1: int,
             material: str | int | None, overwrite: bool = True) -> int:
        """Inclusive axis-aligned fill; automatically clips to blueprint bounds."""
        if material is None or material == "air":
            packed = 0
        else:
            packed = material if isinstance(material, (int, np.integer)) else palette.state(material)
        xa, xb = sorted((x0, x1))
        ya, yb = sorted((y0, y1))
        za, zb = sorted((z0, z1))
        xa, xb = max(0, xa), min(self.sx - 1, xb)
        ya, yb = max(self.y_min, ya), min(self.y_max, yb)
        za, zb = max(0, za), min(self.sz - 1, zb)
        if xa > xb or ya > yb or za > zb:
            return 0
        ia, ib = ya - self.y_min, yb - self.y_min
        view = self.blocks[xa:xb + 1, ia:ib + 1, za:zb + 1]
        if overwrite:
            changed = int(np.count_nonzero(view != packed))
            view[...] = packed
            if ya <= 0:
                self.carved[xa:xb + 1, ia:ib + 1, za:zb + 1] = (packed == 0)
        else:
            mask = view == 0
            if packed == 0:
                changed = 0
            else:
                changed = int(np.count_nonzero(mask))
                view[mask] = packed
                if ya <= 0:
                    self.carved[xa:xb + 1, ia:ib + 1, za:zb + 1][mask] = False
        return changed

    def fill_if_air(self, x: int, y: int, z: int, material: str) -> bool:
        return self.set(x, y, z, material, overwrite=False)

    def counts(self) -> Counter[str]:
        values, counts = np.unique(self.blocks, return_counts=True)
        result: Counter[str] = Counter()
        for value, count in zip(values.tolist(), counts.tolist()):
            if value == 0:
                continue
            # Group stairs/slabs/logs by their symbolic base where possible.
            name = palette.describe(int(value))
            if name.startswith("id"):
                # orientation-bearing states: fall back to id/meta grouping
                name = f"id{value >> 4}:meta{value & 15}"
            result[name] += int(count)
        return result

    def non_air(self) -> int:
        return int(np.count_nonzero(self.blocks))

    def bounds(self) -> tuple[int, int, int, int, int, int] | None:
        nz = np.argwhere(self.blocks != 0)
        if len(nz) == 0:
            return None
        lo = nz.min(axis=0)
        hi = nz.max(axis=0)
        return (int(lo[0]), int(lo[1]) + self.y_min, int(lo[2]),
                int(hi[0]), int(hi[1]) + self.y_min, int(hi[2]))
