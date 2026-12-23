"""Command-line entry point for Blueprint DSL v1.

Examples:
    python tools/dsl_compile.py examples/dsl/starlight_library.mcdsl
    python tools/dsl_compile.py script.mcdsl --preview out.png --report out.json
    python tools/dsl_compile.py script.mcdsl --world runtime/dsl-check/new-save
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

from blueprint_dsl import compile_file
from dsl_core import DSLCompileError


def _safe_world_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(".")
    return cleaned[:64] or "DSL-Building"


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="编译受约束的 MC-Builder 蓝图 DSL v1")
    parser.add_argument("script", help=".mcdsl 脚本路径")
    parser.add_argument("--preview", metavar="PNG", help="生成等距预览图")
    parser.add_argument("--showcase", metavar="PNG", help="生成带材料统计的展板图")
    parser.add_argument("--view", choices=("front", "right", "back", "left"), default="front",
                        help="预览/展板视角：front 默认、right 右侧、back 反面、left 左侧")
    parser.add_argument("--report", metavar="JSON", help="把确定性编译报告写成 JSON")
    parser.add_argument("--world", metavar="DIR", help="把蓝图写入一个全新的 Minecraft 1.12.2 存档目录")
    parser.add_argument("--world-name", help="存档显示名；默认由脚本标题生成")
    parser.add_argument("--overwrite-world", action="store_true", help="允许覆盖 --world 指向的已存在目录（危险，默认拒绝）")
    parser.add_argument("--margin-chunks", type=int, default=1, help="写盘时额外生成的周边区块数，默认 1")
    parser.add_argument("--json", action="store_true", help="把编译报告打印到标准输出")
    args = parser.parse_args(argv)
    try:
        result = compile_file(args.script)
    except DSLCompileError as exc:
        for diag in exc.diagnostics:
            print(diag.format(), file=sys.stderr)
        print(f"编译失败：共 {len(exc.diagnostics)} 个问题。", file=sys.stderr)
        return 2
    report = result.report
    bp = result.blueprint
    if args.report:
        _write_text(Path(args.report), json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    if args.preview:
        from render_preview import render_preview

        out = Path(args.preview)
        out.parent.mkdir(parents=True, exist_ok=True)
        render_preview(bp, str(out), view=args.view)
    if args.showcase:
        from render_preview import render_showcase

        out = Path(args.showcase)
        out.parent.mkdir(parents=True, exist_ok=True)
        render_showcase(bp, report, str(out), view=args.view)
    world_report = None
    if args.world:
        from world_writer import write_world

        world_dir = Path(args.world)
        world_name = args.world_name or _safe_world_name("DSL-" + report["script"]["name"])
        try:
            world_report = write_world(
                bp,
                str(world_dir),
                world_name=world_name,
                overwrite=args.overwrite_world,
                chunk_bounds="auto",
                margin_chunks=args.margin_chunks,
            )
        except Exception as exc:  # noqa: BLE001 - CLI should report a clean failure
            print(f"写盘失败：{exc}", file=sys.stderr)
            return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        size = report["blueprint"]["size"]
        print(f"编译成功：{report['script']['name']}")
        print(f"蓝图尺寸：{size[0]} × {size[1]} × {size[2]}，非空方块 {report['blueprint']['non_air']:,} 个")
        for mod in report["modules"]:
            print(f"  模块 {mod['id']} ({mod['kind']}, {mod['roof']}) at {mod['at']} size {mod['size']}，顶部 y={mod['top_y']}")
            for stair in mod.get("staircases", []):
                print(
                    f"    楼梯 {stair['id']}：at {stair['at']} 朝 {stair['facing']}，"
                    f"rise {stair['rise']}、宽 {stair['width']}、平台 {stair['landing']} 格，"
                    f"共 {stair['block_count']} 方块，上层落脚 {stair['top_feet']}"
                )
        print(f"使用材料 {len(report['materials'])} 种：" + "、".join(f"{m['display']}×{m['count']}" for m in report["materials"][:8]))
        navigation = report["navigation"]
        if navigation["status"] == "passed":
            for opening in navigation["openings"]:
                print(
                    f"  共享墙开口 {opening['id']}：{opening['from']} 与 {opening['to']}，"
                    f"墙层 {opening['wall_range']}，跨距 {opening['span']}，"
                    f"{opening['width']}×{opening['height']}，净空通过"
                )
            entrance = navigation["entrance"]
            for route in navigation["routes"]:
                reached = "、".join(
                    f"{target['id']}（{'上层平台，' if target.get('kind') == 'staircase' else ''}{target['steps']} 步）"
                    for target in route["targets"]
                    if target["reachable"]
                )
                print(f"  可达性 {route['id']}：从 {entrance['module']}.{entrance['side']} 门外出发 → {reached}")
        if args.preview:
            print(f"预览：{args.preview}")
        if args.showcase:
            print(f"展板：{args.showcase}")
        if args.report:
            print(f"报告：{args.report}")
        if world_report:
            print(
                f"测试存档：{world_report['world_dir']}"
                f"（{world_report['written_chunks']} 个区块，{world_report['written_bytes']:,} 字节）"
            )
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
