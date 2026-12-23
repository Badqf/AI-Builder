r"""Render one blueprint from four real isometric directions and compose a 2x2 board.

The four frames are drawn from rotated voxel grids (not mirrored screenshots),
then placed in the same navy presentation layout as the earlier four-view board.

Example (from the repository root):
    .\tools\.venv\Scripts\python.exe tools\render_view_board.py examples\dsl\twilight_belltower.mcdsl ^
        --out-dir runtime\taste-check --stem twilight_wall_finish
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageDraw

from blueprint_dsl import compile_file
from render_preview import _font, gradient_background, render_preview


ROOT = Path(__file__).resolve().parents[1]
VIEW_ORDER = ("front", "right", "back", "left")
VIEW_LABELS = {
    "front": ("正面", "默认视角（从 +x / +z 方向观察）"),
    "right": ("右侧", "顺时针旋转 90°"),
    "back": ("反面", "旋转 180°（真正绘制背面）"),
    "left": ("左侧", "逆时针旋转 90°"),
}

BOARD_SIZE = (1760, 1560)
GOLD = (246, 213, 137)
PALE = (228, 235, 248)
MUTED = (158, 177, 208)
CARD_FILL = (16, 25, 45)
CARD_OUTLINE = (73, 94, 132)

# Layout measured from the earlier four-view presentation board.
CARD_ORIGINS = ((56, 165), (896, 165), (56, 841), (896, 841))
CARD_WIDTH = 808
CARD_HEIGHT = 650
CARD_RADIUS = 20
FRAME_BOX_WIDTH = 764
FRAME_BOX_HEIGHT = 558
FRAME_BOX_DX = 22
FRAME_BOX_DY = 70


def default_title(report: dict) -> str:
    name = report.get("name") or report.get("script", {}).get("name") or "AI 建筑"
    return f"{name} · 四向等轴预览"


def default_subtitle(report: dict) -> str:
    size = report["blueprint"]["size"]
    dims = "×".join(str(int(v)) for v in size)
    return f"同一份 {dims} 蓝图 · 由真实体素分别旋转渲染，非镜像翻转"


def compose_view_board(
    frames: dict[str, str | Path],
    out_path: str | Path,
    title: str,
    subtitle: str,
) -> Path:
    """Compose four already-rendered RGB previews into one labelled 2x2 board."""
    missing = [view for view in VIEW_ORDER if view not in frames]
    if missing:
        raise ValueError(f"missing view frame(s): {', '.join(missing)}")
    if set(frames) - set(VIEW_ORDER):
        raise ValueError(f"unexpected view key(s): {', '.join(sorted(set(frames) - set(VIEW_ORDER)))}")

    canvas = gradient_background(*BOARD_SIZE).convert("RGB")
    draw = ImageDraw.Draw(canvas)
    draw.text((58, 32), title, font=_font(52, bold=True), fill=GOLD)
    draw.text((62, 105), subtitle, font=_font(24), fill=MUTED)

    for view, (x0, y0) in zip(VIEW_ORDER, CARD_ORIGINS):
        draw.rounded_rectangle(
            [x0, y0, x0 + CARD_WIDTH, y0 + CARD_HEIGHT],
            radius=CARD_RADIUS,
            fill=CARD_FILL,
            outline=CARD_OUTLINE,
            width=2,
        )
        cn, note = VIEW_LABELS[view]
        draw.text((x0 + 28, y0 + 18), f"{cn} · {view}", font=_font(32, bold=True), fill=PALE)
        draw.text((x0 + 780, y0 + 27), note, font=_font(20), fill=MUTED, anchor="ra")

        with Image.open(frames[view]) as source:
            frame = source.convert("RGB")
            scale = min(FRAME_BOX_WIDTH / frame.width, FRAME_BOX_HEIGHT / frame.height, 1.0)
            size = (int(frame.width * scale), int(frame.height * scale))
            if size != frame.size:
                frame = frame.resize(size, Image.Resampling.LANCZOS)
            px = x0 + FRAME_BOX_DX + (FRAME_BOX_WIDTH - frame.width) // 2
            py = y0 + FRAME_BOX_DY + (FRAME_BOX_HEIGHT - frame.height) // 2
            canvas.paste(frame, (px, py))

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)
    return out


def render_view_board(
    script_path: str | Path,
    out_dir: str | Path,
    stem: str,
    title: str | None = None,
    subtitle: str | None = None,
) -> dict[str, Path]:
    """Compile once, render front/right/back/left, and write the board + frames."""
    result = compile_file(str(script_path))
    report = result.report
    bp = result.blueprint
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    frames: dict[str, Path] = {}
    for view in VIEW_ORDER:
        frame_path = target_dir / f"{stem}_{view}.png"
        render_preview(bp, frame_path, view=view)
        frames[view] = frame_path
    board_path = compose_view_board(
        frames,
        target_dir / f"{stem}_views.png",
        title=title or default_title(report),
        subtitle=subtitle or default_subtitle(report),
    )
    return {"board": board_path, **frames}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="一次编译、渲染四向等轴预览并合成 2×2 对照展板")
    parser.add_argument(
        "script",
        nargs="?",
        default=str(ROOT / "examples" / "dsl" / "twilight_belltower.mcdsl"),
        help=".mcdsl 脚本路径（默认手写范例）",
    )
    parser.add_argument("--out-dir", default=str(ROOT / "runtime" / "taste-check"), help="输出目录")
    parser.add_argument("--stem", default="twilight_wall_finish", help="输出文件名前缀")
    parser.add_argument("--title", default=None, help="展板标题（默认脚本名 + 四向等轴预览）")
    parser.add_argument("--subtitle", default=None, help="副标题（默认自动写入蓝图尺寸）")
    args = parser.parse_args(argv)

    outputs = render_view_board(
        args.script,
        args.out_dir,
        args.stem,
        title=args.title,
        subtitle=args.subtitle,
    )
    for key, path in outputs.items():
        print(f"{key}: {path}")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
