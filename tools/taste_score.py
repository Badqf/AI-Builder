"""Diagnostic taste measurements for Blueprint DSL (experimental v0).

This module deliberately does NOT produce a final aesthetic score or rank
buildings.  It exposes raw measurements, heuristic diagnostic scores and
style descriptors so that thresholds can later be calibrated against real
pairwise human preferences.

Key properties of v0 (measurement version ``taste-v0.2``):

* colour / trim shares are computed from exposed block faces, never from raw
  voxel counts (which are dominated by hidden roofs and wall fill); facade
  statistics seal room interiors so open doorways cannot leak the outside
  flood-fill into furniture and inner walls;
* exterior architecture shares exclude the y<=0 site layer;
* dimensions that need window/door/buttress parameters read ``specs`` from the
  additive report section (old reports without ``specs`` yield ``None`` for
  those dimensions instead of guessed numbers);
* rhythm measures the full window module (opening plus its one-block frame
  when ``trim_role`` is present), and colour separately tracks the share of
  facade faces that use highly saturated materials, so a dense row of framed
  windows or a pile-up of saturated blocks lowers its own dimension;
* no model, network, filesystem writes or randomness are involved.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
import colorsys
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from dsl_core import CompileResult
from blueprint_dsl import compile_file
import palette


TASTE_SCHEMA = "mc-builder.taste-report/0"
MEASUREMENT_VERSION = "taste-v0.2"
HIGH_CHROMA_SATURATION = 0.65
DIMENSIONS = (
    "proportion",
    "rhythm",
    "scale",
    "ornamentation",
    "color",
    "unity",
    "site",
    "interior",
)
STYLE_BUCKET_ORDER = ("symmetry", "verticality", "ornamentation", "temperature", "idiom")
STYLE_BUCKET_LABELS: dict[str, dict[str, str]] = {
    "symmetry": {"对称布局": "symmetric", "非对称布局": "asymmetric", "无模块": "none"},
    "verticality": {"高耸": "tall", "水平舒展": "horizontal", "均衡": "balanced", "未知": "unknown"},
    "ornamentation": {"繁复装饰": "ornate", "适度装饰": "moderate", "素净克制": "plain"},
    "temperature": {"暖调": "warm", "冷调": "cool", "中性色": "neutral", "冷暖平衡": "balanced"},
    "idiom": {"古典纪念性": "classical", "极简/功能性": "functional", "混合/其他": "mixed"},
}


# ---------------------------------------------------------------------------
# Surface visibility
# ---------------------------------------------------------------------------


def _material_name(value: int) -> str:
    name = palette.describe(int(value))
    if name.startswith("id"):
        name = f"id{value >> 4}:meta{value & 15}"
    return name


def extract_surface_features(
    bp: Any,
    sealed_regions: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Count exposed faces and outside-visible faces per material.

    ``exposed`` counts every block face touching air (or the blueprint
    boundary), including faces seen from inside rooms.  ``exterior`` only
    counts faces touching air reachable from outside the blueprint while the
    supplied ``sealed_regions`` (room interiors) are treated as closed.  This
    prevents open doors/windows from leaking the exterior flood-fill into
    rooms and counting furniture or inner walls as facade.  Without regions
    the function is a plain outside-air flood fill.  ``architecture`` further
    excludes faces of blocks at local y<=0 (the DSL site ground/path layer).

    Raw voxel counts are included for comparison only.  Shares of exterior
    architecture use face area, not voxel volume.
    """
    blocks = np.asarray(bp.blocks)
    nonair = blocks != 0
    if not nonair.any():
        return {
            "total_exposed_faces": 0,
            "exterior_visible_faces": 0,
            "enclosed_air_exposed_faces": 0,
            "architecture_exterior_faces": 0,
            "materials": [],
        }

    # Exposed faces in all six directions (including room interiors).
    exposed = np.zeros(nonair.shape, dtype=np.uint8)
    for axis in range(3):
        for delta in (-1, 1):
            neighbor = np.zeros_like(nonair)
            src = [slice(None)] * 3
            dst = [slice(None)] * 3
            if delta == 1:
                src[axis] = slice(0, -1)
                dst[axis] = slice(1, None)
            else:
                src[axis] = slice(1, None)
                dst[axis] = slice(0, -1)
            neighbor[tuple(dst)] = nonair[tuple(src)]
            exposed += (nonair & ~neighbor).astype(np.uint8)
    total_exposed = int(exposed.sum())

    # Flood-fill air reachable from outside a one-cell padded volume.  Room
    # interiors are sealed so open doorways cannot pull interior surfaces into
    # the facade statistics.
    barrier = nonair.copy()
    if sealed_regions:
        for region in sealed_regions:
            xa, xb = (int(v) for v in region["x"])
            ya, yb = (int(v) for v in region["y"])
            za, zb = (int(v) for v in region["z"])
            xa, xb = max(0, xa), min(barrier.shape[0] - 1, xb)
            ya, yb = max(bp.y_min, ya), min(bp.y_max, yb)
            za, zb = max(0, za), min(barrier.shape[2] - 1, zb)
            if xa <= xb and ya <= yb and za <= zb:
                barrier[xa:xb + 1, ya - bp.y_min:yb - bp.y_min + 1, za:zb + 1] = True
    pblocks = np.pad(blocks, 1, mode="constant", constant_values=0)
    pbarrier = np.pad(barrier, 1, mode="constant", constant_values=False)
    outside = np.zeros(pblocks.shape, dtype=bool)
    start = (0, 0, 0)
    outside[start] = True
    queue: deque[tuple[int, int, int]] = deque([start])
    nx, ny, nz = pblocks.shape
    directions = ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))
    while queue:
        x, y, z = queue.popleft()
        for dx, dy, dz in directions:
            a, b, c = x + dx, y + dy, z + dz
            if 0 <= a < nx and 0 <= b < ny and 0 <= c < nz and not outside[a, b, c] and not pbarrier[a, b, c]:
                outside[a, b, c] = True
                queue.append((a, b, c))

    exterior_by_state: Counter[int] = Counter()
    architecture_by_state: Counter[int] = Counter()
    air_cells = np.argwhere(outside)
    for cell in air_cells:
        x, y, z = int(cell[0]), int(cell[1]), int(cell[2])
        for dx, dy, dz in directions:
            a, b, c = x + dx, y + dy, z + dz
            if 0 <= a < nx and 0 <= b < ny and 0 <= c < nz:
                value = int(pblocks[a, b, c])
                if value:
                    exterior_by_state[value] += 1
                    # Padded b is original local y index + 1.  y<=0 is site.
                    if b - 1 > 0:
                        architecture_by_state[value] += 1

    exposed_by_state_raw = np.bincount(blocks.ravel(), weights=exposed.ravel(), minlength=65536)
    values, counts = np.unique(blocks, return_counts=True)
    raw_by_state = {int(v): int(c) for v, c in zip(values.tolist(), counts.tolist()) if int(v) != 0}

    aggregated: dict[str, dict[str, Any]] = {}
    for value, raw_count in raw_by_state.items():
        name = _material_name(value)
        r, g, b = palette.rgb(value)
        rec = aggregated.setdefault(
            name,
            {
                "name": name,
                "display": palette.display_name(name),
                "raw": 0,
                "exposed": 0,
                "exterior": 0,
                "architecture": 0,
                "_rgb_sum": [0.0, 0.0, 0.0],
            },
        )
        rec["raw"] += raw_count
        rec["exposed"] += int(exposed_by_state_raw[value])
        rec["exterior"] += int(exterior_by_state.get(value, 0))
        rec["architecture"] += int(architecture_by_state.get(value, 0))
        rec["_rgb_sum"][0] += r * raw_count
        rec["_rgb_sum"][1] += g * raw_count
        rec["_rgb_sum"][2] += b * raw_count

    non_air = int(nonair.sum())
    exterior_total = int(sum(exterior_by_state.values()))
    architecture_total = int(sum(architecture_by_state.values()))
    materials: list[dict[str, Any]] = []
    for rec in aggregated.values():
        rgb = [int(round(c / rec["raw"])) for c in rec.pop("_rgb_sum")]
        materials.append(
            {
                **rec,
                "rgb": rgb,
                "raw_share": rec["raw"] / non_air if non_air else 0.0,
                "exposed_share": rec["exposed"] / total_exposed if total_exposed else 0.0,
                "exterior_share": rec["exterior"] / exterior_total if exterior_total else 0.0,
                "architecture_share": rec["architecture"] / architecture_total if architecture_total else 0.0,
            }
        )
    materials.sort(key=lambda m: (-m["architecture"], -m["exterior"], -m["raw"], m["name"]))
    return {
        "total_exposed_faces": total_exposed,
        "exterior_visible_faces": exterior_total,
        "enclosed_air_exposed_faces": total_exposed - exterior_total,
        "architecture_exterior_faces": architecture_total,
        "materials": materials,
    }


# ---------------------------------------------------------------------------
# Small scoring helpers (heuristic, uncalibrated)
# ---------------------------------------------------------------------------


def _safe_div(numerator: float | int | None, denominator: float | int | None) -> float | None:
    if numerator is None or denominator in (None, 0):
        return None
    return float(numerator) / float(denominator)


def _round(value: float | None, digits: int = 3) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def _band_score(
    value: float | int | None,
    good: tuple[float, float],
    acceptable: tuple[float, float],
) -> float | None:
    """1 inside ``good``, linear ramp inside ``acceptable``, 0 outside.

    These bands are explicit v0 heuristics, not calibrated aesthetic laws.
    """
    if value is None:
        return None
    value = float(value)
    if good[0] <= value <= good[1]:
        return 1.0
    if acceptable[0] <= value < good[0]:
        return (value - acceptable[0]) / (good[0] - acceptable[0])
    if good[1] < value <= acceptable[1]:
        return (acceptable[1] - value) / (acceptable[1] - good[1])
    return 0.0


def _mean(values: Iterable[float | None]) -> float | None:
    present = [float(v) for v in values if v is not None]
    if not present:
        return None
    return sum(present) / len(present)


def _dim(score: float | None, measurements: dict[str, Any], notes: list[str] | None = None) -> dict[str, Any]:
    return {
        "diagnostic_score": _round(score),
        "confidence": "uncalibrated_heuristic",
        "measurements": measurements,
        "notes": list(notes or []),
    }


def _specs(m: dict[str, Any]) -> dict[str, Any] | None:
    specs = m.get("specs")
    return specs if isinstance(specs, dict) else None


# ---------------------------------------------------------------------------
# Dimensions
# ---------------------------------------------------------------------------


def _measure_proportion(modules: list[dict[str, Any]]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    scores: list[float | None] = []
    notes: list[str] = []
    for m in modules:
        kind = m["kind"]
        w, wall_h, d = (int(v) for v in m["size"])
        at = m["at"]
        total_h = int(m["top_y"]) - int(at[1])
        roof_h = total_h - wall_h
        slenderness = total_h / max(w, d)
        roof_ratio = roof_h / wall_h
        roof_kind = m.get("roof")
        row: dict[str, Any] = {
            "id": m["id"],
            "kind": kind,
            "size": [w, wall_h, d],
            "roof": roof_kind,
            "roof_height": roof_h,
            "total_height": total_h,
            "height_to_max_horizontal": _round(slenderness),
            "roof_to_wall_height": _round(roof_ratio),
        }
        if kind == "hall":
            slender_score = _band_score(slenderness, (0.55, 1.35), (0.30, 1.90))
            roof_score = None if roof_kind == "flat" else _band_score(roof_ratio, (0.55, 1.50), (0.25, 2.20))
            if roof_score is not None and roof_score < 0.75 and roof_kind == "gable":
                if roof_ratio < 0.55:
                    notes.append(
                        f"hall {m['id']!r} 屋顶/墙高 = {roof_ratio:.2f}，屋面相对墙身偏矮；"
                        "若追求高耸轮廓，可增加 roof height 或降低墙高。"
                    )
                elif roof_ratio > 1.50:
                    notes.append(
                        f"hall {m['id']!r} 屋顶/墙高 = {roof_ratio:.2f}，屋面相对墙身偏高；"
                        "可适当降低 roof height 或提高墙高，避免头重脚轻。"
                    )
            if slender_score is not None and slender_score < 0.6:
                notes.append(
                    f"hall {m['id']!r} 总高/最大平面边长 = {slenderness:.2f}，体量偏扁或偏瘦长；"
                    "可调整模块 width/depth 与 wall height 的比例。"
                )
            scores.extend([slender_score, roof_score])
        else:
            slender_score = _band_score(slenderness, (1.40, 3.20), (0.80, 4.50))
            roof_score = None if roof_kind == "flat" else _band_score(roof_ratio, (0.25, 0.75), (0.12, 1.20))
            if slender_score is not None and slender_score < 0.6:
                notes.append(
                    f"tower {m['id']!r} 总高/边长 = {slenderness:.2f}；塔楼偏矮宽，"
                    "可提高 wall height 或缩小塔身宽度。"
                )
            scores.extend([slender_score, roof_score])
        row["slenderness_score"] = _round(slender_score)
        row["roof_balance_score"] = _round(roof_score)
        rows.append(row)

    tower_ratio: float | None = None
    tower_score: float | None = None
    halls = [r for r in rows if r["kind"] == "hall"]
    towers = [r for r in rows if r["kind"] == "tower"]
    if halls and towers:
        hall_h = max(r["total_height"] for r in halls)
        tower_h = max(r["total_height"] for r in towers)
        tower_ratio = tower_h / hall_h if hall_h else None
        tower_score = _band_score(tower_ratio, (1.05, 1.80), (0.80, 2.50))
        if tower_score is not None and tower_score < 0.6:
            notes.append(
                f"最高塔楼/主厅总高 = {tower_ratio:.2f}；塔与厅缺少高差层次，"
                "可让塔楼高于主厅，或降低主厅屋顶形成主次。"
            )
        scores.append(tower_score)
    return _dim(
        _mean(scores),
        {
            "modules": rows,
            "tower_to_hall_height_ratio": _round(tower_ratio),
            "tower_to_hall_score": _round(tower_score),
        },
        notes,
    )


def _measure_rhythm(modules: list[dict[str, Any]]) -> dict[str, Any]:
    groups: list[dict[str, Any]] = []
    scores: list[float | None] = []
    horizontal_ratios: list[float] = []
    notes: list[str] = []
    missing_specs = False
    alignment_rows: list[dict[str, Any]] = []
    for m in modules:
        specs = _specs(m)
        if specs is None:
            missing_specs = True
            continue
        win = specs.get("windows")
        if not win:
            continue
        # A trimmed window expands one block to each side.  Ignoring that
        # frame made adjacent five-block window assemblies (opening 3 + frame
        # 2) look like a comfortable 5/3 rhythm.  Measure the full module so
        # density diagnostics agree with what is actually visible.
        rhythm_unit_width = win["width"] + (2 if win.get("trim_role") else 0)
        h_ratio = win["spacing"] / rhythm_unit_width
        horizontal_ratios.append(h_ratio)
        h_score = _band_score(h_ratio, (1.50, 3.50), (1.00, 4.50))
        scores.append(h_score)
        v_ratio = None
        v_score = None
        if win["tiers"] > 1:
            v_ratio = win["tier_spacing"] / win["height"]
            v_score = _band_score(v_ratio, (1.15, 2.00), (1.00, 3.00))
            scores.append(v_score)
            if v_score is not None and v_score < 0.75:
                notes.append(
                    f"{m['kind']} {m['id']!r} 层间距/窗高 = {v_ratio:.2f}；"
                    f"可把 tier_spacing（当前 {win['tier_spacing']}）调整到窗高 {win['height']} 的约 1.2–2 倍。"
                )
        if h_score is not None and h_score < 0.75:
            if h_ratio > 3.5:
                notes.append(
                    f"{m['kind']} {m['id']!r} 窗间距/窗单元宽 = {h_ratio:.2f}，节奏偏疏；"
                    f"可减小 every（当前 {win['spacing']}）或增大窗宽（当前 {win['width']}，含框宽 {rhythm_unit_width}）。"
                )
            else:
                notes.append(
                    f"{m['kind']} {m['id']!r} 窗间距/窗单元宽 = {h_ratio:.2f}，节奏偏密；"
                    f"可增大 every（当前 {win['spacing']}）或减小窗宽（当前 {win['width']}，含框宽 {rhythm_unit_width}）。"
                )
        group: dict[str, Any] = {
            "module": m["id"],
            "kind": m["kind"],
            "sides": list(win["sides"]),
            "spacing": win["spacing"],
            "width": win["width"],
            "rhythm_unit_width": rhythm_unit_width,
            "framed": bool(win.get("trim_role")),
            "height": win["height"],
            "tiers": win["tiers"],
            "spacing_to_width": _round(h_ratio),
            "tier_spacing_to_height": _round(v_ratio),
            "horizontal_score": _round(h_score),
            "vertical_score": _round(v_score),
        }
        groups.append(group)
        for b in specs.get("buttresses", []):
            shared_sides = sorted(set(b["sides"]) & set(win["sides"]))
            if not shared_sides:
                continue
            ratio = b["spacing"] / win["spacing"]
            closeness = max(0.0, 1.0 - abs(ratio - 1.0) / 0.25)
            alignment_rows.append(
                {
                    "module": m["id"],
                    "sides": shared_sides,
                    "window_spacing": win["spacing"],
                    "buttress_spacing": b["spacing"],
                    "ratio": _round(ratio),
                    "alignment_score": _round(closeness),
                }
            )
            scores.append(closeness)
            if closeness < 0.75:
                notes.append(
                    f"{m['kind']} {m['id']!r} 的窗间距 {win['spacing']} 与扶壁间距 {b['spacing']} 不同模数"
                    f"（比值 {ratio:.2f}）；可把扶壁 every 调到 {win['spacing']}，或让窗间距对齐扶壁节奏。"
                )

    cv: float | None = None
    uniformity: float | None = None
    if len(horizontal_ratios) >= 2:
        mean_ratio = sum(horizontal_ratios) / len(horizontal_ratios)
        if mean_ratio > 0:
            variance = sum((r - mean_ratio) ** 2 for r in horizontal_ratios) / len(horizontal_ratios)
            cv = math.sqrt(variance) / mean_ratio
            uniformity = max(0.0, 1.0 - cv / 0.50)
            scores.append(uniformity)
            if uniformity < 0.7:
                notes.append(
                    f"各开窗组的窗间距/窗宽变异系数 = {cv:.2f}，立面节奏不够统一；"
                    "可让不同模块使用相同或成整数倍的间距/窗宽比。"
                )
    elif len(horizontal_ratios) == 1:
        uniformity = 1.0
        scores.append(uniformity)

    measurements = {
        "window_groups": groups,
        "horizontal_ratio_cv": _round(cv),
        "uniformity_score": _round(uniformity),
        "buttress_alignment": alignment_rows,
        "missing_specs": missing_specs,
    }
    if missing_specs:
        notes.append("部分模块报告缺少 specs；请用当前编译器重新生成报告后再测韵律。")
    if not groups:
        notes.append("脚本没有声明窗户，无法测量立面开窗韵律。")
    return _dim(None if missing_specs and not scores else _mean(scores), measurements, notes)


def _measure_scale(modules: list[dict[str, Any]]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    scores: list[float | None] = []
    notes: list[str] = []
    missing_specs = False
    for m in modules:
        specs = _specs(m)
        if specs is None:
            missing_specs = True
            continue
        _w, wall_h, _d = (int(v) for v in m["size"])
        row: dict[str, Any] = {"module": m["id"], "kind": m["kind"], "wall_height": wall_h}
        door = specs.get("door")
        if door:
            dr = door["height"] / wall_h
            if m["kind"] == "hall":
                ds = _band_score(dr, (0.55, 0.95), (0.40, 1.00))
            else:
                ds = _band_score(dr, (0.22, 0.60), (0.12, 0.90))
            row["door_height_to_wall_height"] = _round(dr)
            row["door_score"] = _round(ds)
            scores.append(ds)
            if ds is not None and ds < 0.7:
                notes.append(
                    f"{m['kind']} {m['id']!r} 门高/墙高 = {dr:.2f}（门高 {door['height']}，墙高 {wall_h}）；"
                    "入口在立面上不够显著时可提高 door height，或降低墙身高度。"
                )
        else:
            row["door_height_to_wall_height"] = None
            row["door_score"] = None
        win = specs.get("windows")
        if win:
            span = (win["tiers"] - 1) * win["tier_spacing"] + win["height"]
            cov = span / wall_h
            if m["kind"] == "hall":
                ws = _band_score(cov, (0.35, 0.80), (0.20, 0.95))
            else:
                ws = _band_score(cov, (0.35, 0.80), (0.18, 0.95))
            row["window_height_to_wall_height"] = _round(win["height"] / wall_h)
            row["window_group_span"] = span
            row["window_coverage"] = _round(cov)
            row["window_score"] = _round(ws)
            scores.append(ws)
            if ws is not None and ws < 0.7:
                notes.append(
                    f"{m['kind']} {m['id']!r} 窗组总高/墙高 = {cov:.2f}；"
                    "可调整窗高、层数或墙高，让开窗尺度与墙身更协调。"
                )
        else:
            row["window_height_to_wall_height"] = None
            row["window_coverage"] = None
            row["window_score"] = None
        rows.append(row)
    if missing_specs:
        notes.append("部分模块报告缺少 specs；门窗尺度维度无法完整测量。")
    if not rows and not missing_specs:
        notes.append("脚本没有可测量的门窗尺度。")
    return _dim(None if missing_specs and not scores else _mean(scores), {"modules": rows, "missing_specs": missing_specs}, notes)


def _measure_ornamentation(
    modules: list[dict[str, Any]],
    report: dict[str, Any],
    surface: dict[str, Any],
) -> dict[str, Any]:
    motifs: set[str] = set()
    buttress_total = 0
    missing_specs = False
    for m in modules:
        orn = m.get("ornaments", {})
        specs = _specs(m)
        if specs is None:
            missing_specs = True
        if orn.get("buttresses", 0):
            motifs.add("buttresses")
            buttress_total += int(orn["buttresses"])
        if orn.get("pilasters", 0):
            motifs.add("pilasters")
        if orn.get("cornice_height", 0):
            motifs.add("cornice")
        if orn.get("quoins"):
            motifs.add("quoins")
        if orn.get("window_trim"):
            motifs.add("window_trim")
        if orn.get("window_arches"):
            motifs.add("window_arches")
        if orn.get("window_hoods", 0):
            motifs.add("window_hoods")
        if orn.get("door_arch"):
            motifs.add("door_arch")
        if orn.get("roof_eaves", 0):
            motifs.add("eaves")
        if orn.get("rose"):
            motifs.add("rose")
        if orn.get("ribs"):
            motifs.add("dome_ribs")
        if orn.get("bargeboard"):
            motifs.add("bargeboard")
        if orn.get("dormers", 0):
            motifs.add("dormers")
        if orn.get("dormer_crown"):
            motifs.add("dormer_crown")
        if orn.get("oculi", 0):
            motifs.add("oculi")
        if orn.get("stringcourse"):
            motifs.add("stringcourse")
        if specs:
            win = specs.get("windows")
            if win and win.get("mullions"):
                motifs.add("mullions")
            roof = specs.get("roof") or {}
            if roof.get("kind") == "gable" and roof.get("accent_role") is not None:
                motifs.add("ridge")
            if roof.get("kind") == "dome" and roof.get("accent_role") is not None:
                motifs.add("finial")

    arch_faces = int(surface["architecture_exterior_faces"])
    palette_roles = report.get("palette", {})
    decorative_roles = {"trim", "accent", "glass", "rose", "lamp", "furniture", "bookshelf", "cloth", "plant"}
    glazing_roles = {"glass", "rose"}
    accent_roles = {"accent", "rose"}
    # A material shared with a structural role (for example dark oak used by
    # both ``roof`` and interior ``furniture``) cannot be attributed to the
    # decorative role from surface totals alone: its exterior faces are the
    # roof.  Only materials used exclusively by decorative roles are counted.
    roles_by_material: dict[str, set[str]] = defaultdict(set)
    for role, info in palette_roles.items():
        roles_by_material[info["material"]].add(role)

    def exclusive(roles: set[str]) -> set[str]:
        return {mat for mat, used in roles_by_material.items() if used and used <= roles}

    decorative_materials = exclusive(decorative_roles)
    glazing_materials = exclusive(glazing_roles)
    accent_materials = exclusive(accent_roles)

    def face_share(materials: set[str]) -> float | None:
        if not arch_faces:
            return None
        faces = sum(int(m["architecture"]) for m in surface["materials"] if m["name"] in materials)
        return faces / arch_faces

    decorative_share = face_share(decorative_materials)
    glazing_share = face_share(glazing_materials)
    accent_share = face_share(accent_materials)
    buttress_density = buttress_total / arch_faces * 100 if arch_faces else None
    type_count = len(motifs)
    type_score = _band_score(type_count, (5, 20), (3, 30))
    # Two-sided: bare or over-cluttered trim surfaces both lose heuristic points.
    density_score = _band_score(decorative_share, (0.08, 0.45), (0.02, 0.65))
    score = _mean([type_score, density_score])
    notes: list[str] = []
    if type_count < 3:
        notes.append(
            f"立面装饰母题只有 {type_count} 类（{', '.join(sorted(motifs)) or '无'}），可能偏寡淡；"
            "可考虑加入檐口、隅石、窗框或扶壁等，使立面有层次。"
        )
    if decorative_share is not None and density_score is not None and density_score < 0.75:
        if decorative_share > 0.45:
            notes.append(
                f"饰面角色（线脚/金属/玻璃/植物等）占可见建筑外表面 {decorative_share:.0%}，可能偏繁琐；"
                "可减少檐口/出檐层高或缩窄装饰带，让主墙留白更多。"
            )
        else:
            notes.append(
                f"饰面角色只占可见建筑外表面 {decorative_share:.1%}，装饰较克制；"
                "若目标风格偏纪念性，可增加窗框、檐口或隅石。"
            )
    return _dim(
        score,
        {
            "ornament_types": sorted(motifs),
            "ornament_type_count": type_count,
            "buttress_count": buttress_total,
            "buttress_density_per_100_faces": _round(buttress_density),
            "decorative_face_share": _round(decorative_share),
            "glazing_face_share": _round(glazing_share),
            "accent_face_share": _round(accent_share),
            "type_score": _round(type_score),
            "density_score": _round(density_score),
            "missing_specs": missing_specs,
        },
        notes,
    )


def _measure_color(report: dict[str, Any], surface: dict[str, Any]) -> dict[str, Any]:
    arch_total = int(surface["architecture_exterior_faces"])
    materials = [m for m in surface["materials"] if m["architecture"] > 0]
    palette_roles = report.get("palette", {})
    accent_roles = {"accent", "rose"}
    roles_by_material: dict[str, set[str]] = defaultdict(set)
    for role, info in palette_roles.items():
        roles_by_material[info["material"]].add(role)
    accent_materials = {mat for mat, used in roles_by_material.items() if used and used <= accent_roles}
    rows: list[dict[str, Any]] = []
    warm = cool = neutral = 0.0
    mean_sat = mean_val = high_chroma_share = 0.0
    accent_share = 0.0
    for m in materials:
        share = m["architecture"] / arch_total if arch_total else 0.0
        r, g, b = (c / 255.0 for c in m["rgb"])
        h, s, v = colorsys.rgb_to_hsv(r, g, b)
        hue = h * 360.0
        if s < 0.15 or v < 0.12:
            family = "neutral"
            neutral += share
        elif hue <= 70.0 or hue >= 330.0:
            family = "warm"
            warm += share
        else:
            family = "cool"
            cool += share
        mean_sat += s * share
        mean_val += v * share
        high_chroma = s >= HIGH_CHROMA_SATURATION
        if high_chroma:
            high_chroma_share += share
        if m["name"] in accent_materials:
            accent_share += share
        rows.append(
            {
                "name": m["name"],
                "display": m["display"],
                "rgb": m["rgb"],
                "architecture_faces": m["architecture"],
                "architecture_share": _round(share, 4),
                "raw_voxel_share": _round(m["raw_share"], 4),
                "hsv": {"h": _round(hue, 1), "s": _round(s), "v": _round(v)},
                "hue_family": family,
                "high_chroma": high_chroma,
            }
        )
    rows.sort(key=lambda r: (-r["architecture_faces"], r["name"]))
    shares = [m["architecture"] / arch_total for m in materials] if arch_total else []
    dominant = max(shares) if shares else None
    top3 = sum(sorted(shares, reverse=True)[:3]) if shares else None
    material_count = len(materials)
    palette_count_score = _band_score(material_count, (3, 10), (2, 14))
    dominance_score = _band_score(dominant, (0.35, 0.80), (0.22, 0.92))
    accent_score = _band_score(accent_share, (0.015, 0.20), (0.004, 0.35))
    saturation_score = _band_score(high_chroma_share, (0.0, 0.25), (0.0, 0.50))
    score = _mean([palette_count_score, dominance_score, accent_score, saturation_score])
    notes: list[str] = []
    if dominant is not None and dominance_score is not None and dominance_score < 0.7:
        notes.append(
            f"可见建筑外表面的主材占比只有 {dominant:.1%}，视觉焦点较分散；"
            "可让墙/屋面主材覆盖更多面积，或合并相近的次要材料。"
        )
    if palette_count_score is not None and palette_count_score < 0.7:
        if material_count > 10:
            notes.append(
                f"可见建筑外表面用了 {material_count} 种材料，可能偏杂；"
                "可减少并列的墙材/线脚颜色，把变化留给轮廓与明暗。"
            )
        else:
            notes.append("可见建筑外表面颜色层次很少；若追求丰富度可加入一档线脚或玻璃点缀。")
    if accent_score is not None and accent_score < 0.7 and accent_share < 0.015:
        notes.append(
            f"强调色（accent/rose 角色）只占可见建筑外表面 {accent_share:.2%}；"
            "若希望入口或屋脊更醒目，可增加金饰/彩色玻璃的面积或数量。"
        )
    if saturation_score is not None and saturation_score < 0.7:
        notes.append(
            f"高饱和材料（HSV 饱和度 ≥ {HIGH_CHROMA_SATURATION:.2f}）占可见建筑外表面 {high_chroma_share:.1%}，色彩可能互相抢戏；"
            "可保留一处高饱和强调，把大面积墙/屋面换成更克制的色调。"
        )
    return _dim(
        score,
        {
            "basis": "exterior-visible faces of blocks above local y=0 with room interiors sealed; hidden roof/wall volume excluded; shared materials attributed to their structural use",
            "architecture_face_count": arch_total,
            "visible_material_count": material_count,
            "raw_material_count": len(report.get("materials", [])),
            "dominant_material_share": _round(dominant),
            "top3_material_share": _round(top3),
            "accent_role_face_share": _round(accent_share),
            "mean_saturation": _round(mean_sat),
            "mean_value": _round(mean_val),
            "high_chroma_saturation_threshold": HIGH_CHROMA_SATURATION,
            "high_chroma_face_share": _round(high_chroma_share),
            "warm_share": _round(warm),
            "cool_share": _round(cool),
            "neutral_share": _round(neutral),
            "materials": rows,
            "palette_count_score": _round(palette_count_score),
            "dominance_score": _round(dominance_score),
            "accent_score": _round(accent_score),
            "saturation_restraint_score": _round(saturation_score),
        },
        notes,
    )


def _measure_unity(report: dict[str, Any]) -> dict[str, Any]:
    roles = report.get("palette", {})
    by_material: dict[str, list[str]] = defaultdict(list)
    for role, info in roles.items():
        by_material[info["material"]].append(role)
    shared = [
        {"material": mat, "roles": sorted(rs)}
        for mat, rs in sorted(by_material.items())
        if len(rs) >= 2
    ]
    role_count = len(roles)
    distinct = len(by_material)
    reuse_ratio = 1.0 - distinct / role_count if role_count else None
    reuse_score = _band_score(len(shared), (1, 4), (0, 6))
    parsimony = _band_score(distinct / role_count if role_count else None, (0.45, 0.82), (0.30, 0.95))
    score = _mean([reuse_score, parsimony])
    notes: list[str] = []
    if not shared:
        notes.append("所有角色都各自使用独立材料；可考虑让家具与屋面/地面共享木色，增强统一感。")
    elif len(shared) == 1:
        notes.append(
            f"目前只有 1 种材料跨角色复用（{shared[0]['material']}：{', '.join(shared[0]['roles'])}）；"
            "可再让家具与地板/屋面或线脚与门窗框共享材质，减少孤立配色。"
        )
    if parsimony is not None and parsimony < 0.7 and role_count:
        notes.append(
            f"{role_count} 个配色角色用了 {distinct} 种不同材料，独立材料比例偏高；"
            "可让线脚与墙材、或家具与地板/屋面共享材质，把独立颜色留给真正需要强调的部位。"
        )
    return _dim(
        score,
        {
            "role_count": role_count,
            "distinct_materials": distinct,
            "reuse_ratio": _round(reuse_ratio),
            "shared_materials": shared,
            "shared_material_count": len(shared),
            "reuse_score": _round(reuse_score),
            "parsimony_score": _round(parsimony),
            "roles_by_material": {mat: sorted(rs) for mat, rs in sorted(by_material.items())},
        },
        notes,
    )


def _measure_site(report: dict[str, Any], modules: list[dict[str, Any]]) -> dict[str, Any]:
    site = report.get("site", {})
    sw, sd = int(site.get("width", 0)), int(site.get("depth", 0))
    notes: list[str] = []
    coverage: float | None = None
    margins: dict[str, int] | None = None
    balance: float | None = None
    coverage_score: float | None = None
    balance_score: float | None = None
    if sw and sd and modules:
        minx = min(int(m["at"][0]) for m in modules)
        maxx = max(int(m["at"][0]) + int(m["size"][0]) for m in modules)
        minz = min(int(m["at"][2]) for m in modules)
        maxz = max(int(m["at"][2]) + int(m["size"][2]) for m in modules)
        bw, bd = maxx - minx, maxz - minz
        coverage = bw * bd / (sw * sd)
        margins = {"west": minx, "east": sw - maxx, "north": minz, "south": sd - maxz}
        max_margin = max(margins.values())
        balance = min(margins.values()) / max_margin if max_margin else None
        coverage_score = _band_score(coverage, (0.32, 0.72), (0.18, 0.90))
        balance_score = _band_score(balance, (0.15, 1.0), (0.05, 1.10))
        if coverage_score is not None and coverage_score < 0.7:
            if coverage > 0.72:
                notes.append(
                    f"模块平面占场地 {coverage:.0%}，周边留白偏少；可扩大 site 或收紧模块布局，让建筑有呼吸空间。"
                )
            else:
                notes.append(
                    f"模块平面只占场地 {coverage:.0%}，场地可能偏空；可扩大模块、缩小 site，或增加配景/路径层次。"
                )
        if balance_score is not None and balance_score < 0.7:
            notes.append(
                f"场地四侧留白 {margins} 不均衡（最小/最大 = {balance:.2f}）；"
                "可平移模块或调整 site 尺寸，让建筑在场地中更居中。"
            )

    paths = site.get("paths", [])
    door_rows: list[dict[str, Any]] = []
    hall_scores: list[float] = []
    tower_scores: list[float] = []
    for m in modules:
        specs = _specs(m)
        door = (specs or {}).get("door")
        if not door:
            continue
        x, _y, z = (int(v) for v in m["at"])
        w, _h, d = (int(v) for v in m["size"])
        side = door["side"]
        if side in ("north", "south"):
            center = x + (w - door["width"]) // 2 + door["width"] / 2.0
            axis = "z"
        else:
            center = z + (d - door["width"]) // 2 + door["width"] / 2.0
            axis = "x"
        matching: list[float] = []
        for p in paths:
            (x0, _y0, z0), (x1, _y1, z1) = p["from"], p["to"]
            if axis == "z" and x0 == x1:
                matching.append(float(x0))
            elif axis == "x" and z0 == z1:
                matching.append(float(z0))
        # Keep all parallel path centers as evidence, but only call a center
        # aligned when it is actually within the alignment tolerance.  The
        # previous version exposed every matching center under the aligned
        # field even when ``aligned`` was false, which misled repair prompts.
        aligned_centers = [c for c in matching if abs(c - center) <= 0.51]
        aligned = bool(aligned_centers)
        row = {
            "module": m["id"],
            "kind": m["kind"],
            "side": side,
            "door_center": center,
            "required_path_axis": axis,
            "path_centers": matching,
            "aligned_path_centers": aligned_centers,
            "aligned": aligned,
        }
        door_rows.append(row)
        (hall_scores if m["kind"] == "hall" else tower_scores).append(1.0 if aligned else 0.0)

    hall_alignment = _mean(hall_scores)
    tower_alignment = _mean(tower_scores)
    alignment = _mean([hall_alignment, tower_alignment])
    scores = [coverage_score, balance_score, alignment]
    score = _mean(scores)
    if hall_alignment is not None and hall_alignment < 1.0:
        unaligned = [r for r in door_rows if r["kind"] == "hall" and not r["aligned"]]
        for r in unaligned:
            coord = "x" if r["required_path_axis"] == "z" else "z"
            notes.append(
                f"主厅 {r['module']!r} 的 {r['side']} 门中点在 {coord}={r['door_center']:.1f}，"
                f"但没有路径中线对齐；可把 path 的 {coord} 坐标改为 {int(round(r['door_center']))}。"
            )
    if tower_alignment is not None and tower_alignment < 1.0:
        missing = [r["module"] for r in door_rows if r["kind"] == "tower" and not r["aligned"]]
        notes.append(
            f"塔楼 {', '.join(repr(x) for x in missing)} 的门没有独立路径对齐（主入口已计分）；"
            "若希望塔楼入口更易识别，可补充对准塔门的路径。"
        )
    return _dim(
        score,
        {
            "site_size": [sw, sd],
            "module_bbox": [minx, minz, maxx - 1, maxz - 1] if sw and sd and modules else None,
            "footprint_coverage": _round(coverage),
            "margins": margins,
            "margin_balance": _round(balance),
            "path_count": len(paths),
            "doors": door_rows,
            "hall_door_alignment_rate": _round(hall_alignment),
            "tower_door_alignment_rate": _round(tower_alignment),
            "coverage_score": _round(coverage_score),
            "margin_score": _round(balance_score),
        },
        notes,
    )


def _measure_interior(modules: list[dict[str, Any]]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    scores: list[float | None] = []
    notes: list[str] = []
    for m in modules:
        if m["kind"] != "hall" or "interior" not in m:
            continue
        inter = m["interior"]
        width = inter["x"][1] - inter["x"][0] + 1
        depth = inter["z"][1] - inter["z"][0] + 1
        area = width * depth
        decor = m.get("decor", {})
        types = [k for k, v in decor.items() if v]
        total = sum(int(v) for v in decor.values())
        density = total / area * 100 if area else None
        ch = int(decor.get("chandeliers", 0))
        spacing = depth / ch if ch else None
        type_score = _band_score(len(types), (4, 6), (1, 6))
        spacing_score = _band_score(spacing, (8.0, 12.5), (5.0, 16.0))
        density_score = _band_score(density, (1.5, 15.0), (0.5, 30.0))
        dim_score = _mean([type_score, spacing_score, density_score])
        scores.append(dim_score)
        row = {
            "module": m["id"],
            "interior_footprint": [width, depth],
            "interior_area": area,
            "decor": decor,
            "decor_type_count": len(types),
            "decor_type_names": types,
            "furnishing_count": total,
            "furnishing_density_per_100_area": _round(density),
            "chandeliers": ch,
            "chandelier_spacing": _round(spacing),
            "type_score": _round(type_score),
            "chandelier_score": _round(spacing_score),
            "density_score": _round(density_score),
        }
        rows.append(row)
        if ch == 0:
            notes.append(
                f"hall {m['id']!r} 没有吊灯；若需要室内重点照明，可按进深约每 8–12 格一盏设置 chandeliers。"
            )
        elif spacing is not None and spacing_score is not None and spacing_score < 0.7:
            want = max(1, round(depth / 10))
            notes.append(
                f"hall {m['id']!r} 进深 {depth} 格、{ch} 盏吊灯，平均间距 {spacing:.1f} 格；"
                f"若追求均匀的顶棚节奏，可把 count 调到约 {want}。"
            )
        if len(types) < 4:
            missing = [k for k in ("bookshelves", "tables", "benches_rows", "chandeliers", "planters", "tapestries") if not decor.get(k)]
            notes.append(
                f"hall {m['id']!r} 室内只有 {len(types)} 类陈设；可考虑补充 {', '.join(missing[:3])} 等，让室内也有层次。"
            )
        if density_score is not None and density_score < 0.7 and density is not None and density < 1.5:
            notes.append(
                f"hall {m['id']!r} 陈设密度约 {density:.2f} 件/100 格地面面积，室内可能偏空；"
                "可在墙边增加书架/挂毯/花槽或成排长椅。"
            )
    if not rows:
        notes.append("脚本没有带室内信息的 hall；室内维度不适用。")
    return _dim(_mean(scores), {"halls": rows}, notes)


# ---------------------------------------------------------------------------
# Style descriptors (coarse, rule-based)
# ---------------------------------------------------------------------------


def _style_descriptors(
    report: dict[str, Any],
    modules: list[dict[str, Any]],
    dims: dict[str, dict[str, Any]],
) -> tuple[dict[str, str], list[str]]:
    desc: dict[str, str] = {}

    # Layout symmetry: reflect every module around the vertical x=const axis.
    if modules:
        def sig(m: dict[str, Any]) -> tuple[Any, ...]:
            s = _specs(m) or {}
            orn = m.get("ornaments", {})
            return (
                m["kind"],
                tuple(m["size"]),
                m.get("roof"),
                tuple(sorted(orn.items())),
                json.dumps(s, sort_keys=True, ensure_ascii=False),
            )

        minx = min(int(m["at"][0]) for m in modules)
        max_excl = max(int(m["at"][0]) + int(m["size"][0]) for m in modules)
        by_pos = {(int(m["at"][0]), int(m["at"][2])): sig(m) for m in modules}
        symmetric = True
        for m in modules:
            rx = minx + max_excl - (int(m["at"][0]) + int(m["size"][0]))
            if by_pos.get((rx, int(m["at"][2]))) != sig(m):
                symmetric = False
                break
        desc["symmetry"] = "对称布局" if symmetric else "非对称布局"
    else:
        desc["symmetry"] = "无模块"

    prop = dims["proportion"]["measurements"]["modules"]
    if prop:
        overall_h = max(r["total_height"] for r in prop)
        # Footprint extent from module positions, not site bounds.
        minx = min(int(m["at"][0]) for m in modules)
        maxx = max(int(m["at"][0]) + int(m["size"][0]) for m in modules)
        minz = min(int(m["at"][2]) for m in modules)
        maxz = max(int(m["at"][2]) + int(m["size"][2]) for m in modules)
        ratio = overall_h / max(maxx - minx, maxz - minz)
        if ratio >= 1.25:
            desc["verticality"] = "高耸"
        elif ratio <= 0.85:
            desc["verticality"] = "水平舒展"
        else:
            desc["verticality"] = "均衡"
    else:
        desc["verticality"] = "未知"

    orn = dims["ornamentation"]["measurements"]
    tc = int(orn.get("ornament_type_count", 0))
    if tc >= 6:
        desc["ornamentation"] = "繁复装饰"
    elif tc >= 2:
        desc["ornamentation"] = "适度装饰"
    else:
        desc["ornamentation"] = "素净克制"

    col = dims["color"]["measurements"]
    warm = float(col.get("warm_share") or 0.0)
    cool = float(col.get("cool_share") or 0.0)
    neutral = float(col.get("neutral_share") or 0.0)
    if warm >= 0.45 and warm >= cool * 1.5:
        desc["temperature"] = "暖调"
    elif cool >= 0.45 and cool >= warm * 1.5:
        desc["temperature"] = "冷调"
    elif neutral >= 0.55:
        desc["temperature"] = "中性色"
    else:
        desc["temperature"] = "冷暖平衡"

    classical_motifs = 0
    for m in modules:
        orn_m = m.get("ornaments", {})
        classical_motifs += sum(
            1
            for key in ("window_arches", "door_arch", "rose", "ribs", "quoins", "cornice_height")
            if orn_m.get(key)
        )
        if orn_m.get("buttresses", 0):
            classical_motifs += 1
    if classical_motifs >= 5:
        desc["idiom"] = "古典纪念性"
    elif tc <= 1:
        desc["idiom"] = "极简/功能性"
    else:
        desc["idiom"] = "混合/其他"
    tags = list(desc.values())
    return desc, tags


def style_bucket_key(style_descriptors: dict[str, str]) -> str:
    """Return a stable, machine-readable key for the five descriptive axes.

    The key is only a grouping label.  It does not imply that candidates in
    different buckets may be globally ranked, nor that one bucket is better.
    """
    codes: list[str] = []
    for axis in STYLE_BUCKET_ORDER:
        label = style_descriptors.get(axis, "")
        codes.append(STYLE_BUCKET_LABELS[axis].get(label, "unknown"))
    return "/".join(codes)


# ---------------------------------------------------------------------------
# Public report
# ---------------------------------------------------------------------------


@dataclass
class TasteReport:
    schema: str
    measurement_version: str
    script: str
    calibrated: bool
    ranking_eligible: bool
    total: None
    dims: dict[str, dict[str, Any]]
    style_descriptors: dict[str, str]
    style_tags: list[str]
    style_bucket: str
    features: dict[str, Any]
    notes: list[str]
    caveats: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def sealed_interior_regions(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Return inclusive local-coordinate air volumes that must be sealed.

    Halls publish their finished room box in ``module.interior``.  Towers do
    not, so their hollow shaft is derived from the validated wall thickness:
    the inner box sits one block behind each wall face and runs from the first
    interior layer up to the wall top (the dome/roof shell above is already
    closed).  Old reports without ``specs`` simply seal halls; no dimensions
    are guessed for towers.
    """
    regions: list[dict[str, Any]] = []
    for m in report.get("modules", []):
        kind = m.get("kind")
        interior = m.get("interior")
        if kind == "hall" and isinstance(interior, dict):
            try:
                region = {
                    "module": m.get("id", ""),
                    "x": [int(interior["x"][0]), int(interior["x"][1])],
                    "y": [int(interior["y"][0]), int(interior["y"][1])],
                    "z": [int(interior["z"][0]), int(interior["z"][1])],
                }
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            if all(region[axis][0] <= region[axis][1] for axis in ("x", "y", "z")):
                regions.append(region)
        elif kind == "tower":
            specs = m.get("specs")
            walls = specs.get("walls") if isinstance(specs, dict) else None
            thickness = walls.get("thickness") if isinstance(walls, dict) else None
            if not isinstance(thickness, int) or thickness < 1:
                continue
            try:
                x, y, z = (int(v) for v in m["at"])
                w, wall_h, d = (int(v) for v in m["size"])
            except (KeyError, TypeError, ValueError):
                continue
            region = {
                "module": m.get("id", ""),
                "x": [x + thickness, x + w - 1 - thickness],
                "y": [y + 1, y + wall_h],
                "z": [z + thickness, z + d - 1 - thickness],
            }
            if all(region[axis][0] <= region[axis][1] for axis in ("x", "y", "z")):
                regions.append(region)
    return regions


def score(result: CompileResult, brief: dict[str, Any] | None = None) -> TasteReport:
    """Return diagnostic measurements for one compiled DSL result.

    ``brief`` is accepted for forward compatibility and echoed in the report,
    but v0 does not yet condition its heuristic bands on requested style.
    """
    report = result.report
    modules = report.get("modules", [])
    sealed = sealed_interior_regions(report)
    surface = extract_surface_features(result.blueprint, sealed_regions=sealed)
    dims: dict[str, dict[str, Any]] = {
        "proportion": _measure_proportion(modules),
        "rhythm": _measure_rhythm(modules),
        "scale": _measure_scale(modules),
        "ornamentation": _measure_ornamentation(modules, report, surface),
        "color": _measure_color(report, surface),
        "unity": _measure_unity(report),
        "site": _measure_site(report, modules),
        "interior": _measure_interior(modules),
    }
    style_descriptors, style_tags = _style_descriptors(report, modules, dims)
    notes = [note for dim in DIMENSIONS for note in dims[dim]["notes"]]
    caveats = [
        "v0 未用真实偏好校准：diagnostic_score 只是可复现的启发式测量，不是最终审美分，也不提供 total 排序。",
        "风格尚未条件化：同一比例/疏密在不同目标风格下应有不同解释；当前只给出风格描述符，供后续分桶与校准使用。",
        "色彩与饰面占比基于方块面统计：建筑外表面取封闭房间内腔后从外部可达空气所接触的面，不含真实纹理、光照、着色器或游戏内视角遮挡。",
        "未读取模型偏好或在线服务；相同蓝图、报告与版本产生相同结果。",
    ]
    return TasteReport(
        schema=TASTE_SCHEMA,
        measurement_version=MEASUREMENT_VERSION,
        script=report.get("script", {}).get("name", ""),
        calibrated=False,
        ranking_eligible=False,
        total=None,
        dims=dims,
        style_descriptors=style_descriptors,
        style_tags=style_tags,
        style_bucket=style_bucket_key(style_descriptors),
        features={"brief": brief, "surface": surface, "sealed_interior_regions": sealed},
        notes=notes,
        caveats=caveats,
    )


def _format_human(tr: TasteReport) -> str:
    lines = [
        f"{tr.script}  [{tr.schema} / {tr.measurement_version}]",
        "状态：仅诊断测量，未校准，不提供总分或排序",
        "风格描述：" + " / ".join(tr.style_tags),
        f"风格桶：{tr.style_bucket}（仅分组标签）",
        "",
    ]
    for name in DIMENSIONS:
        d = tr.dims[name]
        s = d["diagnostic_score"]
        label = "—" if s is None else f"{s:.2f}"
        lines.append(f"{name:<13} {label}")
        for note in d["notes"]:
            lines.append(f"  · {note}")
    if not tr.notes:
        lines.append("")
        lines.append("没有需要修改的提示。")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Blueprint DSL 审美诊断 v0（不输出最终总分）")
    parser.add_argument("script", help=".mcdsl 脚本路径")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON 报告")
    parser.add_argument("--out", help="把完整 JSON 报告写入指定文件")
    args = parser.parse_args(argv)
    result = compile_file(args.script)
    tr = score(result)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(tr.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(tr.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(_format_human(tr))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
