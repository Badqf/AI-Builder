"""Deterministic architectural compiler: turns a small AI-authored design
document into a dense, buildable voxel blueprint for Minecraft 1.12.2.

The language model is the architect (concept, palette, proportions, features);
this module is the draughtsman that guarantees structural sanity, valid block
states, closed geometry and reproducible results.
"""
from __future__ import annotations

import math
from typing import Any

import palette
from blueprint import Blueprint


class DesignError(ValueError):
    pass


STYLES = ["celestial_temple", "forest_sanctuary", "royal_cathedral", "moonlit_observatory"]
ROOF_STYLES = ["dome", "gable"]
TOWER_ROOFS = ["cone", "dome", "battlement"]
PALETTE_KEYS = [
    "foundation", "wall", "wall_accent", "pillar", "trim", "floor", "roof", "roof_accent",
    "glass", "glass_accent", "light", "path", "garden_ground", "flower", "tree_leaves",
    "tower", "carpet",
]
PALETTE_DEFAULTS = dict(palette.PALETTE_DEFAULTS)
PALETTE_DEFAULTS.update({
    "tower": "stone_bricks", "carpet": "carpet_red", "roof_accent": "gold_block",
    "trim": "stone_bricks", "floor": "smooth_sandstone", "path": "stone_bricks",
    "flower": "allium", "tree_leaves": "leaves_birch", "light": "sea_lantern",
})

# Materials that the compiler knows how to place correctly for each palette slot.
_NON_CUBE_PREFIXES = ("stairs_", "slab_", "fence_", "pane_")
_GLOWING = {"sea_lantern", "glowstone", "lit_redstone_lamp"}
_GLASS = {k for k in palette.BLOCKS if k == "glass" or k.startswith("glass_")}
_FLOWERS = {
    "yellow_flower", "red_flower", "blue_orchid", "allium", "azure_bluet",
    "tulip_red", "tulip_orange", "tulip_white", "tulip_pink", "oxeye_daisy",
}
_LEAVES = {k for k in palette.BLOCKS if k.startswith("leaves_")}
_CARPETS = {k for k in palette.BLOCKS if k.startswith("carpet_")}
_GROUND = {"grass", "dirt", "coarse_dirt", "podzol"}
_NOT_CUBE = {
    "water", "torch", "ladder", "iron_bars", "tallgrass", "fern", "deadbush", "sugar_cane",
    "brown_mushroom", "red_mushroom",
}
_SOLID_CUBES = {
    k for k in palette.BLOCKS
    if not k.startswith(_NON_CUBE_PREFIXES)
    and k not in _NOT_CUBE and k not in _FLOWERS and k not in _LEAVES and k not in _CARPETS
    and k not in _GLASS and k != "glass_pane"
    # Mod stairs/slabs/doors/... are registered in the palette for rendering
    # existing states, but only full cubes and pillars are generic materials.
    and (k not in palette.MOD_BLOCKS or k in palette.MOD_CUBES)
}
_RECOMMENDED = {
    "wall": "quartz, calcite, cherry_planks, pale_oak_planks, bamboo_planks, tuff_bricks, oxidized_copper, deepslate_bricks, sandstone, red_sandstone, stone_bricks, prismarine, nether_brick, brick_block, terracotta, purpur_block, concrete_white, wool_white, planks_spruce",
    "pillar": "quartz_pillar, cherry_log, stripped_cherry_log, bamboo_block, stripped_bamboo_block, basalt, polished_basalt, deepslate, oxidized_copper, polished_andesite, stone_bricks, prismarine, purpur_pillar, log_dark_oak, log_oak, nether_brick, terracotta_cyan",
    "roof": "oxidized_copper, weathered_copper, prismarine, dark_prismarine, deepslate_tiles, deepslate_bricks, blackstone, brick_block, nether_brick, stone_bricks, quartz, red_sandstone, purpur_block, terracotta_blue, concrete_cyan",
    "roof_accent": "gold_block, gilded_blackstone, copper_block, cut_copper, quartz, quartz_bricks, quartz_pillar, sea_lantern, prismarine_bricks, redstone_block, lapis_block, iron_block",
    "foundation": "deepslate_bricks, cobbled_deepslate, polished_deepslate, tuff_bricks, stone_bricks, cobblestone, mossy_stone_bricks, prismarine, brick_block, nether_brick",
    "trim": "chiseled_tuff, chiseled_deepslate, chiseled_quartz, quartz_bricks, polished_tuff, tuff_bricks, stone_bricks, polished_andesite, chiseled_stone_bricks, quartz, prismarine_bricks",
    "floor": "polished_tuff, polished_deepslate, smooth_quartz, quartz_bricks, cherry_planks, bamboo_mosaic, pale_oak_planks, smooth_sandstone, quartz, stone_bricks, polished_andesite, planks_dark_oak, planks_oak, prismarine_bricks",
    "wall_accent": "chiseled_cinnabar, chiseled_tuff, chiseled_deepslate, chiseled_copper, chiseled_quartz, gold_block, lapis_block, redstone_block, emerald_block, prismarine_bricks, stone_bricks, terracotta_cyan",
    "tower": "deepslate_bricks, tuff_bricks, cherry_planks, calcite, stone_bricks, quartz, prismarine, brick_block, sandstone, terracotta, nether_brick",
    "path": "stone_bricks, polished_tuff, polished_andesite, deepslate_bricks, cobblestone, gravel, smooth_sandstone, quartz, prismarine_bricks",
    "garden_ground": "grass, podzol, coarse_dirt, dirt",
    "glass": "glass, glass_light_blue, glass_blue, glass_cyan, glass_purple, glass_magenta, glass_pink, glass_lime, glass_green, glass_red, glass_orange, glass_yellow, glass_white",
    "glass_accent": "glass_white, glass_yellow, glass_orange, glass_pink, glass_magenta, glass_purple, glass_lime, glass_light_blue, glass_cyan",
    "light": "sea_lantern, glowstone, lit_redstone_lamp",
    "flower": "allium, blue_orchid, oxeye_daisy, tulip_pink, tulip_red, tulip_orange, tulip_white, azure_bluet, yellow_flower, red_flower",
    "tree_leaves": "leaves_birch, leaves_oak, leaves_jungle, leaves_spruce, leaves_acacia, leaves_dark_oak",
    "carpet": "carpet_red, carpet_blue, carpet_purple, carpet_cyan, carpet_yellow, carpet_white, carpet_black, carpet_magenta",
}


def allowed_materials(key: str) -> set[str]:
    if key == "light":
        return _GLOWING
    if key in ("glass", "glass_accent"):
        return _GLASS
    if key == "flower":
        return _FLOWERS
    if key == "tree_leaves":
        return _LEAVES
    if key == "carpet":
        return _CARPETS
    if key == "garden_ground":
        return _GROUND
    return _SOLID_CUBES

# Geometry constants (local blueprint coordinates; world = local + origin).
CX = 24
CZ = 20
PLATFORM = (3, 3, 44, 47)       # inclusive x0,z0,x1,z1 at local y=0
SPAWN_LOCAL = (24, 56)          # world (32, 4, 64)


def _as_int(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise DesignError(f"{name} must be an integer, got boolean")
    try:
        if isinstance(value, float) and not value.is_integer():
            raise ValueError
        return int(value)
    except (TypeError, ValueError):
        raise DesignError(f"{name} must be an integer, got {value!r}") from None


def _as_bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str) and value.strip().lower() in ("true", "false", "yes", "no", "1", "0"):
        return value.strip().lower() in ("true", "yes", "1")
    raise DesignError(f"{name} must be a boolean, got {value!r}")


def _clamp(v: int, lo: int, hi: int, name: str, warnings: list[str]) -> int:
    if v < lo or v > hi:
        warnings.append(f"{name}={v} out of range [{lo},{hi}], clamped to {min(max(v, lo), hi)}")
        return min(max(v, lo), hi)
    return v


def normalize_design(raw: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Validate & fill a design document. Raises DesignError on bad material names
    or malformed values; numeric proportions are clamped into safe ranges."""
    if not isinstance(raw, dict):
        raise DesignError("design root must be a JSON object")
    warnings: list[str] = []
    name = str(raw.get("name", "星辉圣所")).strip()[:24] or "星辉圣所"
    concept = str(raw.get("concept", "")).strip()[:240]
    style = str(raw.get("style", "celestial_temple")).strip().lower()
    if style not in STYLES:
        warnings.append(f"unknown style {style!r}; using celestial_temple")
        style = "celestial_temple"

    raw_pal = raw.get("palette", {})
    if not isinstance(raw_pal, dict):
        raise DesignError("palette must be a JSON object")
    pal: dict[str, str] = {}
    for key in PALETTE_KEYS:
        value = raw_pal.get(key, PALETTE_DEFAULTS[key])
        if not isinstance(value, str):
            raise DesignError(f"palette.{key} must be a material name string")
        value = value.strip().lower()
        # Small local models sometimes leave an unused slot (most often
        # `tower` when towers are disabled) as an empty string. That is not a
        # material choice; fall back to the slot default instead of throwing
        # away an otherwise valid design and spending minutes on a retry.
        if not value:
            warnings.append(f"palette.{key} was empty; using default {PALETTE_DEFAULTS[key]}")
            value = PALETTE_DEFAULTS[key]
        if value not in palette.BLOCKS:
            suggestions = [k for k in sorted(palette.BLOCKS) if value[:4] in k][:8]
            raise DesignError(
                f"palette.{key}={value!r} is not a known 1.12.2 material; "
                f"closest valid names: {suggestions}. Use only names from the material list."
            )
        if value not in allowed_materials(key):
            rec = _RECOMMENDED.get(key, "a full opaque cube block from the material list")
            raise DesignError(
                f"palette.{key}={value!r} is not suitable for that slot. Recommended: {rec}."
            )
        pal[key] = value
    # Optional explicit keys outside the main set are ignored; model gets the defaults.
    raw_l = raw.get("layout", {})
    if not isinstance(raw_l, dict):
        raise DesignError("layout must be a JSON object")
    width = _as_int(raw_l.get("hall_width", 17), "layout.hall_width")
    if width not in (17, 19, 21):
        nw = min((17, 19, 21), key=lambda v: abs(v - width))
        warnings.append(f"hall_width={width} not supported, using {nw}")
        width = nw
    length = _as_int(raw_l.get("hall_length", 25), "layout.hall_length")
    if length not in (23, 25, 27, 29, 31):
        nl = min((23, 25, 27, 29, 31), key=lambda v: abs(v - length))
        warnings.append(f"hall_length={length} not supported, using {nl}")
        length = nl
    wall_h = _clamp(_as_int(raw_l.get("wall_height", 14), "layout.wall_height"), 12, 18, "wall_height", warnings)
    roof_style = str(raw_l.get("roof_style", "dome")).strip().lower()
    if roof_style not in ROOF_STYLES:
        warnings.append(f"unknown roof_style {roof_style!r}; using dome")
        roof_style = "dome"
    roof_h = _clamp(_as_int(raw_l.get("roof_height", 10), "layout.roof_height"), 6, 14, "roof_height", warnings)

    raw_d = raw_l.get("dome", {}) if isinstance(raw_l.get("dome", {}), dict) else {}
    hw = width // 2
    dome = {
        "radius": _clamp(_as_int(raw_d.get("radius", 8), "layout.dome.radius"), 5, min(9, hw), "dome.radius", warnings),
        "height": _clamp(_as_int(raw_d.get("height", 12), "layout.dome.height"), 6, 16, "dome.height", warnings),
    }
    raw_t = raw_l.get("towers", {}) if isinstance(raw_l.get("towers", {}), dict) else {}
    tower_roof = str(raw_t.get("roof", "cone")).strip().lower()
    if tower_roof not in TOWER_ROOFS:
        warnings.append(f"unknown towers.roof {tower_roof!r}; using cone")
        tower_roof = "cone"
    towers = {
        "enabled": _as_bool(raw_t.get("enabled", False), "layout.towers.enabled"),
        "radius": _clamp(_as_int(raw_t.get("radius", 4), "layout.towers.radius"), 3, 4, "tower.radius", warnings),
        "height": _clamp(_as_int(raw_t.get("height", 28), "layout.towers.height"), 20, 36, "tower.height", warnings),
        "spire_height": _clamp(_as_int(raw_t.get("spire_height", 9), "layout.towers.spire_height"), 6, 12, "tower.spire_height", warnings),
        "roof": tower_roof,
    }
    raw_w = raw_l.get("windows", {}) if isinstance(raw_l.get("windows", {}), dict) else {}
    windows = {
        "spacing": _clamp(_as_int(raw_w.get("spacing", 5), "layout.windows.spacing"), 4, 6, "windows.spacing", warnings),
        "width": _clamp(_as_int(raw_w.get("width", 2), "layout.windows.width"), 1, 3, "windows.width", warnings),
        "height": _clamp(_as_int(raw_w.get("height", 6), "layout.windows.height"), 4, 7, "windows.height", warnings),
    }
    raw_e = raw_l.get("entrance", {}) if isinstance(raw_l.get("entrance", {}), dict) else {}
    ent_w = _as_int(raw_e.get("width", 5), "layout.entrance.width")
    if ent_w not in (3, 5):
        ent_w = 3 if ent_w < 4 else 5
        warnings.append(f"entrance.width={raw_e.get('width')} unsupported, using {ent_w}")
    entrance = {
        "width": ent_w,
        "height": _clamp(_as_int(raw_e.get("height", 7), "layout.entrance.height"), 5, 7, "entrance.height", warnings),
    }
    raw_g = raw_l.get("garden", {}) if isinstance(raw_l.get("garden", {}), dict) else {}
    garden = {
        "trees": _clamp(_as_int(raw_g.get("trees", 4), "layout.garden.trees"), 0, 8, "garden.trees", warnings),
        "flowers": _clamp(_as_int(raw_g.get("flowers", 6), "layout.garden.flowers"), 0, 8, "garden.flowers", warnings),
        "lanterns": _clamp(_as_int(raw_g.get("lanterns", 6), "layout.garden.lanterns"), 0, 8, "garden.lanterns", warnings),
    }
    requested_portico = _as_bool(raw_l.get("portico", True), "layout.portico")
    towers_enabled = towers["enabled"]
    portico = requested_portico and not towers_enabled
    if requested_portico and towers_enabled:
        warnings.append("portico omitted because twin towers occupy the front facade")
    layout = {
        "hall_width": width, "hall_length": length, "wall_height": wall_h,
        "roof_style": roof_style, "roof_height": roof_h, "dome": dome, "towers": towers,
        "portico": portico, "requested_portico": requested_portico,
        "buttresses": _as_bool(raw_l.get("buttresses", False), "layout.buttresses"),
        "rose_window": _as_bool(raw_l.get("rose_window", True), "layout.rose_window"),
        "windows": windows, "entrance": entrance, "garden": garden,
        "fountain": _as_bool(raw_l.get("fountain", True), "layout.fountain"),
    }
    raw_i = raw.get("interior", {}) if isinstance(raw.get("interior", {}), dict) else {}
    interior = {
        "enabled": _as_bool(raw_i.get("enabled", True), "interior.enabled"),
        "furniture": _as_bool(raw_i.get("furniture", True), "interior.furniture"),
        "decor": _as_bool(raw_i.get("decor", True), "interior.decor"),
        "lighting": _as_bool(raw_i.get("lighting", True), "interior.lighting"),
    }
    raw_c = raw.get("crypt", {}) if isinstance(raw.get("crypt", {}), dict) else {}
    crypt = {
        "enabled": _as_bool(raw_c.get("enabled", False), "crypt.enabled"),
        "depth": _clamp(_as_int(raw_c.get("depth", 9), "crypt.depth"), 8, 12, "crypt.depth", warnings),
    }
    return {"name": name, "concept": concept, "style": style, "palette": pal, "layout": layout,
            "interior": interior, "crypt": crypt}, warnings


# Rich interior furnishing is intentionally style-led but uses only native
# 1.12.2 blocks.  Every entry names materials that exist in palette.BLOCKS.
INTERIOR_THEMES = {
    "celestial_temple": {
        "wood": "birch", "fabric": "wool_light_blue", "accent": "gold_block",
        "flower": "blue_orchid", "planter": "grass",
    },
    "forest_sanctuary": {
        "wood": "oak", "fabric": "wool_green", "accent": "emerald_block",
        "flower": "tulip_pink", "planter": "grass",
    },
    "royal_cathedral": {
        "wood": "dark_oak", "fabric": "wool_red", "accent": "gold_block",
        "flower": "tulip_red", "planter": "grass",
    },
    "moonlit_observatory": {
        "wood": "spruce", "fabric": "wool_blue", "accent": "lapis_block",
        "flower": "allium", "planter": "grass",
    },
}


class Architect:
    def __init__(self, design: dict[str, Any]):
        self.design, self.warnings = normalize_design(design)
        self.pal = self.design["palette"]
        self.L = self.design["layout"]
        self.I = self.design["interior"]
        self.C = self.design["crypt"]
        self.crypt_on = bool(self.C["enabled"])
        self.bp = Blueprint(48, 64, 48, y_min=-12 if self.crypt_on else 0)
        if self.crypt_on:
            # world_writer raises the grass surface to y=48 for underground rooms
            self.bp.origin = (8, 49, 8)
        self.notes: list[str] = []
        self.features = {"pews": 0, "chandeliers": 0, "interior_light_blocks": 0,
                         "tapestries": 0, "planters": 0, "bookshelves": 0,
                         "crypt_sarcophagi": 0, "crypt_light_blocks": 0, "crypt_columns": 0}
        self.hw = self.L["hall_width"] // 2
        self.hd = (self.L["hall_length"] - 1) // 2
        self.back = CZ - self.hd
        self.front = CZ + self.hd
        self.top = self.L["wall_height"]
        self.tower_centers = [(CX - self.hw, self.front), (CX + self.hw, self.front)]
        self.window_centers: list[int] = []
        self._compute_windows()
        if self.crypt_on:
            depth = self.C["depth"]
            self.crypt_floor_y = 2 - depth          # walkable floor top (local y)
            self.crypt_floor_block_y = self.crypt_floor_y - 1
            self.crypt_ceiling_y = self.crypt_floor_y + 5
            self.stair_x0, self.stair_x1 = CX + self.hw - 2, CX + self.hw - 1
            self.stair_top_z = self.front - 4
            self.stair_last_z = self.stair_top_z - (depth - 1)
            self.stair_top_y = 1                     # first stair block base
            self.stair_last_y = self.crypt_floor_y   # last stair block base

    # ------------------------------------------------------------------ helpers
    def _mat(self, key: str) -> str:
        return self.pal[key]

    def _in_tower(self, x: int, z: int, margin: float = 0.0) -> bool:
        if not self.L["towers"]["enabled"]:
            return False
        r = self.L["towers"]["radius"] + margin
        return any((x - tx) ** 2 + (z - tz) ** 2 <= r * r for tx, tz in self.tower_centers)

    def _compute_windows(self) -> None:
        spacing = self.L["windows"]["spacing"]
        n = max(2, (self.L["hall_length"] - 4) // spacing)
        candidates: list[int] = []
        for i in range(n):
            z = self.back + int(round((i + 1) * (self.L["hall_length"] - 1) / (n + 1)))
            candidates.append(z)
        # drop bays that collide with front towers
        for z in candidates:
            if self.L["towers"]["enabled"] and abs(z - self.front) <= self.L["towers"]["radius"] + 2:
                continue
            # keep bays clear of the back/front corners
            if z <= self.back + 2 or z >= self.front - 1:
                continue
            self.window_centers.append(z)
        if len(self.window_centers) < 2:
            self.window_centers = [self.back + 5, self.front - 6]
        self.notes.append(f"side window bays at z={self.window_centers}")

    def _fountain_center(self) -> tuple[int, int]:
        return CX, min(43, self.front + 9)

    def _lantern_positions(self) -> list[tuple[int, int]]:
        n = self.L["garden"]["lanterns"]
        if n <= 0:
            return []
        if self.L["portico"]:
            slots = [self.front + 7, self.front + 9, self.front + 11, self.front + 13]
        else:
            slots = [self.front + 2, self.front + 4, self.front + 6, self.front + 8]
        slots = [z for z in slots if z <= 46]
        ordered: list[tuple[int, int]] = []
        for z in slots:
            ordered.append((CX - 4, z))
            ordered.append((CX + 4, z))
        return ordered[:n]

    def _flower_bed_centers(self) -> list[tuple[int, int]]:
        _, zf = self._fountain_center()
        return [
            (CX - 6, zf - 3), (CX + 6, zf - 3), (CX - 10, zf), (CX + 10, zf),
            (9, self.front - 1), (39, self.front - 1), (9, self.back + 6), (39, self.back + 6),
        ]

    def _tree_slots(self) -> list[tuple[int, int, int]]:
        # (x, z, trunk_height)
        return [
            (8, 40, 5), (40, 40, 5), (12, 44, 4), (36, 44, 4),
            (8, self.front - 6, 4), (40, self.front - 6, 4),
            (8, self.back + 4, 5), (40, self.back + 4, 5),
        ]

    # ---------------------------------------------------------------- platform
    def build_platform(self) -> None:
        x0, z0, x1, z1 = PLATFORM
        self.bp.fill(x0, 0, z0, x1, 0, z1, self._mat("foundation"))
        # decorative border ring
        for x in range(x0, x1 + 1):
            self.bp.set(x, 0, z0, self._mat("trim"))
            self.bp.set(x, 0, z1, self._mat("trim"))
        for z in range(z0, z1 + 1):
            self.bp.set(x0, 0, z, self._mat("trim"))
            self.bp.set(x1, 0, z, self._mat("trim"))

    # -------------------------------------------------------------------- hall
    def build_hall_shell(self) -> None:
        wall, floor = self._mat("wall"), self._mat("floor")
        xa, xb = CX - self.hw, CX + self.hw
        self.bp.fill(xa, 1, self.back, xb, self.top, self.front, wall)
        # hollow interior above the floor
        self.bp.fill(xa + 1, 2, self.back + 1, xb - 1, self.top, self.front - 1, None)
        self.bp.fill(xa + 1, 1, self.back + 1, xb - 1, 1, self.front - 1, floor)
        # dark plinth course around the outside
        for x in range(xa, xb + 1):
            self.bp.set(x, 1, self.back, self._mat("trim"))
            self.bp.set(x, 1, self.front, self._mat("trim"))
        for z in range(self.back, self.front + 1):
            self.bp.set(xa, 1, z, self._mat("trim"))
            self.bp.set(xb, 1, z, self._mat("trim"))
        # corner pilasters
        for x in (xa, xb):
            for z in (self.back, self.front):
                self.bp.fill(x, 2, z, x, self.top, z, self._mat("pillar"))

    def build_interior(self) -> None:
        """Walkable nave with rich, style-led furniture, decor and real light sources."""
        top, pillar = self.top, self._mat("pillar")
        # pillars every four blocks along the nave
        px_off = max(3, self.hw - 3)
        zs = list(range(self.back + 4, self.front - 2, 4))
        self._pillar_x = (CX - px_off, CX + px_off)
        self._pillar_z = zs
        for z in zs:
            for x in self._pillar_x:
                self.bp.fill(x, 1, z, x, top, z, pillar)
                self.bp.set(x, top, z, self._mat("roof_accent"))
                self.bp.set(x, 2, z, self._mat("wall_accent"))
        # aisle carpet (sits on the floor)
        aisle_end = self.back + 5
        self.bp.fill(CX - 1, 2, aisle_end, CX + 1, 2, self.front - 1, self._mat("carpet"))
        # dais + altar at the rear
        self.bp.fill(CX - 2, 2, self.back + 1, CX + 2, 2, self.back + 3, self._mat("trim"))
        self.bp.fill(CX - 1, 3, self.back + 2, CX + 1, 3, self.back + 2, self._mat("wall_accent"))
        if not self.I["enabled"]:
            self.bp.set(CX, 4, self.back + 2, self._mat("light"))
            self.notes.append("interior detailing disabled: basic columns, carpet and altar kept")
            return
        theme = self._theme()
        if self.I["furniture"]:
            self._build_pews(theme)
            self._build_bookshelves(theme)
        if self.I["decor"]:
            self._build_tapestries(theme)
            self._build_planters(theme)
        if self.I["lighting"]:
            self._build_interior_lighting(theme)
        self.notes.append(
            f"室内陈设：{self.features['pews']} 张长椅、{self.features['bookshelves']} 组书架、"
            f"{self.features['tapestries']} 幅壁挂、{self.features['planters']} 个花槽（风格 {self.design['style']}）"
        )
        if self.I["lighting"]:
            self.notes.append(
                f"室内照明：{self.features['chandeliers']} 盏吊灯、柱灯与祭坛灯，共 "
                f"{self.features['interior_light_blocks']} 个真实发光方块"
            )

    def _theme(self) -> dict[str, str]:
        return INTERIOR_THEMES.get(self.design["style"], INTERIOR_THEMES["celestial_temple"])

    def _build_pews(self, theme: dict[str, str]) -> None:
        """Side-aisle benches built from stairs: high side against the wall, facing the nave."""
        xa, xb = CX - self.hw, CX + self.hw
        wood = theme["wood"]
        left_chair = palette.state(f"stairs_{wood}") | 1   # ascending west, faces east
        right_chair = palette.state(f"stairs_{wood}") | 0  # ascending east, faces west
        left_x, right_x = xa + 1, xb - 1
        for z in range(self.back + 5, self.front - 4):
            if self.bp.get(left_x, 2, z) == 0:
                self.bp.set(left_x, 2, z, left_chair)
                self.features["pews"] += 1
            # When a crypt stairwell occupies the right outer aisle, keep that
            # lane and its landing clear of benches.
            if self.crypt_on and self.stair_last_z - 1 <= z <= self.stair_top_z + 1:
                continue
            if self.bp.get(right_x, 2, z) == 0:
                self.bp.set(right_x, 2, z, right_chair)
                self.features["pews"] += 1

    def _build_bookshelves(self, theme: dict[str, str]) -> None:
        z = self.back + 1
        for x in (CX - 4, CX + 4):
            self.bp.fill(x, 2, z, x, 3, z, "bookshelf")
            self.bp.set(x, 4, z, theme["accent"])
            self.features["bookshelves"] += 1

    def _build_tapestries(self, theme: dict[str, str]) -> None:
        fabric, accent, top = theme["fabric"], theme["accent"], self.top
        # A large woven reredos above the altar on the rear wall.
        z = self.back + 1
        for y in range(top - 5, top - 1):
            for x in range(CX - 3, CX + 4):
                edge = x in (CX - 3, CX + 3) or y in (top - 5, top - 2)
                self.bp.set(x, y, z, accent if edge else fabric)
        # Simple diamond emblem in the field.
        for dx, dy in ((0, top - 4), (0, top - 3), (-1, top - 4), (1, top - 4)):
            self.bp.set(CX + dx, dy, z, accent)
        self.features["tapestries"] += 1
        # Narrow banners on the side walls, only in bays without windows.
        w = self.L["windows"]["width"]
        blocked: set[int] = set()
        for zc in self.window_centers:
            for dz in range(-(w // 2 + 1), w // 2 + 2):
                blocked.add(zc + dz)
        free = [zz for zz in range(self.back + 3, self.front - 2) if zz not in blocked]
        chosen: list[int] = []
        want = min(4, len(free))
        for i in range(want):
            idx = len(free) // 2 if want == 1 else round(i * (len(free) - 1) / (want - 1))
            if free[idx] not in chosen:
                chosen.append(free[idx])
        xa, xb = CX - self.hw, CX + self.hw
        for zz in chosen:
            for x in (xa + 1, xb - 1):
                for y in range(top - 5, top - 1):
                    mat = accent if y in (top - 5, top - 2) else fabric
                    self.bp.set(x, y, zz, mat)
                self.features["tapestries"] += 1
        # Two more narrow banners flank the doorway on the front interior wall;
        # these are always available even when every side bay is glazed.
        for x in (CX - 6, CX + 6):
            for y in range(top - 5, top - 1):
                if self.bp.get(x, y, self.front - 1) != 0:
                    continue
                mat = accent if y in (top - 5, top - 2) else fabric
                self.bp.set(x, y, self.front - 1, mat)
            self.features["tapestries"] += 1

    def _build_planters(self, theme: dict[str, str]) -> None:
        z = self.front - 2
        for x in (CX - 4, CX + 4):
            if self.bp.get(x, 2, z) != 0:
                continue
            self.bp.set(x, 2, z, theme["planter"])
            self.bp.set(x, 3, z, theme["flower"])
            self.features["planters"] += 1

    def _build_interior_lighting(self, theme: dict[str, str]) -> None:
        light = self._mat("light")
        for z in (CZ - 6, CZ, CZ + 6):
            self._build_chandelier(z, theme)
        # Recessed column lanterns: real glowing blocks inside both pillar rows.
        for z in self._pillar_z:
            for x in self._pillar_x:
                self.bp.set(x, self.top - 3, z, light)
                self.features["interior_light_blocks"] += 1
        # Three lamps on the altar (two flanking candlesticks + central orb).
        for dx in (-1, 1):
            self.bp.set(CX + dx, 3, self.back + 2, theme["accent"])
            self.bp.set(CX + dx, 4, self.back + 2, light)
            self.features["interior_light_blocks"] += 1
        self.bp.set(CX, 4, self.back + 2, light)
        self.features["interior_light_blocks"] += 1

    def _build_chandelier(self, z: int, theme: dict[str, str]) -> None:
        light = self._mat("light")
        y = self.top - 2
        self.bp.set(CX, self.top, z, "iron_bars")
        self.bp.set(CX, self.top - 1, z, "iron_bars")
        self.bp.set(CX, y, z, light)
        self.features["interior_light_blocks"] += 1
        for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            self.bp.set(CX + dx, y, z + dz, f"fence_{theme['wood']}")
            self.bp.set(CX + 2 * dx, y, z + 2 * dz, light)
            self.features["interior_light_blocks"] += 1
        self.features["chandeliers"] += 1

    # ------------------------------------------------------------------- crypt
    def _build_crypt(self) -> None:
        """A real, walkable vault below the hall: stairwell, vaulted chamber,
        columns, sarcophagi, glowing relic and its own light sources."""
        if not self.crypt_on:
            return
        F, ceil_y, depth = self.crypt_floor_y, self.crypt_ceiling_y, self.C["depth"]
        sx0, sx1 = self.stair_x0, self.stair_x1
        z0, zl = self.stair_top_z, self.stair_last_z
        theme = self._theme()
        light, wall = self._mat("light"), "stone_bricks"
        xa, xb = CX - self.hw, CX + self.hw
        xi0, xi1 = xa - 2, xb + 2            # chamber interior air bounds
        zi0, zi1 = self.back - 2, zl - 1
        wx0, wx1, wz0, wz1 = xi0 - 1, xi1 + 1, zi0 - 1, zl
        # Solid stone box, then carve the chamber air.
        self.bp.fill(wx0, F - 1, wz0, wx1, ceil_y, wz1, wall, overwrite=True)
        self.bp.fill(xi0, F, zi0, xi1, F + 4, zi1, None, overwrite=True)
        # Floor trim border and woven runner.
        for x in range(xi0, xi1 + 1):
            for z in (zi0, zi1):
                self.bp.set(x, F - 1, z, "polished_andesite", overwrite=True)
        for z in range(zi0, zi1 + 1):
            for x in (xi0, xi1):
                self.bp.set(x, F - 1, z, "polished_andesite", overwrite=True)
        self.bp.fill(CX - 1, F, zi0, CX + 1, F, zi1, self._mat("carpet"), overwrite=True)
        # Deterministic weathering patches on the chamber's inner wall faces.
        for y in range(F, F + 5):
            for x in range(wx0, wx1 + 1):
                for z in (wz0, wz1):
                    if (x * 7 + y * 11 + z * 13) % 19 == 0 and self.bp.get(x, y, z) != 0:
                        self.bp.set(x, y, z, "mossy_stone_bricks", overwrite=True)
                    elif (x * 7 + y * 11 + z * 13) % 23 == 0 and self.bp.get(x, y, z) != 0:
                        self.bp.set(x, y, z, "cracked_stone_bricks", overwrite=True)
            for z in range(wz0, wz1 + 1):
                for x in (wx0, wx1):
                    if (x * 7 + y * 11 + z * 13) % 19 == 0:
                        self.bp.set(x, y, z, "mossy_stone_bricks", overwrite=True)
                    elif (x * 7 + y * 11 + z * 13) % 23 == 0:
                        self.bp.set(x, y, z, "cracked_stone_bricks", overwrite=True)

        # ── stairwell: 2-wide stone-brick stairs descending toward -z ────────
        stair_state = palette.state("stairs_stone_brick") | 2   # ascending south
        for k in range(depth):
            z, yb = z0 - k, 1 - k
            # Clear everything above this step up to (and including) the
            # natural grass layer at local y=0; y=0 is explicitly excavated.
            if yb + 1 <= 0:
                self.bp.fill(sx0, yb + 1, z, sx1, 0, z, None, overwrite=True)
            if yb < 1:
                self.bp.fill(sx0, 1, z, sx1, 1, z, None, overwrite=True)
            for x in (sx0, sx1):
                self.bp.set(x, yb, z, stair_state, overwrite=True)
        # Stone side walls of the shaft below floor level.
        for z in range(zl, z0 + 1):
            for y in range(F - 1, 1):
                self.bp.set(sx0 - 1, y, z, wall, overwrite=True)
                self.bp.set(sx1 + 1, y, z, wall, overwrite=True)
        # The doorway in the chamber's south wall (last stair itself sits at F).
        self.bp.fill(sx0, F + 1, zl, sx1, F + 4, zl, None, overwrite=True)
        # Open balustrade on the hall side of the stairwell, leaving existing
        # full-height pillars untouched.
        for z in range(zl, z0 + 1):
            if self.bp.get(sx0 - 1, 2, z) == 0:
                self.bp.set(sx0 - 1, 2, z, "fence_dark_oak")
        # A lantern embedded in the right wall every three steps.
        for k in range(0, depth, 3):
            self.bp.set(sx1 + 1, 1 - k + 2, z0 - k, light, overwrite=True)
            self.features["crypt_light_blocks"] += 1

        # ── vault chamber: two column rows, ceiling lamps, relic dais ───────
        col_xs = (CX - 5, CX + 5)
        col_zs = list(range(zi0 + 3, zi1 + 1, 4))
        for z in col_zs:
            for x in col_xs:
                self.bp.fill(x, F, z, x, F + 4, z, wall, overwrite=True)
                self.bp.set(x, F, z, "polished_andesite", overwrite=True)
                self.bp.set(x, F + 4, z, "chiseled_stone_bricks", overwrite=True)
                self.bp.set(x, F + 2, z, light, overwrite=True)
                self.features["crypt_columns"] += 1
                self.features["crypt_light_blocks"] += 1
        for z in range(zi0 + 2, zi1, 4):
            self.bp.set(CX, F + 5, z, light, overwrite=True)
            self.features["crypt_light_blocks"] += 1
        zmid = (zi0 + zi1) // 2
        for x in range(CX - 1, CX + 2):
            for z in range(zmid - 1, zmid + 2):
                self.bp.set(x, F, z, "chiseled_stone_bricks", overwrite=True)
        self.bp.set(CX, F + 1, zmid, theme["accent"], overwrite=True)
        self.bp.set(CX, F + 2, zmid, light, overwrite=True)
        self.features["crypt_light_blocks"] += 1

        # ── stone sarcophagi along both side aisles ──────────────────────────
        for z in range(zi0 + 1, zi1 - 1, 7):
            for x in (xi0 + 1, xi1 - 1):
                for j in range(3):
                    zz = z + j
                    self.bp.set(x, F, zz, wall, overwrite=True)
                    lid = "chiseled_stone_bricks" if j == 1 else wall
                    self.bp.set(x, F + 1, zz, lid, overwrite=True)
                self.bp.set(x, F + 2, z + 1, theme["accent"], overwrite=True)
                self.features["crypt_sarcophagi"] += 1

        self.notes.append(
            f"可探索地下墓室：主厅右侧双宽石砖楼梯从 local (x={sx0}..{sx1}, z={z0}) 向下 "
            f"{depth} 格，经 z={zl} 的门洞进入；墓室内部 x={xi0}..{xi1}, z={zi0}..{zi1}, "
            f"地面 local y={F}，净高 5 格。含 {len(col_zs) * len(col_xs)} 根石柱、"
            f"{self.features['crypt_sarcophagi']} 座石棺、中央圣物台与 "
            f"{self.features['crypt_light_blocks']} 个墓室/楼梯发光方块。"
        )

    def build_side_windows(self) -> None:
        w, h = self.L["windows"]["width"], self.L["windows"]["height"]
        glass, accent = self._mat("glass"), self._mat("glass_accent")
        sill = 4
        h = min(h, self.top - sill - 1)
        for side in (-1, 1):
            x = CX + side * self.hw
            for zc in self.window_centers:
                start = zc - (w - 1) // 2
                for j in range(w):
                    z = start + j
                    extra = 1 if (w >= 3 and j == w // 2) else 0
                    for y in range(sill, sill + h + extra):
                        self.bp.set(x, y, z, glass if ((y + j) % 5 != 0) else accent)
                # jambs and sill
                for zj in (start - 1, start + w):
                    self.bp.fill(x, sill - 1, zj, x, sill + h, zj, self._mat("pillar"))
                for z in range(start - 1, start + w + 1):
                    self.bp.set(x, sill - 1, z, self._mat("roof_accent"))
                # keystone
                self.bp.set(x, sill + h + (1 if w >= 3 else 0), zc, self._mat("roof_accent"))

    def build_entrance(self) -> None:
        w, h = self.L["entrance"]["width"], self.L["entrance"]["height"]
        for dx in range(-(w // 2), w // 2 + 1):
            extra = 1 if (w >= 3 and abs(dx) <= w // 2 - 1) else 0
            for y in range(1, h + extra + 1):
                self.bp.set(CX + dx, y, self.front, None)
        # door frame
        for dx in (-(w // 2 + 1), w // 2 + 1):
            self.bp.fill(CX + dx, 1, self.front, CX + dx, h + 1, self.front, self._mat("pillar"))
        for dx in range(-(w // 2 + 1), w // 2 + 2):
            self.bp.set(CX + dx, h + 2, self.front, self._mat("roof_accent"))

    def build_rose_window(self) -> None:
        if not self.L["rose_window"]:
            return
        # Fit the round window into the free wall above the entrance lintel.
        clearance = self.L["entrance"]["height"] + 2
        r, cy = 0, 0
        for cand_r, cand_cy in ((3, self.top - 3), (2, self.top - 2)):
            if cand_cy - cand_r > clearance and cand_cy + cand_r <= self.top:
                r, cy = cand_r, cand_cy
                break
        if r == 0:
            self.notes.append("rose window skipped: wall too low above the doorway")
            return
        glass, accent, light = self._mat("glass"), self._mat("glass_accent"), self._mat("light")
        z = self.front
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                d = math.hypot(dx, dy)
                if d > r + 0.45:
                    continue
                if d > r - 0.55:
                    mat = self._mat("roof_accent")
                elif d < 0.7:
                    mat = light
                elif d < (1.7 if r == 3 else 1.25):
                    mat = accent
                else:
                    mat = glass if ((dx + dy) % 2 == 0) else accent
                self.bp.set(CX + dx, cy + dy, z, mat)
        self.notes.append(f"rose window centre y={cy}, radius={r}")

    # -------------------------------------------------------------------- roof
    def build_roof(self) -> None:
        roof, accent = self._mat("roof"), self._mat("roof_accent")
        xa, xb = CX - self.hw, CX + self.hw
        ydeck = self.top + 1
        # flat deck doubles as cornice for both styles
        self.bp.fill(xa, ydeck, self.back, xb, ydeck, self.front, roof)
        for x in range(xa, xb + 1):
            self.bp.set(x, ydeck, self.back, accent)
            self.bp.set(x, ydeck, self.front, accent)
        for z in range(self.back, self.front + 1):
            self.bp.set(xa, ydeck, z, accent)
            self.bp.set(xb, ydeck, z, accent)
        if self.L["roof_style"] == "dome":
            # parapet ring
            for x in range(xa, xb + 1):
                self.bp.set(x, ydeck + 1, self.back, accent)
                self.bp.set(x, ydeck + 1, self.front, accent)
            for z in range(self.back, self.front + 1):
                self.bp.set(xa, ydeck + 1, z, accent)
                self.bp.set(xb, ydeck + 1, z, accent)
            self._build_dome(CX, ydeck + 2, CZ, self.L["dome"]["radius"], self.L["dome"]["height"], roof, accent)
        else:
            self._build_gable(roof, accent)

    def _build_gable(self, roof: str, accent: str) -> None:
        rh = self.L["roof_height"]
        y0 = self.top + 1
        for k in range(rh):
            y = y0 + k
            half = int(round(self.hw * (rh - 1 - k) / (rh - 1))) if rh > 1 else 0
            mat = accent if k in (0, rh - 1) else roof
            for z in range(self.back - 1, self.front + 2):
                for x in range(CX - half, CX + half + 1):
                    self.bp.set(x, y, z, mat)
        # little oculus in the front gable, only if the triangle is wide enough there
        cy = y0 + max(2, rh // 2)
        r = 1.6
        if self.L["rose_window"] and rh >= 8:
            for dx in range(-2, 3):
                for dy in range(-2, 3):
                    if math.hypot(dx, dy) <= r:
                        self.bp.set(CX + dx, cy + dy, self.front + 1,
                                    self._mat("light") if dx == 0 and dy == 0 else self._mat("glass"))
            self.notes.append(f"gable oculus centre y={cy}")
        self.notes.append(f"gable roof: height={rh}, ridge y={y0 + rh - 1}")

    def _build_dome(self, cx: int, base_y: int, cz: int, r: int, h: int, roof: str, accent: str) -> None:
        # solid ellipsoidal cap (interior is already closed by the roof deck)
        for y in range(base_y, base_y + h + 1):
            t = (y - base_y) / h
            if t > 1:
                continue
            for dx in range(-r, r + 1):
                for dz in range(-r, r + 1):
                    if (dx * dx + dz * dz) / (r * r + 0.4) + t * t <= 1.0:
                        self.bp.set(cx + dx, y, cz + dz, roof)
        # eight gilded ribs following meridians
        shell_r = math.sqrt(r * r + 0.4) + 0.22
        for k in range(8):
            theta = k * math.pi / 4
            for step in range(0, 121):
                phi = (math.pi / 2) * step / 120
                rr = shell_r * math.cos(phi)
                px = cx + int(round(rr * math.cos(theta)))
                pz = cz + int(round(rr * math.sin(theta)))
                py = base_y + int(round(h * math.sin(phi)))
                self.bp.set(px, py, pz, accent)
        # base ring
        for dx in range(-r - 1, r + 2):
            for dz in range(-r - 1, r + 2):
                d = math.hypot(dx, dz)
                if r - 0.6 <= d <= r + 0.5:
                    self.bp.set(cx + dx, base_y, cz + dz, accent)
        # finial
        top_y = base_y + h
        self.bp.set(cx, top_y + 1, cz, accent)
        self.bp.fill(cx, top_y + 2, cz, cx, top_y + 3, cz, self._mat("pillar"))
        self.bp.set(cx, top_y + 4, cz, self._mat("light"))
        self.notes.append(f"dome: radius={r}, height={h}, crown y={top_y + 4}")

    # ------------------------------------------------------------------ towers
    def build_towers(self) -> None:
        if not self.L["towers"]["enabled"]:
            return
        t = self.L["towers"]
        r, th, sh = t["radius"], t["height"], t["spire_height"]
        wall, pillar, accent = self._mat("tower"), self._mat("pillar"), self._mat("roof_accent")
        for ti, (tx, tz) in enumerate(self.tower_centers):
            # slightly wider plinth
            for y in (1, 2):
                self._disk(tx, tz, r + 0.6, y, self._mat("trim") if y == 1 else wall)
            for y in range(1, th + 1):
                self._disk(tx, tz, r, y, wall)
            # cornice rings
            for y in (th - 1, th):
                for dx in range(-r - 1, r + 2):
                    for dz in range(-r - 1, r + 2):
                        d = math.hypot(dx, dz)
                        if r - 0.55 <= d <= r + 0.35:
                            self.bp.set(tx + dx, y, tz + dz, accent)
            # vertical ribs at eight compass points
            for k in range(8):
                theta = k * math.pi / 4
                ox, oz = int(round(r * math.cos(theta))), int(round(r * math.sin(theta)))
                for y in range(3, th - 1):
                    if (tx + ox, tz + oz) in self._tower_window_cells(tx, tz, r, th):
                        continue
                    self.bp.set(tx + ox, y, tz + oz, pillar)
            # lancet windows on the front and the outward-facing flank
            for (wx, wz) in self._tower_window_cells(tx, tz, r, th):
                for y in range(7, th - 3):
                    mat = self._mat("glass") if (y % 5) else self._mat("glass_accent")
                    self.bp.set(wx, y, wz, mat)
            # roof
            if t["roof"] == "cone":
                for k in range(sh):
                    y = th + 1 + k
                    rad = r * (sh - k) / sh
                    mat = accent if k >= sh - 2 else self._mat("roof")
                    self._disk(tx, tz, rad, y, mat)
                top_y = th + sh
                self.bp.set(tx, top_y + 1, tz, self._mat("pillar"))
                self.bp.set(tx, top_y + 2, tz, self._mat("light"))
                self.notes.append(f"tower{ti + 1} at ({tx},{tz}): r={r}, shaft_top={th}, cone_top={top_y + 2}")
            elif t["roof"] == "dome":
                self._build_tower_dome(tx, tz, th + 1, r, sh)
                self.notes.append(f"tower{ti + 1} at ({tx},{tz}): r={r}, domed crown")
            else:
                # crenellated parapet
                ring = []
                for dx in range(-r - 1, r + 2):
                    for dz in range(-r - 1, r + 2):
                        d = math.hypot(dx, dz)
                        if r - 0.55 <= d <= r + 0.35:
                            ring.append((dx, dz))
                for dx, dz in ring:
                    self.bp.set(tx + dx, th + 1, tz + dz, accent)
                    if (dx + dz) % 2 == 0:
                        self.bp.set(tx + dx, th + 2, tz + dz, accent)
                self.notes.append(f"tower{ti + 1} at ({tx},{tz}): r={r}, battlement top={th + 2}")

    def _tower_window_cells(self, tx: int, tz: int, r: int, th: int) -> set[tuple[int, int]]:
        cells = {(tx, tz + r)}
        # outer flank: left tower's -x face, right tower's +x face
        cells.add((tx - r if tx < CX else tx + r, tz))
        return cells

    def _disk(self, cx: int, cz: int, radius: float, y: int, mat: str) -> None:
        ri = int(math.floor(radius)) + 1
        for dx in range(-ri, ri + 1):
            for dz in range(-ri, ri + 1):
                if dx * dx + dz * dz <= radius * radius + 1e-6:
                    self.bp.set(cx + dx, y, cz + dz, mat)

    def _build_tower_dome(self, tx: int, tz: int, base_y: int, r: int, sh: int) -> None:
        h = max(4, sh)
        roof, accent = self._mat("roof"), self._mat("roof_accent")
        R = r + 0.4
        for k in range(h + 1):
            t = k / h
            rad = R * math.sqrt(max(0.0, 1 - t * t))
            self._disk(tx, tz, rad, base_y + k, roof)
        for a in range(8):
            theta = a * math.pi / 4
            for step in range(0, 41):
                phi = (math.pi / 2) * step / 40
                px = tx + int(round((R - 0.15) * math.cos(phi) * math.cos(theta)))
                pz = tz + int(round((R - 0.15) * math.cos(phi) * math.sin(theta)))
                py = base_y + int(round(h * math.sin(phi)))
                self.bp.set(px, py, pz, accent)
        top_y = base_y + h
        self.bp.set(tx, top_y + 1, tz, accent)
        self.bp.set(tx, top_y + 2, tz, self._mat("light"))

    # ----------------------------------------------------------------- portico
    def build_portico(self) -> None:
        if not self.L["portico"]:
            return
        off = self.hw - 4          # 4,5,6 for hw 8,9,10 -> clear of r<=4 towers
        top = self.top
        pillar, accent, roof = self._mat("pillar"), self._mat("roof_accent"), self._mat("roof")
        # hexastyle porch: three pairs of columns receding toward the doorway
        columns = [(CX - off, self.front + 1), (CX + off, self.front + 1),
                   (CX - off, self.front + 3), (CX + off, self.front + 3),
                   (CX - off, self.front + 5), (CX + off, self.front + 5)]
        for (x, z) in columns:
            self.bp.set(x, 1, z, accent)
            self.bp.fill(x, 2, z, x, top - 1, z, pillar)
            self.bp.set(x, top, z, accent)
        # porch paving
        self.bp.fill(CX - off - 1, 0, self.front + 1, CX + off + 1, 0, self.front + 5, self._mat("floor"))
        # entablature slab
        self.bp.fill(CX - off - 1, top + 1, self.front + 1, CX + off + 1, top + 1, self.front + 5, roof)
        for x in range(CX - off - 1, CX + off + 2):
            self.bp.set(x, top + 1, self.front + 5, accent)
        # triangular pediment, solid prism
        PW = off + 2
        PH = off + 2
        for k in range(PH):
            half = int(round(PW * (PH - 1 - k) / (PH - 1))) if PH > 1 else 0
            y = top + 2 + k
            for z in range(self.front + 2, self.front + 6):
                for x in range(CX - half, CX + half + 1):
                    self.bp.set(x, y, z, roof)
            # gilded front edge of the pediment
            for x in range(CX - half, CX + half + 1):
                self.bp.set(x, y, self.front + 5, accent if k in (0, PH - 1) else roof)
        # radiant emblem in the tympanum
        ey = top + 2 + PH // 2
        self.bp.set(CX, ey, self.front + 5, self._mat("light"))
        for dx, dy in ((-2, 0), (2, 0), (0, -1), (0, 1)):
            if abs(dx) + abs(dy) == 2:
                self.bp.set(CX + dx, ey + dy, self.front + 5, accent)
        self.notes.append(f"hexastyle portico: 6 columns at x=CX±{off}, z=front+1/+3/+5, pediment top y={top + 1 + PH}")

    # -------------------------------------------------------------- buttresses
    def build_buttresses(self) -> None:
        if not self.L["buttresses"]:
            return
        pillar, accent = self._mat("pillar"), self._mat("roof_accent")
        zs: set[int] = set()
        w = self.L["windows"]["width"]
        for zc in self.window_centers:
            zs.add(zc - (w // 2 + 2))
            zs.add(zc + (w // 2 + 2))
        for side in (-1, 1):
            x1 = CX + side * (self.hw + 1)
            x2 = CX + side * (self.hw + 2)
            for z in sorted(zs):
                if z <= self.back + 1 or z >= self.front - 1:
                    continue
                if self._in_tower(x1, z, margin=0.9) or self._in_tower(x2, z, margin=0.9):
                    continue
                self.bp.fill(x1, 1, z, x1, self.top - 2, z, pillar)
                self.bp.set(x1, self.top - 1, z, accent)
                half = max(3, self.top // 2)
                self.bp.fill(x2, 1, z, x2, half, z, self._mat("trim"))
                self.bp.set(x2, half + 1, z, accent)
        self.notes.append("stepped exterior buttresses added between side windows")

    # ------------------------------------------------------------------ garden
    def build_garden(self) -> None:
        x0, z0, x1, z1 = PLATFORM
        grass = self._mat("garden_ground")
        # reserve under/around the hall and porch; everything else inside the
        # border becomes planted garden ground.
        rx0, rx1 = CX - self.hw - 2, CX + self.hw + 2
        rz0, rz1 = self.back - 2, self.front + (5 if self.L["portico"] else 2)
        for x in range(x0 + 1, x1):
            for z in range(z0 + 1, z1):
                if rx0 <= x <= rx1 and rz0 <= z <= rz1:
                    continue
                self.bp.set(x, 0, z, grass)
        # formal central path
        fx, fz = self._fountain_center()
        for z in range(self.front + 1, 48):
            for x in range(CX - 2, CX + 3):
                if self.L["fountain"] and math.hypot(x - fx, z - fz) <= 3.3:
                    continue
                self.bp.set(x, 0, z, self._mat("path"))
        # garden ground must also sit under trees / beds even if inside reserve margin
        # (only when the cell is not structural paving)
        self._build_fountain(fx, fz)
        self._build_flower_beds()
        self._build_trees()
        self._build_lanterns()

    def _build_fountain(self, fx: int, fz: int) -> None:
        if not self.L["fountain"]:
            return
        rim, pillar, light = self._mat("wall_accent"), self._mat("pillar"), self._mat("light")
        water = "water"
        for dx in range(-4, 5):
            for dz in range(-4, 5):
                d = math.hypot(dx, dz)
                x, z = fx + dx, fz + dz
                if d <= 3.3:
                    self.bp.set(x, 0, z, self._mat("trim"))
                if d <= 3.3 and d > 2.25:
                    self.bp.set(x, 1, z, rim)
                    self.bp.set(x, 2, z, rim)
                elif d <= 2.25:
                    self.bp.set(x, 1, z, water)
                    self.bp.set(x, 2, z, None)
        self.bp.fill(fx, 1, fz, fx, 3, fz, pillar)
        self.bp.set(fx, 4, fz, light)
        # four small water jets around the pedestal
        for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            self.bp.set(fx + dx, 2, fz + dz, "water")
        self.notes.append(f"fountain centre ({fx},{fz}), radius≈3.3")

    def _build_flower_beds(self) -> None:
        n = self.L["garden"]["flowers"]
        if n <= 0:
            return
        flower = self._mat("flower")
        centers = self._flower_bed_centers()
        for ci, (cx, cz) in enumerate(centers[:n]):
            # plus-shaped bed on open garden ground
            cells = [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)]
            placed = 0
            for dx, dz in cells:
                x, z = cx + dx, cz + dz
                if not (PLATFORM[0] + 1 <= x <= PLATFORM[2] - 1 and PLATFORM[1] + 1 <= z <= PLATFORM[3] - 1):
                    continue
                if self.bp.get(x, 1, z) != 0:
                    continue
                ground = self.bp.get(x, 0, z)
                if ground != palette.state(self._mat("garden_ground")):
                    continue
                self.bp.set(x, 1, z, flower)
                placed += 1
            if placed:
                self.notes.append(f"flower bed {ci + 1} at ({cx},{cz}): {placed} blossoms")

    def _build_trees(self) -> None:
        n = self.L["garden"]["trees"]
        if n <= 0:
            return
        leaves = self._mat("tree_leaves")
        log = "log_oak"
        for ti, (tx, tz, trunk_h) in enumerate(self._tree_slots()[:n]):
            # ensure a grassy patch under each tree, even if margin reservation missed it
            for dx in range(-2, 3):
                for dz in range(-2, 3):
                    x, z = tx + dx, tz + dz
                    if not (PLATFORM[0] + 1 <= x <= PLATFORM[2] - 1 and PLATFORM[1] + 1 <= z <= PLATFORM[3] - 1):
                        continue
                    # do not disturb building paving or the path
                    if self.bp.get(x, 1, z) != 0:
                        continue
                    cur = self.bp.get(x, 0, z)
                    if cur == palette.state(self._mat("path")) or cur == palette.state(self._mat("trim")) or cur == palette.state(self._mat("floor")):
                        continue
                    self.bp.set(x, 0, z, self._mat("garden_ground"))
            self.bp.fill(tx, 1, tz, tx, trunk_h, tz, log)
            # leafy crown: stacked irregular ellipsoids
            layers = [
                (trunk_h - 1, 2.6, 1.7),
                (trunk_h, 2.9, 2.1),
                (trunk_h + 1, 2.4, 1.9),
                (trunk_h + 2, 1.4, 1.4),
            ]
            for dy, rad, _ in layers:
                y = int(dy)
                ri = int(math.ceil(rad))
                for dx in range(-ri, ri + 1):
                    for dz in range(-ri, ri + 1):
                        # deterministic irregular outline
                        bump = 0.18 * math.sin((dx + tx) * 1.7 + (dz + tz) * 2.3 + y)
                        if dx * dx + dz * dz <= rad * rad + bump:
                            self.bp.set(tx + dx, y, tz + dz, leaves, overwrite=False)
            self.bp.set(tx, trunk_h + 3, tz, leaves)
            self.notes.append(f"tree {ti + 1} at ({tx},{tz}), trunk height {trunk_h}")

    def _build_lanterns(self) -> None:
        for li, (x, z) in enumerate(self._lantern_positions()):
            if self.bp.get(x, 1, z) != 0:
                continue
            # clear any flower accidentally under the post
            self.bp.set(x, 0, z, self._mat("foundation"))
            self.bp.set(x, 1, z, "fence_oak")
            self.bp.set(x, 2, z, "fence_oak")
            self.bp.set(x, 3, z, self._mat("light"))
            self.notes.append(f"lantern {li + 1} at ({x},{z})")

    # -------------------------------------------------------------------- main
    def build(self) -> Blueprint:
        self.build_platform()
        self.build_hall_shell()
        self.build_interior()
        if self.crypt_on:
            self._build_crypt()
        self.build_side_windows()
        self.build_entrance()
        self.build_rose_window()
        self.build_roof()
        self.build_towers()
        self.build_portico()
        self.build_buttresses()
        self.build_garden()
        return self.bp

    def report(self) -> dict[str, Any]:
        counts = self.bp.counts()
        return {
            "name": self.design["name"], "concept": self.design["concept"], "style": self.design["style"],
            "palette": self.pal, "layout": self.L, "warnings": self.warnings, "notes": self.notes,
            "interior": self.I, "crypt": self.C, "features": self.features,
            "blocks_total": self.bp.non_air(), "bounds": self.bp.bounds(),
            "materials": dict(counts.most_common()), "spawn_world": (self.bp.origin[0] + SPAWN_LOCAL[0], self.bp.origin[1], self.bp.origin[2] + SPAWN_LOCAL[1]),
        }


def compile_design(design: dict[str, Any]) -> tuple[Blueprint, dict[str, Any]]:
    arch = Architect(design)
    bp = arch.build()
    return bp, arch.report()


if __name__ == "__main__":
    import json, sys
    src = sys.argv[1] if len(sys.argv) > 1 else None
    raw = json.load(open(src, encoding="utf-8")) if src else {}
    bp, rep = compile_design(raw)
    print(json.dumps({k: rep[k] for k in ("name", "style", "blocks_total", "bounds", "warnings", "notes", "materials")}, ensure_ascii=False, indent=2))
