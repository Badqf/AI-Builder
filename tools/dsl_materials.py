"""Material whitelist and role categories for Blueprint DSL v1.

The DSL palette is symbolic.  A script may only refer to material names that
already exist in :mod:`palette`; this module narrows them further by purpose.
"""
from __future__ import annotations

from palette import BLOCKS, STAIRS


# Opaque, full-cube vanilla blocks that are safe as ordinary building blocks.
# Transparent glass, leaves, flowers, lamps and gravity powders are excluded.
_STRUCTURAL_VANILLA_IDS = {
    1, 2, 3, 4, 5, 7, 12, 13, 14, 15, 16, 17, 21, 22, 24, 41, 42, 45, 48, 49,
    56, 57, 73, 79, 80, 82, 86, 87, 88, 91, 98, 103, 112, 121, 129, 133, 152,
    153, 155, 162, 168, 170, 173, 174, 179, 201, 202, 213, 214, 215, 216, 235,
    236, 237, 238, 239, 240, 241, 242, 243, 244, 245, 246, 247, 248, 249, 250,
}

STRUCTURAL_MATERIALS = frozenset(
    name
    for name, (block_id, _meta) in BLOCKS.items()
    if block_id in _STRUCTURAL_VANILLA_IDS
)
GLASS_MATERIALS = frozenset(name for name, (block_id, _meta) in BLOCKS.items() if block_id in {20, 95})
LIGHT_MATERIALS = frozenset({"sea_lantern", "glowstone", "lit_redstone_lamp"})
CLOTH_MATERIALS = frozenset(
    name for name, (block_id, _meta) in BLOCKS.items() if block_id in {35, 159, 172, 251}
)
PLANT_MATERIALS = frozenset(
    name for name, (block_id, _meta) in BLOCKS.items() if block_id in {18, 31, 37, 38, 39, 40, 161, 175}
)
STAIR_MATERIALS = frozenset(f"stairs_{wood}" for wood in STAIRS)
FURNITURE_MATERIALS = frozenset(set(STRUCTURAL_MATERIALS) | {"bookshelf"})

MATERIAL_CATEGORIES: dict[str, frozenset[str]] = {
    "structural": STRUCTURAL_MATERIALS,
    "glass": GLASS_MATERIALS,
    "light": LIGHT_MATERIALS,
    "stair": STAIR_MATERIALS,
    "furniture": FURNITURE_MATERIALS,
    "cloth": CLOTH_MATERIALS,
    "plant": PLANT_MATERIALS,
}

# Palette role -> category.  Roles describe intended use, not only color.
ROLE_CATEGORIES: dict[str, str] = {
    "ground": "structural",
    "path": "structural",
    "wall": "structural",
    "trim": "structural",
    "accent": "structural",
    "floor": "structural",
    "roof": "structural",
    "glass": "glass",
    "rose": "glass",
    "lamp": "light",
    "stair": "stair",
    "furniture": "furniture",
    "bookshelf": "furniture",
    "cloth": "cloth",
    "plant": "plant",
}

CATEGORY_LABELS = {
    "structural": "结构/实心建筑块",
    "glass": "玻璃类",
    "light": "光源类",
    "stair": "楼梯类",
    "furniture": "家具类",
    "cloth": "布料/软装类",
    "plant": "植物类",
}


def material_category(material: str) -> str | None:
    for category, names in MATERIAL_CATEGORIES.items():
        if material in names:
            return category
    return None
