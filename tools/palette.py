"""Minecraft 1.12.2 (pre-flattening) block palette used by the local AI builder.

Every entry maps a symbolic, human-friendly material name to the legacy
(numeric id, metadata) pair stored inside Anvil chunk Sections.  Besides the
vanilla 1.12.2 palette, the optional TeamYtz Building Blocks mod contributes
high-version full cubes and pillars.  Its registry ids can exceed 255, so the
world writer stores their high bits in the Anvil ``Add`` nibble.
"""
from __future__ import annotations

import json
from pathlib import Path

COLORS = [
    "white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray",
    "light_gray", "cyan", "purple", "blue", "brown", "green", "red", "black",
]
COLOR_INDEX = {c: i for i, c in enumerate(COLORS)}


class PaletteError(ValueError):
    pass


BLOCKS: dict[str, tuple[int, int]] = {
    # --- natural / mineral full blocks -------------------------------------
    "stone": (1, 0), "granite": (1, 1), "polished_granite": (1, 2),
    "diorite": (1, 3), "polished_diorite": (1, 4), "andesite": (1, 5),
    "polished_andesite": (1, 6),
    "grass": (2, 0), "dirt": (3, 0), "coarse_dirt": (3, 1), "podzol": (3, 2),
    "cobblestone": (4, 0), "bedrock": (7, 0), "sand": (12, 0), "gravel": (13, 0),
    "gold_ore": (14, 0), "iron_ore": (15, 0), "coal_ore": (16, 0),
    "diamond_ore": (56, 0), "emerald_ore": (129, 0), "lapis_ore": (21, 0),
    "redstone_ore": (73, 0), "quartz_ore": (153, 0),
    "mossy_cobblestone": (48, 0), "obsidian": (49, 0), "clay": (82, 0),
    "netherrack": (87, 0), "soul_sand": (88, 0), "ice": (79, 0),
    "packed_ice": (174, 0), "snow": (80, 0), "end_stone": (121, 0),
    "magma": (213, 0),
    # --- building blocks ----------------------------------------------------
    "glass": (20, 0), "glowstone": (89, 0), "sea_lantern": (169, 0),
    "brick_block": (45, 0), "bookshelf": (47, 0), "nether_brick": (112, 0),
    "prismarine": (168, 0), "prismarine_bricks": (168, 1), "dark_prismarine": (168, 2),
    "stone_bricks": (98, 0), "mossy_stone_bricks": (98, 1),
    "cracked_stone_bricks": (98, 2), "chiseled_stone_bricks": (98, 3),
    "quartz": (155, 0), "chiseled_quartz": (155, 1), "quartz_pillar": (155, 2),
    "sandstone": (24, 0), "chiseled_sandstone": (24, 1), "smooth_sandstone": (24, 2),
    "red_sandstone": (179, 0), "chiseled_red_sandstone": (179, 1),
    "smooth_red_sandstone": (179, 2),
    "purpur_block": (201, 0), "purpur_pillar": (202, 0), "terracotta": (172, 0),
    "gold_block": (41, 0), "iron_block": (42, 0), "diamond_block": (57, 0),
    "emerald_block": (133, 0), "lapis_block": (22, 0), "redstone_block": (152, 0),
    "coal_block": (173, 0), "melon_block": (103, 0), "pumpkin": (86, 0),
    "hay_block": (170, 0), "glowstone": (89, 0),
    # --- water & plants -----------------------------------------------------
    "water": (9, 0), "redstone_lamp": (123, 0), "lit_redstone_lamp": (124, 0),
    "iron_bars": (101, 0), "glass_pane": (102, 0), "torch": (50, 5),
    "tallgrass": (31, 1), "fern": (31, 2),
    "yellow_flower": (37, 0),
    "red_flower": (38, 0), "blue_orchid": (38, 1), "allium": (38, 2),
    "azure_bluet": (38, 3), "tulip_red": (38, 4), "tulip_orange": (38, 5),
    "tulip_white": (38, 6), "tulip_pink": (38, 7), "oxeye_daisy": (38, 8),
    "brown_mushroom": (39, 0), "red_mushroom": (40, 0), "deadbush": (32, 0),
    "sugar_cane": (83, 0), "ladder": (65, 2),
}

WOODS = ["oak", "spruce", "birch", "jungle", "acacia", "dark_oak"]
for _i, _w in enumerate(WOODS):
    BLOCKS[f"planks_{_w}"] = (5, _i)
    # logs: lower two bits select species, bits 2-3 select axis (0=Y, 1=X, 2=Z)
    if _i < 4:
        BLOCKS[f"log_{_w}"] = (17, _i)
        BLOCKS[f"log_{_w}_x"] = (17, _i | 4)
        BLOCKS[f"log_{_w}_z"] = (17, _i | 8)
    else:
        BLOCKS[f"log_{_w}"] = (162, _i - 4)
        BLOCKS[f"log_{_w}_x"] = (162, (_i - 4) | 4)
        BLOCKS[f"log_{_w}_z"] = (162, (_i - 4) | 8)

# Persistent leaves (bit 2 set); lower bits select species.
for _w, _meta in zip(WOODS, [4, 5, 6, 7, 4, 5]):
    BLOCKS[f"leaves_{_w}"] = (18 if _w in WOODS[:4] else 161, _meta)

# Stairs (base metadata 0 = ascending east); orientation is added by the compiler.
STAIRS = {
    "oak": 53, "cobblestone": 67, "brick": 108, "stone_brick": 109,
    "nether_brick": 114, "sandstone": 128, "spruce": 134, "birch": 135,
    "jungle": 136, "quartz": 156, "acacia": 163, "dark_oak": 164,
    "red_sandstone": 180, "purpur": 203,
}
for _s, _id in STAIRS.items():
    BLOCKS[f"stairs_{_s}"] = (_id, 0)

# Slabs: (id, bottom metadata). Top slab is bottom | 8.
SLABS_BOTTOM = {
    "stone": (44, 0), "sandstone": (44, 1), "petrified_oak": (44, 2),
    "cobblestone": (44, 3), "brick": (44, 4), "stone_brick": (44, 5),
    "nether_brick": (44, 6), "quartz": (44, 7),
    "oak": (126, 0), "spruce": (126, 1), "birch": (126, 2), "jungle": (126, 3),
    "acacia": (126, 4), "dark_oak": (126, 5),
    "red_sandstone": (182, 0), "purpur": (205, 0),
}
for _s, (_id, _m) in SLABS_BOTTOM.items():
    BLOCKS[f"slab_{_s}"] = (_id, _m)
    BLOCKS[f"slab_{_s}_top"] = (_id, _m | 8)

FENCES = {
    "oak": 85, "nether_brick": 113, "spruce": 188, "birch": 189,
    "jungle": 190, "dark_oak": 191, "acacia": 192,
}
for _f, _id in FENCES.items():
    BLOCKS[f"fence_{_f}"] = (_id, 0)
BLOCKS["cobblestone_wall"] = (139, 0)
BLOCKS["mossy_cobblestone_wall"] = (139, 1)

for _c, _i in COLOR_INDEX.items():
    BLOCKS[f"wool_{_c}"] = (35, _i)
    BLOCKS[f"glass_{_c}"] = (95, _i)
    BLOCKS[f"pane_{_c}"] = (160, _i)
    BLOCKS[f"terracotta_{_c}"] = (159, _i)
    BLOCKS[f"carpet_{_c}"] = (171, _i)
    BLOCKS[f"concrete_{_c}"] = (251, _i)
    BLOCKS[f"concrete_powder_{_c}"] = (252, _i)

# --- TeamYtz Building Blocks (异天庄的建筑方块) 0.2.4 ---------------------
# Catalog generated from the installed jar's stone_set.json and Forge's own
# registry snapshot.  Only full cubes and pillars are exposed as generic
# building materials; stairs/slabs/doors/... need shaped placement and are not
# advertised to the model as solid cubes.
_MOD_CATALOG = json.loads((Path(__file__).with_name("mod_blocks.json")).read_text(encoding="utf-8"))
MOD_META = {
    "modid": _MOD_CATALOG["modid"], "name": _MOD_CATALOG["mod_name"],
    "version": _MOD_CATALOG["version"], "mc": _MOD_CATALOG["mc"],
}
MOD_BLOCKS: dict[str, dict] = {b["name"]: b for b in _MOD_CATALOG["blocks"]}
MOD_CUBES = frozenset(n for n, b in MOD_BLOCKS.items() if b["kind"] in ("block", "column"))
MOD_RGB_BY_ID = {b["numeric_id"]: tuple(b["rgb"]) for b in MOD_BLOCKS.values()}
for _name, _entry in MOD_BLOCKS.items():
    BLOCKS[_name] = (_entry["numeric_id"], 0)


def resolve(name: str) -> tuple[int, int]:
    if name not in BLOCKS:
        close = [k for k in sorted(BLOCKS) if name[:4] in k][:8]
        raise PaletteError(f"unknown material '{name}'; did you mean {close}?")
    return BLOCKS[name]


def state(name: str) -> int:
    """Pack (id, meta) into one uint16 value: id*16 + meta."""
    i, m = resolve(name)
    if not (0 <= i <= 4095 and 0 <= m <= 15):
        raise PaletteError(f"block state id={i}, meta={m} cannot be packed into 16 bits")
    return (i << 4) | m


def describe(packed: int) -> str:
    """Reverse lookup for reports."""
    if packed == 0:
        return "air"
    for name, (i, m) in BLOCKS.items():
        if ((i << 4) | m) == packed:
            return name
    return f"id{packed >> 4}:meta{packed & 15}"


# --- preview colours (sRGB, deliberately slightly painterly) ----------------
_COLOR_RGB = {
    "white": (242, 240, 232), "orange": (236, 124, 38), "magenta": (192, 74, 182),
    "light_blue": (112, 180, 230), "yellow": (238, 206, 65), "lime": (124, 198, 56),
    "pink": (232, 142, 172), "gray": (66, 70, 76), "light_gray": (158, 158, 150),
    "cyan": (42, 158, 170), "purple": (124, 56, 176), "blue": (52, 72, 178),
    "brown": (116, 78, 48), "green": (74, 112, 42), "red": (176, 48, 42),
    "black": (28, 30, 36),
}

_BASE_RGB = {
    "stone": (128, 128, 128), "granite": (154, 106, 90), "polished_granite": (154, 106, 90),
    "diorite": (190, 190, 190), "polished_diorite": (192, 192, 192),
    "andesite": (136, 136, 136), "polished_andesite": (140, 140, 140),
    "grass": (116, 166, 74), "dirt": (134, 96, 67), "coarse_dirt": (120, 86, 60),
    "podzol": (122, 86, 46), "cobblestone": (118, 118, 118), "mossy_cobblestone": (100, 124, 82),
    "bedrock": (52, 52, 52), "sand": (220, 208, 156), "gravel": (136, 128, 124),
    "gold_ore": (160, 146, 104), "iron_ore": (152, 140, 126), "coal_ore": (104, 104, 104),
    "diamond_ore": (126, 170, 164), "emerald_ore": (130, 168, 132), "lapis_ore": (104, 118, 160),
    "redstone_ore": (154, 112, 106), "quartz_ore": (192, 172, 154), "obsidian": (28, 22, 44),
    "clay": (158, 164, 180), "netherrack": (124, 56, 56), "soul_sand": (82, 64, 54),
    "ice": (146, 190, 242), "packed_ice": (126, 172, 232), "snow": (244, 248, 250),
    "end_stone": (220, 222, 164), "magma": (154, 76, 42),
    "glass": (196, 226, 240), "glowstone": (246, 210, 128), "sea_lantern": (174, 230, 220),
    "brick_block": (160, 86, 72), "bookshelf": (154, 118, 76), "nether_brick": (62, 30, 36),
    "prismarine": (96, 164, 152), "prismarine_bricks": (108, 176, 164), "dark_prismarine": (52, 112, 100),
    "stone_bricks": (126, 126, 126), "mossy_stone_bricks": (106, 128, 96),
    "cracked_stone_bricks": (118, 118, 118), "chiseled_stone_bricks": (130, 130, 130),
    "quartz": (238, 232, 220), "chiseled_quartz": (240, 234, 222), "quartz_pillar": (236, 230, 216),
    "sandstone": (222, 206, 150), "chiseled_sandstone": (224, 208, 154), "smooth_sandstone": (226, 212, 158),
    "red_sandstone": (188, 102, 54), "chiseled_red_sandstone": (190, 104, 56),
    "smooth_red_sandstone": (192, 108, 58),
    "purpur_block": (172, 132, 172), "purpur_pillar": (168, 128, 168), "terracotta": (152, 94, 74),
    "gold_block": (248, 214, 82), "iron_block": (220, 220, 220), "diamond_block": (106, 226, 222),
    "emerald_block": (72, 208, 112), "lapis_block": (42, 84, 174), "redstone_block": (178, 36, 28),
    "coal_block": (36, 36, 38), "melon_block": (128, 172, 64), "pumpkin": (216, 136, 42),
    "hay_block": (206, 178, 76), "water": (64, 126, 214), "redstone_lamp": (126, 86, 54),
    "lit_redstone_lamp": (246, 206, 128), "iron_bars": (170, 174, 178),
    "glass_pane": (204, 230, 242), "torch": (250, 200, 90), "tallgrass": (112, 160, 72),
    "fern": (96, 148, 72), "yellow_flower": (246, 216, 64), "red_flower": (214, 54, 48),
    "blue_orchid": (84, 186, 222), "allium": (188, 132, 232), "azure_bluet": (222, 232, 236),
    "tulip_red": (206, 52, 46), "tulip_orange": (238, 132, 44), "tulip_white": (242, 242, 234),
    "tulip_pink": (238, 166, 196), "oxeye_daisy": (238, 236, 222),
    "brown_mushroom": (160, 126, 96), "red_mushroom": (204, 60, 54), "deadbush": (154, 116, 70),
    "sugar_cane": (140, 190, 96), "ladder": (176, 136, 84),
}
_WOOD_RGB = {
    "oak": (168, 132, 82), "spruce": (116, 84, 50), "birch": (216, 204, 164),
    "jungle": (166, 118, 76), "acacia": (188, 104, 58), "dark_oak": (78, 54, 34),
}
_LEAF_RGB = {
    "oak": (92, 138, 58), "spruce": (68, 104, 74), "birch": (126, 162, 84),
    "jungle": (84, 144, 58), "acacia": (124, 154, 64), "dark_oak": (72, 112, 52),
}


def rgb(packed: int) -> tuple[int, int, int]:
    """Approximate preview colour for a packed block state."""
    if packed == 0:
        return (0, 0, 0)
    bid, meta = packed >> 4, packed & 15
    if bid in MOD_RGB_BY_ID:
        return MOD_RGB_BY_ID[bid]
    if bid == 5:
        return _WOOD_RGB[WOODS[meta & 7]]
    if bid in (17, 162):
        return _WOOD_RGB[WOODS[(meta & 3) + (4 if bid == 162 else 0)]]
    if bid in (18, 161):
        return _LEAF_RGB[WOODS[(meta & 3) + (4 if bid == 161 else 0)]]
    if bid in (95, 160, 159, 35, 171, 251, 252):
        return _COLOR_RGB[COLORS[meta & 15]]
    if bid in (44, 126, 182, 205):
        family = {44: ["stone", "sandstone", "planks_oak", "cobblestone", "brick_block", "stone_bricks", "nether_brick", "quartz"],
                  126: ["planks_oak", "planks_spruce", "planks_birch", "planks_jungle", "planks_acacia", "planks_dark_oak"],
                  182: ["red_sandstone"], 205: ["purpur_block"]}[bid]
        return rgb(state(family[min(meta & 7, len(family) - 1)]))
    if bid in STAIRS.values():
        name = next(k for k, v in STAIRS.items() if v == bid)
        return rgb(state({"cobblestone": "cobblestone", "stone_brick": "stone_bricks", "brick": "brick_block",
                          "quartz": "quartz", "sandstone": "sandstone", "red_sandstone": "red_sandstone",
                          "purpur": "purpur_block", "nether_brick": "nether_brick"}.get(name, f"planks_{name}")))
    if bid in (85, 188, 189, 190, 191, 192, 113):
        name = next(k for k, v in FENCES.items() if v == bid)
        return rgb(state(f"planks_{name}" if name != "nether_brick" else "nether_brick"))
    if bid == 139:
        return (112, 112, 112) if meta == 0 else (100, 122, 84)
    if bid == 50:
        return _BASE_RGB["torch"]
    name = describe(packed)
    return _BASE_RGB.get(name, (200, 60, 200))


# Sensible defaults for optional palette fields.
PALETTE_DEFAULTS = {
    "foundation": "stone_bricks",
    "wall": "quartz",
    "wall_accent": "chiseled_quartz",
    "pillar": "quartz_pillar",
    "trim": "stone_bricks",
    "floor": "smooth_sandstone",
    "roof": "prismarine",
    "roof_accent": "stone_bricks",
    "glass": "glass_light_blue",
    "glass_accent": "glass_white",
    "light": "sea_lantern",
    "path": "stone_bricks",
    "garden_ground": "grass",
    "flower": "allium",
    "tree_leaves": "leaves_birch",
    "tower": "stone_bricks",
}


# Human-facing names for the vanilla materials most often chosen by the local
# designer.  The build pipeline keeps using the internal English ids; this is
# presentation only, so the web desk never shows raw ids to the player.
VANILLA_ZH = {
    "stone": "石头", "granite": "花岗岩", "polished_granite": "磨制花岗岩",
    "diorite": "闪长岩", "polished_diorite": "磨制闪长岩", "andesite": "安山岩",
    "polished_andesite": "磨制安山岩", "grass": "草方块", "dirt": "泥土",
    "coarse_dirt": "砂土", "podzol": "灰化土", "cobblestone": "圆石",
    "mossy_cobblestone": "苔石", "sand": "沙子", "gravel": "沙砾",
    "clay": "黏土块", "obsidian": "黑曜石", "netherrack": "下界岩",
    "soul_sand": "灵魂沙", "ice": "冰", "packed_ice": "浮冰", "snow": "雪块",
    "end_stone": "末地石", "magma": "岩浆块", "glass": "玻璃",
    "glowstone": "荧石", "sea_lantern": "海晶灯", "brick_block": "红砖块",
    "bookshelf": "书架", "nether_brick": "下界砖块", "prismarine": "海晶石",
    "prismarine_bricks": "海晶石砖", "dark_prismarine": "暗海晶石",
    "stone_bricks": "石砖", "mossy_stone_bricks": "苔石砖",
    "cracked_stone_bricks": "裂纹石砖", "chiseled_stone_bricks": "錾制石砖",
    "quartz": "石英块", "chiseled_quartz": "錾制石英块", "quartz_pillar": "石英柱",
    "sandstone": "砂岩", "chiseled_sandstone": "錾制砂岩",
    "smooth_sandstone": "平滑砂岩", "red_sandstone": "红砂岩",
    "chiseled_red_sandstone": "錾制红砂岩", "smooth_red_sandstone": "平滑红砂岩",
    "purpur_block": "紫珀块", "purpur_pillar": "紫珀柱", "terracotta": "陶瓦",
    "gold_block": "金块", "iron_block": "铁块", "diamond_block": "钻石块",
    "emerald_block": "绿宝石块", "lapis_block": "青金石块",
    "redstone_block": "红石块", "coal_block": "煤炭块", "melon_block": "西瓜",
    "pumpkin": "南瓜", "hay_block": "干草块", "redstone_lamp": "红石灯",
    "lit_redstone_lamp": "点亮的红石灯", "iron_bars": "铁栏杆",
    "glass_pane": "玻璃板", "water": "水", "ladder": "梯子",
}

_WOOD_ZH = {"oak": "橡木", "spruce": "云杉木", "birch": "白桦木", "jungle": "丛林木",
            "acacia": "金合欢木", "dark_oak": "深色橡木"}
_COLOR_ZH = {"white": "白色", "orange": "橙色", "magenta": "品红色", "light_blue": "淡蓝色",
             "yellow": "黄色", "lime": "黄绿色", "pink": "粉红色", "gray": "灰色",
             "light_gray": "淡灰色", "cyan": "青色", "purple": "紫色", "blue": "蓝色",
             "brown": "棕色", "green": "绿色", "red": "红色", "black": "黑色"}
_LEAF_ZH = {"oak": "橡树", "spruce": "云杉", "birch": "白桦", "jungle": "丛林"}


def display_name(name: str) -> str:
    """Chinese label for a material id (vanilla or the optional mod catalog)."""
    if name in MOD_BLOCKS:
        return MOD_BLOCKS[name].get("zh") or name
    if name in VANILLA_ZH:
        return VANILLA_ZH[name]
    if name.startswith("planks_") and name[7:] in _WOOD_ZH:
        return f"{_WOOD_ZH[name[7:]]}木板"
    if name.startswith("log_") and name[4:] in _WOOD_ZH:
        return f"{_WOOD_ZH[name[4:]]}原木"
    if name.startswith("leaves_") and name[7:] in _LEAF_ZH:
        return f"{_LEAF_ZH[name[7:]]}树叶"
    if name.startswith("glass_") and name[6:] in _COLOR_ZH:
        return f"{_COLOR_ZH[name[6:]]}染色玻璃"
    if name.startswith("carpet_") and name[7:] in _COLOR_ZH:
        return f"{_COLOR_ZH[name[7:]]}地毯"
    return name
