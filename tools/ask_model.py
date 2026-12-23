"""Thin client for the local llama.cpp server + the two AI architect prompts."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import palette
import architect

DEFAULT_URL = os.environ.get("AI_BUILDER_LLM_URL", "http://127.0.0.1:8080/v1")
MODEL = os.environ.get("AI_BUILDER_MODEL", "ornith-1.5-9b")


def _post(url: str, payload: dict, timeout: int = 300) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:1500]
        raise RuntimeError(f"LLM server HTTP {e.code}: {detail}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"cannot reach local model server at {url}: {e.reason}") from None


def chat(messages: list[dict], max_tokens: int = 1500, temperature: float = 0.72,
         top_p: float = 0.92, json_mode: bool = True, thinking: bool = False,
         url: str = DEFAULT_URL, model: str = MODEL, timeout: int = 300) -> tuple[str, dict]:
    payload = {
        "model": model, "messages": messages, "max_tokens": max_tokens,
        "temperature": temperature, "top_p": top_p, "stream": False,
        "chat_template_kwargs": {"enable_thinking": thinking},
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    t0 = time.time()
    try:
        resp = _post(url.rstrip("/") + "/chat/completions", payload, timeout)
    except RuntimeError as e:
        # Older llama.cpp builds may reject response_format; retry once without it.
        if json_mode and "response_format" in str(e):
            payload.pop("response_format", None)
            resp = _post(url.rstrip("/") + "/chat/completions", payload, timeout)
        else:
            raise
    elapsed = time.time() - t0
    choice = resp["choices"][0]
    text = choice["message"].get("content") or ""
    usage = resp.get("usage", {})
    timings = resp.get("timings", {})
    meta = {
        "elapsed_s": round(elapsed, 2),
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "predicted_per_second": timings.get("predicted_per_second"),
        "finish_reason": choice.get("finish_reason"),
        "model": resp.get("model"),
    }
    return text, meta


def parse_json_object(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    # find the outermost balanced {...}
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object in model output")
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[start:i + 1])
    raise ValueError("unbalanced JSON object in model output")


def _available_materials() -> str:
    usable = set(architect._SOLID_CUBES) | architect._GLOWING | architect._GLASS | architect._FLOWERS | architect._LEAVES | architect._CARPETS | architect._GROUND
    return ", ".join(sorted(usable))


def _mod_materials_note() -> str:
    return "、".join(f"{b['name']}（{b['zh']}）" for b in palette.MOD_BLOCKS.values() if b["name"] in palette.MOD_CUBES)


def plan_messages() -> list[dict]:
    system = (
        "你是一位富有想象力的 Minecraft 建筑总设计师，擅长为 1.12.2 设计恢弘、完整、可落地的原创地标。"
        "当前已安装“异天庄的建筑方块 0.2.4”模组，可使用高版本风格的竹、樱花木、苍白橡木、杨木、深板岩、凝灰岩、方解石、铜与氧化铜、朱砂、硫磺、黑石、玄武岩等装饰方块；"
        "它们适合融入配色与亮点（模组没有发光灯源，灯光仍是原版）。"
        "现在要在一块 42×45 的平坦草地上建一座第一眼就令人惊叹的独栋大型建筑：主殿带花园、喷泉与灯柱，"
        "正门朝南，玩家出生后会从南侧正面仰望它。请先给出整体方案，不要写代码、不要输出解释，只输出一个 JSON 对象。\n"
        "可选风格 style：\n"
        "- celestial_temple：星穹圣殿，古典柱廊、宏伟穹顶、金色装饰，圣洁而浪漫；\n"
        "- forest_sanctuary：森语圣所，白墙、青绿/翡翠屋顶、大量自然材质与花园，清新宁静；\n"
        "- royal_cathedral：王庭大教堂，高耸山墙、双塔尖顶、飞扶壁与彩窗，庄严震撼；\n"
        "- moonlit_observatory：月影观星台，深蓝、银白、紫色与发光方块，神秘梦幻。\n"
        "建筑形制必须二选一：roof_style=dome（穹顶，通常配 portico=true 柱廊，不配双塔）或 roof_style=gable（陡峭人字屋顶，配双塔 towers=true、buttresses=true、portico=false）。\n"
        "请只输出如下字段的 JSON：\n"
        '{"title":"建筑中文名（4-8字）","vision":"一句话整体意象","style":"上述四选一","roof_style":"dome 或 gable",'
        '"towers":true/false,"portico":true/false,"buttresses":true/false,"rose_window":true/false,'
        '"palette_direction":"主要配色思路，中文一句话，点明主墙、屋顶、点缀、玻璃颜色",'
        '"highlights":["三个到四个最期待的设计亮点"],"garden_theme":"花园、喷泉与灯柱的氛围描述"}'
    )
    user = (
        "请为这座 Minecraft 1.12.2 建筑构思一个完整、有记忆点的方案；可把已安装的高版本材质作为配色特色。"
        "我希望它宏伟、精致、色彩和谐，像真正的奇幻地标，而不是普通方盒子。现在请输出方案 JSON。"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def design_system_prompt() -> str:
    rec = "\n".join(f"- {k}: {v}" for k, v in architect._RECOMMENDED.items())
    return (
        "你是 Minecraft 1.12.2 建筑总设计师，也是一位严谨的参数化建筑师。"
        "根据已经确定的方案，把想象落实为一份可直接编译的精确设计文档。只输出一个合法 JSON 对象，不要 Markdown，不要解释。\n\n"
        "【输出结构】\n"
        "{\n"
        ' "name":"建筑中文名（4-8字，取自方案 title）",\n'
        ' "concept":"45-85字中文设计说明，具体描述外观、配色与氛围",\n'
        ' "style":"celestial_temple | forest_sanctuary | royal_cathedral | moonlit_observatory",\n'
        ' "palette": {"foundation":材料, "wall":材料, "wall_accent":材料, "pillar":材料, "trim":材料, "floor":材料, "roof":材料, "roof_accent":材料, "glass":材料, "glass_accent":材料, "light":材料, "path":材料, "garden_ground":材料, "flower":材料, "tree_leaves":材料, "tower":材料, "carpet":材料},\n'
        ' "layout": {\n'
        '   "hall_width": 17 或 19 或 21,\n'
        '   "hall_length": 23 到 31 的奇数,\n'
        '   "wall_height": 12 到 18 的整数,\n'
        '   "roof_style": "dome" 或 "gable",\n'
        '   "roof_height": 6 到 14（仅 gable 使用，建议 9-12）,\n'
        '   "dome": {"radius": 5 到 9 的整数（不能超过 hall_width 的一半，宽17最多8）, "height": 6 到 16 的整数},\n'
        '   "towers": {"enabled": true/false, "radius": 3 或 4, "height": 20 到 36, "spire_height": 6 到 12, "roof": "cone" 或 "dome" 或 "battlement"},\n'
        '   "portico": true/false, "buttresses": true/false, "rose_window": true/false,\n'
        '   "windows": {"spacing": 4 到 6, "width": 1 到 3, "height": 4 到 7},\n'
        '   "entrance": {"width": 3 或 5, "height": 5 到 7},\n'
        '   "garden": {"trees": 0 到 8, "flowers": 0 到 8, "lanterns": 0 到 8},\n'
        '   "fountain": true/false\n'
        " },\n"
        ' "interior": {"enabled": true/false, "furniture": true/false, "decor": true/false, "lighting": true/false},\n'
        ' "crypt": {"enabled": true/false, "depth": 8 到 12 的整数}\n'
        "}\n\n"
        "【硬性规则】\n"
        "1. 所有材料必须是下面推荐清单或可用材料名里的英文名，不要自创、不要用数字ID、不要用 stairs/slab/fence/pane 之类。"
        "异天庄模组只有完整方块和柱可以直接选（如 bamboo_planks、cherry_planks、pale_oak_planks、calcite、tuff_bricks、deepslate_bricks、oxidized_copper、cinnabar、sulfur、blackstone、basalt、cherry_log、stripped_bamboo_block）；"
        "模组的楼梯、半砖、门、栅栏、按钮等不要选。\n"
        "2. light 只能从 sea_lantern、glowstone、lit_redstone_lamp 选；flower 只能选花名；tree_leaves 只能选 leaves_ 开头；carpet 选 carpet_ 开头。\n"
        "3. roof_style=dome：dome 半径建议 8（宽19/21可9），高度建议 11-14；通常 towers.enabled=false、portico=true、buttresses=false。\n"
        "4. roof_style=gable：墙更高更挺拔，建议 wall_height 16-18、roof_height 10-12、towers.enabled=true（radius 4、height 32-36、spire_height 10-12、roof cone）、portico=false、buttresses=true、rose_window=true。\n"
        "5. 如果 towers.enabled=true，编译器会自动省略柱廊 portico。\n"
        "6. 配色要有明确主次：主墙、主屋顶、点缀色、玻璃色协调统一，不要把所有颜色堆在一起。浅色墙面（quartz、sandstone、prismarine_bricks）配彩色屋顶通常很出彩；也可大胆用深色。\n"
        "7. 比例要均衡：宽17-19适合精致，宽21更宏伟但花园较窄；长25-29较均衡，31纵深最大。\n"
        "8. 所有 17 个 palette 键和 layout 的所有字段都要填写。概念说明用中文，具体而生动。\n\n"
        "9. interior 控制风格化室内：enabled 开启整套室内陈设，furniture=阶梯长椅与书架，"
        "decor=挂毯与花槽，lighting=吊灯、柱灯、祭坛灯；不确定时四个都填 true。"
        "crypt 控制可探索地下石墓室：enabled 默认 false，只有需求明确要求地下空间才为 true；"
        "depth 为 8–12 的整数，默认 9。若需求卡已经给定这些字段，必须原样遵守。\n\n"
        "【各槽位推荐材料】\n" + rec + "\n\n"
        "【已安装的异天庄模组可用材料：全方块与柱（名称后为中文）】\n" + _mod_materials_note() + "\n"
        "建议至少为 1–3 个主要槽位选用合适的模组材料，例如氧化铜/深板岩瓦屋顶、方解石/凝灰岩砖/樱花木/竹木板墙面、玄武岩/深板岩/去皮原木立柱、抛光凝灰岩或竹马赛克地面，让新材质成为真实配色的一部分；不要把所有模组材料都堆上去。\n\n"
        "【可用材料名】\n" + _available_materials()
    )


def design_messages(plan: dict, requirements: dict | None = None) -> list[dict]:
    brief = ""
    if requirements:
        import requirements as req_mod
        brief = (
            "\n\n【用户已确认的需求卡（最高优先级，必须遵守）】\n" +
            json.dumps(req_mod.design_brief(requirements), ensure_ascii=False, indent=2) +
            "\n\n请使建筑名、风格气质、设计说明、配色方向、亮点和花园氛围与需求卡一致。"
            "配色方向是用户要求，必须落实到上面 17 个实际材料槽位；只能选推荐清单里的材料。"
            "需求卡中标为不支持的愿望不要在 concept 里谎称已经做到。"
            "尺寸、形制、特征开关、室内陈设与地下墓室配置以需求卡为准，系统会在校验后强制采用卡上的参数。"
            "concept 可自然提及已启用的室内陈设或地下石墓室，但不得虚构卡上没有的家具、房间或地下层。"
        )
    user = (
        "已确认的建筑方案如下：\n" + json.dumps(plan, ensure_ascii=False, indent=2) +
        "\n\n请把方案忠实而精彩地落实成设计文档。注意：roof_style 必须与方案一致；若方案 towers=true 则设置 towers.enabled=true；"
        "若方案 roof_style=gable 则配置高墙、陡屋顶与尖塔；若为 dome 则配置穹顶与柱廊。只输出设计 JSON。" + brief
    )
    return [{"role": "system", "content": design_system_prompt()}, {"role": "user", "content": user}]


def make_plan(url: str = DEFAULT_URL, model: str = MODEL, log_dir: Path | None = None) -> tuple[dict, dict]:
    last_err = None
    for attempt in range(1, 4):
        try:
            text, meta = chat(plan_messages(), max_tokens=1100, temperature=0.85, url=url, model=model)
            if log_dir:
                (log_dir / f"plan-raw-attempt{attempt}.txt").write_text(text, encoding="utf-8")
            plan = parse_json_object(text)
            meta["attempt"] = attempt
            return plan, meta
        except Exception as e:
            last_err = e
    raise RuntimeError(f"could not obtain a valid plan JSON: {last_err}")


def make_design(plan: dict, url: str = DEFAULT_URL, model: str = MODEL, log_dir: Path | None = None,
                requirements: dict | None = None) -> tuple[dict, dict, list[str]]:
    messages = design_messages(plan, requirements)
    last_err: Exception | None = None
    for attempt in range(1, 5):
        text, meta = chat(messages, max_tokens=1800, temperature=0.65 if attempt == 1 else 0.35, url=url, model=model)
        if log_dir:
            (log_dir / f"design-raw-attempt{attempt}.txt").write_text(text, encoding="utf-8")
        try:
            raw = parse_json_object(text)
            design, warnings = architect.normalize_design(raw)
            if requirements:
                # The confirmed card wins over any numeric drift in the model's JSON.
                design["name"] = requirements["title"]
                design["style"] = requirements["style"]
                design["layout"] = json.loads(json.dumps(requirements["layout"]))
                design["interior"] = json.loads(json.dumps(requirements["interior"]))
                design["crypt"] = json.loads(json.dumps(requirements["crypt"]))
                design, enforced_warnings = architect.normalize_design(design)
                for w in enforced_warnings:
                    if w not in warnings:
                        warnings.append(w)
                meta["requirements_applied"] = True
            meta["attempt"] = attempt
            return design, meta, warnings
        except (ValueError, architect.DesignError) as e:
            last_err = e
            messages = messages + [
                {"role": "assistant", "content": text},
                {"role": "user", "content": f"上面的设计无法通过校验：{e}。请修正这个问题，保持其余设计不变，重新输出完整且合法的 JSON。"},
            ]
    raise RuntimeError(f"could not obtain a valid design JSON: {last_err}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["plan", "design"])
    ap.add_argument("--plan", help="path to plan.json (design mode)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--log-dir", default=None)
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    log_dir = Path(args.log_dir) if args.log_dir else None
    if log_dir:
        log_dir.mkdir(parents=True, exist_ok=True)
    if args.mode == "plan":
        obj, meta = make_plan(args.url, args.model, log_dir)
    else:
        if not args.plan:
            raise SystemExit("--plan is required for design mode")
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        obj, meta, _ = make_design(plan, args.url, args.model, log_dir)
    out.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"saved": str(out), "meta": meta}, ensure_ascii=False))


if __name__ == "__main__":
    main()
