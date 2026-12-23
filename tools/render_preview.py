"""Software isometric renderer for Blueprint objects (pure Pillow + numpy).

It is intentionally independent from Minecraft: the same voxel data that is
written into the Anvil region is projected here, so the preview is an honest
representation of the generated structure (not an AI-generated concept image).
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import palette

# Isometric basis (pixels per block before supersampling).
A = 11.2   # x-z horizontal shear
B = 5.6    # ground depth per x+z
C = 11.6   # vertical rise per y

PLANTS = {31, 32, 37, 38, 39, 40, 81, 83, 175}
FENCE_IDS = {85, 113, 188, 189, 190, 191, 192}
NON_OCCLUDING = PLANTS | FENCE_IDS

# Horizontal viewing directions around the model.  The original isometric
# preview looks from (+x, +z); each other view rotates the voxel grid by 90°
# around Y, so rear/side faces are genuinely rendered rather than mirrored
# from the front image.  Order: front → right → back → left (clockwise).
VIEW_ROTATIONS = {"front": 0, "right": 1, "back": 2, "left": 3}


def _shade(rgb: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
    return tuple(max(0, min(255, int(round(c * factor)))) for c in rgb)


class IsoRenderer:
    def __init__(self, bp, supersample: int = 2, padding: int = 56, include_underground: bool = False,
                 view: str = "front"):
        self.bp = bp
        self.S = supersample
        self.padding = padding
        if view not in VIEW_ROTATIONS:
            raise ValueError(f"unknown view {view!r}; expected one of {', '.join(VIEW_ROTATIONS)}")
        self.view = view
        rotation = VIEW_ROTATIONS[view]
        self.blocks = (bp.blocks if rotation == 0
                       else np.ascontiguousarray(np.rot90(bp.blocks, k=rotation, axes=(0, 2))))
        self.nz = np.argwhere(self.blocks != 0)
        if bp.y_min < 0 and not include_underground:
            # Keep the exterior presentation clean: basement rooms are below
            # ground and are not part of the silhouette above the grass.
            local_y = self.nz[:, 1] + bp.y_min
            self.nz = self.nz[local_y >= 0]
        if len(self.nz) == 0:
            raise ValueError("blueprint is empty")
        xs, yi, zs = self.nz[:, 0], self.nz[:, 1], self.nz[:, 2]
        ys = yi + bp.y_min
        corners = np.array([(x, y, z) for x, y, z in self.nz for dx in (0, 1) for dy in (0, 1) for dz in (0, 1)])
        # include small extra headroom for plants
        px, py, pz = corners[:, 0], corners[:, 1], corners[:, 2]
        us = (px - pz) * A
        vs = (px + pz) * B - py * C
        self.min_u, self.max_u = float(us.min()), float(us.max())
        self.min_v, self.max_v = float(vs.min()) - 2.0, float(vs.max())
        self.W = int(math.ceil(self.max_u - self.min_u + 2 * padding))
        self.H = int(math.ceil(self.max_v - self.min_v + 2 * padding))
        self.ox = -self.min_u + padding
        self.oy = -self.min_v + padding
        self.order = np.argsort((xs + ys + zs), kind="stable")
        self.xs, self.ys, self.zs = xs, ys, zs

    def project(self, x: float, y: float, z: float) -> tuple[float, float]:
        return (self.ox + (x - z) * A) * self.S, (self.oy + (x + z) * B - y * C) * self.S

    def _poly(self, draw: ImageDraw.ImageDraw, pts: list[tuple[float, float]], rgb, outline_factor=0.86):
        fill = _shade(rgb, 1.0)
        outline = _shade(rgb, outline_factor)
        draw.polygon(pts, fill=fill + (255,), outline=outline + (255,), width=max(1, self.S // 2))

    def _face_top(self, draw, x, y, z, rgb):
        pts = [self.project(x, y + 1, z), self.project(x + 1, y + 1, z),
               self.project(x + 1, y + 1, z + 1), self.project(x, y + 1, z + 1)]
        self._poly(draw, pts, _shade(rgb, 1.0))

    def _face_px(self, draw, x, y, z, rgb):
        pts = [self.project(x + 1, y, z), self.project(x + 1, y + 1, z),
               self.project(x + 1, y + 1, z + 1), self.project(x + 1, y, z + 1)]
        self._poly(draw, pts, _shade(rgb, 0.78))

    def _face_pz(self, draw, x, y, z, rgb):
        pts = [self.project(x, y, z + 1), self.project(x + 1, y, z + 1),
               self.project(x + 1, y + 1, z + 1), self.project(x, y + 1, z + 1)]
        self._poly(draw, pts, _shade(rgb, 0.60))

    def _cuboid(self, draw, x0, x1, y0, y1, z0, z1, rgb):
        # top, +x, +z faces of an axis-aligned box
        top = [self.project(x0, y1, z0), self.project(x1, y1, z0), self.project(x1, y1, z1), self.project(x0, y1, z1)]
        self._poly(draw, top, rgb)
        fx = [self.project(x1, y0, z0), self.project(x1, y1, z0), self.project(x1, y1, z1), self.project(x1, y0, z1)]
        self._poly(draw, fx, _shade(rgb, 0.78))
        fz = [self.project(x0, y0, z1), self.project(x1, y0, z1), self.project(x1, y1, z1), self.project(x0, y1, z1)]
        self._poly(draw, fz, _shade(rgb, 0.60))

    def render_layer(self) -> Image.Image:
        S = self.S
        layer = Image.new("RGBA", (self.W * S, self.H * S), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        blocks = self.blocks
        sx, sy, sz = blocks.shape
        for idx in self.order:
            x, y, z = int(self.xs[idx]), int(self.ys[idx]), int(self.zs[idx])
            packed = int(blocks[x, y - self.bp.y_min, z])
            bid, meta = packed >> 4, packed & 15
            rgb = palette.rgb(packed)
            if bid in PLANTS:
                # draw a small stem + blossom
                cx, cy = self.project(x + 0.5, y + 0.58, z + 0.5)
                stem_color = (62, 108, 58)
                bx, by = self.project(x + 0.5, y + 0.05, z + 0.5)
                draw.line([(bx, by), (cx, cy)], fill=stem_color + (255,), width=max(1, int(S * 1.6)))
                rad = 3.3 * S
                draw.ellipse([cx - rad, cy - rad * 0.85, cx + rad, cy + rad * 0.85], fill=rgb + (255,), outline=_shade(rgb, 0.75) + (255,))
                if bid == 38 and meta in (0, 1, 4, 6):
                    # little bright heart for the blossoms
                    draw.ellipse([cx - rad * 0.35, cy - rad * 0.35, cx + rad * 0.35, cy + rad * 0.35], fill=(250, 228, 120, 255))
                continue
            if bid in FENCE_IDS:
                col = palette.rgb(palette.state("planks_oak"))
                self._cuboid(draw, x + 0.38, x + 0.62, y, y + 1.0, z + 0.38, z + 0.62, col)
                # small finial cap
                self._cuboid(draw, x + 0.32, x + 0.68, y + 0.86, y + 1.0, z + 0.32, z + 0.68, col)
                continue
            # Standard voxel: draw only exposed faces. Plants and thin fence
            # posts do not hide the solid face behind/under them.
            def blocks_view(nx, ny, nz):
                nyi = ny - self.bp.y_min
                if nx < 0 or nyi < 0 or nz < 0 or nx >= sx or nyi >= sy or nz >= sz:
                    return False
                nb = int(blocks[nx, nyi, nz])
                return nb != 0 and (nb >> 4) not in NON_OCCLUDING

            if not blocks_view(x, y + 1, z):
                self._face_top(draw, x, y, z, rgb)
            if not blocks_view(x + 1, y, z):
                self._face_px(draw, x, y, z, rgb)
            if not blocks_view(x, y, z + 1):
                self._face_pz(draw, x, y, z, rgb)
        return layer.resize((self.W, self.H), Image.Resampling.LANCZOS)


def gradient_background(w: int, h: int, top=(13, 20, 36), bottom=(24, 35, 58), glow=(52, 82, 130)) -> Image.Image:
    """Vertical night gradient with a soft radial glow in the middle."""
    yy = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    top_a = np.array(top, dtype=np.float32)
    bot_a = np.array(bottom, dtype=np.float32)
    grad = top_a[None, None, :] * (1 - yy[:, :, None]) + bot_a[None, None, :] * yy[:, :, None]
    grad = np.repeat(grad, w, axis=1)
    yy2 = np.linspace(-1, 1, h, dtype=np.float32)[:, None]
    xx2 = np.linspace(-1, 1, w, dtype=np.float32)[None, :]
    dist = np.sqrt((xx2 * 1.15) ** 2 + ((yy2 + 0.05) * 1.05) ** 2)
    halo = np.clip(1 - dist / 0.95, 0, 1) ** 2.2
    grad += halo[:, :, None] * np.array(glow, dtype=np.float32)[None, None, :] * 0.55
    # fine stars / dust in the upper sky
    rng = np.random.default_rng(7)
    stars = np.zeros((h, w), dtype=np.float32)
    count = (w * h) // 5200
    ys = rng.integers(0, max(1, int(h * 0.72)), count)
    xs = rng.integers(0, w, count)
    stars[ys, xs] = rng.uniform(0.25, 0.8, count)
    stars_img = Image.fromarray(np.uint8(np.clip(stars * 255, 0, 255)), "L").filter(ImageFilter.GaussianBlur(0.55))
    star_arr = np.asarray(stars_img, dtype=np.float32)[:, :, None] / 255.0
    grad += star_arr * np.array([210, 225, 255], dtype=np.float32)
    return Image.fromarray(np.uint8(np.clip(grad, 0, 255)), "RGB")


def render_transparent(bp, supersample: int = 2, padding: int = 56, include_underground: bool = False,
                       view: str = "front") -> Image.Image:
    return IsoRenderer(bp, supersample, padding, include_underground, view=view).render_layer()


def render_preview(bp, out_path: str | Path, supersample: int = 2, padding: int = 56,
                   include_underground: bool = False, view: str = "front") -> Path:
    layer = render_transparent(bp, supersample, padding, include_underground, view=view)
    bg = gradient_background(layer.width, layer.height)
    bg = bg.convert("RGBA")
    bg.alpha_composite(layer)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    bg.convert("RGB").save(out)
    return out


def _font(size: int, bold: bool = False):
    candidates = [
        "C:/Windows/Fonts/msyhbd.ttc" if bold else "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/segoeui.ttf",
    ]
    for c in candidates:
        try:
            return ImageFont.truetype(c, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _wrap(text: str, font, max_width: int) -> list[str]:
    lines: list[str] = []
    cur = ""
    for ch in text:
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        if font.getlength(cur + ch) > max_width and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def render_showcase(bp, report: dict, out_path: str | Path, width: int = 1440, height: int = 1320,
                    view: str = "front") -> Path:
    """Polished presentation card: real render + title, concept, palette, stats."""
    layer = render_transparent(bp, supersample=2, padding=64, view=view)
    canvas = gradient_background(width, height).convert("RGBA")
    # fit render into the central stage
    stage_top, stage_bottom = 190, height - 170
    max_w, max_h = width - 90, stage_bottom - stage_top
    scale = min(max_w / layer.width, max_h / layer.height, 1.0)
    if scale < 1.0:
        layer = layer.resize((int(layer.width * scale), int(layer.height * scale)), Image.Resampling.LANCZOS)
    px = (width - layer.width) // 2
    py = stage_top + (max_h - layer.height) // 2
    # soft ground shadow glow behind building
    shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.ellipse([width // 2 - 390, py + layer.height - 195, width // 2 + 390, py + layer.height - 45], fill=(0, 0, 0, 105))
    shadow = shadow.filter(ImageFilter.GaussianBlur(38))
    canvas.alpha_composite(shadow)
    canvas.alpha_composite(layer, (px, py))
    d = ImageDraw.Draw(canvas)

    # header
    gold = (246, 213, 137)
    pale = (228, 235, 248)
    muted = (158, 177, 208)
    is_dsl = report.get("schema") == "mc-builder.blueprint-dsl-report/1"
    title = report.get("name") or report.get("script", {}).get("name") or "AI 建筑"
    d.text((64, 42), title, font=_font(58, bold=True), fill=gold)
    style_label = {
        "celestial_temple": "星穹圣殿", "forest_sanctuary": "森语圣所",
        "royal_cathedral": "王庭大教堂", "moonlit_observatory": "月影观星台",
    }.get(report.get("style", ""), report.get("style", ""))
    if is_dsl:
        kicker = "MINECRAFT 1.12.2  ·  Blueprint DSL v1  ·  确定性编译"
    else:
        kicker = f"MINECRAFT 1.12.2  ·  AI 原创设计  ·  {style_label}"
    d.text((68, 120), kicker, font=_font(23), fill=muted)
    # thin divider with gradient-like fade
    for i in range(0, width - 128, 4):
        alpha = max(0.0, 1 - i / (width - 128))
        col = tuple(int(gold[k] * (0.35 + 0.35 * alpha) + muted[k] * (1 - alpha) * 0.35) for k in range(3))
        d.line([(64 + i, 166), (64 + i + 4, 166)], fill=col + (255,), width=2)

    # concept paragraph under title (top-right side of header if space)
    concept = report.get("concept", "")
    if concept:
        f = _font(20)
        panel_w = 610
        lines = _wrap(concept, f, panel_w)
        if len(lines) > 3:
            lines = lines[:3]
            lines[-1] = lines[-1][:-1].rstrip("，。；、 ") + "…"
        yy = 56
        for ln in lines:
            d.text((width - 64 - panel_w, yy), ln, font=f, fill=pale)
            yy += 31

    # footer panel
    footer_y = height - 144
    d.rounded_rectangle([50, footer_y, width - 50, height - 36], radius=22, fill=(10, 16, 30, 200), outline=(73, 94, 132, 150), width=2)
    # stats
    total = report.get("blueprint", {}).get("non_air", report.get("blocks_total", 0)) if is_dsl else report.get("blocks_total", 0)
    raw_materials = report.get("materials", {})
    counts = raw_materials if isinstance(raw_materials, dict) else {item["name"]: item["count"] for item in raw_materials}
    top_mats = [k for k in counts.keys() if k not in ("grass",)][:6]
    f_label = _font(18)
    f_val = _font(32, bold=True)
    x = 86
    if is_dsl:
        size = report.get("blueprint", {}).get("size", ["?", "?", "?"])
        stats = [("非空方块", f"{total:,}"), ("蓝图尺寸", f"{size[0]}×{size[1]}×{size[2]}"), ("生成方式", "确定性编译")]
    else:
        stats = [("方块总数", f"{total:,}"), ("建筑风格", style_label), ("设计者", "本地 Ornith-1.5-9B")]
    for label, val in stats:
        d.text((x, footer_y + 24), label, font=f_label, fill=muted)
        d.text((x, footer_y + 52), val, font=f_val, fill=pale)
        x += 255 if label != "方块总数" else 205
    # palette swatches on the right
    sx = width - 86 - len(top_mats) * 52
    for i, mat in enumerate(top_mats):
        try:
            col = palette.rgb(palette.state(mat))
        except Exception:
            col = (150, 150, 150)
        cx = sx + i * 52
        d.rounded_rectangle([cx, footer_y + 42, cx + 38, footer_y + 80], radius=8, fill=col + (255,), outline=(230, 235, 245, 120), width=1)
    d.text((sx, footer_y + 18), "主要材质", font=_font(17), fill=muted)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out)
    return out


if __name__ == "__main__":
    import argparse, json
    import architect
    ap = argparse.ArgumentParser()
    ap.add_argument("design", nargs="?", help="design JSON path; omit for default test design")
    ap.add_argument("--out", default="builds/preview.png")
    ap.add_argument("--showcase", default=None)
    ap.add_argument("--view", choices=tuple(VIEW_ROTATIONS), default="front",
                    help="等轴视角：front（默认）/ right / back（反面）/ left")
    args = ap.parse_args()
    raw = json.loads(Path(args.design).read_text(encoding="utf-8")) if args.design else {}
    bp, rep = architect.compile_design(raw)
    p = render_preview(bp, args.out, view=args.view)
    print("rendered", p)
    if args.showcase:
        print("showcase", render_showcase(bp, rep, args.showcase, view=args.view))
