"""Local-only web desk for AI-Builder.

Flow: typed wish or a reference picture + optional supplement -> requirement
card -> optional feedback revisions -> previewed plan and cost estimate ->
confirmed construction -> a brand-new save.  A finished build can be revised
with natural-language feedback, producing a new card and then a new save.

Nothing here overwrites a world.  The server binds to 127.0.0.1 and serves only
the bundled frontend, a tiny job API, and the preview images of a job.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

TOOLS_DIR = Path(__file__).resolve().parent
PROJECT_DIR = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import architect
import ask_model
import palette
import render_preview
import requirements
import save_manager
import vision
import world_writer

WEB_DIR = PROJECT_DIR / "web"
# PCL's isolated 1.12.2 profile keeps its saves inside the version folder.
GAME_VERSION_DIR = PROJECT_DIR.parent / ".minecraft" / "versions" / "1.12.2-Forge_14.23.5.2847-OptiFine_G5"
BUILDS_DIR = Path(os.environ.get("AI_BUILDER_SAVES_DIR", str(GAME_VERSION_DIR / "saves")))
JOBS_DIR = PROJECT_DIR / "runtime" / "web-jobs"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
MAX_BODY = 12 * 1024 * 1024  # resized reference image data URL + JSON
ARTIFACTS = {"preview.png", "showcase.png"}
VISION_START_SCRIPT = PROJECT_DIR / "start-vision.ps1"
VISION_STOP_SCRIPT = PROJECT_DIR / "stop-vision.ps1"

_LOCK = threading.RLock()
_JOBS: dict[str, dict[str, Any]] = {}
_ACTIVE: str | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _steps(kind: str, payload: dict[str, Any] | None = None) -> list[dict[str, str]]:
    payload = payload or {}
    if kind == "requirements":
        if payload.get("reference"):
            labels = ["观察参考图，提取配色与风格线索", "结合你的补充，整理成需求卡"]
        else:
            labels = ["读懂你的想法，整理成需求卡"]
    elif kind == "revision":
        labels = ["读懂修改意见，更新需求卡"]
    elif kind == "plan":
        labels = [
            "核对已确认的需求卡",
            "设计师绘制蓝图",
            "工程师编译方块并核算成本",
            "渲染方案预览与设计展板",
        ]
    else:  # build
        labels = [
            "核对已确认的需求卡",
            "工程师校验并编译方块",
            "写入全新的世界存档",
            "渲染等轴预览与设计展板",
        ]
    return [{"label": label, "status": "pending", "detail": ""} for label in labels]


def _snapshot(jid: str) -> dict[str, Any] | None:
    with _LOCK:
        job = _JOBS.get(jid)
        if job is None:
            return None
        snap = copy.deepcopy(job)
    total = len(snap["steps"])
    done = sum(1 for s in snap["steps"] if s["status"] == "done")
    snap["progress"] = round(done * 100 / total) if total else 0
    snap["step_index"] = next((i for i, s in enumerate(snap["steps"]) if s["status"] == "active"), None)
    return snap


def _start_job(kind: str, payload: dict[str, Any]) -> str | None:
    global _ACTIVE
    with _LOCK:
        if _ACTIVE is not None:
            return None
        jid = uuid.uuid4().hex[:12]
        _JOBS[jid] = {
            "id": jid, "kind": kind, "status": "queued", "created_at": _now(),
            "updated_at": _now(), "steps": _steps(kind, payload), "result": None, "error": None,
        }
        _ACTIVE = jid
    threading.Thread(target=_run_job, args=(jid, kind, payload), daemon=True, name=f"ai-builder-{jid}").start()
    return jid


def _set_step(jid: str, index: int, status: str, detail: str = "") -> None:
    with _LOCK:
        job = _JOBS[jid]
        job["steps"][index]["status"] = status
        if detail:
            job["steps"][index]["detail"] = detail
        job["updated_at"] = _now()


def _friendly_error(exc: Exception) -> str:
    text = str(exc)
    lower = text.lower()
    if "cannot reach local model server" in lower or "connection refused" in lower or "winerror 10061" in lower:
        return "本地模型服务没有响应。请确认模型已经启动，稍等它就绪后再试。"
    if "timed out" in lower or "timeout" in lower:
        return "本地模型这次思考超时了。本次没有写入存档，请稍后重试。"
    if "http 500" in lower or "http 502" in lower or "http 503" in lower:
        return "本地模型服务暂时返回了错误。本次没有写入存档，请稍后重试或重启模型服务。"
    if "没有可应用的改动" in text:
        return text[:260]
    if isinstance(exc, vision.VisionError):
        return str(exc)[:220]
    if "参考图" in text and isinstance(exc, ValueError):
        return text[:220]
    if "没能整理出有效需求卡" in text or "could not obtain a valid design" in text:
        return "模型这次没能给出合格的结果。本次没有写入任何存档，请重试一次。"
    if isinstance(exc, FileExistsError):
        return "目标存档名已存在，工坊没有覆盖它。请重试，系统会另取新名字。"
    if isinstance(exc, (ValueError, architect.DesignError)):
        return "参数或设计未通过校验：" + text[:180]
    return "工坊生成中断：" + text[:240]


def _run_job(jid: str, kind: str, payload: dict[str, Any]) -> None:
    global _ACTIVE
    job_dir = JOBS_DIR / jid
    job_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    try:
        with _LOCK:
            _JOBS[jid]["status"] = "running"
            _JOBS[jid]["updated_at"] = _now()
        if kind == "requirements":
            result = _work_requirements(jid, payload, job_dir)
        elif kind == "revision":
            result = _work_revision(jid, payload, job_dir)
        elif kind == "plan":
            result = _work_plan(jid, payload, job_dir)
        elif kind == "build":
            result = _work_build(jid, payload, job_dir)
        else:
            raise ValueError("未知的任务类型：" + str(kind))
        with _LOCK:
            _JOBS[jid]["result"] = result
            _JOBS[jid]["elapsed_s"] = round(time.monotonic() - started, 2)
            _JOBS[jid]["status"] = "done"
            _JOBS[jid]["updated_at"] = _now()
    except Exception as exc:  # keep the server alive and give the UI a clean message
        (job_dir / "error.log").write_text(traceback.format_exc(), encoding="utf-8")
        with _LOCK:
            job = _JOBS[jid]
            for step in job["steps"]:
                if step["status"] == "active":
                    step["status"] = "error"
            job["status"] = "error"
            job["error"] = _friendly_error(exc)
            job["updated_at"] = _now()
    finally:
        with _LOCK:
            if _ACTIVE == jid:
                _ACTIVE = None


def _work_requirements(jid: str, payload: dict[str, Any], job_dir: Path) -> dict[str, Any]:
    if payload.get("reference"):
        _set_step(jid, 0, "active")
        # Single 8 GB laptop GPU: run the vision model only while looking at
        # the picture, then release it before Ornith has to reason about the
        # observation.  Without this hand-off the text stage is several times
        # slower because both models fight over the same VRAM.
        vision_was_online = vision.vision_online()
        if not vision_was_online:
            _run_powershell(VISION_START_SCRIPT, timeout=200)
        try:
            reference = vision.inspect_reference(
                payload["image_bytes"], payload.get("image_name", "reference"), payload.get("reference_level", "style")
            )
        finally:
            _run_powershell(VISION_STOP_SCRIPT, timeout=30, quiet=True)
        _set_step(
            jid, 0, "done",
            f"{reference['provider_label']} · {reference['width']}×{reference['height']} · 参考程度：{reference['level_label']}",
        )
        _set_step(jid, 1, "active")
        card, meta = requirements.parse_requirements(
            payload.get("text", ""), reference=vision.sanitize_reference(reference), log_dir=job_dir
        )
        _set_step(jid, 1, "done", f"已整理为「{card['title']}」需求卡")
        result = {"card": card, "model": meta, "vision": reference.get("meta", {})}
    else:
        _set_step(jid, 0, "active")
        card, meta = requirements.parse_requirements(payload["text"], log_dir=job_dir)
        _set_step(jid, 0, "done", f"已整理为「{card['title']}」需求卡")
        result = {"card": card, "model": meta}
    (job_dir / "card.json").write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def _run_powershell(script: Path, timeout: int, quiet: bool = False) -> None:
    """Run one of our local lifecycle scripts without involving the browser."""
    if not script.is_file():
        if quiet:
            return
        raise RuntimeError(f"缺少模型启动脚本：{script.name}")
    exe = shutil.which("powershell.exe") or shutil.which("pwsh.exe") or shutil.which("pwsh") or shutil.which("powershell")
    if not exe:
        if quiet:
            return
        raise RuntimeError("找不到 PowerShell，无法启动本地视觉模型。")
    # Never capture the child's stdout/stderr through a pipe here: the
    # long-lived llama-server inherits those handles, so waiting for pipe EOF
    # would block until the model exits.  The scripts already write their own
    # logs under builds/logs.
    proc = subprocess.run(
        [exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        cwd=str(PROJECT_DIR), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0 and not quiet:
        raise RuntimeError(f"本地视觉模型启动失败（退出码 {proc.returncode}），请检查 builds/logs/vision-8081.err.log。")


def _work_revision(jid: str, payload: dict[str, Any], job_dir: Path) -> dict[str, Any]:
    _set_step(jid, 0, "active")
    before = _safe_card(payload["card"])
    after, meta = requirements.revise_card(before, payload["feedback"], log_dir=job_dir)
    (job_dir / "card.json").write_text(json.dumps(after, ensure_ascii=False, indent=2), encoding="utf-8")
    changes = (after.get("revision") or {}).get("changes") or []
    _set_step(jid, 0, "done", f"需求卡已更新到第 {after.get('revision_number', 1)} 版，共 {len(changes)} 项变化")
    return {"card": after, "changes": changes, "model": meta}


def _safe_card(card: Any) -> dict[str, Any]:
    if not isinstance(card, dict):
        raise ValueError("缺少需求卡。")
    reference = card.get("reference") if isinstance(card.get("reference"), dict) else None
    return requirements.normalize_card(card, str(card.get("original_text") or ""), reference=reference)


def _interior_labels(card: dict[str, Any]) -> list[str]:
    interior = card.get("interior") or {}
    if not interior.get("enabled", True):
        return ["朴素室内（不做室内陈设）"]
    labels: list[str] = []
    if interior.get("furniture"):
        labels.append("阶梯长椅与书架")
    if interior.get("decor"):
        labels.append("挂毯与花槽")
    if interior.get("lighting"):
        labels.append("吊灯、柱灯与祭坛暖光")
    return labels or ["基础室内空间"]


def _garden_labels(card: dict[str, Any]) -> list[str]:
    layout = card.get("layout") or {}
    garden = layout.get("garden") or {}
    labels: list[str] = []
    trees = int(garden.get("trees") or 0)
    flowers = int(garden.get("flowers") or 0)
    lanterns = int(garden.get("lanterns") or 0)
    if trees:
        labels.append(f"庭园树 × {trees}")
    if flowers:
        labels.append(f"花圃 × {flowers}")
    if lanterns:
        labels.append(f"花园灯柱 × {lanterns}")
    if layout.get("fountain", card.get("fountain")):
        labels.append("庭院喷泉")
    return labels or ["简约前庭"]


def _feature_labels(stats: dict[str, Any]) -> list[str]:
    names = {
        "pews": "阶梯长椅", "bookshelves": "书架", "tapestries": "挂毯", "planters": "花槽",
        "chandeliers": "吊灯", "interior_light_blocks": "室内暖光光源",
        "crypt_sarcophagi": "石棺", "crypt_light_blocks": "墓室光源", "crypt_columns": "墓室石柱",
    }
    features = stats.get("features") or {}
    return [f"{label} × {int(features[key])}" for key, label in names.items() if int(features.get(key) or 0) > 0]


_LAYOUT_FIELD_ZH = {
    "hall_width": "中殿宽度", "hall_length": "中殿纵深", "wall_height": "墙高", "roof_height": "屋顶高度",
    "dome.radius": "穹顶半径", "dome.height": "穹顶高度", "tower.radius": "塔楼半径",
    "tower.height": "塔楼高度", "tower.spire_height": "塔尖高度", "windows.spacing": "窗间距",
    "windows.width": "窗宽", "windows.height": "窗高", "entrance.width": "正门宽度",
    "entrance.height": "正门高度", "garden.trees": "庭园树数量", "garden.flowers": "花圃数量",
    "garden.lanterns": "花园灯柱数量",
}


def _friendly_warnings(warnings: list[str]) -> list[str]:
    """Translate the designer's internal correction log into player-facing notes."""
    result: list[str] = []
    for raw in warnings:
        raw = str(raw)
        m = re.match(r"^([a-z_.]+)=([-\d.]+) out of range \[([-\d.]+),([-\d.]+)\], clamped to ([-\d.]+)$", raw)
        if m:
            name, value, lo, hi, fixed = m.groups()
            label = _LAYOUT_FIELD_ZH.get(name, name)
            result.append(f"{label}（模型给出 {value}）超出允许范围 {lo}–{hi}，已自动调整为 {fixed}；请以本页的预览与估算为准。")
            continue
        m = re.match(r"^([a-z_.]+)=(.+) not supported, using (.+)$", raw)
        if m:
            name, value, fixed = m.groups()
            result.append(f"{_LAYOUT_FIELD_ZH.get(name, name)}（模型给出 {value}）不在可选规格内，已自动采用最接近的 {fixed}。")
            continue
        if raw.startswith("unknown style "):
            result.append("模型给出的风格名称无法识别，已自动采用「星穹圣殿」风格。")
        elif raw.startswith("unknown roof_style "):
            result.append("模型给出的屋顶样式无法识别，已自动采用「穹顶」。")
        elif raw.startswith("unknown towers.roof "):
            result.append("模型给出的塔顶样式无法识别，已自动采用「尖锥顶」。")
        elif raw == "portico omitted because twin towers occupy the front facade":
            result.append("双塔占据了正立面，已自动省略正门柱廊。")
        else:
            m = re.match(r"^palette\.([a-z_]+) was empty; using default (.+)$", raw)
            if m:
                key, material = m.groups()
                result.append(f"配色槽位「{key}」未填写，已自动使用默认材料「{palette.display_name(material)}」。")
            else:
                result.append(raw)
    # Several clamped fields may be mentioned; keep the card compact and avoid duplicates.
    return list(dict.fromkeys(result))


def _plan_object(jid: str, card: dict[str, Any], design: dict[str, Any], stats: dict[str, Any],
                 warnings: list[str]) -> dict[str, Any]:
    roof_labels = {"dome": "穹顶", "gable": "尖顶山墙"}
    layout = card.get("layout") or {}
    crypt = card.get("crypt") or {}
    bounds = stats["bounds"]
    width, height, depth = bounds[3] - bounds[0] + 1, bounds[4] - bounds[1] + 1, bounds[5] - bounds[2] + 1
    materials: dict[str, int] = stats["materials"]
    mod_total = sum(count for name, count in materials.items() if name in palette.MOD_BLOCKS)
    total = int(stats["blocks_total"])
    estimate = max(6, round(4 + total / 900))
    top = sorted(materials.items(), key=lambda item: (-item[1], item[0]))[:8]
    top_materials = [
        {"name": name, "label": palette.display_name(name), "count": int(count)}
        for name, count in top
    ]
    layout_summary = (
        f"中殿 {int(layout.get('hall_width', 19))} × {int(layout.get('hall_length', 27))} 格，"
        f"墙高 {int(layout.get('wall_height', 14))} 格，屋顶高 {int(layout.get('roof_height', 6))} 格"
    )
    return {
        "plan_id": jid,
        "title": card["title"],
        "design_name": design.get("name") or card["title"],
        "concept": design.get("concept") or card.get("summary") or "",
        "style_label": card.get("style_label") or card.get("style") or "",
        "roof_label": roof_labels.get(card.get("roof_style", "dome"), str(card.get("roof_style", ""))),
        "scale_label": card.get("scale_label") or card.get("scale") or "",
        "palette_direction": card.get("palette_direction") or "",
        "layout_summary": layout_summary,
        "interior_labels": _interior_labels(card),
        "crypt_label": (
            f"可探索地下石墓室 · {int(crypt.get('depth', 9))} 级台阶" if crypt.get("enabled") else "不设置地下墓室"
        ),
        "garden_labels": _garden_labels(card),
        "highlights": [str(item) for item in (card.get("highlights") or [])][:5],
        "features": _feature_labels(stats),
        "warnings": _friendly_warnings(warnings),
        "cost": {
            "blocks_total": total,
            "materials_count": len(materials),
            "mod_blocks_total": int(mod_total),
            "footprint": f"{width} × {depth} 格",
            "height": f"{height} 格",
            "estimated_seconds": estimate,
            "estimated_label": f"约 {max(1, estimate - 2)}–{estimate + 4} 秒",
            "note": "仅估算离线施工与出图耗时，不含本地模型思考、读图及游戏加载时间；不是显卡性能测试。",
        },
        "top_materials": top_materials,
        "preview_url": f"/api/jobs/{jid}/artifacts/preview.png",
        "showcase_url": f"/api/jobs/{jid}/artifacts/showcase.png",
        "card": card,
    }


def _work_plan(jid: str, payload: dict[str, Any], job_dir: Path) -> dict[str, Any]:
    _set_step(jid, 0, "active")
    card = _safe_card(payload["card"])
    (job_dir / "card.json").write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
    _set_step(jid, 0, "done", f"{card['style_label']} · {card['scale_label']} · 已核对需求卡第 {card.get('revision_number', 1)} 版")

    _set_step(jid, 1, "active")
    plan = requirements.plan_from_card(card)
    design, design_meta, warnings = ask_model.make_design(plan, log_dir=job_dir, requirements=card)
    (job_dir / "design.json").write_text(json.dumps(design, ensure_ascii=False, indent=2), encoding="utf-8")
    _set_step(jid, 1, "done", f"《{design['name']}》蓝图完成，第 {design_meta.get('attempt', 1)} 次通过校验")

    _set_step(jid, 2, "active")
    bp, stats = architect.compile_design(design)
    _set_step(jid, 2, "done", f"{stats['blocks_total']:,} 个方块，{len(stats['materials'])} 种材料")

    _set_step(jid, 3, "active")
    render_preview.render_preview(bp, job_dir / "preview.png")
    render_preview.render_showcase(bp, stats, job_dir / "showcase.png")
    _set_step(jid, 3, "done", "方案预览与设计展板已就绪，尚未写入任何存档")

    obj = _plan_object(jid, card, design, stats, warnings)
    (job_dir / "plan.json").write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"plan": obj, "model": design_meta}


def _next_world_name(title: str) -> str:
    base = f"{title}-AI建筑"
    candidate = base
    n = 2
    while (BUILDS_DIR / candidate).exists():
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def _work_build(jid: str, payload: dict[str, Any], job_dir: Path) -> dict[str, Any]:
    plan_id = payload["plan_id"]
    plan_dir = JOBS_DIR / plan_id
    if not (plan_dir / "card.json").is_file() or not (plan_dir / "design.json").is_file():
        raise ValueError("找不到已完成的方案，请先生成施工前预览。")
    if (plan_dir / "consumed.json").exists():
        raise ValueError("这个方案已经施工过；如需调整请提交修改意见生成新方案，工坊不会重复施工或覆盖存档。")
    card = _safe_card(json.loads((plan_dir / "card.json").read_text(encoding="utf-8")))
    design = json.loads((plan_dir / "design.json").read_text(encoding="utf-8"))
    (job_dir / "card.json").write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
    (job_dir / "design.json").write_text(json.dumps(design, ensure_ascii=False, indent=2), encoding="utf-8")
    _set_step(jid, 0, "done", f"{card['style_label']} · {card['scale_label']} · 已确认方案 {plan_id}")

    # Compile the already-previewed blueprint again; never ask a model for a
    # second design at construction time.  The browser cannot inject a layout.
    _set_step(jid, 1, "active")
    bp, stats = architect.compile_design(design)
    plan_obj = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8")) if (plan_dir / "plan.json").is_file() else {}
    warnings = list(plan_obj.get("warnings") or [])
    design_meta = {"source": "confirmed_plan", "plan_id": plan_id}
    _set_step(jid, 1, "done", f"已复核 {stats['blocks_total']:,} 个方块，{len(stats['materials'])} 种材料")

    _set_step(jid, 2, "active")
    BUILDS_DIR.mkdir(parents=True, exist_ok=True)
    world_name = ""
    report: dict[str, Any] | None = None
    for _ in range(12):
        world_name = _next_world_name(card["title"])
        try:
            # overwrite is deliberately never exposed to the web request.
            report = world_writer.write_world(bp, BUILDS_DIR / world_name, world_name=world_name, overwrite=False)
            break
        except FileExistsError:
            continue
    if report is None:
        raise RuntimeError("连续遇到同名存档，未写入，请稍后重试")
    (job_dir / "build_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    # The marker is written only after the world exists and the report proves
    # where it came from.  The save library recognises nothing else.
    save_manager.stamp_save(
        BUILDS_DIR / world_name, build_job=jid, plan_id=plan_id, card=card, design=design,
        stats=stats, report=report, save_id=jid,
    )
    (plan_dir / "consumed.json").write_text(
        json.dumps({"plan_id": plan_id, "build_job": jid, "world_name": world_name}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _set_step(jid, 2, "done", f"已保存为新存档「{world_name}」")

    _set_step(jid, 3, "active")
    render_preview.render_preview(bp, job_dir / "preview.png")
    render_preview.render_showcase(bp, report, job_dir / "showcase.png")
    _set_step(jid, 3, "done", "等轴预览与设计展板已就绪")

    result = {
        "title": card["title"], "world_name": world_name, "world_dir": report["world_dir"],
        "style": card["style"], "style_label": card["style_label"], "scale_label": card["scale_label"],
        "roof_style": card["roof_style"], "summary": card["summary"], "vision": card["vision"],
        "palette_direction": card["palette_direction"], "garden_theme": card["garden_theme"],
        "blocks_total": stats["blocks_total"], "materials_count": len(stats["materials"]),
        "mod_materials": report.get("mod_materials", []),
        "mod_blocks_total": report.get("mod_blocks_total", 0),
        "requires_mods": report.get("requires_mods", []),
        "warnings": warnings, "bounds": report["building_world_bounds"],
        "card": card, "model": design_meta, "plan_id": plan_id,
        "preview_url": f"/api/jobs/{jid}/artifacts/preview.png",
        "showcase_url": f"/api/jobs/{jid}/artifacts/showcase.png",
    }
    return result


def _model_online() -> bool:
    try:
        with urllib.request.urlopen(ask_model.DEFAULT_URL.rstrip("/") + "/models", timeout=0.7) as resp:
            return resp.status == 200
    except Exception:
        return False


class Handler(BaseHTTPRequestHandler):
    server_version = "AIBuilderWeb/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        if self.path.startswith("/api/") and self.command == "GET" and "/api/jobs/" in self.path:
            return  # polling noise
        print(f"[web] {self.address_string()} {fmt % args}", flush=True)

    def _headers(self, status: int, ctype: str, length: int, cache: str = "no-store") -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        )
        self.end_headers()

    def _bytes(self, status: int, data: bytes, ctype: str, cache: str = "no-store") -> None:
        try:
            self._headers(status, ctype, len(data), cache)
            if self.command != "HEAD":
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _json(self, status: int, obj: Any) -> None:
        self._bytes(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _error(self, status: int, message: str, code: str = "bad_request") -> None:
        self._json(status, {"error": message, "code": code})

    def _read_json(self) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if length <= 0 or length > MAX_BODY:
            self._error(413 if length > MAX_BODY else 400, "请求内容为空或过大。")
            return None
        ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._error(415, "请求格式应为 JSON。")
            return None
        try:
            obj = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._error(400, "请求内容不是合法的 JSON。")
            return None
        if not isinstance(obj, dict):
            self._error(400, "请求内容应为 JSON 对象。")
            return None
        return obj

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/health":
            self._json(200, {"ok": True, "model_online": _model_online(), "model": ask_model.MODEL,
                             "model_label": "Ornith-1.5-9B", "vision_online": vision.vision_online(),
                             "vision_model_label": "Qwen2.5-VL-3B", "workspace": str(BUILDS_DIR)})
            return
        if path == "/api/saves":
            try:
                saves = save_manager.list_saves(BUILDS_DIR, JOBS_DIR)
            except save_manager.SaveError as exc:
                self._error(exc.status, str(exc), exc.code)
                return
            self._json(200, {"saves": saves, "count": len(saves), "workspace": str(BUILDS_DIR)})
            return
        m = re.fullmatch(r"/api/saves/([0-9a-f]{12})/(preview\.png|showcase\.png)", path)
        if m:
            jid, name = m.groups()
            p = JOBS_DIR / jid / name
            if not p.is_file() or save_manager._is_reparse(p):
                self._error(404, "这张预览图已不可用。", "not_found")
                return
            self._bytes(200, p.read_bytes(), "image/png", "no-store")
            return
        m = re.fullmatch(r"/api/jobs/([0-9a-f]{12})", path)
        if m:
            snap = _snapshot(m.group(1))
            if snap is None:
                self._error(404, "找不到这次任务，可能服务已重启。", "not_found")
            else:
                self._json(200, snap)
            return
        m = re.fullmatch(r"/api/jobs/([0-9a-f]{12})/artifacts/([a-z]+\.png)", path)
        if m:
            jid, name = m.groups()
            with _LOCK:
                known = jid in _JOBS
            p = JOBS_DIR / jid / name
            if not known or name not in ARTIFACTS or not p.is_file():
                self._error(404, "图片尚未生成或已不可用。", "not_found")
                return
            self._bytes(200, p.read_bytes(), "image/png", "no-store")
            return
        static = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/index.html": ("index.html", "text/html; charset=utf-8"),
            "/app.css": ("app.css", "text/css; charset=utf-8"),
            "/theme.css": ("theme.css", "text/css; charset=utf-8"),
            "/app.js": ("app.js", "text/javascript; charset=utf-8"),
            "/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
            "/favicon.svg": ("favicon.svg", "image/svg+xml"),
        }
        if path in static:
            fname, ctype = static[path]
            p = WEB_DIR / fname
            if not p.is_file():
                self._error(404, "页面资源不存在。", "not_found")
                return
            self._bytes(200, p.read_bytes(), ctype, "no-cache")
            return
        self._error(404, "页面不存在。", "not_found")

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        save_routes = {"/api/saves/restore", "/api/saves/rename", "/api/saves/delete"}
        if path not in {"/api/requirements", "/api/revisions", "/api/plans", "/api/build"} | save_routes:
            self._error(404, "接口不存在。", "not_found")
            return
        payload = self._read_json()
        if payload is None:
            return
        if path in save_routes:
            self._handle_save_action(path, payload)
            return
        if path == "/api/requirements":
            mode = payload.get("input_mode")
            if mode not in {"text", "image"}:
                mode = "image" if payload.get("image_data") else "text"
            text = payload.get("text") or ""
            if not isinstance(text, str):
                self._error(400, "补充说明应为文字。")
                return
            text = text.strip()
            if len(text) > requirements.MAX_REQUEST_CHARS:
                self._error(400, f"需求最多写 {requirements.MAX_REQUEST_CHARS} 个字符，请精简后再试。")
                return
            if mode == "text":
                if not text:
                    self._error(400, "请先写下你的建筑想法。")
                    return
                jid = _start_job("requirements", {"text": text})
            else:
                level = payload.get("reference_level")
                if level not in vision.REFERENCE_LEVELS:
                    self._error(400, "请选择参考程度：配色与氛围、风格与母题，或体量与布局。")
                    return
                if not payload.get("image_data"):
                    self._error(400, "请先选择一张参考图片。")
                    return
                try:
                    image_bytes = vision.decode_image_data_url(payload["image_data"])
                except Exception as exc:
                    self._error(400, "参考图无法读取：" + str(exc)[:160])
                    return
                image_name = re.sub(r"[^0-9A-Za-z._\-\u4e00-\u9fff]", "_", Path(str(payload.get("image_name") or "reference")).name)[:100] or "reference"
                jid = _start_job("requirements", {
                    "text": text, "reference": {"level": level}, "reference_level": level,
                    "image_bytes": image_bytes, "image_name": image_name,
                })
        elif path == "/api/revisions":
            card = payload.get("card")
            if not isinstance(card, dict):
                self._error(400, "缺少待确认的需求卡。")
                return
            try:
                safe = _safe_card(card)
            except Exception as exc:
                self._error(400, "需求卡没有通过校验：" + str(exc)[:160])
                return
            feedback = payload.get("feedback")
            if not isinstance(feedback, str) or not feedback.strip():
                self._error(400, "请写下你想修改的地方。")
                return
            feedback = feedback.strip()
            limit = getattr(requirements, "MAX_FEEDBACK_CHARS", 500)
            if len(feedback) > limit:
                self._error(400, f"修改意见最多写 {limit} 个字符，请精简后再试。")
                return
            jid = _start_job("revision", {"card": safe, "feedback": feedback})
        elif path == "/api/plans":
            card = payload.get("card")
            if not isinstance(card, dict):
                self._error(400, "缺少待确认的需求卡。")
                return
            try:
                safe = _safe_card(card)
            except Exception as exc:
                self._error(400, "需求卡没有通过校验：" + str(exc)[:160])
                return
            jid = _start_job("plan", {"card": safe})
        else:  # /api/build: only a previously previewed, confirmed plan may build
            plan_id = payload.get("plan_id")
            if not isinstance(plan_id, str) or not re.fullmatch(r"[0-9a-f]{12}", plan_id):
                self._error(400, "缺少施工前预览生成的方案编号。请先生成方案并预览。")
                return
            with _LOCK:
                parent = _JOBS.get(plan_id)
                if parent is None or parent.get("kind") != "plan":
                    self._error(404, "找不到对应的施工前方案，请重新生成预览。", "not_found")
                    return
                if parent.get("status") != "done":
                    self._error(409, "方案尚未生成完毕，请等待预览就绪后再确认施工。", "not_ready")
                    return
            if (JOBS_DIR / plan_id / "consumed.json").exists():
                self._error(409, "这个方案已经施工过。请返回修改需求或意见，生成新方案后再施工。", "consumed")
                return
            jid = _start_job("build", {"plan_id": plan_id})
        if jid is None:
            self._error(409, "工坊正在处理上一项任务，请等它完成后再试。", "busy")
            return
        self._json(202, {"job_id": jid, "status": "queued"})

    def _handle_save_action(self, path: str, payload: dict[str, Any]) -> None:
        """Synchronous, provenance-checked operations on finished saves only."""
        name = payload.get("name")
        try:
            if path == "/api/saves/restore":
                snap = save_manager.restore_save(BUILDS_DIR, JOBS_DIR, name)
                try:
                    card = _safe_card(snap["card"])
                    architect.compile_design(snap["design"])
                except Exception as exc:
                    raise save_manager.SaveError(
                        "这个存档里的设计快照已损坏，无法取回工作台；仍可在存档库里改名或删除。", 422, "invalid_snapshot"
                    ) from exc
                self._json(200, {"save": snap["save"], "card": card, "source": "save_library"})
                return
            with _LOCK:
                if _ACTIVE is not None:
                    self._error(409, "工坊正在处理上一项任务，请等它完成后再整理存档。", "busy")
                    return
                if path == "/api/saves/rename":
                    result = save_manager.rename_save(BUILDS_DIR, JOBS_DIR, name, payload.get("new_name"))
                    self._json(200, {"ok": True, **result})
                else:
                    result = save_manager.delete_save(BUILDS_DIR, JOBS_DIR, name)
                    self._json(200, {"ok": True, **result})
        except save_manager.SaveError as exc:
            self._error(exc.status, str(exc), exc.code)
        except Exception as exc:
            print(f"[web] save action failed: {exc!r}", flush=True)
            self._error(500, "存档操作没有完成，请检查存档是否被游戏占用后重试。", "save_failed")

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()


def main() -> None:
    ap = argparse.ArgumentParser(description="AI-Builder local web desk")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    if args.host not in {"127.0.0.1", "localhost"}:
        raise SystemExit("AI-Builder web desk is local-only; bind to 127.0.0.1 or localhost.")
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    BUILDS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        adopted = save_manager.backfill_saves(BUILDS_DIR, JOBS_DIR)
        if adopted["added"]:
            print(f"[web] 已为 {len(adopted['added'])} 个有施工记录的旧存档补写工坊标记。", flush=True)
        if adopted["errors"]:
            print(f"[web] 旧存档标记跳过：{'; '.join(adopted['errors'])}", flush=True)
    except Exception as exc:
        print(f"[web] 旧存档标记检查失败：{exc!r}", flush=True)
    class LocalDeskServer(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

        def handle_error(self, request: Any, client_address: Any) -> None:
            error = sys.exc_info()[1]
            # Browsers routinely close idle keep-alive sockets while we wait
            # for the next request. That is not a builder failure.
            if isinstance(error, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
                return
            super().handle_error(request, client_address)

    server = LocalDeskServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}/"
    print(f"[web] AI-Builder 本地创作台已启动：{url}", flush=True)
    print(f"[web] 存档目录：{BUILDS_DIR}", flush=True)
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[web] 已停止。", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
