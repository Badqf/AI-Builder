"""Controlled sensitivity checks for the diagnostic taste score.

This is NOT a human-preference calibration set.  It mutates the two delivered
example scripts in a few explicit, compile-checked ways and records whether
the intended diagnostic dimension reacts and whether comments/title/blank
lines leave the measurements unchanged.  The report deliberately has no
overall score and is not ranking-eligible.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from blueprint_dsl import compile_script
from taste_score import (
    DIMENSIONS,
    MEASUREMENT_VERSION,
    score,
)


ROOT = Path(__file__).resolve().parent.parent
OAK_PATH = ROOT / "examples" / "dsl" / "oak_chapel.mcdsl"
STAR_PATH = ROOT / "examples" / "dsl" / "starlight_library.mcdsl"
VALIDATION_SCHEMA = "mc-builder.taste-validation/0"


def _replace(source: str, *pairs: tuple[str, str]) -> str:
    for old, new in pairs:
        if old not in source:
            raise ValueError(f"fixture anchor not found: {old!r}")
        source = source.replace(old, new)
    return source


def _oak() -> str:
    return OAK_PATH.read_text(encoding="utf-8")


def _star() -> str:
    return STAR_PATH.read_text(encoding="utf-8")


def _reformatted(source: str, title: str, renamed: str) -> str:
    """Change only the script title, comments and blank lines."""
    return _replace(
        source,
        (f'script "{title}" version 1', f'script "{renamed}" version 1'),
        ("\n\npalette {", "\n\n# 仅用于不变性检查的注释：标题与空白不应改变测量。\n\npalette {"),
        ("\n\nsite ", "\n\n# 第二个无关注释。\n\nsite "),
    )


def _oak_color_pileup() -> str:
    return _replace(
        _oak(),
        ("wall = smooth_sandstone", "wall = lapis_block"),
        ("trim = stone_bricks", "trim = redstone_block"),
        ("roof = planks_dark_oak", "roof = emerald_block"),
        ("glass = glass_blue", "glass = glass_orange"),
        ("rose = glass_red", "rose = glass_lime"),
        ("furniture = planks_dark_oak", "furniture = planks_jungle"),
        ("cloth = wool_red", "cloth = wool_magenta"),
    )


def _star_color_pileup() -> str:
    return _replace(
        _star(),
        ("wall = calcite", "wall = lapis_block"),
        ("trim = deepslate_bricks", "trim = redstone_block"),
        ("roof = oxidized_copper", "roof = emerald_block"),
        ("glass = glass_cyan", "glass = glass_orange"),
        ("rose = glass_red", "rose = glass_lime"),
        ("floor = cherry_planks", "floor = planks_jungle"),
        ("furniture = cherry_planks", "furniture = planks_jungle"),
        ("cloth = wool_red", "cloth = wool_magenta"),
    )


def _oak_plain() -> str:
    return _replace(
        _oak(),
        (" plinth trim plinth_height 3", ""),
        (" cornice trim cornice_height 2", ""),
        (" quoins trim", ""),
        (" trim trim mullions arch", ""),
        (" material trim arch", " material trim"),
        (" material roof height 17 ridge accent axis z eaves 1 rose rose", " material roof height 16 axis z"),
        (" material trim width 1 height 10 cap accent", " material trim width 1 height 10"),
    )


def fixtures() -> dict[str, dict[str, Any]]:
    """Return source fixtures with the base example they were derived from."""
    oak, star = _oak(), _star()
    return {
        "oak_dense_framed_windows": {
            "base": "oak",
            "source": _replace(
                oak,
                ("every 9 width 3 height 6", "every 5 width 3 height 6"),
                ("every 9 offset 10", "every 5 offset 10"),
            ),
        },
        "star_dense_framed_windows": {
            "base": "star",
            "source": _replace(
                star,
                ("every 8 width 3 height 8", "every 5 width 3 height 8"),
                ("every 8 offset 7", "every 5 offset 7"),
                ("every 8 offset 1", "every 5 offset 1"),
            ),
        },
        "oak_color_pileup": {"base": "oak", "source": _oak_color_pileup()},
        "star_color_pileup": {"base": "star", "source": _star_color_pileup()},
        "oak_plain_undecorated": {"base": "oak", "source": _oak_plain()},
        "oak_no_accent_hierarchy": {
            "base": "oak",
            "source": _replace(oak, ("accent = gold_block", "accent = smooth_sandstone")),
        },
    }


def _score_source(source: str) -> dict[str, Any]:
    return score(compile_script(source)).to_dict()


def _dims(data: dict[str, Any]) -> dict[str, Any]:
    return {key: data["dims"][key]["diagnostic_score"] for key in DIMENSIONS}


def _changed_dims(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    return [key for key in DIMENSIONS if before["dims"][key]["diagnostic_score"] != after["dims"][key]["diagnostic_score"]]


def run_validation() -> dict[str, Any]:
    baselines = {
        "oak": _score_source(_oak()),
        "star": _score_source(_star()),
    }
    cases: list[dict[str, Any]] = []

    for base in ("oak", "star"):
        candidate = _score_source(_reformatted(_oak() if base == "oak" else _star(), *(
            ("白橡小礼堂", "测量不变性测试") if base == "oak" else ("星港双塔图书馆", "测量不变性测试")
        )))
        baseline = baselines[base]
        same_dims = candidate["dims"] == baseline["dims"]
        same_style = candidate["style_descriptors"] == baseline["style_descriptors"]
        cases.append(
            {
                "id": f"invariance_{base}_title_comment_blank",
                "kind": "invariance",
                "base": base,
                "expected": "only script title/comments/blank lines change; all dimension results and style descriptors stay identical",
                "passed": same_dims and same_style,
                "observed": {
                    "changed_dimensions": _changed_dims(baseline, candidate),
                    "dims_equal": same_dims,
                    "style_equal": same_style,
                    "title_before": baseline["script"],
                    "title_after": candidate["script"],
                },
            }
        )

    built = fixtures()
    for name, spec in built.items():
        base = baselines[spec["base"]]
        candidate = _score_source(spec["source"])
        case: dict[str, Any] = {
            "id": name,
            "kind": "negative_sensitivity",
            "base": spec["base"],
            "expected": "",
            "passed": False,
            "observed": {
                "dims_before": _dims(base),
                "dims_after": _dims(candidate),
                "changed_dimensions": _changed_dims(base, candidate),
                "style_tags_before": base["style_tags"],
                "style_tags_after": candidate["style_tags"],
            },
        }
        if name.endswith("dense_framed_windows"):
            before = base["dims"]["rhythm"]["diagnostic_score"]
            after = candidate["dims"]["rhythm"]["diagnostic_score"]
            groups = candidate["dims"]["rhythm"]["measurements"]["window_groups"]
            hall = next(g for g in groups if g["kind"] == "hall")
            notes = candidate["dims"]["rhythm"]["notes"]
            case["expected"] = "denser framed windows lower rhythm; hall window assembly fills its pitch; a density note is emitted"
            case["passed"] = (
                before is not None
                and after is not None
                and after < before
                and hall["framed"] is True
                and hall["rhythm_unit_width"] == hall["width"] + 2
                and hall["horizontal_score"] is not None
                and hall["horizontal_score"] < 1.0
                and any("节奏偏密" in note and "含框宽" in note for note in notes)
            )
            case["observed"].update(
                {
                    "rhythm_before": before,
                    "rhythm_after": after,
                    "hall_window_group": hall,
                    "rhythm_notes": notes,
                }
            )
        elif name.endswith("color_pileup"):
            before = base["dims"]["color"]["diagnostic_score"]
            after = candidate["dims"]["color"]["diagnostic_score"]
            cm = candidate["dims"]["color"]["measurements"]
            notes = candidate["dims"]["color"]["notes"]
            case["expected"] = "piling saturated clashing materials on the same footprint lowers colour; saturation restraint reacts and emits a note"
            case["passed"] = (
                before is not None
                and after is not None
                and after < before
                and cm["saturation_restraint_score"] is not None
                and cm["saturation_restraint_score"] < 1.0
                and cm["high_chroma_face_share"] > 0.5
                and any("高饱和材料" in note for note in notes)
            )
            case["observed"].update(
                {
                    "color_before": before,
                    "color_after": after,
                    "mean_saturation": cm["mean_saturation"],
                    "high_chroma_face_share": cm["high_chroma_face_share"],
                    "saturation_restraint_score": cm["saturation_restraint_score"],
                    "color_notes": notes,
                }
            )
        elif name == "oak_plain_undecorated":
            before = base["dims"]["ornamentation"]["diagnostic_score"]
            after = candidate["dims"]["ornamentation"]["diagnostic_score"]
            om = candidate["dims"]["ornamentation"]["measurements"]
            case["expected"] = "removing trim, cornice, arches, rose and accent ornaments lowers ornamentation and changes its style descriptor"
            case["passed"] = (
                before is not None
                and after is not None
                and after < before
                and om["ornament_type_count"] <= 1
                and candidate["style_descriptors"]["ornamentation"] == "素净克制"
            )
            case["observed"].update(
                {
                    "ornamentation_before": before,
                    "ornamentation_after": after,
                    "ornament_types": om["ornament_types"],
                    "ornamentation_style": candidate["style_descriptors"]["ornamentation"],
                }
            )
        elif name == "oak_no_accent_hierarchy":
            before = base["dims"]["color"]["diagnostic_score"]
            after = candidate["dims"]["color"]["diagnostic_score"]
            cm = candidate["dims"]["color"]["measurements"]
            notes = candidate["dims"]["color"]["notes"]
            case["expected"] = "merging the accent into the wall removes visual emphasis and lowers colour through the accent term"
            case["passed"] = (
                before is not None
                and after is not None
                and after < before
                and cm["accent_score"] is not None
                and cm["accent_score"] < 0.7
                and cm["accent_role_face_share"] < 0.015
                and any("强调色" in note for note in notes)
            )
            case["observed"].update(
                {
                    "color_before": before,
                    "color_after": after,
                    "accent_role_face_share": cm["accent_role_face_share"],
                    "accent_score": cm["accent_score"],
                    "color_notes": notes,
                }
            )
        cases.append(case)

    failed = [case["id"] for case in cases if not case["passed"]]
    return {
        "schema": VALIDATION_SCHEMA,
        "measurement_version": MEASUREMENT_VERSION,
        "calibrated": False,
        "ranking_eligible": False,
        "note": "Controlled sensitivity and invariance checks on two delivered examples; not evidence of human preference calibration or aesthetic authority.",
        "baselines": {
            name: {
                "script": data["script"],
                "dims": _dims(data),
                "style_descriptors": data["style_descriptors"],
                "style_tags": data["style_tags"],
                "style_bucket": data["style_bucket"],
            }
            for name, data in baselines.items()
        },
        "cases": cases,
        "summary": {
            "total": len(cases),
            "passed": len(cases) - len(failed),
            "failed": len(failed),
            "failed_ids": failed,
            "all_passed": not failed,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run controlled sensitivity checks for taste_score v0.")
    parser.add_argument("--json", action="store_true", help="Print the validation report as JSON.")
    parser.add_argument("--out", type=Path, help="Also write the JSON validation report to this path.")
    args = parser.parse_args(argv)
    report = run_validation()
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"taste validation {report['measurement_version']} — uncalibrated sensitivity checks only")
        for case in report["cases"]:
            mark = "PASS" if case["passed"] else "FAIL"
            print(f"[{mark}] {case['id']} ({case['base']})")
        summary = report["summary"]
        print(f"{summary['passed']}/{summary['total']} passed")
    return 0 if report["summary"]["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
