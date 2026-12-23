"""Turn a free-form Chinese request into a reviewable, editable requirement card.

The local model only makes the semantic reading.  Every number that reaches the
compiler is chosen here from a small, explicit set of profiles, then checked by
architect.normalize_design.  A card is a proposal: nothing is built until the
user confirms it through the local web app.
"""
from __future__ import annotations

import copy
import json
import math
import re
from typing import Any

import architect
import ask_model

STYLES: dict[str, dict[str, str]] = {
    "celestial_temple": {
        "label": "星穹圣殿",
        "note": "象牙白石材、金色装饰与圣洁穹顶",
        "palette": "象牙白、暖金与天空蓝，圣洁明亮",
        "garden": "对称修剪的花园、喷泉与暖色灯光",
    },
    "forest_sanctuary": {
        "label": "森语圣所",
        "note": "白墙、青绿或翡翠色屋顶与自然材质",
        "palette": "海晶青绿、石英白与苔石的自然配色",
        "garden": "草木丰茂、灯柱点缀的宁静花园",
    },
    "royal_cathedral": {
        "label": "王庭大教堂",
        "note": "高耸山墙、双塔尖顶、飞扶壁与彩窗",
        "palette": "庄严石材主色、深色屋顶与金色或宝石蓝点缀",
        "garden": "对称石径、花坛与灯柱，衬托大教堂的仪式感",
    },
    "moonlit_observatory": {
        "label": "月影观星台",
        "note": "深蓝、银白、紫色与发光方块的梦幻气质",
        "palette": "深蓝与紫色屋顶、银白墙体和海晶灯点缀",
        "garden": "夜色花境、灯柱与喷泉，营造静谧的观星场所",
    },
}

SCALE_INFO: dict[str, dict[str, str]] = {
    "compact": {"label": "精致", "note": "紧凑的小体量，细节集中"},
    "balanced": {"label": "均衡", "note": "标准地标比例，舒展而稳重"},
    "grand": {"label": "宏伟", "note": "当前生成器上限：最宽、最深、最高"},
}

# Widths/lengths are odd by design.  These are the only values the card hands
# to the compiler; the model's own numbers are never trusted or passed through.
_PROFILES: dict[tuple[str, str], dict[str, Any]] = {
    ("dome", "compact"): dict(hall_width=17, hall_length=23, wall_height=12, roof_height=9,
        dome_radius=6, dome_height=8, tower_radius=3, tower_height=22, spire=7,
        win_spacing=5, win_width=1, win_height=4, ent_width=3, ent_height=5,
        trees=2, flowers=3, lanterns=4),
    ("dome", "balanced"): dict(hall_width=19, hall_length=27, wall_height=14, roof_height=10,
        dome_radius=8, dome_height=12, tower_radius=4, tower_height=28, spire=9,
        win_spacing=5, win_width=2, win_height=6, ent_width=5, ent_height=6,
        trees=4, flowers=6, lanterns=6),
    ("dome", "grand"): dict(hall_width=21, hall_length=31, wall_height=18, roof_height=11,
        dome_radius=9, dome_height=16, tower_radius=4, tower_height=36, spire=12,
        win_spacing=4, win_width=3, win_height=7, ent_width=5, ent_height=7,
        trees=8, flowers=8, lanterns=8),
    ("gable", "compact"): dict(hall_width=17, hall_length=23, wall_height=14, roof_height=8,
        dome_radius=6, dome_height=8, tower_radius=3, tower_height=24, spire=8,
        win_spacing=5, win_width=1, win_height=5, ent_width=3, ent_height=5,
        trees=2, flowers=3, lanterns=4),
    ("gable", "balanced"): dict(hall_width=19, hall_length=27, wall_height=16, roof_height=10,
        dome_radius=8, dome_height=12, tower_radius=4, tower_height=32, spire=10,
        win_spacing=5, win_width=2, win_height=6, ent_width=5, ent_height=6,
        trees=4, flowers=6, lanterns=6),
    ("gable", "grand"): dict(hall_width=21, hall_length=31, wall_height=18, roof_height=14,
        dome_radius=9, dome_height=16, tower_radius=4, tower_height=36, spire=12,
        win_spacing=5, win_width=3, win_height=7, ent_width=5, ent_height=7,
        trees=8, flowers=8, lanterns=8),
}

MAX_REQUEST_CHARS = 1000
MAX_FEEDBACK_CHARS = 500
MAX_REVISION_NUMBER = 99

# Reference-image observation metadata.  Only these fields are accepted from
# the untrusted browser round-trip; everything else is dropped.
REFERENCE_LEVELS: dict[str, str] = {
    "mood": "配色与氛围",
    "style": "风格与母题",
    "layout": "体量与布局",
}
REFERENCE_PROVIDERS: dict[str, str] = {
    "vlm": "本地视觉模型分析",
    "heuristic": "离线图像特征（未启动视觉模型）",
}
HEURISTIC_ASSUMPTION = "参考图只按离线图像特征提取了主色与构图线索，未做深度语义识别。"

ROOF_STYLE_LABELS: dict[str, str] = {"dome": "穹顶", "gable": "尖顶山墙"}

# Flat dotted keys the revision model is allowed to patch.  Derived fields
# (layout, style_label, ...) and everything else are never taken from a patch.
REVISION_PATCH_KEYS = (
    "style", "roof_style", "scale", "towers", "portico", "buttresses",
    "rose_window", "fountain", "trees", "flowers", "lanterns", "title",
    "summary", "vision", "palette_direction", "highlights", "garden_theme",
    "interior.enabled", "interior.furniture", "interior.decor", "interior.lighting",
    "crypt.enabled", "crypt.depth",
)
_REVISION_PATCH_KEY_SET = frozenset(REVISION_PATCH_KEYS)
_INTERIOR_PART_KEYS = ("interior.furniture", "interior.decor", "interior.lighting")
SCOPE_NOTE = (
    "当前生成器施工范围：单座参数化地标，主厅宽 17–21、长 23–31、墙高 12–18 格，最高塔 36 格，"
    "以 1.12.2 原版方块为基础，并已安装“异天庄的建筑方块”模组：可选其高版本全方块与柱"
    "（竹、樱花木、苍白橡木、杨木、深板岩、凝灰岩、方解石、氧化铜、朱砂、硫磺、黑石等）作墙面、地面、立柱和装饰；"
    "模组不发光，灯光仍用原版发光方块。默认加入按风格生成的室内陈设：阶梯长椅、书架、挂毯、花槽，"
    "以及吊灯、柱灯、祭坛灯等真实发光方块；可开启可探索地下石墓室：双格宽步行楼梯、"
    "8–12 级深度、石柱、石棺、圣物台和墓室照明。室内与地下均由风格模板程序化生成，"
    "不是自由设计的户型或逐件定制的家具；不含红石、命令方块、自定义地形、多建筑群，"
    "也不能照着参考图逐块复刻。花园乔木、花簇、灯柱各 0–8；窗户与玫瑰窗为装饰性简化。"
)


def _system_prompt() -> str:
    return (
        "你是本地 Minecraft 建筑工坊的需求整理员。你的唯一任务是把用户的一段中文建筑想法，"
        "提取成一张可确认、可修改的需求卡。你不是施工队：现在绝不能声称已经开工或建成。"
        "只输出一个合法的 JSON 对象，不要 Markdown，不要解释。\n\n"
        "【这座工坊实际能做的】\n"
        "- 只做 Minecraft Java 1.12.2 的单座地标，固定花园场地约 42×45 格，正门朝南。"
        "方块以原版为基础，已安装“异天庄的建筑方块 0.2.4”模组，可使用其中高版本的全方块和柱"
        "（如竹木板、樱花木、苍白橡木、杨木、深板岩、凝灰岩、方解石、铜块/氧化铜、朱砂、硫磺、黑石、玄武岩）；"
        "模组只提供装饰方块，不提供新灯源、物品玩法或实体。\n"
        "- style 四选一：celestial_temple（星穹圣殿：古典柱廊、穹顶、金饰，明亮圣洁）；"
        "forest_sanctuary（森语圣所：白墙、翡翠/青绿屋顶、花园，清新自然）；"
        "royal_cathedral（王庭大教堂：高耸山墙、双塔尖顶、飞扶壁、彩窗，庄严）；"
        "moonlit_observatory（月影观星台：深蓝、银白、紫色与发光方块，神秘梦幻）。\n"
        "- roof_style 二选一：dome = 穹顶形制，通常有正门柱廊；gable = 陡峭人字形屋顶，"
        "通常配双塔和飞扶壁。它是建筑形制，不是屋顶材料。\n"
        "- scale 三选一，表示在当前生成器上限以内的相对规模：compact（小巧精致）、"
        "balanced（均衡标准）、grand（最宏伟：主厅最宽最深，墙最高，塔最高、花园最满）。"
        "用户说宏大、气派、雄伟、尽量大，选 grand；说小巧、简单、精致，选 compact；"
        "没提规模且没有线索，选 balanced。\n"
        "- 可调特征：towers（正立面双塔）、portico（正门柱廊）、buttresses（飞扶壁）、"
        "rose_window（圆形玫瑰窗）、fountain（中央喷泉）。towers=true 时柱廊会被省略，"
        "所以两者不要同时为 true。\n"
        "- interior：室内陈设，包含 enabled、furniture、decor、lighting 四个布尔值。"
        "默认全部 true：furniture=阶梯长椅与书架，decor=壁挂/挂毯与花槽，"
        "lighting=吊灯、柱灯与祭坛灯（真实发光方块）。用户明确不要某类才设为 false；"
        "只要求空壳或朴素无装饰的室内时设 enabled=false。\n"
        "- crypt：可探索地下石墓室，包含 enabled（布尔）和 depth（8–12 的整数，台阶数/下降深度）。"
        "默认 enabled=false、depth=9。只有用户明确想要地下室、地宫、地下墓室或可探索地下空间时才设 enabled=true；"
        "没提地下就不要擅自开启。depth 未指定用 9，说更深/大规模可用 10–12。\n"
        "- garden 里 trees、flowers、lanterns 各为 0–8 的整数。用户明确说数量就照填并截到 0–8；"
        "未提就填 null，由工坊按规模给默认值。\n\n"
        "【必须诚实标出的边界】\n"
        "用户想要但当前做不到的，不要假装支持，逐条写进 unsupported（简短中文，最多 5 条）。例如："
        "要求高度/占地明显超过上限（用 grand 作为最接近的规模，并写明无法达到多少格）；"
        "完全自由设计的室内户型、逐件指定家具造型/材质/坐标、逐块还原室内光影；"
        "非石墓风格或超过 12 级的任意地下室、自定义房间；红石、电梯、命令方块；"
        "自定义地形、浮空岛、水域、瀑布；多座建筑组成的城市/王国；指定外部图片逐块还原；"
        "其他游戏版本；未安装的其他模组、模组新物品/实体/玩法；模组的楼梯/半砖/门等复杂变体不由 AI 自动选用；"
        "非原版光影或材质包。已安装的异天庄建筑方块的全方块与柱可用，不要把它们列为 unsupported。"
        "不要因为用户没提就编造 unsupported。用户只描述氛围、颜色、用途或规模时，尽量在现有能力里"
        "选最贴近的风格与形制，把推断写进 assumptions（最多 5 条），不要动辄拒绝。\n\n"
        "【字段说明】\n"
        "- title：4–8 个汉字左右的建筑名，取自用户意象，不要每次都用同一个名字。\n"
        "- summary：一句不超过 45 字的中文，准确复述用户想要什么。\n"
        "- style / roof_style / scale：只能填上面的英文枚举。\n"
        "- towers / portico / buttresses / rose_window / fountain：布尔值。用户未明确提及的，"
        "按所选风格与形制给合理默认；明确提到的必须反映。\n"
        "- trees / flowers / lanterns：整数 0–8 或 null。\n"
        "- vision：一句有画面感的整体意象（25–60 字），必须与用户的气质和配色一致。\n"
        "- palette_direction：中文配色方向，点明主墙、屋顶、点缀和玻璃的色系；用户指定颜色必须保留，"
        "但不要写具体英文材料名，材料由后续设计师选择。\n"
        "- highlights：3–4 个与需求相关的设计亮点短语。\n"
        "- garden_theme：一句花园、喷泉、灯光的氛围描述（12–40 字）。\n"
        "- assumptions：你替用户采用的默认或推断；没有就输出 []。\n"
        "- unsupported：超出能力、当前不会实现的部分；没有就输出 []。\n\n"
        "【输出 JSON 模板】\n"
        '{"title":"...","summary":"...","style":"...","roof_style":"dome 或 gable","scale":"compact 或 balanced 或 grand",'
        '"towers":true,"portico":false,"buttresses":false,"rose_window":true,"fountain":true,'
        '"interior":{"enabled":true,"furniture":true,"decor":true,"lighting":true},'
        '"crypt":{"enabled":false,"depth":9},'
        '"trees":null,"flowers":null,"lanterns":null,"vision":"...","palette_direction":"...",'
        '"highlights":["...","...","..."],"garden_theme":"...","assumptions":[],"unsupported":[]}\n'
        "现在只输出这个 JSON。"
    )


_REFERENCE_LEVEL_RULES: dict[str, str] = {
    "mood": "只借参考图的主色、明暗与气质；建筑形制可以自由发挥，不必对应图中的建筑类型或布局。",
    "style": "借参考图的风格轮廓、母题与材料感觉；不要照搬图中的布局。",
    "layout": "尽量参考参考图的大轮廓、体块关系与前后层次；但绝不声称逐块复刻参考图。",
}


def _observation_for_prompt(reference: dict[str, Any]) -> dict[str, Any]:
    """The compact observation card shown to the local text model."""
    return {
        "image_name": reference.get("image_name", ""),
        "width": reference.get("width", 0),
        "height": reference.get("height", 0),
        "level": reference.get("level", ""),
        "level_label": reference.get("level_label", ""),
        "observation": copy.deepcopy(reference.get("observation") or {}),
        "notes": copy.deepcopy(reference.get("notes") or []),
    }


def _reference_prompt_block(reference: dict[str, Any]) -> str:
    level = str(reference.get("level") or "")
    label = str(reference.get("level_label") or REFERENCE_LEVELS.get(level, "") or "未注明")
    rule = _REFERENCE_LEVEL_RULES.get(level, "只把观察卡当作配色、风格与体量的灵感，不要逐项硬套，更不要编造图中没有的细节。")
    return (
        "【参考图观察卡（待验证的推断，不是用户明确指令）】\n"
        + json.dumps(_observation_for_prompt(reference), ensure_ascii=False, indent=2)
        + f"\n\n【参考程度：{label}（{level or '未注明'}）】\n{rule}\n\n"
        "【参考图使用规则】\n"
        "- 观察卡是视觉分析给出的待验证推断，不是用户明确指令，也不是必须逐条照搬的字段。\n"
        "- 用户的补充文字优先于图片推断；两者冲突时以补充文字为准。\n"
        "- 不要编造观察卡里没有的图中细节，不要声称能照着参考图逐块复刻。\n"
        "- 仍然只输出系统提示要求的同一份需求卡 JSON 模板，不要输出观察卡本身。\n"
    )


def parse_messages(user_text: str, reference: dict[str, Any] | None = None) -> list[dict[str, str]]:
    cleaned = _clean_reference(reference)
    if cleaned is None:
        return [
            {"role": "system", "content": _system_prompt()},
            {"role": "user", "content": "请把下面这段需求整理成需求卡：\n\n" + user_text},
        ]
    supplement = user_text.strip()
    if supplement:
        ask = (
            "请把下面这次需求整理成需求卡（参考图观察卡 + 用户补充要求）：\n\n"
            + _reference_prompt_block(cleaned)
            + "\n【用户补充要求（优先于图片推断）】\n" + supplement
        )
    else:
        ask = (
            "请把下面这次需求整理成需求卡。用户没有另写补充文字，请只根据参考图观察卡与参考规则提炼：\n\n"
            + _reference_prompt_block(cleaned)
            + "\n【用户补充要求】\n（未填写。请优先落实观察卡中置信度较高、与参考程度相符的特征，不确定的地方写进 assumptions，不要编造。）"
        )
    return [
        {"role": "system", "content": _system_prompt()},
        {"role": "user", "content": ask},
    ]


def _loose_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in {"true", "yes", "1", "是", "需要", "有", "要", "开启"}:
            return True
        if v in {"false", "no", "0", "否", "不需要", "没有", "不要", "关闭"}:
            return False
    return None


def _loose_int(value: Any, default: int, lo: int = 0, hi: int = 8) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        v = int(round(float(str(value).strip())))
    except (TypeError, ValueError, OverflowError):
        return default
    return min(max(v, lo), hi)


def _clean_text(value: Any, default: str, limit: int) -> str:
    if not isinstance(value, str):
        value = str(value) if value is not None else default
    value = re.sub(r"\s+", " ", value).strip()
    return value[:limit] or default


def _clean_list(value: Any, limit: int = 5, item_limit: int = 120) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        if not isinstance(item, (str, int, float)):
            continue
        text = re.sub(r"\s+", " ", str(item)).strip(" -•·\t")
        if text and text not in out:
            out.append(text[:item_limit])
        if len(out) >= limit:
            break
    return out


def _clean_str(value: Any, limit: int) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()[:limit]


def _clean_reference(reference: Any) -> dict[str, Any] | None:
    """Keep only the expected reference-observation fields (deep copy)."""
    if not isinstance(reference, dict) or not reference:
        return None
    level = _clean_str(reference.get("level"), 20).lower()
    if level not in REFERENCE_LEVELS:
        level = ""
    level_label = _clean_str(reference.get("level_label"), 40) or REFERENCE_LEVELS.get(level, "")
    provider = _clean_str(reference.get("provider"), 20).lower()
    if provider not in REFERENCE_PROVIDERS:
        provider = ""
    provider_label = _clean_str(reference.get("provider_label"), 80) or REFERENCE_PROVIDERS.get(provider, "")
    raw_obs = reference.get("observation") if isinstance(reference.get("observation"), dict) else {}
    confidence = _clean_str(raw_obs.get("confidence"), 10).lower()
    if confidence not in {"low", "medium", "high"}:
        confidence = ""
    observation = {
        "summary": _clean_str(raw_obs.get("summary"), 600),
        "scene_type": _clean_str(raw_obs.get("scene_type"), 80),
        "style_tags": _clean_list(raw_obs.get("style_tags"), limit=12, item_limit=40),
        "palette": _clean_list(raw_obs.get("palette"), limit=12, item_limit=40),
        "motifs": _clean_list(raw_obs.get("motifs"), limit=12, item_limit=60),
        "composition": _clean_str(raw_obs.get("composition"), 400),
        "architecture": _clean_str(raw_obs.get("architecture"), 400),
        "landscape": _clean_str(raw_obs.get("landscape"), 300),
        "uncertainties": _clean_list(raw_obs.get("uncertainties"), limit=8, item_limit=160),
        "confidence": confidence,
    }
    return {
        "image_name": _clean_str(reference.get("image_name"), 200),
        "width": _loose_int(reference.get("width"), 0, 0, 1000000),
        "height": _loose_int(reference.get("height"), 0, 0, 1000000),
        "sha256": _clean_str(reference.get("sha256"), 128),
        "level": level,
        "level_label": level_label,
        "provider": provider,
        "provider_label": provider_label,
        "observation": observation,
        "notes": _clean_list(reference.get("notes"), limit=10, item_limit=300),
    }


def _json_safe(value: Any) -> Any:
    """Return a plain JSON-compatible deep copy of an untrusted value."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return None


_NOTE_TERMS: dict[str, str] = {
    **{key: info["label"] for key, info in STYLES.items()},
    **{key: info["label"] for key, info in SCALE_INFO.items()},
}


def _humanize_terms(text: str) -> str:
    """Keep internal enum names out of notes that are shown to the user."""
    for key, label in _NOTE_TERMS.items():
        text = re.sub(r"\s*(?<![A-Za-z0-9_])" + re.escape(key) + r"(?![A-Za-z0-9_])\s*",
                      label, text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", text).strip()


_STYLE_ALIASES: dict[str, str] = {
    "celestial": "celestial_temple", "星穹圣殿": "celestial_temple", "圣殿": "celestial_temple",
    "forest": "forest_sanctuary", "森语圣所": "forest_sanctuary", "森林": "forest_sanctuary",
    "royal": "royal_cathedral", "王庭大教堂": "royal_cathedral", "哥特": "royal_cathedral",
    "moonlit": "moonlit_observatory", "月影观星台": "moonlit_observatory", "观星台": "moonlit_observatory",
}


def _known_style(value: Any) -> str | None:
    v = str(value or "").strip().lower()
    if v in STYLES:
        return v
    aliases = _STYLE_ALIASES
    for key, target in aliases.items():
        if key in v:
            return target
    return None


def _style(value: Any) -> str:
    return _known_style(value) or "celestial_temple"


def _scale(value: Any) -> str:
    v = str(value or "").strip().lower()
    if v in SCALE_INFO:
        return v
    if any(word in v for word in ("compact", "small", "tiny", "小巧", "精致", "迷你", "小")):
        return "compact"
    if any(word in v for word in ("grand", "large", "huge", "史诗", "宏大", "宏伟", "壮丽", "气派", "雄伟", "大")):
        return "grand"
    return "balanced"


def normalize_card(raw: dict[str, Any], original_text: str = "",
                   reference: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate untrusted model/UI output and return a complete card.

    Layout is rebuilt solely from the enumerated style / roof form / scale and
    the small set of supported toggles and counts.  ``reference`` is the
    cleaned observation metadata for an image-guided request; it never feeds
    dimensions or layout numbers.
    """
    if not isinstance(raw, dict):
        raise ValueError("需求卡必须是一个对象")
    cleaned_ref = _clean_reference(reference)
    style = _style(raw.get("style"))
    roof = str(raw.get("roof_style") or "").strip().lower()
    if roof not in architect.ROOF_STYLES:
        roof = "gable" if style == "royal_cathedral" else "dome"
    scale = _scale(raw.get("scale"))
    p = _PROFILES[(roof, scale)]

    def opt_bool(key: str, default: bool) -> bool:
        b = _loose_bool(raw.get(key))
        return default if b is None else b

    towers = opt_bool("towers", style == "royal_cathedral" and roof == "gable")
    if roof == "gable":
        portico_default = False
    else:
        portico_default = not towers
    portico = opt_bool("portico", portico_default)
    buttresses = opt_bool("buttresses", roof == "gable" and (towers or style == "royal_cathedral"))
    rose = opt_bool("rose_window", True)
    fountain = opt_bool("fountain", True)
    trees = _loose_int(raw.get("trees"), p["trees"])
    flowers = _loose_int(raw.get("flowers"), p["flowers"])
    lanterns = _loose_int(raw.get("lanterns"), p["lanterns"])
    raw_i = raw.get("interior") if isinstance(raw.get("interior"), dict) else {}
    interior_on = _loose_bool(raw_i.get("enabled"))
    interior_on = True if interior_on is None else interior_on
    def _interior_part(key: str) -> bool:
        if not interior_on:
            return False
        b = _loose_bool(raw_i.get(key))
        return True if b is None else b
    interior_in = {
        "enabled": interior_on,
        "furniture": _interior_part("furniture"),
        "decor": _interior_part("decor"),
        "lighting": _interior_part("lighting"),
    }
    raw_c = raw.get("crypt") if isinstance(raw.get("crypt"), dict) else {}
    crypt_on = _loose_bool(raw_c.get("enabled"))
    crypt_in = {
        "enabled": False if crypt_on is None else crypt_on,
        "depth": _loose_int(raw_c.get("depth"), 9, 8, 12),
    }

    tower_roof = "cone" if roof == "gable" else "dome"
    layout_in = {
        "hall_width": p["hall_width"], "hall_length": p["hall_length"],
        "wall_height": p["wall_height"], "roof_style": roof, "roof_height": p["roof_height"],
        "dome": {"radius": p["dome_radius"], "height": p["dome_height"]},
        "towers": {"enabled": towers, "radius": p["tower_radius"], "height": p["tower_height"],
                   "spire_height": p["spire"], "roof": tower_roof},
        "portico": portico, "buttresses": buttresses, "rose_window": rose,
        "windows": {"spacing": p["win_spacing"], "width": p["win_width"], "height": p["win_height"]},
        "entrance": {"width": p["ent_width"], "height": p["ent_height"]},
        "garden": {"trees": trees, "flowers": flowers, "lanterns": lanterns},
        "fountain": fountain,
    }
    safe_design, design_warnings = architect.normalize_design({
        "name": _clean_text(raw.get("title"), "星辉圣所", 24),
        "palette": copy.deepcopy(architect.PALETTE_DEFAULTS),
        "layout": layout_in,
        "interior": interior_in,
        "crypt": crypt_in,
    })
    layout = safe_design["layout"]
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", safe_design["name"]).strip(" .")[:24] or "星辉圣所"
    info = STYLES[style]
    vision = _clean_text(raw.get("vision"), f"一座以{info['label']}为灵感的地标", 120)
    summary = _clean_text(raw.get("summary"), f"想要一座{info['label']}风格的建筑", 100)
    # Six slots (instead of the model-facing five) keep an already normalized
    # card idempotent when it is fed back into normalize_card during a revision.
    assumptions = [_humanize_terms(item) for item in _clean_list(raw.get("assumptions"), limit=6)]
    if layout["towers"]["enabled"] and portico:
        note = "双塔占据正立面，本方案自动省略正门柱廊。"
        if note not in assumptions:
            assumptions.insert(0, note)
    for w in design_warnings:
        if "portico" not in w.lower():
            assumptions.append("参数已校准：" + w)
    heuristic = bool(cleaned_ref and cleaned_ref.get("provider") == "heuristic")
    if heuristic and HEURISTIC_ASSUMPTION not in assumptions:
        assumptions.append(HEURISTIC_ASSUMPTION)
    assumptions = assumptions[:6]
    if heuristic and HEURISTIC_ASSUMPTION not in assumptions:
        # Never let truncation hide the honest offline-features disclaimer.
        assumptions = assumptions[:5] + [HEURISTIC_ASSUMPTION]
    revision_number = _loose_int(raw.get("revision_number", 1), 1, 1, MAX_REVISION_NUMBER)
    raw_revision = raw.get("revision")
    revision = _json_safe(raw_revision) if isinstance(raw_revision, dict) else None
    return {
        "title": title,
        "summary": summary,
        "style": style,
        "style_label": info["label"],
        "style_note": info["note"],
        "roof_style": roof,
        "scale": scale,
        "scale_label": SCALE_INFO[scale]["label"],
        "scale_note": SCALE_INFO[scale]["note"],
        "vision": vision,
        "palette_direction": _clean_text(raw.get("palette_direction"), info["palette"], 120),
        "highlights": _clean_list(raw.get("highlights"), limit=4, item_limit=60) or [info["note"]],
        "garden_theme": _clean_text(raw.get("garden_theme"), info["garden"], 100),
        "towers": layout["towers"]["enabled"],
        "portico": layout["portico"],
        "buttresses": layout["buttresses"],
        "rose_window": layout["rose_window"],
        "fountain": layout["fountain"],
        "trees": layout["garden"]["trees"],
        "flowers": layout["garden"]["flowers"],
        "lanterns": layout["garden"]["lanterns"],
        "interior": safe_design["interior"],
        "crypt": safe_design["crypt"],
        "assumptions": assumptions[:6],
        "unsupported": [_humanize_terms(item) for item in _clean_list(raw.get("unsupported"), limit=6, item_limit=160)],
        "original_text": _clean_text(original_text, "", 2000),
        "input_mode": "image" if cleaned_ref else "text",
        "reference_level": cleaned_ref["level"] if cleaned_ref else "",
        "reference_label": cleaned_ref["level_label"] if cleaned_ref else "",
        "reference": copy.deepcopy(cleaned_ref) if cleaned_ref else None,
        "revision_number": revision_number,
        "revision": revision,
        "layout": layout,
        "scope_note": SCOPE_NOTE,
    }


def parse_requirements(text: str, url: str = ask_model.DEFAULT_URL, model: str = ask_model.MODEL,
                       log_dir=None, reference: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Ask the local model for a semantic reading, with validation retries.

    In image mode (``reference`` given) the text may be empty and is treated as
    an optional supplement that outranks inferences drawn from the image.
    """
    cleaned_ref = _clean_reference(reference)
    text = text.strip() if isinstance(text, str) else ("" if text is None else str(text).strip())
    if not text and cleaned_ref is None:
        raise ValueError("请先写下你的建筑想法")
    if len(text) > MAX_REQUEST_CHARS:
        raise ValueError(f"需求最多写 {MAX_REQUEST_CHARS} 个字符，请精简后再试")
    messages = parse_messages(text, reference=cleaned_ref)
    input_mode = "image" if cleaned_ref else "text"
    last_err: Exception | None = None
    for attempt in range(1, 4):
        try:
            raw_text, meta = ask_model.chat(
                messages, max_tokens=1350, temperature=0.35 if attempt > 1 else 0.55,
                top_p=0.9, json_mode=True, url=url, model=model,
            )
            if log_dir is not None:
                from pathlib import Path
                p = Path(log_dir)
                p.mkdir(parents=True, exist_ok=True)
                (p / f"card-raw-attempt{attempt}.txt").write_text(raw_text, encoding="utf-8")
            raw = ask_model.parse_json_object(raw_text)
            if not isinstance(raw, dict):
                raise ValueError("需求模型没有返回 JSON 对象")
            meta["attempt"] = attempt
            meta["input_mode"] = input_mode
            return normalize_card(raw, text, reference=cleaned_ref), meta
        except Exception as e:  # server/protocol/model-shape errors all get a bounded retry
            last_err = e
            if isinstance(e, ValueError) and attempt == 1:
                messages = messages + [
                    {"role": "assistant", "content": locals().get("raw_text", "")},
                    {"role": "user", "content": "上一次输出无法解析。请只输出符合模板的合法 JSON，不要 Markdown。"},
                ]
    raise RuntimeError(f"模型没能整理出有效需求卡：{last_err}")


_REVISION_SYSTEM_PROMPT = (
    "你是本地 Minecraft 建筑工坊的需求卡修订员。用户已经有一张当前需求卡，现在用自然语言提出修改意见。"
    "你的任务是把反馈增量映射为对当前卡的修改，只输出一个合法 JSON 对象，不要 Markdown，不要多余解释，不要输出整张卡。\n\n"
    "【这座工坊实际能做的】\n"
    "- 只做 Minecraft Java 1.12.2 的单座参数化地标，固定花园场地约 42×45 格，正门朝南；"
    "方块以原版为基础，另可选“异天庄的建筑方块”模组的高版本全方块与柱作装饰；模组不提供新灯源、实体或玩法。\n"
    "- 室内与地下石墓室由风格模板程序化生成：室内只有家具、装饰、照明三类开关；地下只有开关与 8–12 级台阶深度，"
    "不是自由设计的户型或逐件定制的家具。不含红石、命令方块、自定义地形/水域/浮空岛、多建筑群；"
    "不能照着参考图逐块复刻，也不支持指定灯色/色温/亮度数值、逐块还原室内光影或非原版光影材质包。\n\n"
    "【只输出变化的 patch】\n"
    "- 能映射到下面白名单卡字段的反馈才改；明确要求优先于默认值。\n"
    "- patch 只包含确实需要改动的白名单字段（扁平点号键），不要重复未改动字段；没有可行改动时输出 \"patch\": {}。\n\n"
    "【白名单字段、中文标签与可用值】\n"
    "- style 风格（四选一）：celestial_temple 星穹圣殿 / forest_sanctuary 森语圣所 / "
    "royal_cathedral 王庭大教堂 / moonlit_observatory 月影观星台。\n"
    "- roof_style 屋顶形制（二选一）：dome 穹顶 / gable 尖顶山墙。它是建筑形制，不是屋顶材料，也不是精确高度。\n"
    "- scale 规模（三选一）：compact 精致 / balanced 均衡 / grand 宏伟（当前上限内最宽、最深、最高）。\n"
    "- 布尔：towers 正立面双塔、portico 正门柱廊、buttresses 飞扶壁、rose_window 玫瑰窗、fountain 中央喷泉。\n"
    "- 整数 0–8：trees 花园乔木、flowers 花簇、lanterns 灯柱。\n"
    "- 文案：title 建筑名（4–8 个汉字）、summary 需求摘要（一句不超过 45 字）、vision 整体意象（一句 25–60 字）、"
    "palette_direction 配色方向、garden_theme 花园氛围（12–40 字）、highlights 设计亮点（3–4 个短语的字符串数组）。\n"
    "- 布尔：interior.enabled 室内陈设开关、interior.furniture 室内家具、interior.decor 室内装饰、"
    "interior.lighting 室内照明（吊灯、柱灯、祭坛灯等真实发光方块的有/无）。\n"
    "- crypt.enabled 地下石墓室开关（布尔）；crypt.depth 墓室深度（8–12 的整数，级台阶）。\n\n"
    "【映射规则】\n"
    "- 改 roof_style/style/scale 时，按需联动 towers/portico/buttresses/fountain/garden 等字段，让新卡整体自洽。"
    "例如 gable 通常配 towers=true、buttresses=true、portico=false；dome 通常配 towers=false、portico=true、buttresses=false。"
    "towers=true 时柱廊会被自动省略，不要同时要求双塔和柱廊同时出现。\n"
    "- 例如“去掉喷泉”→ {\"fountain\": false}；“不要双塔”→ {\"towers\": false}（按需同时补 {\"portico\": true}）；"
    "“花园树多一点”可把 trees 调到 0–8 内更合适的整数。\n"
    "- “灯更暖/更亮”只能在现有字段里映射：interior.lighting（室内照明的有/无），或改 palette_direction/vision 的文字氛围；"
    "不能承诺新的灯色、色温、亮度数值或逐块光影，做不到的细节如实写进 unsupported，并在 notes 说明。\n"
    "- “屋顶再高一点”只能在现有 roof_style/scale 等枚举中选最接近的（例如 scale 调为 grand），或如实说明无法精确控制高度；"
    "不得编造新的高度数值，绝不要输出 roof_height、layout、dome、wall_height 等非白名单字段。\n"
    "- 室内或地下等超出能力的需求（自由户型、逐件家具造型/坐标、指定灯色、非石墓或超过 12 级的地下室、红石、命令方块、"
    "地形、水域、多建筑群等）写进 unsupported，不要假称支持。\n"
    "- 重新打开整套室内：{\"interior.enabled\": true}（若未同时列出任何室内子项，工坊会自动恢复家具、装饰、照明三类）；"
    "只想开关某一类时单独给 interior.furniture/decor/lighting；关闭整套用 {\"interior.enabled\": false}。\n"
    "- 数值字段用 JSON 数字，不要用 null；布尔用 true/false；枚举用上面的英文值。\n\n"
    "【assumptions / unsupported / notes】\n"
    "- patch 只含变化；assumptions 是更新后的完整 assumptions 列表（不只是新增项）；unsupported 是更新后的完整 unsupported 列表；"
    "若无需调整可省略这两个字段（工坊会沿用当前列表）。\n"
    "- 若反馈改动了室内或地下室等结构，必须检查 summary 是否仍准确；例如新增地下墓室后，不能保留“无地下室”的旧摘要，"
    "应在 patch 里同步更新 summary。\n"
    "- unsupported 只列用户仍想要但工坊做不到的事；用户主动关闭、去掉的功能是已满足的需求，不要写进 unsupported。\n"
    "- notes：中文、最多 4 条、每条简短，说明你如何理解并应用了本次反馈；无可行改动时 patch 为空并在 notes 说明原因，"
    "做不到的部分写进 unsupported。\n\n"
    "【输出 JSON 契约】\n"
    '{"patch":{"style":"...","roof_style":"...","scale":"...","towers":false,"portico":true,"buttresses":false,'
    '"rose_window":true,"fountain":false,"trees":0,"flowers":3,"lanterns":8,"title":"...","summary":"...",'
    '"vision":"...","palette_direction":"...","highlights":["..."],"garden_theme":"...","interior.enabled":true,'
    '"interior.furniture":true,"interior.decor":true,"interior.lighting":true,"crypt.enabled":true,"crypt.depth":10},'
    '"assumptions":["..."],"unsupported":["..."],"notes":["简短说明你如何理解并应用了反馈"]}\n'
    "上面模板只是字段示意，实际只输出需要变化的字段。现在只输出这个 JSON。"
)

_PATCH_BOOL_KEYS = frozenset({
    "towers", "portico", "buttresses", "rose_window", "fountain",
    "interior.enabled", "interior.furniture", "interior.decor", "interior.lighting",
    "crypt.enabled",
})
_PATCH_TEXT_KEYS = frozenset({"title", "summary", "vision", "palette_direction", "garden_theme"})


def _known_roof(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    v = value.strip().lower()
    if v in {"dome", "穹顶", "圆顶", "穹顶形制"}:
        return "dome"
    if v in {"gable", "尖顶山墙", "人字屋顶", "人字形屋顶", "人字"}:
        return "gable"
    return None


def _known_scale(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    v = value.strip().lower()
    if v in SCALE_INFO:
        return v
    if any(word in v for word in ("compact", "small", "tiny", "小巧", "精致", "迷你")):
        return "compact"
    if any(word in v for word in ("grand", "large", "huge", "史诗", "宏大", "宏伟", "壮丽", "气派", "雄伟")):
        return "grand"
    if any(word in v for word in ("balanced", "standard", "medium", "均衡", "标准", "适中")):
        return "balanced"
    return None


def _patch_int(value: Any, lo: int, hi: int) -> int | None:
    """Loose numeric conversion like _loose_int, but reject junk instead of defaulting."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            num = float(s)
        except ValueError:
            return None
    elif isinstance(value, (int, float)):
        num = float(value)
    else:
        return None
    if not math.isfinite(num):
        return None
    return min(max(int(round(num)), lo), hi)


def _sanitize_revision_patch(raw_patch: dict[str, Any]) -> dict[str, Any]:
    """Keep only whitelisted, plausibly typed patch entries with canonical values."""
    clean: dict[str, Any] = {}
    for key, value in raw_patch.items():
        if key not in _REVISION_PATCH_KEY_SET:
            continue
        if key == "style":
            cv = _known_style(value) if isinstance(value, str) else None
        elif key == "roof_style":
            cv = _known_roof(value)
        elif key == "scale":
            cv = _known_scale(value)
        elif key in _PATCH_BOOL_KEYS:
            cv = _loose_bool(value)
        elif key in {"trees", "flowers", "lanterns"}:
            cv = _patch_int(value, 0, 8)
        elif key == "crypt.depth":
            cv = _patch_int(value, 8, 12)
        elif key == "highlights":
            if isinstance(value, str):
                items = _clean_list([value], limit=4, item_limit=60)
            elif isinstance(value, list):
                items = _clean_list(value, limit=4, item_limit=60)
            else:
                items = []
            cv = items or None
        elif key in _PATCH_TEXT_KEYS:
            cv = value.strip() if isinstance(value, str) and value.strip() else None
        else:
            cv = None
        if cv is None:
            continue
        clean[key] = cv
    return clean


def _revision_user_message(card: dict[str, Any], feedback: str) -> str:
    brief = design_brief(card)
    style_labels = "；".join(f"{k}={v['label']}" for k, v in STYLES.items())
    scale_labels = "；".join(f"{k}={v['label']}" for k, v in SCALE_INFO.items())
    blocks = [
        f"【当前需求卡 design_brief（版本 v{card.get('revision_number', 1)}，只读的当前状态）】\n"
        + json.dumps(brief, ensure_ascii=False, indent=2),
        "【字段中文标签与可用值】\n"
        f"- style 风格：{style_labels}\n"
        "- roof_style 屋顶形制：dome=穹顶；gable=尖顶山墙\n"
        f"- scale 规模：{scale_labels}\n"
        "- towers 正立面双塔、portico 正门柱廊、buttresses 飞扶壁、rose_window 玫瑰窗、fountain 中央喷泉：true/false\n"
        "- trees 花园乔木、flowers 花簇、lanterns 灯柱：0–8 的整数\n"
        "- interior.enabled 室内陈设、interior.furniture 室内家具、interior.decor 室内装饰、interior.lighting 室内照明：true/false\n"
        "- crypt.enabled 地下石墓室：true/false；crypt.depth 墓室深度：8–12 的整数（级台阶）\n"
        "- 文案字段：title 建筑名、summary 需求摘要、vision 整体意象、palette_direction 配色方向、"
        "highlights 设计亮点（字符串数组）、garden_theme 花园氛围",
        "【当前 assumptions】\n" + json.dumps(card.get("assumptions") or [], ensure_ascii=False),
        "【当前 unsupported】\n" + json.dumps(card.get("unsupported") or [], ensure_ascii=False),
    ]
    ref = card.get("reference")
    if isinstance(ref, dict):
        blocks.append(
            "【当前卡关联的参考图观察摘要（仅作背景，不是本次新指令，也不要求重做整卡）】\n"
            + json.dumps(_observation_for_prompt(ref), ensure_ascii=False)
        )
    blocks.append(
        "【用户本次反馈】\n" + feedback
        + "\n\n请把这次反馈映射为对当前卡的增量修改，只输出修订 JSON（patch 只含变化字段；assumptions/unsupported 可选；notes 简短中文）。"
    )
    return "\n\n".join(blocks)


def _revision_messages(card: dict[str, Any], feedback: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": _REVISION_SYSTEM_PROMPT},
        {"role": "user", "content": _revision_user_message(card, feedback)},
    ]


def _apply_revision_patch(before: dict[str, Any], raw: dict[str, Any],
                          patch: dict[str, Any]) -> dict[str, Any]:
    """Build the provisional next card from a normalized before-card + whitelisted patch."""
    new_raw = copy.deepcopy(before)
    for key, value in patch.items():
        if key.startswith("interior."):
            part = key.split(".", 1)[1]
            interior = new_raw.get("interior")
            if not isinstance(interior, dict):
                interior = {}
                new_raw["interior"] = interior
            interior[part] = value
        elif key.startswith("crypt."):
            part = key.split(".", 1)[1]
            crypt = new_raw.get("crypt")
            if not isinstance(crypt, dict):
                crypt = {}
                new_raw["crypt"] = crypt
            crypt[part] = value
        else:
            new_raw[key] = value
    # Re-opening the interior without naming individual parts restores all three.
    if patch.get("interior.enabled") is True and not any(k in patch for k in _INTERIOR_PART_KEYS):
        interior = new_raw.get("interior")
        if not isinstance(interior, dict):
            interior = {}
            new_raw["interior"] = interior
        for key in _INTERIOR_PART_KEYS:
            interior[key.split(".", 1)[1]] = True
    if isinstance(raw.get("assumptions"), list):
        new_raw["assumptions"] = list(raw["assumptions"])
    else:
        new_raw["assumptions"] = list(before.get("assumptions") or [])
    if isinstance(raw.get("unsupported"), list):
        new_raw["unsupported"] = list(raw["unsupported"])
    else:
        new_raw["unsupported"] = list(before.get("unsupported") or [])
    new_raw["revision_number"] = before["revision_number"] + 1
    # The old revision record must never leak into the next card; it is set
    # only after provisional normalization proves that something changed.
    new_raw["revision"] = None
    return normalize_card(
        new_raw,
        str(before.get("original_text") or ""),
        reference=before.get("reference") if isinstance(before.get("reference"), dict) else None,
    )


def _no_change_message(notes: list[str], unsupported: list[str]) -> str:
    parts: list[str] = []
    if notes:
        parts.append("；".join(notes))
    if unsupported:
        parts.append("当前做不到：" + "；".join(unsupported))
    if not parts:
        parts.append("模型没有给出可应用的修改，请换个说法再试。")
    return "没有可应用的改动：" + "；".join(parts)


_NEGATIVE_CRYPT_PHRASES = ("无地下室", "不含地下室", "没有地下室", "不要地下室", "不设地下室", "无地下", "不含地下", "不设地下")
_NEGATIVE_INTERIOR_PHRASES = ("无室内", "不含室内", "没有室内", "不要室内", "不设室内", "无陈设", "朴素空壳")


def _summary_conflicts(card: dict[str, Any]) -> bool:
    """True when the prose summary directly contradicts structured switches."""
    summary = _card_text(card.get("summary"))
    crypt = card.get("crypt") if isinstance(card.get("crypt"), dict) else {}
    interior = card.get("interior") if isinstance(card.get("interior"), dict) else {}
    scale = _card_text(card.get("scale"))
    # The revision model occasionally changes scale but leaves an old phrase
    # such as “一座精致规模的……” in the summary.  Treat a different scale
    # label used as a size descriptor as a contradiction; the deterministic
    # summary below reflects the merged, normalized card.
    for key, info in SCALE_INFO.items():
        if key == scale:
            continue
        label = info["label"]
        if f"{label}规模" in summary or f"{label}的" in summary:
            return True
    if _loose_bool(crypt.get("enabled")) is True and any(word in summary for word in _NEGATIVE_CRYPT_PHRASES):
        return True
    if _loose_bool(interior.get("enabled")) is True and any(word in summary for word in _NEGATIVE_INTERIOR_PHRASES):
        return True
    return False


def _coherent_summary(card: dict[str, Any]) -> str:
    """Short deterministic summary derived from the normalized card switches."""
    scale = _card_text(card.get("scale_label")) or SCALE_INFO.get(_card_text(card.get("scale")), {}).get("label", "")
    style = _card_text(card.get("style_label")) or STYLES.get(_card_text(card.get("style")), {}).get("label", "")
    interior = card.get("interior") if isinstance(card.get("interior"), dict) else {}
    crypt = card.get("crypt") if isinstance(card.get("crypt"), dict) else {}
    head = f"{scale}的{style}".strip("的") or "一座建筑"
    if _loose_bool(interior.get("enabled")) is True:
        parts = [k for k in ("furniture", "decor", "lighting") if _loose_bool(interior.get(k)) is True]
        if not parts:
            inside = "仅保留建筑外观"
        elif parts == ["lighting"]:
            inside = "室内设暖光照明"
        elif "lighting" in parts:
            inside = "设有风格化室内陈设与照明"
        else:
            inside = "设有风格化室内陈设"
    else:
        inside = "不设室内陈设"
    if _loose_bool(crypt.get("enabled")) is True:
        try:
            depth = int(crypt.get("depth", 9))
        except (TypeError, ValueError):
            depth = 9
        below = f"含 {min(max(depth, 8), 12)} 级台阶的可探索地下石墓室"
    else:
        below = "不设地下墓室"
    return f"{head}，{inside}，{below}。"


_CANNOT_WORDS = ("无法", "不能", "不支持", "做不到", "不提供", "不会生成")
_REMOVE_REFUSAL_PHRASES = (
    "无法去掉", "不能去掉", "无法去除", "不能去除", "无法关闭", "不能关闭",
    "不支持关闭", "不支持去掉", "无法移除", "不能移除", "无法取消", "不能取消",
    "无法单独关闭", "无法逐件关闭", "不能单独关闭", "不能逐件关闭", "无法选择关闭",
    "无法不再生成", "不会关闭", "不能屏蔽",
)
_REMOVABLE_FEATURE_TERMS = {
    "interior.decor": ("挂毯", "花槽", "室内装饰", "装饰性元素"),
    "interior.furniture": ("长椅", "书架", "室内家具"),
    "interior.lighting": ("室内照明", "吊灯", "柱灯", "祭坛灯", "暖光", "灯光"),
}
_CRYPT_HARD_LIMITS = ("超过", "12", "非石墓", "逐件", "自由", "任意", "自定义", "多层", "红石", "户型", "房间")
_GENERIC_CRYPT_DENIALS = (
    "仅程序化生成", "只生成风格模板", "不做自由可探索", "不做自由设计",
    "不是自由设计的可探索", "不是自由设计", "无法生成可探索", "不支持可探索",
    "不提供可探索", "不可探索", "无法生成地下", "不支持地下", "无法生成石墓", "不支持石墓",
)


def _unsupported_conflicts(after: dict[str, Any], items: list[str]) -> list[str]:
    """Drop model claims that a switch we actually turned off cannot be turned off.

    The 9B model occasionally keeps an item such as “无法去掉挂毯和花槽装饰”
    in ``unsupported`` even though the normalized card has ``interior.decor =
    false``.  That is not a capability limit; it is a satisfied request.  Keep
    genuine limits (for example “无法指定灯色/色温”), and keep limitations for
    features that are still enabled.
    """
    interior = after.get("interior") if isinstance(after.get("interior"), dict) else {}
    crypt = after.get("crypt") if isinstance(after.get("crypt"), dict) else {}
    result: list[str] = []
    for item in items:
        text = _card_text(item)
        false_claim = False
        if _loose_bool(interior.get("enabled")) is True:
            for dotted, terms in _REMOVABLE_FEATURE_TERMS.items():
                part = dotted.split(".", 1)[1]
                if _loose_bool(interior.get(part)) is not False:
                    continue
                mentions_removed = any(term in text for term in terms)
                if mentions_removed and any(phrase in text for phrase in _REMOVE_REFUSAL_PHRASES):
                    false_claim = True
                    break
        mentions_crypt = ("墓室" in text or "地下室" in text)
        if _loose_bool(crypt.get("enabled")) is True and mentions_crypt:
            subject = re.split(r"[：:—]", text, maxsplit=1)[0]
            # The model sometimes labels the whole “可探索的地下石墓室” as
            # unsupported while the normalized card enables it, and hides the
            # contradiction behind a generic “only a procedural template”
            # explanation.  That explanation belongs in the scope note, not
            # in the list of wishes this revision refuses.  Keep real limits
            # such as “自由设计的可探索户型” or “超过 12 级”.
            generic_explorable = (
                any(word in subject for word in ("可探索", "可进入", "可步行"))
                and not any(limit in subject for limit in _CRYPT_HARD_LIMITS)
                and any(phrase in text for phrase in _GENERIC_CRYPT_DENIALS)
            )
            flat_denial = any(word in text for word in _CANNOT_WORDS) and not any(
                limit in text for limit in ("超过", "12", "逐件", "自由", "任意", "自定义")
            )
            if generic_explorable or flat_denial:
                false_claim = True
        if _loose_bool(crypt.get("enabled")) is False and mentions_crypt and any(
                phrase in text for phrase in _REMOVE_REFUSAL_PHRASES):
            false_claim = True
        if not false_claim:
            result.append(text)
    return result


def _consistent_revision_notes(after: dict[str, Any], notes: list[str]) -> list[str]:
    """Keep the displayed “how I understood you” notes aligned with the card.

    When the crypt is enabled, a small local model may still explain that it
    “only makes a template and refuses explorable crypts” and that this was
    recorded in unsupported.  That reads as a refusal of a feature the card
    actually enables.  Replace only those contradictory notes with the real
    scope boundary; unrelated notes are kept untouched.
    """
    crypt = after.get("crypt") if isinstance(after.get("crypt"), dict) else {}
    if _loose_bool(crypt.get("enabled")) is not True:
        return notes
    result: list[str] = []
    replaced = False
    for note in notes:
        about_crypt = any(word in note for word in ("可探索", "墓室", "地下室"))
        denial = any(phrase in note for phrase in _GENERIC_CRYPT_DENIALS) or (
            "记入 unsupported" in note and "可探索" in note
        )
        if about_crypt and denial:
            if not replaced:
                result.append("地下石墓室按程序化石墓模板实现，可步行探索，深度最多 12 级；自由设计的任意户型不在本次施工范围内。")
                replaced = True
            continue
        result.append(note)
    return result[:4]


def revise_card(card: dict[str, Any], feedback: str, url: str = ask_model.DEFAULT_URL,
                model: str = ask_model.MODEL, log_dir=None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Apply one natural-language feedback turn to a current card as a minimal patch.

    The browser-supplied ``card`` is untrusted: it is rebuilt through
    normalize_card first.  The local model only proposes a whitelisted flat
    patch; merging, clamping, layout regeneration and diffing happen here.
    """
    if not isinstance(card, dict):
        raise ValueError("需求卡必须是一个对象")
    feedback = feedback.strip() if isinstance(feedback, str) else ("" if feedback is None else str(feedback).strip())
    if not feedback:
        raise ValueError("请写下想修改的地方")
    if len(feedback) > MAX_FEEDBACK_CHARS:
        raise ValueError(f"修改意见最多写 {MAX_FEEDBACK_CHARS} 个字符，请精简后再试")
    ref_in = card.get("reference") if isinstance(card.get("reference"), dict) else None
    before = normalize_card(card, str(card.get("original_text") or ""), reference=ref_in)
    messages = _revision_messages(before, feedback)
    last_err: Exception | None = None
    for attempt in range(1, 4):
        try:
            raw_text, meta = ask_model.chat(
                messages, max_tokens=900, temperature=0.25 if attempt == 1 else 0.15,
                top_p=0.9, json_mode=True, url=url, model=model,
            )
        except Exception as e:  # bounded retry on server/protocol errors
            last_err = e
            continue
        if log_dir is not None:
            from pathlib import Path
            p = Path(log_dir)
            p.mkdir(parents=True, exist_ok=True)
            (p / f"revision-raw-attempt{attempt}.txt").write_text(raw_text, encoding="utf-8")
        try:
            raw = ask_model.parse_json_object(raw_text)
            if not isinstance(raw, dict):
                raise ValueError("修订模型没有返回 JSON 对象")
            raw_patch = raw.get("patch")
            if not isinstance(raw_patch, dict):
                raise ValueError("修订 JSON 必须包含 patch 对象")
            patch = _sanitize_revision_patch(raw_patch)
            if raw_patch and not patch:
                raise ValueError("修订 patch 没有可应用的白名单字段")
        except Exception as e:
            last_err = e
            messages = messages + [
                {"role": "assistant", "content": raw_text},
                {"role": "user", "content": (
                    "上一次输出不符合修订 JSON 契约。请只输出一个合法 JSON 对象："
                    '{"patch":{只含需要变化的扁平白名单字段},"assumptions":[...],"unsupported":[...],"notes":[...]}。'
                    "不要输出 layout 或其他未知字段，不要 Markdown。"
                )},
            ]
            continue

        after = _apply_revision_patch(before, raw, patch)
        # The small local model sometimes changes switches but leaves an old
        # summary such as “无地下室” untouched.  Never show that contradiction
        # to the user: rebuild only a conflicting summary from the final card.
        if _summary_conflicts(after):
            after["summary"] = _coherent_summary(after)
        after["unsupported"] = _unsupported_conflicts(after, list(after.get("unsupported") or []))
        changes = diff_cards(before, after)
        notes_raw = raw.get("notes")
        notes = _clean_list(notes_raw, limit=4, item_limit=120)
        notes = [n for n in (_humanize_terms(item) for item in notes) if n][:4]
        notes = _consistent_revision_notes(after, notes)
        if not changes:
            # Effective unsupported list: the model's updated list if given, else before's.
            eff_unsupported = raw.get("unsupported") if isinstance(raw.get("unsupported"), list) else before.get("unsupported")
            unsupported_summary = [
                n for n in (_humanize_terms(item) for item in _clean_list(eff_unsupported, limit=6, item_limit=160)) if n
            ]
            raise ValueError(_no_change_message(notes, unsupported_summary))
        after["revision"] = {
            "version": after["revision_number"],
            "parent_version": before["revision_number"],
            "feedback": feedback,
            "changes": changes,
            "notes": notes,
        }
        if not isinstance(meta, dict):
            meta = {}
        meta["attempt"] = attempt
        meta["input_mode"] = after["input_mode"]
        return after, meta
    raise RuntimeError(f"模型没能给出可应用的修订：{last_err}")


def _card_text(value: Any) -> str:
    return "" if value is None else str(value)


def _bool_display(value: Any, yes: str, no: str) -> str:
    return yes if _loose_bool(value) is True else no


def _highlights_display(card: dict[str, Any]) -> str:
    value = card.get("highlights")
    if isinstance(value, list):
        items = [_card_text(v) for v in value if v is not None and _card_text(v)]
    elif isinstance(value, str) and value.strip():
        items = [value.strip()]
    else:
        items = []
    return " / ".join(items) or "无"


def diff_cards(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    """Return user-visible field differences in a stable, Chinese-labelled order.

    Derived/generated fields (layout, assumptions, style_note, ...) are not
    listed here on purpose; only the adjustable card fields are compared.
    """
    b = before if isinstance(before, dict) else {}
    a = after if isinstance(after, dict) else {}

    def sub(card: dict[str, Any], outer: str) -> dict[str, Any]:
        value = card.get(outer)
        return value if isinstance(value, dict) else {}

    def style_label(card: dict[str, Any]) -> str:
        label = card.get("style_label")
        if isinstance(label, str) and label:
            return label
        return STYLES.get(_card_text(card.get("style")), {}).get("label", _card_text(card.get("style")))

    def roof_label(card: dict[str, Any]) -> str:
        value = _card_text(card.get("roof_style")).strip().lower()
        return ROOF_STYLE_LABELS.get(value, _card_text(card.get("roof_style")))

    def scale_label(card: dict[str, Any]) -> str:
        label = card.get("scale_label")
        if isinstance(label, str) and label:
            return label
        return SCALE_INFO.get(_card_text(card.get("scale")), {}).get("label", _card_text(card.get("scale")))

    def count(card: dict[str, Any], key: str, unit: str) -> str:
        value = card.get(key)
        if isinstance(value, bool) or value is None:
            return "未设置"
        return f"{value} {unit}"

    def yes_no(card: dict[str, Any], dotted: str) -> str:
        if "." in dotted:
            outer, inner = dotted.split(".", 1)
            value = sub(card, outer).get(inner)
        else:
            value = card.get(dotted)
        return _bool_display(value, "有", "无")

    def on_off(card: dict[str, Any], dotted: str) -> str:
        outer, inner = dotted.split(".", 1)
        return _bool_display(sub(card, outer).get(inner), "开启", "关闭")

    specs = [
        ("title", "建筑名", lambda c: _card_text(c.get("title"))),
        ("summary", "需求摘要", lambda c: _card_text(c.get("summary"))),
        ("style", "风格", style_label),
        ("roof_style", "屋顶形制", roof_label),
        ("scale", "规模", scale_label),
        ("towers", "正立面双塔", lambda c: yes_no(c, "towers")),
        ("portico", "正门柱廊", lambda c: yes_no(c, "portico")),
        ("buttresses", "飞扶壁", lambda c: yes_no(c, "buttresses")),
        ("rose_window", "玫瑰窗", lambda c: yes_no(c, "rose_window")),
        ("fountain", "中央喷泉", lambda c: yes_no(c, "fountain")),
        ("trees", "花园乔木", lambda c: count(c, "trees", "棵")),
        ("flowers", "花簇", lambda c: count(c, "flowers", "簇")),
        ("lanterns", "灯柱", lambda c: count(c, "lanterns", "盏")),
        ("vision", "整体意象", lambda c: _card_text(c.get("vision"))),
        ("palette_direction", "配色方向", lambda c: _card_text(c.get("palette_direction"))),
        ("highlights", "设计亮点", _highlights_display),
        ("garden_theme", "花园氛围", lambda c: _card_text(c.get("garden_theme"))),
        ("interior.enabled", "室内陈设", lambda c: on_off(c, "interior.enabled")),
        ("interior.furniture", "室内家具", lambda c: yes_no(c, "interior.furniture")),
        ("interior.decor", "室内装饰", lambda c: yes_no(c, "interior.decor")),
        ("interior.lighting", "室内照明", lambda c: yes_no(c, "interior.lighting")),
        ("crypt.enabled", "地下石墓室", lambda c: on_off(c, "crypt.enabled")),
        ("crypt.depth", "墓室深度", lambda c: count(sub(c, "crypt"), "depth", "级台阶")),
    ]
    changes: list[dict[str, Any]] = []
    for key, label, display in specs:
        bv, av = display(b), display(a)
        if bv != av:
            changes.append({"field": key, "label": label, "before": bv, "after": av})
    return changes


def plan_from_card(card: dict[str, Any]) -> dict[str, Any]:
    """Adapt a confirmed card to the existing architect plan vocabulary."""
    return {
        "title": card["title"], "vision": card["vision"], "style": card["style"],
        "roof_style": card["roof_style"], "towers": card["towers"], "portico": card["portico"],
        "buttresses": card["buttresses"], "rose_window": card["rose_window"],
        "palette_direction": card["palette_direction"], "highlights": card["highlights"],
        "garden_theme": card["garden_theme"],
        "interior": copy.deepcopy(card["interior"]),
        "crypt": copy.deepcopy(card["crypt"]),
    }


def design_brief(card: dict[str, Any]) -> dict[str, Any]:
    """The compact, user-facing part of a card to put in the design prompt."""
    keys = ("title", "summary", "style", "style_label", "roof_style", "scale", "scale_label",
            "vision", "palette_direction", "highlights", "garden_theme", "towers", "portico",
            "buttresses", "rose_window", "fountain", "trees", "flowers", "lanterns")
    keys = keys + ("interior", "crypt")
    return {k: card[k] for k in keys}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Turn a free-form request into an AI-Builder requirement card.")
    ap.add_argument("text", nargs="?")
    ap.add_argument("--in", dest="infile")
    ap.add_argument("--out")
    args = ap.parse_args()
    source = args.text or (open(args.infile, encoding="utf-8").read() if args.infile else "")
    if not source:
        raise SystemExit("provide request text or --in file")
    card, meta = parse_requirements(source)
    text = json.dumps(card, ensure_ascii=False, indent=2)
    if args.out:
        from pathlib import Path
        Path(args.out).write_text(text, encoding="utf-8")
        print(json.dumps({"saved": args.out, "meta": meta}, ensure_ascii=False))
    else:
        print(text)
