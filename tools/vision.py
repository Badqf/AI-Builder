"""Read a user-supplied reference picture into a small, honest observation card.

Two providers are supported:

* a local OpenAI-compatible vision-language server (Qwen2.5-VL by default);
* a deterministic Pillow-only fallback that reports colour, light and framing
  statistics without pretending to understand architecture or semantics.

The picture is only a design reference.  It is never copied block-for-block
and no image bytes are persisted by this module.
"""
from __future__ import annotations

import base64
import binascii
import colorsys
import hashlib
import io
import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any

from PIL import Image, ImageFilter, ImageOps, UnidentifiedImageError

DEFAULT_VISION_URL = os.environ.get("AI_BUILDER_VISION_URL", "http://127.0.0.1:8081/v1")
VISION_MODEL = os.environ.get("AI_BUILDER_VISION_MODEL", "ai-builder-vision")
VISION_API_KEY = os.environ.get("AI_BUILDER_VISION_API_KEY", "local")
VISION_LABEL = "Qwen2.5-VL-3B（本地）"
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 36_000_000
MAX_SIDE = 1024

REFERENCE_LEVELS: dict[str, dict[str, str]] = {
    "mood": {
        "label": "配色与氛围",
        "hint": "只借主色、明暗和气质，建筑形制自由发挥",
    },
    "style": {
        "label": "风格与母题",
        "hint": "借鉴风格、轮廓、装饰纹样与材料感觉，不照搬布局",
    },
    "layout": {
        "label": "体量与布局",
        "hint": "尽量参考大轮廓、体块关系和前后层次，不是逐块复刻",
    },
}


class VisionError(ValueError):
    """The uploaded picture or the observation could not be used."""


def level_label(level: str) -> str:
    return REFERENCE_LEVELS.get(level, REFERENCE_LEVELS["mood"])["label"]


def decode_image_data_url(value: Any) -> bytes:
    """Validate a browser data URL and return the decoded image bytes."""
    if not isinstance(value, str) or not value:
        raise VisionError("请选择一张参考图")
    if len(value) > MAX_IMAGE_BYTES * 2:
        raise VisionError("参考图过大，请换一张小一些的图片（最大约 8 MB）")
    m = re.match(r"^data:image/(png|jpe?g|webp);base64,(.+)$", value, flags=re.IGNORECASE | re.DOTALL)
    if not m:
        raise VisionError("参考图需要是 PNG、JPG 或 WebP 图片")
    try:
        raw = base64.b64decode(re.sub(r"\s+", "", m.group(2)), validate=True)
    except (binascii.Error, ValueError):
        raise VisionError("参考图数据不完整，请重新选择图片") from None
    if not raw:
        raise VisionError("参考图内容为空，请重新选择图片")
    return raw


def _open_rgb(image_bytes: bytes) -> tuple[Image.Image, str]:
    if not isinstance(image_bytes, (bytes, bytearray)) or not image_bytes:
        raise VisionError("参考图内容为空，请重新选择图片")
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise VisionError("参考图过大，请换一张小一些的图片（最大约 8 MB）")
    try:
        with Image.open(io.BytesIO(image_bytes)) as probe:
            fmt = (probe.format or "").upper()
            if fmt not in {"PNG", "JPEG", "WEBP"}:
                raise VisionError("参考图需要是 PNG、JPG 或 WebP 图片")
            w, h = probe.size
            if w < 16 or h < 16:
                raise VisionError("参考图太小了，请换一张更清晰的图片")
            if w * h > MAX_IMAGE_PIXELS:
                raise VisionError("参考图分辨率过高，请换一张小一些的图片")
            probe.verify()
        with Image.open(io.BytesIO(image_bytes)) as im:
            im.load()
            rgb = ImageOps.exif_transpose(im).convert("RGB")
    except VisionError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise VisionError("参考图无法读取，请确认它是有效的 PNG、JPG 或 WebP 图片") from None
    return rgb, fmt


def _fit(im: Image.Image, max_side: int) -> Image.Image:
    out = im.copy()
    out.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return out


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#%02X%02X%02X" % rgb


def _colour_name(rgb: tuple[int, int, int]) -> str:
    r, g, b = (c / 255.0 for c in rgb)
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    deg = h * 360.0
    if s < 0.13:
        if v > 0.82:
            return "象牙白"
        if v > 0.55:
            return "浅灰"
        if v > 0.25:
            return "深灰"
        return "近黑"
    if v < 0.16:
        return "近黑"
    if deg < 14 or deg >= 345:
        base = "红"
    elif deg < 38:
        base = "橙棕"
    elif deg < 66:
        base = "金黄"
    elif deg < 155:
        base = "绿"
    elif deg < 195:
        base = "青"
    elif deg < 250:
        base = "蓝"
    elif deg < 290:
        base = "紫"
    else:
        base = "玫红"
    if s < 0.34:
        return "灰" + base
    if v > 0.78:
        return "亮" + base
    if v < 0.42:
        return "深" + base
    return base


def _heuristic_observation(im: Image.Image) -> dict[str, Any]:
    """Describe measurable colour/light/framing facts only."""
    small = im.copy()
    small.thumbnail((128, 128), Image.Resampling.LANCZOS)
    rgb = small.convert("RGB")
    pixels = list(rgb.getdata())
    total = max(1, len(pixels))
    lumas: list[float] = []
    sats: list[float] = []
    warm = cool = dark = bright = 0
    for r, g, b in pixels:
        h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        lumas.append(0.2126 * r + 0.7152 * g + 0.0722 * b)
        sats.append(s)
        deg = h * 360.0
        if s > 0.18 and v > 0.2 and (deg < 70 or deg >= 320):
            warm += 1
        elif s > 0.18 and v > 0.2 and 170 <= deg < 270:
            cool += 1
        if v < 0.25:
            dark += 1
        if v > 0.82 and s < 0.35:
            bright += 1
    mean_luma = sum(lumas) / total
    mean_sat = sum(sats) / total
    brightness = "明亮" if mean_luma >= 165 else ("偏暗" if mean_luma <= 85 else "中等明暗")
    saturation = "色彩鲜明" if mean_sat >= 0.42 else ("较柔和" if mean_sat <= 0.2 else "色彩适中")
    warm_ratio, cool_ratio = warm / total, cool / total
    if warm_ratio >= 0.35 and warm_ratio > cool_ratio * 1.4:
        tone = "暖色占主导"
    elif cool_ratio >= 0.25 and cool_ratio > warm_ratio * 1.3:
        tone = "冷色较突出"
    else:
        tone = "冷暖分布较均衡"

    q = rgb.quantize(colors=6, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    pal = q.getpalette() or []
    counts = sorted(q.getcolors() or [], reverse=True)
    palette: list[str] = []
    for count, idx in counts[:6]:
        rgb_c = tuple(pal[idx * 3: idx * 3 + 3])
        if len(rgb_c) != 3:
            continue
        share = round(count * 100 / total)
        palette.append(f"{_colour_name(rgb_c)} {_hex(rgb_c)}（约 {share}%）")

    w, h = im.size
    if abs(w - h) / max(w, h) < 0.08:
        framing = "近方形画幅"
    elif w > h:
        framing = "横向画幅"
    else:
        framing = "纵向画幅"
    # Crude top/middle/bottom light distribution; this is framing statistics,
    # not a claim about where an actual building sits.
    sw, sh = rgb.size
    thirds = []
    for i in range(3):
        box = rgb.crop((0, i * sh // 3, sw, max(i * sh // 3 + 1, (i + 1) * sh // 3)))
        vals = [0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in box.getdata()]
        thirds.append(sum(vals) / max(1, len(vals)))
    names = ["上", "中", "下"]
    brightest = names[thirds.index(max(thirds))]
    darkest = names[thirds.index(min(thirds))]
    gray = rgb.convert("L").filter(ImageFilter.FIND_EDGES)
    edges = list(gray.getdata())
    edge_density = sum(1 for v in edges if v > 38) / max(1, len(edges))
    detail = "画面细节较丰富" if edge_density > 0.16 else ("画面较简洁" if edge_density < 0.05 else "画面细节适中")
    tags = [tone, saturation, brightness, detail]
    summary = (
        f"离线图像特征：{framing}，{brightness}、{tone}、{saturation}；"
        f"主色包括{'、'.join(_colour_name(tuple((q.getpalette() or [])[idx * 3: idx * 3 + 3])) for _, idx in counts[:3] if len((q.getpalette() or [])[idx * 3: idx * 3 + 3]) == 3)}。"
        "未识别具体建筑或场景。"
    )
    return {
        "summary": summary[:160],
        "scene_type": "未识别（离线图像特征）",
        "style_tags": tags,
        "palette": palette,
        "motifs": [],
        "composition": f"{framing}（{w}×{h}）；明暗分区粗略统计：{brightest}部最亮、{darkest}部最暗。",
        "architecture": "离线模式未做建筑语义识别。",
        "landscape": "离线模式未做景观语义识别。",
        "uncertainties": [
            "未启动本地视觉模型，无法识别具体建筑类型、构件、材质或装饰纹样。",
            "主色与明暗只是图片像素统计，不代表图中的真实空间结构或实际方块材料。",
        ],
        "confidence": "low",
    }


def _vision_online(timeout: float = 0.7) -> bool:
    try:
        req = urllib.request.Request(
            DEFAULT_VISION_URL.rstrip("/") + "/models",
            headers={"Authorization": "Bearer " + VISION_API_KEY},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def vision_online() -> bool:
    return _vision_online()


def _extract_json(text: str) -> dict[str, Any]:
    s = text.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*```$", "", s)
    try:
        obj = json.loads(s)
    except json.JSONDecodeError:
        a, b = s.find("{"), s.rfind("}")
        if a < 0 or b <= a:
            raise ValueError("vision model did not return JSON")
        obj = json.loads(s[a:b + 1])
    if not isinstance(obj, dict):
        raise ValueError("vision model did not return a JSON object")
    return obj


def _text(value: Any, limit: int, default: str = "") -> str:
    if not isinstance(value, str):
        value = str(value) if value is not None else default
    return re.sub(r"\s+", " ", value).strip()[:limit] or default


def _texts(value: Any, limit: int, item_limit: int) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        if not isinstance(item, (str, int, float)):
            continue
        t = re.sub(r"\s+", " ", str(item)).strip(" -•·\t")
        if t and t not in out:
            out.append(t[:item_limit])
        if len(out) >= limit:
            break
    return out


def _normalize_observation(raw: dict[str, Any]) -> dict[str, Any]:
    conf = str(raw.get("confidence") or "medium").strip().lower()
    if conf not in {"low", "medium", "high"}:
        conf = "medium"
    obs = {
        "summary": _text(raw.get("summary"), 180, "参考图提供了色彩与氛围线索。"),
        "scene_type": _text(raw.get("scene_type"), 40, "未说明"),
        "style_tags": _texts(raw.get("style_tags"), 6, 24),
        "palette": _texts(raw.get("palette"), 8, 36),
        "motifs": _texts(raw.get("motifs"), 8, 36),
        "composition": _text(raw.get("composition"), 160),
        "architecture": _text(raw.get("architecture"), 180),
        "landscape": _text(raw.get("landscape"), 160),
        "uncertainties": _texts(raw.get("uncertainties"), 5, 140),
        "confidence": conf,
    }
    if not obs["palette"]:
        obs["palette"] = []
    # Small local VLMs sometimes answer the overall summary and motif fields
    # well, then contradict themselves with a canned "no building" phrase in
    # the detail fields.  Never surface that contradiction: fall back to the
    # positive observations already made, or state plainly that the detail was
    # not reliable.
    def negative(value: str, phrase: str) -> bool:
        return (not value) or phrase in value or value.strip() in {"无", "没有", "未见", "none", "unknown"}

    if negative(obs["composition"], "无明显建筑"):
        obs["composition"] = f"{obs['scene_type']}；{obs['summary']}"
    if negative(obs["architecture"], "无明显建筑"):
        if obs["motifs"]:
            obs["architecture"] = "图中可辨认的风格与构件线索：" + "、".join(obs["motifs"][:6]) + "。"
        else:
            obs["architecture"] = "模型未可靠描述具体建筑形制，请以原图和补充说明为准。"
            if not any("建筑" in item or "构件" in item for item in obs["uncertainties"]):
                obs["uncertainties"].append("视觉模型未可靠描述建筑轮廓、体量与立面，请人工核对原图。")
                obs["confidence"] = "low"
    if negative(obs["landscape"], "无明显景观"):
        obs["landscape"] = "单张参考图中未见可可靠辨认的独立景观要素。"
    return obs


def _vlm_prompt(level: str) -> str:
    info = REFERENCE_LEVELS[level]
    return (
        "请仔细观察这张作为 Minecraft 建筑设计参考的图片，输出一个严格的 JSON 对象，不要 Markdown。"
        "先在 summary 里明确写出主体是什么（例如“一座象牙白与海晶青配色的哥特式幻想圣殿”），后续字段必须与 summary 一致，不得写“无明显建筑”来否定已经识别出的主体。\n"
        "只描述图中确实可见的内容；看不清就写进 uncertainties，不要编造比例尺、材料名称或图中不存在的细节。"
        f"用户选择的参考程度是「{info['label']}」：{info['hint']}。\n"
        "请用简体中文填写以下字段：\n"
        "- summary：1–2 句整体观察（不超过 100 字）。\n"
        "- scene_type：图片类型，如概念插画、建筑摄影、游戏截图、实景照片等。\n"
        "- style_tags：3–6 个风格/气质标签，如“哥特式”“东方幻想”“童话感”。\n"
        "- palette：3–6 个主色及点缀色，尽量用“象牙白、暖金、海晶青”这类可用于选材的颜色描述。\n"
        "- motifs：图中可见的装饰母题/标志元素，最多 8 个，如尖拱、彩窗、飞扶壁、樱花、水景。\n"
        "- composition：画幅、视角、主体位置、对称性或前后层次，只写可见事实。\n"
        "- architecture：可见的建筑类型、轮廓、体块、屋顶、立面特征；若没有建筑就写“画面中无明显建筑”。\n"
        "- landscape：可见的植被、花园、水景、地形或天空特征；没有就写“画面中无明显景观元素”。\n"
        "- uncertainties：不确定或无法从单张图判断的地方，1–4 条。\n"
        "- confidence：low、medium 或 high。\n"
        '输出模板：{"summary":"","scene_type":"","style_tags":[],"palette":[],"motifs":[],'
        '"composition":"","architecture":"","landscape":"","uncertainties":[],"confidence":"medium"}'
    )


def _ask_vlm(im: Image.Image, level: str) -> tuple[dict[str, Any], dict[str, Any]]:
    started = time.monotonic()
    fitted = _fit(im, MAX_SIDE)
    buf = io.BytesIO()
    fitted.save(buf, format="JPEG", quality=90)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    payload = {
        "model": VISION_MODEL,
        "messages": [
            {"role": "system", "content": "你是严谨的建筑参考图视觉观察员。只输出合法 JSON，只描述可见内容。"},
            {"role": "user", "content": [
                {"type": "text", "text": _vlm_prompt(level)},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}},
            ]},
        ],
        "max_tokens": 900,
        "temperature": 0.2,
        "top_p": 0.9,
        "response_format": {"type": "json_object"},
    }
    req = urllib.request.Request(
        DEFAULT_VISION_URL.rstrip("/") + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + VISION_API_KEY},
        method="POST",
    )
    last_err: Exception | None = None
    for attempt in range(1, 3):
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            text = body["choices"][0]["message"]["content"]
            if isinstance(text, list):
                text = "".join(str(p.get("text", "")) for p in text if isinstance(p, dict))
            raw = _extract_json(str(text))
            obs = _normalize_observation(raw)
            meta = {
                "provider": "vlm", "model": VISION_MODEL,
                "attempt": attempt, "elapsed_s": round(time.monotonic() - started, 2),
            }
            return obs, meta
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"vision model failed: {last_err}")


def inspect_reference(image_bytes: bytes, filename: str = "", level: str = "mood") -> dict[str, Any]:
    """Return the reference package stored on a requirement card.

    A configured local vision server is preferred.  If it is not running, the
    deterministic colour/framing observer is used and clearly labelled.
    """
    if level not in REFERENCE_LEVELS:
        level = "mood"
    im, fmt = _open_rgb(image_bytes)
    w, h = im.size
    name = _text(filename, 80, "参考图")
    # Keep only the final path component and no control characters.
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name) or "参考图"
    digest = hashlib.sha256(image_bytes).hexdigest()
    notes: list[str] = []
    meta: dict[str, Any] = {}
    obs: dict[str, Any]
    if _vision_online():
        try:
            obs, meta = _ask_vlm(im, level)
            provider = "vlm"
            provider_label = "本地视觉模型分析"
            notes.append("观察卡由本地视觉模型生成，是待确认的推断，不是逐像素施工图。")
        except Exception as exc:
            obs = _heuristic_observation(im)
            provider = "heuristic"
            provider_label = "离线图像特征（未启动视觉模型）"
            notes.append("视觉模型调用未成功，已回退到离线颜色与构图特征：" + str(exc)[:100])
    else:
        obs = _heuristic_observation(im)
        provider = "heuristic"
        provider_label = "离线图像特征（未启动视觉模型）"
        notes.append("未启动本地视觉模型；只提取了主色、明暗、饱和度、画幅与粗略色彩分布，未做语义识别。")
    return {
        "image_name": name,
        "width": w,
        "height": h,
        "format": fmt,
        "sha256": digest,
        "level": level,
        "level_label": REFERENCE_LEVELS[level]["label"],
        "provider": provider,
        "provider_label": provider_label,
        "observation": obs,
        "notes": notes,
        "meta": meta,
    }


def sanitize_reference(value: Any) -> dict[str, Any] | None:
    """Keep only known reference fields when a browser sends a card back."""
    if not isinstance(value, dict):
        return None
    level = str(value.get("level") or "mood").strip().lower()
    if level not in REFERENCE_LEVELS:
        level = "mood"
    provider = str(value.get("provider") or "heuristic").strip().lower()
    if provider not in {"vlm", "heuristic"}:
        provider = "heuristic"
    obs = value.get("observation") if isinstance(value.get("observation"), dict) else {}
    return {
        "image_name": _text(value.get("image_name"), 80, "参考图"),
        "width": int(value.get("width") or 0) if str(value.get("width") or "0").isdigit() else 0,
        "height": int(value.get("height") or 0) if str(value.get("height") or "0").isdigit() else 0,
        "sha256": _text(value.get("sha256"), 64),
        "level": level,
        "level_label": level_label(level),
        "provider": provider,
        "provider_label": "本地视觉模型分析" if provider == "vlm" else "离线图像特征（未启动视觉模型）",
        "observation": _normalize_observation(obs),
        "notes": _texts(value.get("notes"), 3, 140),
    }
