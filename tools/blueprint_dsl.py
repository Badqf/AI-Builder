"""Deterministic Blueprint DSL v1 compiler.

Public entry points:
    compile_script(source, budgets=None) -> CompileResult
    compile_file(path, budgets=None) -> CompileResult
    validate_script(source, budgets=None) -> list[Diagnostic]

The compiler never runs script text and never touches disk; callers decide
whether to render a preview or write a new save.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
import difflib
import math
from pathlib import Path
from typing import Any, Iterable

from blueprint import Blueprint
import palette
from dsl_core import (
    DSL_VERSION,
    REPORT_SCHEMA,
    CompileResult,
    DSLBudgets,
    DSLCompileError,
    Diagnostic,
    ModuleAST,
    OpeningAST,
    RouteAST,
    ScriptAST,
    Statement,
    Token,
)
from dsl_materials import (
    CATEGORY_LABELS,
    MATERIAL_CATEGORIES,
    ROLE_CATEGORIES,
    material_category,
)
from dsl_navigation import (
    JAVA_1_12_2,
    EntrancePoint,
    ModuleAccess,
    OpeningGeometry,
    StaircaseAccess,
    validate_navigation,
)
from dsl_parser import parse_script


SIDES = ("north", "south", "east", "west")


# ---------------------------------------------------------------------------
# Internal control flow and diagnostics
# ---------------------------------------------------------------------------


class _Abort(Exception):
    """Abort the current command/module after recording a diagnostic."""


@dataclass(frozen=True)
class ResolvedRole:
    role: str
    material: str
    packed: int
    category: str


class _Collector:
    def __init__(self, resolved: dict[str, ResolvedRole]):
        self.resolved = resolved
        self.diags: list[Diagnostic] = []

    def fail(
        self,
        code: str,
        message: str,
        line: int | None = None,
        column: int | None = None,
        hint: str | None = None,
    ) -> None:
        self.diags.append(Diagnostic(code, message, line, column, hint))
        raise _Abort()

    def note(
        self,
        code: str,
        message: str,
        line: int | None = None,
        column: int | None = None,
        hint: str | None = None,
    ) -> None:
        self.diags.append(Diagnostic(code, message, line, column, hint))

    def packed(self, role: str) -> int:
        return self.resolved[role].packed

    def role(self, role: str, expected_category: str, usage: str, line: int) -> str:
        resolved = self.resolved.get(role)
        if resolved is None:
            self.fail(
                "DSL013",
                f"{usage} 引用了未在 palette 定义的角色 {role!r}",
                line,
                hint="在 palette 中增加该角色，或改用已定义的角色",
            )
        if resolved.category != expected_category:
            self.fail(
                "DSL021",
                f"{usage} 需要{CATEGORY_LABELS[expected_category]}角色，但 {role!r} 是{CATEGORY_LABELS[resolved.category]}（{resolved.material}）",
                line,
                hint="为不同用途定义不同的语义角色，不要把玻璃/光源等角色当作结构材料",
            )
        return role


class _Args:
    def __init__(self, cmd: Statement, ctx: _Collector):
        self.tokens: tuple[Token, ...] = cmd.args
        self.pos = 0
        self.line = cmd.line
        self.command = cmd.keyword
        self.ctx = ctx

    def peek(self) -> Token | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _need(self, what: str) -> Token:
        if self.pos >= len(self.tokens):
            self.ctx.fail(
                "DSL001",
                f"{self.command} 缺少 {what}",
                self.line,
                hint=f"检查 {self.command} 的参数顺序和完整性",
            )
        return self.tokens[self.pos]

    def keyword(self, word: str) -> None:
        tok = self._need(f"关键字 {word}")
        if tok.kind != "IDENT" or str(tok.value).lower() != word:
            self.ctx.fail(
                "DSL001",
                f"{self.command} 此处需要关键字 {word}，实际是 {tok.value!r}",
                self.line,
                tok.column,
            )
        self.pos += 1

    def accept(self, word: str) -> bool:
        tok = self.peek()
        if tok is not None and tok.kind == "IDENT" and str(tok.value).lower() == word:
            self.pos += 1
            return True
        return False

    def ident(self, what: str) -> Token:
        tok = self._need(what)
        if tok.kind != "IDENT":
            self.ctx.fail("DSL001", f"{self.command} 此处需要 {what}，实际是 {tok.value!r}", self.line, tok.column)
        self.pos += 1
        return tok

    def integer(self, what: str) -> int:
        tok = self._need(what)
        if tok.kind != "INT":
            self.ctx.fail("DSL001", f"{self.command} 此处需要 {what}（整数），实际是 {tok.value!r}", self.line, tok.column)
        self.pos += 1
        return int(tok.value)

    def role(self, expected_category: str, what: str) -> str:
        tok = self.ident(what)
        return self.ctx.role(str(tok.value), expected_category, f"{self.command} 的 {what}", self.line)

    def end(self) -> None:
        if self.pos < len(self.tokens):
            tok = self.tokens[self.pos]
            self.ctx.fail(
                "DSL001",
                f"{self.command} 末尾有多余内容 {tok.value!r}",
                self.line,
                tok.column,
                hint="对照 DSL v1 规范检查参数顺序或删除多余内容",
            )

    def range(self, value: int, lo: int, hi: int, what: str) -> int:
        if not (lo <= value <= hi):
            self.ctx.fail(
                "DSL012",
                f"{self.command} 的 {what} 必须在 {lo}–{hi}，当前为 {value}",
                self.line,
            )
        return value


# ---------------------------------------------------------------------------
# Validated command specs
# ---------------------------------------------------------------------------


@dataclass
class WallSpec:
    role: str
    thickness: int
    plinth_role: str | None
    plinth_height: int
    line: int
    cornice_role: str | None = None
    cornice_height: int = 0
    quoin_role: str | None = None
    quoin_base_role: str | None = None


@dataclass
class WindowSpec:
    sides: tuple[str, ...]
    spacing: int
    width: int
    height: int
    role: str
    tiers: int
    tier_spacing: int
    line: int
    trim_role: str | None = None
    mullions: bool = False
    arch: bool = False
    hood_role: str | None = None


@dataclass
class DoorSpec:
    side: str
    width: int
    height: int
    role: str
    line: int
    arch: bool = False


@dataclass
class OculusSpec:
    """Round stained-glass window with a projecting stone surround.

    ``size`` is the odd diameter of the glazed disk (3 or 5).  The trim ring
    adds one block on every side, so a size-5 oculus has a 7-block footprint.
    """

    sides: tuple[str, ...]
    spacing: int
    size: int
    at: int
    role: str
    trim_role: str
    line: int
    count: int = 0


@dataclass
class RoofSpec:
    kind: str
    role: str
    height: int | None
    accent_role: str | None
    axis: str | None
    line: int
    eaves: int = 0
    rose_role: str | None = None
    ribs_role: str | None = None
    bargeboard_role: str | None = None
    dormers: int = 0
    dormer_role: str | None = None
    dormer_glass_role: str | None = None
    dormer_crown: bool = False


@dataclass
class ButtressSpec:
    sides: tuple[str, ...]
    spacing: int
    offset: int
    role: str
    width: int
    height: int
    cap_role: str | None
    line: int


@dataclass
class StringcourseSpec:
    role: str
    level: int
    line: int


@dataclass
class PilasterSpec:
    sides: tuple[str, ...]
    spacing: int
    offset: int
    role: str
    width: int
    height: int
    base_role: str | None
    cap_role: str | None
    line: int


@dataclass
class GableReliefSpec:
    bands_role: str
    ring_role: str | None
    arches_role: str | None
    finial_role: str | None
    line: int


@dataclass
class BookshelfSpec:
    side: str
    height: int
    role: str
    line: int


@dataclass
class TableSpec:
    count: int
    role: str
    line: int


@dataclass
class BenchSpec:
    rows: int
    length: int
    role: str
    line: int


@dataclass
class ChandelierSpec:
    count: int
    role: str
    line: int


@dataclass
class PlanterSpec:
    side: str
    count: int
    role: str
    line: int


@dataclass
class TapestrySpec:
    side: str
    count: int
    role: str
    line: int


@dataclass
class StaircaseSpec:
    """A straight flight of vanilla bottom stairs with a solid top landing.

    ``x``/``z`` are world coordinates of the lowest tread.  The flight rises
    along ``facing`` by one block per tread; ``width`` extends to the right
    of that travel direction (positive x for north/south travel, positive z
    for east/west travel).
    """

    id: str
    x: int
    z: int
    facing: str
    rise: int
    role: str
    line: int
    width: int = 1
    landing: int = 3


@dataclass
class HallSpec:
    module: ModuleAST
    walls: WallSpec | None = None
    window_groups: list[WindowSpec] = field(default_factory=list)
    oculi: OculusSpec | None = None
    door: DoorSpec | None = None
    roof: RoofSpec | None = None
    bookshelves: list[BookshelfSpec] = field(default_factory=list)
    tables: TableSpec | None = None
    benches: BenchSpec | None = None
    chandeliers: ChandelierSpec | None = None
    planters: list[PlanterSpec] = field(default_factory=list)
    tapestries: list[TapestrySpec] = field(default_factory=list)
    staircases: list[StaircaseSpec] = field(default_factory=list)
    buttresses: list[ButtressSpec] = field(default_factory=list)
    stringcourses: list[StringcourseSpec] = field(default_factory=list)
    pilasters: list[PilasterSpec] = field(default_factory=list)
    gable_relief: GableReliefSpec | None = None
    top_y: int = 0

    @property
    def windows(self) -> WindowSpec | None:
        """First window group, retained for callers that inspect legacy scripts."""
        return self.window_groups[0] if self.window_groups else None


@dataclass
class TowerSpec:
    module: ModuleAST
    walls: WallSpec | None = None
    window_groups: list[WindowSpec] = field(default_factory=list)
    oculi: OculusSpec | None = None
    door: DoorSpec | None = None
    roof: RoofSpec | None = None
    staircases: list[StaircaseSpec] = field(default_factory=list)
    buttresses: list[ButtressSpec] = field(default_factory=list)
    stringcourses: list[StringcourseSpec] = field(default_factory=list)
    pilasters: list[PilasterSpec] = field(default_factory=list)
    top_y: int = 0

    @property
    def windows(self) -> WindowSpec | None:
        """First window group, retained for callers that inspect legacy scripts."""
        return self.window_groups[0] if self.window_groups else None


# ---------------------------------------------------------------------------
# Palette validation
# ---------------------------------------------------------------------------


def _validate_palette(ast: ScriptAST) -> dict[str, ResolvedRole]:
    diags: list[Diagnostic] = []
    resolved: dict[str, ResolvedRole] = {}
    for role, entry in ast.palette.items():
        if role not in ROLE_CATEGORIES:
            allowed = "、".join(ROLE_CATEGORIES)
            diags.append(
                Diagnostic(
                    "DSL012",
                    f"未知的调色板角色 {role!r}；可用角色：{allowed}",
                    entry.line,
                    hint="角色名是固定积木接口；材料名写在等号右边",
                )
            )
            continue
        material = entry.material
        if material not in palette.BLOCKS:
            close = difflib.get_close_matches(material, list(palette.BLOCKS), n=3, cutoff=0.55)
            hint = f"相近的可用材料：{', '.join(close)}" if close else "材料名区分大小写，只支持 palette 中已有的方块"
            diags.append(Diagnostic("DSL020", f"未知材料 {material!r}（角色 {role}）", entry.line, hint=hint))
            continue
        category = ROLE_CATEGORIES[role]
        actual = material_category(material)
        if material not in MATERIAL_CATEGORIES[category]:
            diags.append(
                Diagnostic(
                    "DSL021",
                    f"角色 {role!r} 需要{CATEGORY_LABELS[category]}，但材料 {material!r} 属于{CATEGORY_LABELS.get(actual or '', '未允许类别')}",
                    entry.line,
                    hint="例如 wall/roof 只能用不透明实心块，glass 用玻璃，lamp 用光源，plant 用植物",
                )
            )
            continue
        resolved[role] = ResolvedRole(role, material, int(palette.state(material)), category)
    if diags:
        raise DSLCompileError(diags)
    return resolved


# ---------------------------------------------------------------------------
# Command parsing and semantic checks
# ---------------------------------------------------------------------------


def _side(tok: Token, ctx: _Collector, line: int) -> str:
    side = str(tok.value).lower()
    if side not in SIDES:
        ctx.fail("DSL012", f"未知朝向 {tok.value!r}；只支持 north、south、east、west", line, tok.column)
    return side


def _parse_walls(cmd: Statement, ctx: _Collector) -> WallSpec:
    a = _Args(cmd, ctx)
    a.keyword("material")
    role = a.role("structural", "material")
    a.keyword("thickness")
    thickness = a.range(a.integer("墙体厚度"), 1, 2, "thickness")
    plinth_role: str | None = None
    plinth_height = 0
    if a.accept("plinth"):
        plinth_role = a.role("structural", "plinth 材料角色")
        a.keyword("plinth_height")
        plinth_height = a.range(a.integer("勒脚高度"), 0, 6, "plinth_height")
    elif a.accept("plinth_height"):
        ctx.fail("DSL001", "plinth_height 需要与 plinth 角色一起使用", cmd.line, hint="写法：plinth trim plinth_height 2")
    cornice_role: str | None = None
    cornice_height = 0
    if a.accept("cornice"):
        cornice_role = a.role("structural", "cornice 材料角色")
        cornice_height = 1
        if a.accept("cornice_height"):
            cornice_height = a.range(a.integer("檐口高度"), 1, 4, "cornice_height")
    elif a.accept("cornice_height"):
        ctx.fail("DSL001", "cornice_height 需要与 cornice 角色一起使用", cmd.line, hint="写法：cornice trim cornice_height 2")
    quoin_role: str | None = None
    quoin_base_role: str | None = None
    if a.accept("quoins"):
        quoin_role = a.role("structural", "quoins 材料角色")
        if a.accept("quoin_base"):
            quoin_base_role = a.role("structural", "quoin_base 材料角色")
    elif a.accept("quoin_base"):
        ctx.fail("DSL001", "quoin_base 需要与 quoins 角色一起使用", cmd.line, hint="写法：quoins trim quoin_base trim")
    a.end()
    return WallSpec(role, thickness, plinth_role, plinth_height, cmd.line, cornice_role, cornice_height, quoin_role, quoin_base_role)


def _parse_windows(cmd: Statement, ctx: _Collector) -> WindowSpec:
    a = _Args(cmd, ctx)
    a.keyword("along")
    sides: list[str] = []
    while True:
        tok = a.peek()
        if tok is None:
            ctx.fail("DSL001", "windows 的 along 后缺少朝向，或缺少关键字 every", cmd.line)
        if tok.kind == "IDENT" and str(tok.value).lower() == "every":
            break
        tok = a.ident("朝向 north/south/east/west")
        side = _side(tok, ctx, cmd.line)
        if side in sides:
            ctx.fail("DSL012", f"windows 的朝向 {side} 重复", cmd.line, tok.column)
        sides.append(side)
    if not sides:
        ctx.fail("DSL012", "windows along 后至少需要一个朝向", cmd.line)
    a.keyword("every")
    spacing = a.range(a.integer("窗间距"), 2, 24, "every")
    a.keyword("width")
    width = a.range(a.integer("窗宽"), 1, 7, "width")
    a.keyword("height")
    height = a.range(a.integer("窗高"), 1, 16, "height")
    a.keyword("material")
    role = a.role("glass", "material")
    tiers = 1
    tier_spacing = 0
    if a.accept("tiers"):
        tiers = a.range(a.integer("窗层数"), 1, 6, "tiers")
        if a.accept("tier_spacing"):
            tier_spacing = a.range(a.integer("窗层间距"), height + 1, 32, "tier_spacing")
        elif tiers > 1:
            tier_spacing = height + 1
    elif a.accept("tier_spacing"):
        ctx.fail("DSL001", "tier_spacing 必须与 tiers 一起使用", cmd.line)
    trim_role: str | None = None
    mullions = False
    arch = False
    if a.accept("trim"):
        trim_role = a.role("structural", "trim 材料角色")
    if a.accept("mullions"):
        if trim_role is None:
            ctx.fail("DSL001", "windows 的 mullions 需要先写 trim 角色", cmd.line, hint="写法：… material glass trim trim mullions")
        if width < 3:
            ctx.fail("DSL012", "窗宽至少为 3 才能加 mullions 窗棂", cmd.line)
        mullions = True
    if a.accept("arch"):
        if width < 3 or width % 2 == 0:
            ctx.fail("DSL012", "windows 的 arch 尖拱需要大于等于 3 的奇数窗宽", cmd.line, hint="例如 width 3 或 width 5")
        rise = (width - 1) // 2
        if height < rise + 2:
            ctx.fail("DSL012", "windows 的 arch 尖拱相对窗高过大", cmd.line, hint="增加 height，或减小 width")
        arch = True
    hood_role: str | None = None
    if a.accept("hood"):
        hood_role = a.role("structural", "hood 材料角色")
        if trim_role is None:
            ctx.fail("DSL001", "windows 的 hood 山花需要先写 trim 角色", cmd.line, hint="写法：… material glass trim trim arch hood accent")
        if width < 3 or width % 2 == 0:
            ctx.fail("DSL012", "windows 的 hood 山花需要大于等于 3 的奇数窗宽", cmd.line, hint="例如 width 3、5 或 7")
    a.end()
    return WindowSpec(tuple(sides), spacing, width, height, role, tiers, tier_spacing, cmd.line, trim_role, mullions, arch, hood_role)


def _add_window_group(spec: HallSpec | TowerSpec, win: WindowSpec, ctx: _Collector) -> None:
    """Register a window command, assigning each facade to at most one group."""
    existing = {side for group in spec.window_groups for side in group.sides}
    shared = [side for side in win.sides if side in existing]
    if shared:
        ctx.fail(
            "DSL012",
            f"{spec.module.kind} {spec.module.id!r} 的 windows 朝向 {'、'.join(shared)} 重复；每个立面只能分配给一组窗",
            win.line,
            hint="可写多条 windows，但它们的 along 朝向必须互不重叠",
        )
    spec.window_groups.append(win)


def _parse_oculi(cmd: Statement, ctx: _Collector) -> OculusSpec:
    """Parse ``oculi along <sides> every <spacing> size <3|5> at <wall-course> material <glass> trim <structural>``."""
    a = _Args(cmd, ctx)
    a.keyword("along")
    sides: list[str] = []
    while True:
        tok = a.peek()
        if tok is None:
            ctx.fail("DSL001", "oculi 的 along 后缺少朝向，或缺少关键字 every", cmd.line)
        if tok.kind == "IDENT" and str(tok.value).lower() == "every":
            break
        tok = a.ident("朝向 north/south/east/west")
        side = _side(tok, ctx, cmd.line)
        if side in sides:
            ctx.fail("DSL012", f"oculi 的朝向 {side} 重复", cmd.line, tok.column)
        sides.append(side)
    if not sides:
        ctx.fail("DSL012", "oculi along 后至少需要一个朝向", cmd.line)
    a.keyword("every")
    spacing = a.range(a.integer("圆窗间距"), 4, 24, "every")
    a.keyword("size")
    size = a.integer("圆窗玻璃直径")
    if size not in (3, 5):
        ctx.fail("DSL012", "oculi 的 size 只能是 3 或 5（玻璃圆盘直径；外框另加 1 格）", cmd.line, hint="小圆窗写 size 3，大圆窗写 size 5")
    a.keyword("at")
    at = a.range(a.integer("圆窗中心墙层"), 1, 32, "at")
    a.keyword("material")
    role = a.role("glass", "oculi material")
    a.keyword("trim")
    trim_role = a.role("structural", "oculi trim")
    a.end()
    outer_diameter = size + 2
    if spacing < outer_diameter + 1:
        ctx.fail(
            "DSL050",
            f"oculi size {size} 的外框直径为 {outer_diameter}，带框圆窗间距至少需要 {outer_diameter + 1}，当前 {spacing}",
            cmd.line,
            hint="增大 every，或改用更小的 size 3",
        )
    return OculusSpec(tuple(sides), spacing, size, at, role, trim_role, cmd.line)


def _parse_door(cmd: Statement, ctx: _Collector) -> DoorSpec:
    a = _Args(cmd, ctx)
    tok = a.ident("门的朝向")
    side = _side(tok, ctx, cmd.line)
    a.keyword("center")
    a.keyword("width")
    width = a.range(a.integer("门宽"), 3, 7, "width")
    a.keyword("height")
    height = a.range(a.integer("门高"), 3, 24, "height")
    a.keyword("material")
    role = a.role("structural", "material")
    arch = False
    if a.accept("arch"):
        if width < 3 or width % 2 == 0:
            ctx.fail("DSL012", "door 的 arch 尖拱需要大于等于 3 的奇数门宽", cmd.line, hint="例如 width 3 或 width 5")
        rise = (width - 1) // 2
        if height < rise + 2:
            ctx.fail("DSL012", "door 的 arch 尖拱相对门高过大", cmd.line, hint="增加 height，或减小 width")
        arch = True
    a.end()
    return DoorSpec(side, width, height, role, cmd.line, arch)


def _parse_roof(cmd: Statement, ctx: _Collector, kind: str) -> RoofSpec:
    a = _Args(cmd, ctx)
    roof_kind = str(a.ident("屋顶类型").value).lower()
    allowed = ("gable", "flat") if kind == "hall" else ("dome", "flat")
    if roof_kind not in allowed:
        ctx.fail("DSL002", f"{kind} 不支持屋顶类型 {roof_kind!r}；可用：{'、'.join(allowed)}", cmd.line)
    a.keyword("material")
    role = a.role("structural", "material")
    height: int | None = None
    accent_role: str | None = None
    axis: str | None = None
    eaves = 0
    rose_role: str | None = None
    ribs_role: str | None = None
    bargeboard_role: str | None = None
    dormers = 0
    dormer_role: str | None = None
    dormer_glass_role: str | None = None
    dormer_crown = False
    if roof_kind == "gable":
        a.keyword("height")
        height = a.range(a.integer("屋顶高度"), 1, 32, "height")
        if a.accept("ridge"):
            accent_role = a.role("structural", "ridge 材料角色")
        if a.accept("axis"):
            axis = str(a.ident("屋脊轴向 x 或 z").value).lower()
            if axis not in ("x", "z"):
                ctx.fail("DSL012", "gable 的 axis 只能是 x 或 z", cmd.line)
        if a.accept("eaves"):
            eaves = a.range(a.integer("屋檐外挑"), 0, 3, "eaves")
        if a.accept("rose"):
            rose_role = a.role("glass", "rose 材料角色")
        # Optional silhouette/details for a gable. They may be written in
        # either order after the classic gable options so existing scripts
        # remain byte-for-byte valid.
        while True:
            if a.accept("bargeboard"):
                bargeboard_role = a.role("structural", "bargeboard 材料角色")
            elif a.accept("dormers"):
                dormers = a.range(a.integer("每坡老虎窗数量"), 1, 3, "dormers")
                a.keyword("material")
                dormer_role = a.role("structural", "dormer 屋顶材料角色")
                a.keyword("glass")
                dormer_glass_role = a.role("glass", "dormer 窗玻璃角色")
                if a.accept("crown"):
                    if dormers != 3:
                        ctx.fail(
                            "DSL012",
                            "dormers 的 crown 主次模式只用于 dormers 3：两小一大，中间的老虎窗放大为视觉焦点",
                            cmd.line,
                            hint="写成 dormers 3 material … glass … crown，或去掉 crown",
                        )
                    dormer_crown = True
            else:
                break
    elif roof_kind == "dome":
        a.keyword("height")
        height = a.range(a.integer("穹顶高度"), 4, 20, "height")
        if a.accept("finial"):
            accent_role = a.role("structural", "finial 材料角色")
        if a.accept("ribs"):
            ribs_role = a.role("structural", "ribs 材料角色")
        if a.accept("eaves"):
            eaves = a.range(a.integer("檐口外挑"), 0, 3, "eaves")
    else:  # flat
        if a.accept("trim"):
            accent_role = a.role("structural", "trim 材料角色")
    a.end()
    return RoofSpec(
        roof_kind,
        role,
        height,
        accent_role,
        axis,
        cmd.line,
        eaves,
        rose_role,
        ribs_role,
        bargeboard_role=bargeboard_role,
        dormers=dormers,
        dormer_role=dormer_role,
        dormer_glass_role=dormer_glass_role,
        dormer_crown=dormer_crown,
    )


def _parse_stringcourse(cmd: Statement, ctx: _Collector) -> StringcourseSpec:
    """Parse ``stringcourse <structural-role> at <wall-course>``."""
    a = _Args(cmd, ctx)
    role = a.role("structural", "腰线材料角色")
    a.keyword("at")
    level = a.range(a.integer("腰线所在墙层"), 1, 32, "at")
    a.end()
    return StringcourseSpec(role, level, cmd.line)


def _parse_buttresses(cmd: Statement, ctx: _Collector) -> ButtressSpec:
    a = _Args(cmd, ctx)
    a.keyword("along")
    sides: list[str] = []
    while True:
        tok = a.peek()
        if tok is None:
            ctx.fail("DSL001", "buttresses 的 along 后缺少朝向，或缺少关键字 every", cmd.line)
        if tok.kind == "IDENT" and str(tok.value).lower() == "every":
            break
        tok = a.ident("朝向 north/south/east/west")
        side = _side(tok, ctx, cmd.line)
        if side in sides:
            ctx.fail("DSL012", f"buttresses 的朝向 {side} 重复", cmd.line, tok.column)
        sides.append(side)
    if not sides:
        ctx.fail("DSL012", "buttresses along 后至少需要一个朝向", cmd.line)
    a.keyword("every")
    spacing = a.range(a.integer("扶壁间距"), 3, 16, "every")
    a.keyword("offset")
    offset = a.range(a.integer("扶壁起始偏移"), 0, 24, "offset")
    a.keyword("material")
    role = a.role("structural", "material")
    a.keyword("width")
    width = a.range(a.integer("扶壁宽度"), 1, 3, "width")
    a.keyword("height")
    height = a.range(a.integer("扶壁高度"), 3, 32, "height")
    cap_role: str | None = None
    if a.accept("cap"):
        cap_role = a.role("structural", "cap 材料角色")
    a.end()
    return ButtressSpec(tuple(sides), spacing, offset, role, width, height, cap_role, cmd.line)


def _parse_pilasters(cmd: Statement, ctx: _Collector) -> PilasterSpec:
    """Parse ``pilasters along <sides> every <spacing> offset <offset> material <role> width <w> height <h> [base <role>] [cap <role>]``."""
    a = _Args(cmd, ctx)
    a.keyword("along")
    sides: list[str] = []
    while True:
        tok = a.peek()
        if tok is None:
            ctx.fail("DSL001", "pilasters 的 along 后缺少朝向，或缺少关键字 every", cmd.line)
        if tok.kind == "IDENT" and str(tok.value).lower() == "every":
            break
        tok = a.ident("朝向 north/south/east/west")
        side = _side(tok, ctx, cmd.line)
        if side in sides:
            ctx.fail("DSL012", f"pilasters 的朝向 {side} 重复", cmd.line, tok.column)
        sides.append(side)
    if not sides:
        ctx.fail("DSL012", "pilasters along 后至少需要一个朝向", cmd.line)
    a.keyword("every")
    spacing = a.range(a.integer("壁柱间距"), 3, 16, "every")
    a.keyword("offset")
    offset = a.range(a.integer("壁柱起始偏移"), 0, 24, "offset")
    a.keyword("material")
    role = a.role("structural", "material")
    a.keyword("width")
    width = a.range(a.integer("壁柱宽度"), 1, 3, "width")
    a.keyword("height")
    height = a.range(a.integer("壁柱高度"), 3, 32, "height")
    base_role: str | None = None
    cap_role: str | None = None
    if a.accept("base"):
        base_role = a.role("structural", "base 材料角色")
    if a.accept("cap"):
        cap_role = a.role("structural", "cap 材料角色")
    a.end()
    return PilasterSpec(tuple(sides), spacing, offset, role, width, height, base_role, cap_role, cmd.line)


def _parse_gable_relief(cmd: Statement, ctx: _Collector) -> GableReliefSpec:
    """Parse ``gable bands <role> [ring <role>] [arches <role>] [finial <role>]``."""
    a = _Args(cmd, ctx)
    a.keyword("bands")
    bands_role = a.role("structural", "bands 材料角色")
    ring_role: str | None = None
    arches_role: str | None = None
    finial_role: str | None = None
    if a.accept("ring"):
        ring_role = a.role("structural", "ring 材料角色")
    if a.accept("arches"):
        arches_role = a.role("structural", "arches 材料角色")
    if a.accept("finial"):
        finial_role = a.role("structural", "finial 材料角色")
    a.end()
    return GableReliefSpec(bands_role, ring_role, arches_role, finial_role, cmd.line)


def _parse_bookshelves(cmd: Statement, ctx: _Collector) -> BookshelfSpec:
    a = _Args(cmd, ctx)
    a.keyword("along")
    side = _side(a.ident("书架朝向"), ctx, cmd.line)
    a.keyword("height")
    height = a.range(a.integer("书架高度"), 1, 32, "height")
    a.keyword("material")
    role = a.role("furniture", "material")
    a.end()
    return BookshelfSpec(side, height, role, cmd.line)


def _parse_tables(cmd: Statement, ctx: _Collector) -> TableSpec:
    a = _Args(cmd, ctx)
    a.keyword("count")
    count = a.range(a.integer("桌子数量"), 1, 12, "count")
    a.keyword("material")
    role = a.role("furniture", "material")
    a.end()
    return TableSpec(count, role, cmd.line)


def _parse_benches(cmd: Statement, ctx: _Collector) -> BenchSpec:
    a = _Args(cmd, ctx)
    a.keyword("rows")
    rows = a.range(a.integer("长椅排数"), 1, 8, "rows")
    a.keyword("length")
    length = a.range(a.integer("长椅长度"), 3, 48, "length")
    a.keyword("material")
    role = a.role("furniture", "material")
    a.end()
    return BenchSpec(rows, length, role, cmd.line)


def _parse_chandeliers(cmd: Statement, ctx: _Collector) -> ChandelierSpec:
    a = _Args(cmd, ctx)
    a.keyword("count")
    count = a.range(a.integer("吊灯数量"), 1, 8, "count")
    a.keyword("material")
    role = a.role("light", "material")
    a.end()
    return ChandelierSpec(count, role, cmd.line)


def _parse_planters(cmd: Statement, ctx: _Collector) -> PlanterSpec:
    a = _Args(cmd, ctx)
    a.keyword("along")
    side = _side(a.ident("花槽朝向"), ctx, cmd.line)
    a.keyword("count")
    count = a.range(a.integer("花槽数量"), 1, 12, "count")
    a.keyword("material")
    role = a.role("plant", "material")
    a.end()
    return PlanterSpec(side, count, role, cmd.line)


def _parse_tapestries(cmd: Statement, ctx: _Collector) -> TapestrySpec:
    a = _Args(cmd, ctx)
    a.keyword("along")
    side = _side(a.ident("挂毯朝向"), ctx, cmd.line)
    a.keyword("count")
    count = a.range(a.integer("挂毯数量"), 1, 10, "count")
    a.keyword("material")
    role = a.role("cloth", "material")
    a.end()
    return TapestrySpec(side, count, role, cmd.line)


def _roof_top(module: ModuleAST, roof: RoofSpec) -> int:
    x, y, z = module.at
    if roof.kind == "flat":
        return y + module.size[1] + 1
    assert roof.height is not None
    return y + module.size[1] + roof.height


def _oculus_outer_diameter(size: int) -> int:
    """Glazed disk diameter plus the one-block trim ring on both sides."""
    return size + 2


def _oculus_side_count(length: int, spacing: int, size: int) -> int:
    """How many complete oculus surrounds fit along one facade."""
    return (length - 4 - _oculus_outer_diameter(size)) // spacing + 1


def _opening_footprints(spec: HallSpec | TowerSpec) -> dict[str, dict[tuple[int, int], str]]:
    """Map every facade cell occupied by an opening or its carved surround.

    Columns are zero-based from the north-west corner of that facade; wall
    layers are one-based above the module floor.  The footprints mirror the
    painting rules in ``_carve_windows``, ``_carve_oculi`` and ``_carve_door``:
    glass, trim, mullions, sills, lintels, hoods, round surrounds and door
    lintels are all included.  They let horizontal belts stop cleanly at
    openings and let vertical relief skip any whole pillar that would touch
    an opening before carving.
    """
    _x, _y, _z = spec.module.at
    w, h, d = spec.module.size
    lengths = {"north": w, "south": w, "east": d, "west": d}
    footprints: dict[str, dict[tuple[int, int], str]] = {side: {} for side in SIDES}

    def mark(side: str, col: int, layer: int, kind: str) -> None:
        if 0 <= col < lengths[side] and 1 <= layer <= h:
            footprints[side].setdefault((col, layer), kind)

    for windows in spec.window_groups:
        group_h = windows.height + (windows.tiers - 1) * windows.tier_spacing
        if group_h <= h:
            base_local = 1 + (h - group_h) // 2
            rise = (windows.width - 1) // 2 if windows.arch else 0
            for side in windows.sides:
                length = lengths[side]
                n = (length - 4 - windows.width) // windows.spacing + 1
                if n < 1:
                    continue
                span = windows.width + (n - 1) * windows.spacing
                offset = (length - span) // 2
                for index in range(n):
                    start = offset + index * windows.spacing
                    for tier in range(windows.tiers):
                        tier_base = base_local + tier * windows.tier_spacing
                        for dy in range(windows.height):
                            layer = tier_base + dy
                            inset = max(0, dy - (windows.height - 1 - rise)) if windows.arch else 0
                            lo, hi = start + inset, start + windows.width - 1 - inset
                            for col in range(lo, hi + 1):
                                mark(side, col, layer, "windows")
                            if windows.trim_role is not None:
                                for col in (lo - 1, hi + 1):
                                    mark(side, col, layer, "windows")
                                if windows.mullions and hi - lo + 1 >= 3:
                                    mark(side, (lo + hi) // 2, layer, "windows")
                        if windows.trim_role is not None:
                            for col in range(start - 1, start + windows.width + 1):
                                mark(side, col, tier_base - 1, "windows")
                            top_lo = start + (rise if windows.arch else 0)
                            top_hi = start + windows.width - 1 - (rise if windows.arch else 0)
                            for col in range(top_lo - 1, top_hi + 2):
                                mark(side, col, tier_base + windows.height, "windows")
                        if windows.hood_role is not None:
                            base_half = windows.width // 2 + 1
                            center = start + windows.width // 2
                            for row in range(3):
                                half = 0 if row == 2 else (base_half * (2 - row) + 1) // 2
                                layer = tier_base + windows.height + row
                                for col in range(center - half, center + half + 1):
                                    mark(side, col, layer, "windows")

    oculi = spec.oculi
    if oculi is not None:
        radius = (oculi.size - 1) // 2
        outer_r = radius + 1
        outer_d = _oculus_outer_diameter(oculi.size)
        for side in oculi.sides:
            length = lengths[side]
            n = _oculus_side_count(length, oculi.spacing, oculi.size)
            if n < 1:
                continue
            total_width = (n - 1) * oculi.spacing + outer_d
            left = (length - total_width) // 2
            for index in range(n):
                center = left + outer_r + index * oculi.spacing
                for dy in range(-outer_r, outer_r + 1):
                    layer = oculi.at + dy
                    for dx in range(-outer_r, outer_r + 1):
                        if dx * dx + dy * dy <= outer_r * outer_r:
                            mark(side, center + dx, layer, "oculi")

    door = spec.door
    if door is not None and door.width <= lengths[door.side] - 6:
        side = door.side
        start = (lengths[side] - door.width) // 2
        if door.arch:
            rise = (door.width - 1) // 2
            for dy in range(door.height):
                layer = 1 + dy
                inset = max(0, dy - (door.height - 1 - rise))
                lo, hi = start + inset, start + door.width - 1 - inset
                for col in range(lo, hi + 1):
                    mark(side, col, layer, "door")
                for col in (lo - 1, hi + 1):
                    mark(side, col, layer, "door")
            top_lo = start + rise
            top_hi = start + door.width - 1 - rise
            for col in range(top_lo - 1, top_hi + 2):
                mark(side, col, door.height + 1, "door")
        else:
            for layer in range(1, door.height + 1):
                for col in range(start, start + door.width):
                    mark(side, col, layer, "door")
                for col in (start - 1, start + door.width):
                    mark(side, col, layer, "door")
            for col in range(start - 1, start + door.width + 1):
                mark(side, col, door.height + 1, "door")
    return footprints


def _pillar_layout(
    module: ModuleAST,
    openings: dict[str, dict[tuple[int, int], str]],
    *,
    sides: tuple[str, ...],
    offset: int,
    spacing: int,
    width: int,
    height: int,
) -> tuple[list[tuple[str, int]], int]:
    """Resolve whole pilasters/buttresses, keeping one solid cell of clearance.

    Pillars are atomic pieces of relief.  A candidate whose footprint touches or
    sits immediately beside a window, oculus or door (including their sills,
    frames, hoods and surrounds) is omitted in full.  Expanding each opening
    footprint by one cell in every direction leaves at least one full cell of
    wall between the pillar and the opening, so same-material trim cannot merge
    into a window frame or leave a thin stub beside it.
    Returns ``(placed_positions, skipped_count)``.
    """
    w, h, d = module.size
    lengths = {"north": w, "south": w, "east": d, "west": d}
    placed: list[tuple[str, int]] = []
    skipped = 0
    for side in sides:
        length = lengths[side]
        clearance = 1
        blocked_cells: set[tuple[int, int]] = set()
        for col, yy in openings[side]:
            for dc in range(-clearance, clearance + 1):
                for dy in range(-clearance, clearance + 1):
                    blocked_cells.add((col + dc, yy + dy))
        pos = offset
        while pos + width <= length:
            blocked = any(
                (col, yy) in blocked_cells
                for yy in range(1, min(height, h) + 1)
                for col in range(pos, pos + width)
            )
            if blocked:
                skipped += 1
            else:
                placed.append((side, pos))
            pos += spacing
    return placed, skipped


def _pillar_suggestions(
    module: ModuleAST,
    openings: dict[str, dict[tuple[int, int], str]],
    *,
    sides: tuple[str, ...],
    offset: int,
    spacing: int,
    width: int,
    height: int,
    limit: int = 2,
) -> list[dict[str, int]]:
    """Find nearby pillar parameters that keep every candidate clear of openings.

    Suggestions keep the pillar width, height and sides, changing only ``every``
    and ``offset`` within the DSL ranges.  They are ordered by smallest change
    to the author's spacing first and offset second, so a model can repair the
    declaration without redesigning the facade or relying on skipped pillars.
    """
    lengths = {"north": module.size[0], "south": module.size[0], "east": module.size[2], "west": module.size[2]}
    longest = max(lengths[side] for side in sides)
    max_offset = min(24, longest - width)
    if max_offset < 0:
        return []
    candidates: list[tuple[tuple[int, int, int, int], dict[str, int]]] = []
    for every in sorted(range(3, 17), key=lambda value: (abs(value - spacing), value)):
        for start in range(max_offset + 1):
            placed, skipped = _pillar_layout(
                module,
                openings,
                sides=sides,
                offset=start,
                spacing=every,
                width=width,
                height=height,
            )
            if skipped or not placed:
                continue
            rank = (abs(every - spacing), abs(start - offset), -len(placed), start)
            candidates.append((rank, {"spacing": every, "offset": start, "placed": len(placed)}))
    candidates.sort(key=lambda item: item[0])
    return [item[1] for item in candidates[:limit]]


def _pillar_layout_report(
    module: ModuleAST,
    openings: dict[str, dict[tuple[int, int], str]],
    specs: list[Any],
) -> list[dict[str, Any]]:
    """Describe each pillar declaration and any nearby safe replacements."""
    layouts: list[dict[str, Any]] = []
    for spec in specs:
        placed, skipped = _pillar_layout(
            module,
            openings,
            sides=spec.sides,
            offset=spec.offset,
            spacing=spec.spacing,
            width=spec.width,
            height=spec.height,
        )
        suggestions = (
            _pillar_suggestions(
                module,
                openings,
                sides=spec.sides,
                offset=spec.offset,
                spacing=spec.spacing,
                width=spec.width,
                height=spec.height,
            )
            if skipped
            else []
        )
        layouts.append(
            {
                "sides": list(spec.sides),
                "spacing": spec.spacing,
                "offset": spec.offset,
                "width": spec.width,
                "height": spec.height,
                "placed": len(placed),
                "skipped": skipped,
                "suggestions": suggestions,
            }
        )
    return layouts


def _validate_oculi(spec: HallSpec | TowerSpec, ctx: _Collector) -> None:
    oc = spec.oculi
    if oc is None:
        return
    module = spec.module
    _x, _y, _z = module.at
    w, h, d = module.size
    outer_r = _oculus_outer_diameter(oc.size) // 2
    if spec.walls is not None:
        cornice_h = spec.walls.cornice_height if spec.walls.cornice_role is not None else 0
        lo_at = spec.walls.plinth_height + 1 + outer_r
        hi_at = h - cornice_h - outer_r
        if oc.at < lo_at or oc.at > hi_at:
            ctx.fail(
                "DSL050",
                f"{module.kind} {module.id!r} 的圆窗（含外框）占据墙层 {oc.at - outer_r}..{oc.at + outer_r}，"
                f"需完全位于基座以上、檐口以下；当前墙高 {h}、基座 {spec.walls.plinth_height}、檐口 {cornice_h} 时 at 应在 {lo_at}..{hi_at}",
                oc.line,
                hint="调整 oculi 的 at，增加墙高，或改用更小的 size 3 / 去掉檐口",
            )
    for sc in getattr(spec, "stringcourses", []):
        if oc.at - outer_r <= sc.level <= oc.at + outer_r:
            ctx.fail(
                "DSL012",
                f"{module.kind} {module.id!r} 的圆窗占据墙层 {oc.at - outer_r}..{oc.at + outer_r}，与腰线层 {sc.level} 重叠；请调整 oculi 的 at 或 stringcourse 的 at",
                sc.line,
                hint="把腰线放在圆窗下方或上方，避开圆窗石环所在墙层",
            )
    window_sides = {side for win in spec.window_groups for side in win.sides}
    if window_sides:
        shared = [side for side in oc.sides if side in window_sides]
        if shared:
            ctx.fail(
                "DSL012",
                f"{module.kind} {module.id!r} 的圆窗与 windows 不能写在同一朝向（{'、'.join(shared)}）；同一立面只选一种窗型",
                oc.line,
                hint="让不同朝向承担不同窗型：例如大尖拱窗放 east/west，圆窗放 north，南立面留给玫瑰窗与入口",
            )
    if spec.door is not None and spec.door.side in oc.sides and oc.at - outer_r <= spec.door.height + 1:
        ctx.fail(
            "DSL012",
            f"{module.kind} {module.id!r} 的圆窗下缘在墙层 {oc.at - outer_r}，与 {spec.door.side} 侧门扇/门楣（到第 {spec.door.height + 1} 层）重叠",
            oc.line,
            hint="提高 oculi 的 at，或把圆窗放到没有门的朝向",
        )
    total = 0
    for side in oc.sides:
        length = w if side in ("north", "south") else d
        n = _oculus_side_count(length, oc.spacing, oc.size)
        if n < 1:
            ctx.fail(
                "DSL050",
                f"{module.kind} {module.id!r} 的 {side} 墙长 {length}，放不下带外框直径 {_oculus_outer_diameter(oc.size)}、间距 {oc.spacing} 的 oculi",
                oc.line,
                hint="减小 size 或间距，换更长的墙，或去掉该朝向",
            )
        total += n
    oc.count = total


def _validate_wall_relief(spec: HallSpec | TowerSpec, ctx: _Collector) -> None:
    """Check repeatable stringcourses and wall pilasters against the wall bands."""
    walls = spec.walls
    if walls is None:
        return
    module = spec.module
    _x, _y, _z = module.at
    _w, h, _d = module.size
    cornice_h = walls.cornice_height if walls.cornice_role is not None else 0
    seen_levels: set[int] = set()
    for sc in getattr(spec, "stringcourses", []):
        if sc.level > h:
            ctx.note("DSL050", f"{module.kind} {module.id!r} 的腰线层 {sc.level} 超过墙高 {h}", sc.line)
        elif sc.level <= walls.plinth_height:
            ctx.note(
                "DSL012",
                f"{module.kind} {module.id!r} 的腰线层 {sc.level} 落在基座（1..{walls.plinth_height} 层）内；请选基座以上、檐口以下的墙层",
                sc.line,
            )
        elif cornice_h > 0 and sc.level > h - cornice_h:
            ctx.note(
                "DSL012",
                f"{module.kind} {module.id!r} 的腰线层 {sc.level} 落在檐口（{h - cornice_h + 1}..{h} 层）内；请选 {walls.plinth_height + 1}..{h - cornice_h} 之间的墙层",
                sc.line,
            )
        if sc.level in seen_levels:
            ctx.note(
                "DSL012",
                f"{module.kind} {module.id!r} 的腰线层 {sc.level} 重复声明；同一墙层只能有一条腰线",
                sc.line,
                hint="让每条 stringcourse 使用不同 at 墙层；可用多层腰线形成竖向节奏",
            )
        seen_levels.add(sc.level)
    for ps in getattr(spec, "pilasters", []):
        if ps.height > h:
            ctx.note("DSL050", f"{module.kind} {module.id!r} 的壁柱高度 {ps.height} 超过墙高 {h}", ps.line)


def _parse_staircase(cmd: Statement, ctx: _Collector) -> StaircaseSpec:
    usage = (
        "staircase <名称> at <x> <z> facing <north|south|east|west> rise <级数> "
        "material <楼梯角色> [width <1..3>] [landing <1..8>]"
    )
    a = _Args(cmd, ctx)
    stair_id = str(a.ident("楼梯名称").value)
    if len(stair_id) > 32:
        ctx.fail("DSL012", "楼梯名称最长 32 个字符", cmd.line, hint=usage)
    a.keyword("at")
    stair_x = a.integer("最低一级踏步的 x 坐标")
    stair_z = a.integer("最低一级踏步的 z 坐标")
    a.keyword("facing")
    facing = _side(a.ident("上楼朝向"), ctx, cmd.line)
    a.keyword("rise")
    rise = a.range(a.integer("上升高度"), 1, 16, "rise")
    a.keyword("material")
    role = a.role("stair", "material")
    width = 1
    landing = 3
    if a.accept("width"):
        width = a.range(a.integer("楼梯宽度"), 1, 3, "width")
    if a.accept("landing"):
        landing = a.range(a.integer("上层平台长度"), 1, 8, "landing")
    a.end()
    return StaircaseSpec(stair_id, stair_x, stair_z, facing, rise, role, cmd.line, width, landing)


def _parse_hall(module: ModuleAST, ctx: _Collector, budgets: DSLBudgets) -> HallSpec:
    spec = HallSpec(module)
    seen: set[str] = set()

    def once(kw: str) -> None:
        if kw in seen:
            ctx.fail("DSL011", f"{module.id!r} 中 {kw} 已经声明过，不能重复", module.line)
        seen.add(kw)

    for cmd in module.commands:
        kw = cmd.keyword
        try:
            if kw == "walls":
                once(kw)
                spec.walls = _parse_walls(cmd, ctx)
            elif kw == "windows":
                _add_window_group(spec, _parse_windows(cmd, ctx), ctx)
            elif kw == "oculi":
                once(kw)
                spec.oculi = _parse_oculi(cmd, ctx)
            elif kw == "door":
                once(kw)
                spec.door = _parse_door(cmd, ctx)
            elif kw == "roof":
                once(kw)
                spec.roof = _parse_roof(cmd, ctx, "hall")
            elif kw == "bookshelves":
                spec.bookshelves.append(_parse_bookshelves(cmd, ctx))
            elif kw == "tables":
                once(kw)
                spec.tables = _parse_tables(cmd, ctx)
            elif kw == "benches":
                once(kw)
                spec.benches = _parse_benches(cmd, ctx)
            elif kw == "chandeliers":
                once(kw)
                spec.chandeliers = _parse_chandeliers(cmd, ctx)
            elif kw == "planters":
                spec.planters.append(_parse_planters(cmd, ctx))
            elif kw == "tapestries":
                spec.tapestries.append(_parse_tapestries(cmd, ctx))
            elif kw == "staircase":
                spec.staircases.append(_parse_staircase(cmd, ctx))
            elif kw == "buttresses":
                spec.buttresses.append(_parse_buttresses(cmd, ctx))
            elif kw == "stringcourse":
                spec.stringcourses.append(_parse_stringcourse(cmd, ctx))
            elif kw == "pilasters":
                spec.pilasters.append(_parse_pilasters(cmd, ctx))
            elif kw == "gable":
                once(kw)
                spec.gable_relief = _parse_gable_relief(cmd, ctx)
            else:
                ctx.fail("DSL002", f"hall 内未知命令 {kw!r}", cmd.line, hint="可用：walls/windows/oculi/door/roof/buttresses/stringcourse/pilasters/gable/bookshelves/tables/benches/chandeliers/planters/tapestries/staircase")
        except _Abort:
            continue
    if spec.walls is None:
        ctx.note("DSL010", f"hall {module.id!r} 缺少必需的 walls 命令", module.line)
    if spec.roof is None:
        ctx.note("DSL010", f"hall {module.id!r} 缺少必需的 roof 命令", module.line)
    if "floor" not in ctx.resolved:
        ctx.note("DSL013", f"hall {module.id!r} 需要 palette 中定义 floor 角色作为室内地面", module.line)
    w, h, d = module.size
    x, y, z = module.at
    if w > budgets.max_hall_width:
        ctx.note("DSL060", f"hall {module.id!r} 宽 {w} 超过当前档位上限 {budgets.max_hall_width}", module.line)
    if d > budgets.max_hall_depth:
        ctx.note("DSL060", f"hall {module.id!r} 深 {d} 超过当前档位上限 {budgets.max_hall_depth}", module.line)
    if h > budgets.max_wall_height:
        ctx.note("DSL060", f"hall {module.id!r} 墙高 {h} 超过当前档位上限 {budgets.max_wall_height}", module.line)
    if spec.walls is not None and spec.walls.plinth_height > max(0, h - 2):
        ctx.note("DSL012", f"hall {module.id!r} 的 plinth_height {spec.walls.plinth_height} 过高；墙高 {h} 时最多 {max(0, h - 2)}", spec.walls.line)
    if spec.walls is not None and spec.walls.cornice_role is not None and spec.walls.plinth_height + spec.walls.cornice_height > h - 1:
        ctx.note("DSL012", f"hall {module.id!r} 的基座高 {spec.walls.plinth_height} + 檐口高 {spec.walls.cornice_height} 占满墙高 {h}，中间需至少留 1 层墙身", spec.walls.line)
    _validate_wall_relief(spec, ctx)
    for bs in spec.buttresses:
        if bs.height > h:
            ctx.note("DSL050", f"hall {module.id!r} 的扶壁高度 {bs.height} 超过墙高 {h}", bs.line)
    if spec.walls is not None:
        for bs in spec.bookshelves:
            if bs.height > h - 1:
                ctx.note("DSL012", f"hall {module.id!r} 的书架高度 {bs.height} 超过墙高 {h} 允许的 {h - 1}", bs.line)
    if spec.door is not None and spec.door.height > h - 1:
        ctx.note("DSL050", f"hall {module.id!r} 的门高 {spec.door.height} 放不进墙高 {h}（最多 {h - 1}）", spec.door.line)
    if spec.roof is not None:
        if spec.roof.kind == "gable" and spec.roof.height is not None:
            axis = spec.roof.axis or ("z" if d >= w else "x")
            span = w if axis == "z" else d
            max_h = (span + 1) // 2 + spec.roof.eaves
            if spec.roof.height > max_h:
                ctx.note("DSL050", f"hall {module.id!r} 的人字顶高度 {spec.roof.height} 超过跨度 {span} 允许的 {max_h}", spec.roof.line)
            if spec.roof.dormers:
                try:
                    _gable_dormer_layout(module, spec.roof)
                except ValueError as exc:
                    ctx.note(
                        "DSL050",
                        f"hall {module.id!r} 的 dormers 放不下：{exc}",
                        spec.roof.line,
                        hint="减少每坡老虎窗数量、增大沿屋脊边长，或把 axis 转到更长的方向",
                    )
        if spec.gable_relief is not None:
            if spec.roof.kind != "gable":
                ctx.note("DSL050", f"hall {module.id!r} 的 gable 浮雕只能用于 roof gable", spec.gable_relief.line)
            elif spec.roof.rose_role is None:
                ctx.note("DSL050", f"hall {module.id!r} 的 gable 浮雕以玫瑰窗为构图中心，需要 roof gable ... rose <角色>", spec.gable_relief.line, hint="在 roof gable 上补 rose，或去掉 gable 命令")
            elif spec.roof.height is not None:
                axis = spec.roof.axis or ("z" if d >= w else "x")
                span = w if axis == "z" else d
                start = x if axis == "z" else z
                try:
                    _gable_relief_layout(start, span, spec.roof.height, spec.roof.eaves, spec.gable_relief)
                except ValueError as exc:
                    ctx.note(
                        "DSL050",
                        f"hall {module.id!r} 的 gable 浮雕放不下：{exc}",
                        spec.gable_relief.line,
                        hint="增大主厅宽度或 roof height，或去掉 gable 中对应的 ring/arches/finial 选项",
                    )
        spec.top_y = _roof_top(module, spec.roof)
    if spec.top_y > budgets.world_max_y:
        ctx.note("DSL060", f"hall {module.id!r} 顶部 y={spec.top_y} 超过世界高度 {budgets.world_max_y}", module.line)
    _validate_oculi(spec, ctx)
    return spec


def _parse_tower(module: ModuleAST, ctx: _Collector, budgets: DSLBudgets) -> TowerSpec:
    spec = TowerSpec(module)
    seen: set[str] = set()
    for cmd in module.commands:
        kw = cmd.keyword
        try:
            if kw in ("walls", "windows", "oculi", "door", "roof", "buttresses", "stringcourse", "pilasters", "staircase"):
                if kw in ("windows", "buttresses", "stringcourse", "pilasters", "staircase"):
                    pass
                elif kw in seen:
                    ctx.fail("DSL011", f"{module.id!r} 中 {kw} 已经声明过，不能重复", cmd.line)
                seen.add(kw)
                if kw == "walls":
                    spec.walls = _parse_walls(cmd, ctx)
                elif kw == "windows":
                    _add_window_group(spec, _parse_windows(cmd, ctx), ctx)
                elif kw == "oculi":
                    spec.oculi = _parse_oculi(cmd, ctx)
                elif kw == "door":
                    spec.door = _parse_door(cmd, ctx)
                elif kw == "roof":
                    spec.roof = _parse_roof(cmd, ctx, "tower")
                elif kw == "buttresses":
                    spec.buttresses.append(_parse_buttresses(cmd, ctx))
                elif kw == "stringcourse":
                    spec.stringcourses.append(_parse_stringcourse(cmd, ctx))
                elif kw == "staircase":
                    spec.staircases.append(_parse_staircase(cmd, ctx))
                else:
                    spec.pilasters.append(_parse_pilasters(cmd, ctx))
            else:
                ctx.fail("DSL002", f"tower 内不支持命令 {kw!r}；塔楼只支持 walls/windows/oculi/door/roof/buttresses/stringcourse/pilasters/staircase", cmd.line, hint="其它室内陈设命令目前只属于 hall")
        except _Abort:
            continue
    if spec.walls is None:
        ctx.note("DSL010", f"tower {module.id!r} 缺少必需的 walls 命令", module.line)
    if spec.roof is None:
        ctx.note("DSL010", f"tower {module.id!r} 缺少必需的 roof 命令", module.line)
    w, h, d = module.size
    if w != d:
        ctx.note("DSL012", f"tower {module.id!r} 目前只支持正方形塔身，但宽 {w}、深 {d}", module.line)
    if w > budgets.max_tower_width or d > budgets.max_tower_width:
        ctx.note("DSL060", f"tower {module.id!r} 宽/深超过当前档位上限 {budgets.max_tower_width}", module.line)
    if h > budgets.max_tower_height:
        ctx.note("DSL060", f"tower {module.id!r} 墙高 {h} 超过当前档位上限 {budgets.max_tower_height}", module.line)
    if spec.walls is not None and spec.walls.plinth_height > max(0, h - 2):
        ctx.note("DSL012", f"tower {module.id!r} 的 plinth_height {spec.walls.plinth_height} 过高；墙高 {h} 时最多 {max(0, h - 2)}", spec.walls.line)
    if spec.walls is not None and spec.walls.cornice_role is not None and spec.walls.plinth_height + spec.walls.cornice_height > h - 1:
        ctx.note("DSL012", f"tower {module.id!r} 的基座高 {spec.walls.plinth_height} + 檐口高 {spec.walls.cornice_height} 占满墙高 {h}，中间需至少留 1 层墙身", spec.walls.line)
    _validate_wall_relief(spec, ctx)
    for bs in spec.buttresses:
        if bs.height > h:
            ctx.note("DSL050", f"tower {module.id!r} 的扶壁高度 {bs.height} 超过墙高 {h}", bs.line)
    if spec.door is not None and spec.door.height > h - 1:
        ctx.note("DSL050", f"tower {module.id!r} 的门高 {spec.door.height} 放不进墙高 {h}（最多 {h - 1}）", spec.door.line)
    if spec.roof is not None:
        spec.top_y = _roof_top(module, spec.roof)
    if spec.top_y > budgets.world_max_y:
        ctx.note("DSL060", f"tower {module.id!r} 顶部 y={spec.top_y} 超过世界高度 {budgets.world_max_y}", module.line)
    _validate_oculi(spec, ctx)
    return spec


def _expanded_path(p: Any) -> tuple[int, int, int, int]:
    half = p.width // 2
    if p.x0 == p.x1:
        return (p.x0 - half, min(p.z0, p.z1), p.x0 + half, max(p.z0, p.z1))
    return (min(p.x0, p.x1), p.z0 - half, max(p.x0, p.x1), p.z0 + half)


def _ornament_margins(spec: HallSpec | TowerSpec) -> dict[str, int]:
    """How many cells each facade projects beyond the module footprint."""
    margins = {"west": 0, "east": 0, "north": 0, "south": 0}
    walls = spec.walls
    if walls is not None and walls.cornice_role is not None:
        for side in margins:
            margins[side] = max(margins[side], 1)
    if walls is not None and walls.quoin_base_role is not None:
        # Grounded quoin feet project one block outward on both adjoining faces.
        for side in margins:
            margins[side] = max(margins[side], 1)
    if getattr(spec, "stringcourses", []):
        for side in margins:
            margins[side] = max(margins[side], 1)
    openings = _opening_footprints(spec)
    for bs in spec.buttresses:
        placed, _skipped = _pillar_layout(
            spec.module,
            openings,
            sides=bs.sides,
            offset=bs.offset,
            spacing=bs.spacing,
            width=bs.width,
            height=bs.height,
        )
        for side, _pos in placed:
            margins[side] = max(margins[side], 1)
    for ps in getattr(spec, "pilasters", []):
        placed, _skipped = _pillar_layout(
            spec.module,
            openings,
            sides=ps.sides,
            offset=ps.offset,
            spacing=ps.spacing,
            width=ps.width,
            height=ps.height,
        )
        for side, _pos in placed:
            margins[side] = max(margins[side], 1)
    for win in spec.window_groups:
        if win.trim_role is not None:
            for side in win.sides:
                margins[side] = max(margins[side], 1)
    if spec.oculi is not None:
        # The stone surround projects one voxel beyond the wall face.
        for side in spec.oculi.sides:
            margins[side] = max(margins[side], 1)
    if spec.door is not None and spec.door.arch:
        margins[spec.door.side] = max(margins[spec.door.side], 1)
    roof = spec.roof
    if getattr(spec, "gable_relief", None) is not None and roof is not None and roof.kind == "gable":
        w, _h, d = spec.module.size
        axis = roof.axis or ("z" if d >= w else "x")
        sides = ("north", "south") if axis == "z" else ("west", "east")
        for side in sides:
            margins[side] = max(margins[side], 1)
    if roof is not None and roof.eaves > 0:
        w, _h, d = spec.module.size
        if roof.kind == "gable":
            axis = roof.axis or ("z" if d >= w else "x")
            sides = ("west", "east") if axis == "z" else ("north", "south")
            for side in sides:
                margins[side] = max(margins[side], roof.eaves)
        elif roof.kind == "dome":
            for side in margins:
                margins[side] = max(margins[side], roof.eaves)
    return margins


def _check_ornament_margins(spec: HallSpec | TowerSpec, site: Any, ctx: _Collector) -> None:
    x, _y, z = spec.module.at
    w, _h, d = spec.module.size
    margins = _ornament_margins(spec)
    ok = (
        x - margins["west"] >= 0
        and x + w - 1 + margins["east"] < site.width
        and z - margins["north"] >= 0
        and z + d - 1 + margins["south"] < site.depth
    )
    if not ok:
        ctx.note(
            "DSL030",
            f"{spec.module.kind} {spec.module.id!r} 的装饰外挑超出 site {site.width} x {site.depth}；需要四周余量 west={margins['west']}, east={margins['east']}, north={margins['north']}, south={margins['south']}（扶壁/檐口/隅石柱脚/窗框/圆窗石环/尖拱门/屋檐会伸到占地外）",
            spec.module.line,
            hint="把模块向场地内移动、给模块间留出外挑间隙，或扩大 site；也可减少 eaves/去掉对应装饰",
        )


def _parse_specs(ast: ScriptAST, ctx: _Collector, budgets: DSLBudgets) -> list[HallSpec | TowerSpec]:
    site = ast.site
    try:
        ctx.role(site.ground_role, "structural", "site.ground", site.ground_line)
    except _Abort:
        pass
    for p in site.paths:
        try:
            ctx.role(p.role, "structural", "path 的 material", p.line)
        except _Abort:
            pass
        xa, za, xb, zb = _expanded_path(p)
        if xa < 0 or za < 0 or xb >= site.width or zb >= site.depth:
            ctx.note(
                "DSL030",
                f"path 的铺地区域 ({xa},{za})–({xb},{zb}) 超出 site {site.width} x {site.depth}",
                p.line,
                hint="把路径端点/宽度收回场地，或扩大 site（仍受当前档位预算限制）",
            )
    specs: list[HallSpec | TowerSpec] = []
    for m in ast.modules:
        x, y, z = m.at
        w, h, d = m.size
        if y != 0:
            ctx.note("DSL012", f"模块 {m.id!r} 当前必须落地 at y=0，实际 y={y}", m.line)
        if x < 0 or z < 0 or x + w > site.width or z + d > site.depth:
            ctx.note(
                "DSL030",
                f"模块 {m.id!r} 占地 x={x}..{x + w - 1}, z={z}..{z + d - 1} 超出 site {site.width} x {site.depth}",
                m.line,
            )
        if m.kind == "hall":
            if w < 12 or w > budgets.max_hall_width:
                ctx.note("DSL012", f"hall {m.id!r} 宽必须在 12–{budgets.max_hall_width}，当前 {w}", m.line)
            if d < 12 or d > budgets.max_hall_depth:
                ctx.note("DSL012", f"hall {m.id!r} 深必须在 12–{budgets.max_hall_depth}，当前 {d}", m.line)
            if h < 6 or h > budgets.max_wall_height:
                ctx.note("DSL012", f"hall {m.id!r} 墙高必须在 6–{budgets.max_wall_height}，当前 {h}", m.line)
            hall = _parse_hall(m, ctx, budgets)
            _check_ornament_margins(hall, site, ctx)
            specs.append(hall)
        else:
            if w < 8 or w > budgets.max_tower_width:
                ctx.note("DSL012", f"tower {m.id!r} 宽必须在 8–{budgets.max_tower_width}，当前 {w}", m.line)
            if d < 8 or d > budgets.max_tower_width:
                ctx.note("DSL012", f"tower {m.id!r} 深必须在 8–{budgets.max_tower_width}，当前 {d}", m.line)
            if h < 10 or h > budgets.max_tower_height:
                ctx.note("DSL012", f"tower {m.id!r} 墙高必须在 10–{budgets.max_tower_height}，当前 {h}", m.line)
            tower = _parse_tower(m, ctx, budgets)
            _check_ornament_margins(tower, site, ctx)
            specs.append(tower)
    if any(s.top_y == 0 for s in specs):
        # A malformed roof may leave top_y unset; errors are already recorded.
        return specs
    for i, later in enumerate(specs):
        lx, ly, lz = later.module.at
        lw, _, ld = later.module.size
        for earlier in specs[:i]:
            ex, ey, ez = earlier.module.at
            ew, _, ed = earlier.module.size
            if lx <= ex + ew - 1 and ex <= lx + lw - 1 and lz <= ez + ed - 1 and ez <= lz + ld - 1:
                ctx.note(
                    "DSL040",
                    f"模块 {later.module.id!r} 的占地与 {earlier.module.id!r} 重叠；模块之间不能相交",
                    later.module.line,
                    hint="移动其中一个模块，留出至少 1 格间隙",
                )
    return specs


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------


def _pick_even(seq: list[Any], count: int) -> list[Any]:
    if count <= 0 or count > len(seq):
        return []
    n = len(seq)
    return [seq[((2 * i + 1) * n) // (2 * count)] for i in range(count)]


def _wall_bands(bp: Blueprint, x: int, y: int, z: int, w: int, h: int, d: int, thickness: int, mat: int, trim: int | None = None, plinth_height: int = 0, base_y: int = 0, cornice: int | None = None, cornice_height: int = 0) -> None:
    """Build the four perimeter walls for levels y..y+h-1.

    Colours run bottom-to-top: plinth trim -> wall material -> cornice trim.
    The cornice takes precedence if the two bands would overlap (the parser
    rejects that case, but the compiler stays deterministic for bad input).
    """
    t = thickness
    for yy in range(y, y + h):
        if cornice is not None and cornice_height > 0 and yy > y + h - 1 - cornice_height:
            level_mat = cornice
        elif trim is not None and yy <= base_y + plinth_height:
            level_mat = trim
        else:
            level_mat = mat
        bp.fill(x, yy, z, x + w - 1, yy, z + t - 1, level_mat)
        bp.fill(x, yy, z + d - t, x + w - 1, yy, z + d - 1, level_mat)
        if d - 2 * t > 0:
            bp.fill(x, yy, z + t, x + t - 1, yy, z + d - t - 1, level_mat)
            bp.fill(x + w - t, yy, z + t, x + w - 1, yy, z + d - t - 1, level_mat)


def _decorate_walls(bp: Blueprint, module: ModuleAST, walls: WallSpec, ctx: _Collector) -> None:
    """Alternating corner quoins (with optional grounded feet) plus a projecting cornice ring."""
    x, y, z = module.at
    w, wall_h, d = module.size
    top = y + wall_h
    if walls.quoin_role is not None:
        q = ctx.packed(walls.quoin_role)
        # (corner_x, corner_z, arm1_dx, arm1_dz, arm2_dx, arm2_dz)
        corners = (
            (x, z, 1, 0, 0, 1),
            (x + w - 1, z, -1, 0, 0, 1),
            (x, z + d - 1, 1, 0, 0, -1),
            (x + w - 1, z + d - 1, -1, 0, 0, -1),
        )
        for yy in range(y + 1, top + 1):
            long_course = ((yy - (y + 1)) % 2 == 0)
            for cx, cz, ax, az, bx, bz in corners:
                bp.set(cx, yy, cz, q)
                if long_course:
                    bp.set(cx + ax, yy, cz + az, q)
                    bp.set(cx + bx, yy, cz + bz, q)
        if walls.quoin_base_role is not None:
            base = ctx.packed(walls.quoin_base_role)
            foot_y = y + 1
            # A grounded 2x2 corner pad: corner, outward on each face, and the outward diagonal.
            for cx, cz, ax, az, bx, bz in corners:
                bp.set(cx, foot_y, cz, base)
                bp.set(cx - ax, foot_y, cz - az, base)
                bp.set(cx - bx, foot_y, cz - bz, base)
                bp.set(cx - ax - bx, foot_y, cz - az - bz, base)
    if walls.cornice_role is not None:
        c = ctx.packed(walls.cornice_role)
        # One-block projection on all four sides at the topmost wall course.
        bp.fill(x - 1, top, z - 1, x + w, top, z - 1, c)
        bp.fill(x - 1, top, z + d, x + w, top, z + d, c)
        bp.fill(x - 1, top, z, x - 1, top, z + d - 1, c)
        bp.fill(x + w, top, z, x + w, top, z + d - 1, c)


def _add_stringcourse(
    bp: Blueprint,
    module: ModuleAST,
    level: int,
    mat: int,
    openings: dict[str, dict[tuple[int, int], str]] | None = None,
) -> None:
    """Recolour one wall course and add a one-block projecting belt around it.

    ``level`` is one-based from the first wall course above the floor. The
    interior faces are deliberately untouched: only the outside perimeter is
    recoloured, then an exterior ring is added.  Cells occupied by a window,
    oculus or door footprint are skipped so a belt stops at the opening instead
    of floating across glass or cutting through a door surround.
    """
    x, y, z = module.at
    w, _wall_h, d = module.size
    yy = y + level
    footprints = openings or {}

    def blocked(side: str, col: int) -> bool:
        return (col, level) in footprints.get(side, {})

    # Outer perimeter voxels (not the whole thickness) get the belt colour.
    # One-block projection on all four sides, like a cornice at mid-height.
    # North/south rows include the four diagonal corner projections.
    for col in range(-1, w + 1):
        if not (0 <= col < w and blocked("north", col)):
            if 0 <= col < w:
                bp.set(x + col, yy, z, mat)
            bp.set(x + col, yy, z - 1, mat)
        if not (0 <= col < w and blocked("south", col)):
            if 0 <= col < w:
                bp.set(x + col, yy, z + d - 1, mat)
            bp.set(x + col, yy, z + d, mat)
    for col in range(d):
        if not blocked("west", col):
            bp.set(x, yy, z + col, mat)
            bp.set(x - 1, yy, z + col, mat)
        if not blocked("east", col):
            bp.set(x + w - 1, yy, z + col, mat)
            bp.set(x + w, yy, z + col, mat)


def _add_buttresses(
    bp: Blueprint,
    module: ModuleAST,
    buttresses: list[ButtressSpec],
    ctx: _Collector,
    openings: dict[str, dict[tuple[int, int], str]] | None = None,
) -> tuple[int, int]:
    """Place exterior buttresses on solid wall; return ``(placed, skipped)``."""
    x, y, z = module.at
    w, wall_h, d = module.size
    count = 0
    skipped_total = 0
    footprints = openings if openings is not None else {}
    for bs in buttresses:
        mat = ctx.packed(bs.role)
        cap = ctx.packed(bs.cap_role) if bs.cap_role is not None else None
        candidates = sum(
            1
            for side in bs.sides
            for pos in range(bs.offset, (w if side in ("north", "south") else d) - bs.width + 1, bs.spacing)
        )
        if candidates == 0:
            ctx.fail("DSL050", f"{module.kind} {module.id!r} 的 buttresses 按 offset {bs.offset}、间距 {bs.spacing}、宽度 {bs.width} 在所选墙面上一个也放不下", bs.line, hint="减小 offset/宽度/间距，或换更长的墙面")
        placed, skipped = _pillar_layout(
            module,
            footprints,
            sides=bs.sides,
            offset=bs.offset,
            spacing=bs.spacing,
            width=bs.width,
            height=bs.height,
        )
        for side, pos in placed:
            for yy in range(y + 1, y + bs.height + 1):
                use = cap if (cap is not None and yy == y + bs.height) else mat
                for i in range(bs.width):
                    col = pos + i
                    if side == "north":
                        cx, cz = x + col, z - 1
                    elif side == "south":
                        cx, cz = x + col, z + d
                    elif side == "west":
                        cx, cz = x - 1, z + col
                    else:
                        cx, cz = x + w, z + col
                    bp.set(cx, yy, cz, use)
        count += len(placed)
        skipped_total += skipped
    return count, skipped_total


def _add_pilasters(
    bp: Blueprint,
    module: ModuleAST,
    pilasters: list[PilasterSpec],
    ctx: _Collector,
    openings: dict[str, dict[tuple[int, int], str]] | None = None,
) -> tuple[int, int]:
    """Apply engaged wall pilasters on solid wall; return ``(placed, skipped)``."""
    x, y, z = module.at
    w, _wall_h, d = module.size
    count = 0
    skipped_total = 0
    footprints = openings if openings is not None else {}
    for ps in pilasters:
        mat = ctx.packed(ps.role)
        base = ctx.packed(ps.base_role) if ps.base_role is not None else None
        cap = ctx.packed(ps.cap_role) if ps.cap_role is not None else None
        candidates = sum(
            1
            for side in ps.sides
            for pos in range(ps.offset, (w if side in ("north", "south") else d) - ps.width + 1, ps.spacing)
        )
        if candidates == 0:
            ctx.fail(
                "DSL050",
                f"{module.kind} {module.id!r} 的 pilasters 按 offset {ps.offset}、间距 {ps.spacing}、宽度 {ps.width} 在所选墙面上一个也放不下",
                ps.line,
                hint="减小 offset/宽度/间距，或换更长的墙面",
            )
        placed, skipped = _pillar_layout(
            module,
            footprints,
            sides=ps.sides,
            offset=ps.offset,
            spacing=ps.spacing,
            width=ps.width,
            height=ps.height,
        )
        for side, pos in placed:
            for yy in range(y + 1, y + ps.height + 1):
                use = mat
                if base is not None and yy == y + 1:
                    use = base
                elif cap is not None and yy == y + ps.height:
                    use = cap
                for i in range(ps.width):
                    col = pos + i
                    if side == "north":
                        fx, fz, ox, oz = x + col, z, x + col, z - 1
                    elif side == "south":
                        fx, fz, ox, oz = x + col, z + d - 1, x + col, z + d
                    elif side == "west":
                        fx, fz, ox, oz = x, z + col, x - 1, z + col
                    else:
                        fx, fz, ox, oz = x + w - 1, z + col, x + w, z + col
                    bp.set(fx, yy, fz, use)
                    bp.set(ox, yy, oz, use)
        count += len(placed)
        skipped_total += skipped
    return count, skipped_total


def _carve_windows(
    bp: Blueprint,
    module: ModuleAST,
    windows: WindowSpec | None,
    thickness: int,
    ctx: _Collector,
    cornice_height: int = 0,
) -> int:
    if windows is None:
        return 0
    x, y, z = module.at
    w, wall_h, d = module.size
    group_h = windows.height + (windows.tiers - 1) * windows.tier_spacing
    if group_h > wall_h:
        ctx.fail(
            "DSL050",
            f"{module.kind} {module.id!r} 的窗组总高 {group_h} 超过墙高 {wall_h}",
            windows.line,
            hint="降低窗高/层数/层间距，或增加墙高",
        )
    base = y + 1 + (wall_h - group_h) // 2
    margin = 2
    glass = ctx.packed(windows.role)
    trim = ctx.packed(windows.trim_role) if windows.trim_role is not None else None
    hood = ctx.packed(windows.hood_role) if windows.hood_role is not None else None
    hood_rows = 3
    hood_count = 0
    if trim is not None:
        if windows.spacing < windows.width + 2:
            ctx.fail("DSL050", f"{module.kind} {module.id!r} 的带框窗每侧外扩 1 格，spacing {windows.spacing} 小于 width+2={windows.width + 2}", windows.line, hint="增大 spacing，或去掉 trim")
        if windows.tiers > 1 and windows.tier_spacing < windows.height + 2:
            ctx.fail("DSL050", f"{module.kind} {module.id!r} 的多层带框窗需要 tier_spacing ≥ height+2={windows.height + 2}，当前 {windows.tier_spacing}", windows.line, hint="增大 tier_spacing，或去掉 trim")
    if hood is not None:
        if windows.tiers > 1 and windows.tier_spacing < windows.height + hood_rows + 1:
            ctx.fail(
                "DSL050",
                f"{module.kind} {module.id!r} 的多层山花窗需要 tier_spacing ≥ height+{hood_rows + 1}={windows.height + hood_rows + 1}，当前 {windows.tier_spacing}",
                windows.line,
                hint="增大 tier_spacing，或去掉 hood",
            )
        apex = base + (windows.tiers - 1) * windows.tier_spacing + windows.height + hood_rows - 1
        limit = y + wall_h - cornice_height
        if apex > limit:
            ctx.fail(
                "DSL050",
                f"{module.kind} {module.id!r} 的窗顶山花最高层为 {apex}，超过檐口下可用墙层 {limit}（墙高 {wall_h}、檐口 {cornice_height}）",
                windows.line,
                hint="降低窗高/层数/间距，增加墙高，或去掉 hood / 减小檐口高度",
            )
    rise = (windows.width - 1) // 2 if windows.arch else 0

    def cell(col: int, layer: int) -> tuple[int, int]:
        if side == "north":
            return x + col, z + layer
        if side == "south":
            return x + col, z + d - 1 - layer
        if side == "west":
            return x + layer, z + col
        return x + w - 1 - layer, z + col

    def outward(col: int) -> tuple[int, int]:
        if side == "north":
            return x + col, z - 1
        if side == "south":
            return x + col, z + d
        if side == "west":
            return x - 1, z + col
        return x + w, z + col

    def paint_trim(col: int, yy: int) -> None:
        """Outer wall face + one-block projecting trim for a visible relief."""
        if trim is None:
            return
        fx, fz = cell(col, 0)
        bp.set(fx, yy, fz, trim)
        ox, oz = outward(col)
        bp.set(ox, yy, oz, trim)

    for side in windows.sides:
        length = w if side in ("north", "south") else d
        n = (length - 2 * margin - windows.width) // windows.spacing + 1
        if n < 1:
            ctx.fail(
                "DSL050",
                f"{module.kind} {module.id!r} 的 {side} 墙长 {length}，放不下宽 {windows.width}、间距 {windows.spacing} 的窗",
                windows.line,
                hint="减小窗宽/间距、去掉该朝向，或加长墙",
            )
        span = windows.width + (n - 1) * windows.spacing
        offset = (length - span) // 2
        for index in range(n):
            start = offset + index * windows.spacing
            for tier in range(windows.tiers):
                tier_base = base + tier * windows.tier_spacing
                for dy in range(windows.height):
                    yy = tier_base + dy
                    inset = max(0, dy - (windows.height - 1 - rise)) if windows.arch else 0
                    lo, hi = start + inset, start + windows.width - 1 - inset
                    for col in range(lo, hi + 1):
                        for layer in range(thickness):
                            xx, zz = cell(col, layer)
                            bp.set(xx, yy, zz, glass)
                    if trim is not None:
                        paint_trim(lo - 1, yy)
                        paint_trim(hi + 1, yy)
                        if windows.mullions and hi - lo + 1 >= 3:
                            mid = (lo + hi) // 2
                            mx, mz = cell(mid, 0)
                            bp.set(mx, yy, mz, trim)
                            ox, oz = outward(mid)
                            bp.set(ox, yy, oz, trim)
                if trim is not None:
                    # Projecting sill below the glass and hood above the top row.
                    for col in range(start - 1, start + windows.width + 1):
                        paint_trim(col, tier_base - 1)
                    top_lo = start + (rise if windows.arch else 0)
                    top_hi = start + windows.width - 1 - (rise if windows.arch else 0)
                    for col in range(top_lo - 1, top_hi + 2):
                        paint_trim(col, tier_base + windows.height)
                if hood is not None:
                    # Triangular gablet in three stepped courses above the lintel.
                    base_half = windows.width // 2 + 1
                    center = start + windows.width // 2
                    for row in range(hood_rows):
                        if row == hood_rows - 1:
                            half = 0
                        else:
                            half = (base_half * (hood_rows - 1 - row) + (hood_rows - 2)) // (hood_rows - 1)
                        yy = tier_base + windows.height + row
                        for col in range(center - half, center + half + 1):
                            fx, fz = cell(col, 0)
                            bp.set(fx, yy, fz, hood)
                            ox, oz = outward(col)
                            bp.set(ox, yy, oz, hood)
                    hood_count += 1
    return hood_count


def _carve_oculi(bp: Blueprint, module: ModuleAST, oculi: OculusSpec | None, thickness: int, ctx: _Collector) -> None:
    """Carve round glass oculi with a projecting one-block stone surround."""
    if oculi is None:
        return
    x, y, z = module.at
    w, _wall_h, d = module.size
    glass = ctx.packed(oculi.role)
    trim = ctx.packed(oculi.trim_role)
    radius = (oculi.size - 1) // 2
    outer_r = radius + 1
    outer_d = _oculus_outer_diameter(oculi.size)

    def cell(side: str, col: int, layer: int) -> tuple[int, int]:
        if side == "north":
            return x + col, z + layer
        if side == "south":
            return x + col, z + d - 1 - layer
        if side == "west":
            return x + layer, z + col
        return x + w - 1 - layer, z + col

    def outward(side: str, col: int) -> tuple[int, int]:
        if side == "north":
            return x + col, z - 1
        if side == "south":
            return x + col, z + d
        if side == "west":
            return x - 1, z + col
        return x + w, z + col

    for side in oculi.sides:
        length = w if side in ("north", "south") else d
        n = _oculus_side_count(length, oculi.spacing, oculi.size)
        if n < 1:
            ctx.fail(
                "DSL050",
                f"{module.kind} {module.id!r} 的 {side} 墙长 {length}，放不下带外框直径 {outer_d} 的 oculi",
                oculi.line,
            )
        total_width = (n - 1) * oculi.spacing + outer_d
        left = (length - total_width) // 2
        for index in range(n):
            center = left + outer_r + index * oculi.spacing
            for dy in range(-outer_r, outer_r + 1):
                yy = y + oculi.at + dy
                for dx in range(-outer_r, outer_r + 1):
                    dist2 = dx * dx + dy * dy
                    col = center + dx
                    if dist2 <= radius * radius:
                        # Full-depth stained glass through the wall.
                        for layer in range(thickness):
                            xx, zz = cell(side, col, layer)
                            bp.set(xx, yy, zz, glass)
                    elif dist2 <= outer_r * outer_r:
                        # Exposed wall face plus one voxel of relief.
                        fx, fz = cell(side, col, 0)
                        bp.set(fx, yy, fz, trim)
                        ox, oz = outward(side, col)
                        bp.set(ox, yy, oz, trim)


def _carve_door(bp: Blueprint, module: ModuleAST, door: DoorSpec | None, thickness: int, ctx: _Collector) -> None:
    if door is None:
        return
    x, y, z = module.at
    w, wall_h, d = module.size
    length = w if door.side in ("north", "south") else d
    if door.width > length - 6:
        ctx.fail("DSL050", f"{module.kind} {module.id!r} 的 {door.side} 墙宽 {length} 放不下宽 {door.width} 的带框门", door.line, hint="减小门宽或换一侧")
    trim = ctx.packed(door.role)
    if door.arch:
        rise = (door.width - 1) // 2
        if door.side in ("north", "south"):
            start = x + (w - door.width) // 2
            outer_z = z if door.side == "north" else z + d - 1
            out_z = z - 1 if door.side == "north" else z + d
            for dy in range(door.height):
                yy = y + 1 + dy
                inset = max(0, dy - (door.height - 1 - rise))
                lo, hi = start + inset, start + door.width - 1 - inset
                for col in range(lo, hi + 1):
                    for layer in range(thickness):
                        zz = z + layer if door.side == "north" else z + d - 1 - layer
                        bp.set(col, yy, zz, None)
                for col in (lo - 1, hi + 1):
                    bp.set(col, yy, outer_z, trim)
                    bp.set(col, yy, out_z, trim)
            top_lo, top_hi = start + rise, start + door.width - 1 - rise
            for col in range(top_lo - 1, top_hi + 2):
                bp.set(col, y + door.height + 1, outer_z, trim)
                bp.set(col, y + door.height + 1, out_z, trim)
        else:
            start = z + (d - door.width) // 2
            outer_x = x if door.side == "west" else x + w - 1
            out_x = x - 1 if door.side == "west" else x + w
            for dy in range(door.height):
                yy = y + 1 + dy
                inset = max(0, dy - (door.height - 1 - rise))
                lo, hi = start + inset, start + door.width - 1 - inset
                for col in range(lo, hi + 1):
                    for layer in range(thickness):
                        xx = x + layer if door.side == "west" else x + w - 1 - layer
                        bp.set(xx, yy, col, None)
                for col in (lo - 1, hi + 1):
                    bp.set(outer_x, yy, col, trim)
                    bp.set(out_x, yy, col, trim)
            top_lo, top_hi = start + rise, start + door.width - 1 - rise
            for col in range(top_lo - 1, top_hi + 2):
                bp.set(outer_x, y + door.height + 1, col, trim)
                bp.set(out_x, y + door.height + 1, col, trim)
        return
    if door.side in ("north", "south"):
        start = x + (w - door.width) // 2
        outer_z = z if door.side == "north" else z + d - 1
        for yy in range(y + 1, y + door.height + 1):
            for col in range(start, start + door.width):
                for layer in range(thickness):
                    zz = z + layer if door.side == "north" else z + d - 1 - layer
                    bp.set(col, yy, zz, None)
        for yy in range(y + 1, y + door.height + 1):
            bp.set(start - 1, yy, outer_z, trim)
            bp.set(start + door.width, yy, outer_z, trim)
        for col in range(start - 1, start + door.width + 1):
            bp.set(col, y + door.height + 1, outer_z, trim)
    else:
        start = z + (d - door.width) // 2
        outer_x = x if door.side == "west" else x + w - 1
        for yy in range(y + 1, y + door.height + 1):
            for col in range(start, start + door.width):
                for layer in range(thickness):
                    xx = x + layer if door.side == "west" else x + w - 1 - layer
                    bp.set(xx, yy, col, None)
        for yy in range(y + 1, y + door.height + 1):
            bp.set(outer_x, yy, start - 1, trim)
            bp.set(outer_x, yy, start + door.width, trim)
        for col in range(start - 1, start + door.width + 1):
            bp.set(outer_x, y + door.height + 1, col, trim)


def _gable_wall_interior(start: int, span: int, k: int, eaves: int) -> tuple[int, int]:
    """Horizontal range of the wall-coloured gable face at roof layer k."""
    left = start + k - 1 - eaves
    right = start + span - k + eaves
    return max(left + 1, start + k - 1), min(right - 1, start + span - k)


def _gable_relief_layout(
    start: int,
    span: int,
    H: int,
    eaves: int,
    gable: GableReliefSpec,
) -> dict[str, list[tuple[int, int, bool]]]:
    """Resolve gable-face relief into ``(layer, horizontal_pos, projects)`` cells.

    The layout is shared by parse-time validation and compilation so a
    requested ornament either fits every row of both gable faces or reports
    DSL050 instead of silently clipping.
    """
    if H < 15:
        raise ValueError(f"需要 roof height ≥ 15，当前 {H}")
    cx = start + span // 2
    kc = max(5, int(round(H * 0.38)))
    layout: dict[str, list[tuple[int, int, bool]]] = {
        "bands": [],
        "ring": [],
        "arches": [],
        "finial": [],
    }

    # Two stepped courses at the gable foot. The lower course projects one
    # voxel and the upper course stays flush, like a small pediment cornice.
    protected_r2 = 25 if gable.ring_role is not None else 16
    for k in (1, 2):
        lo, hi = _gable_wall_interior(start, span, k, eaves)
        if lo > hi:
            raise ValueError("底边石带没有可用的山墙面")
        for hpos in range(lo, hi + 1):
            dx, dy = hpos - cx, k - kc
            if dx * dx + dy * dy <= protected_r2:
                continue
            layout["bands"].append((k, hpos, k == 1))

    if gable.ring_role is not None:
        for dy in range(-5, 6):
            k = kc + dy
            if k < 1 or k > H - 1:
                raise ValueError(f"圆窗外环半径 5 在屋顶第 {k} 层超出山墙实体")
            lo, hi = _gable_wall_interior(start, span, k, eaves)
            for dx in range(-5, 6):
                dist2 = dx * dx + dy * dy
                if dist2 <= 16 or dist2 > 25:
                    continue
                hpos = cx + dx
                if lo > hi or hpos < lo or hpos > hi:
                    raise ValueError(f"圆窗外环半径 5 在屋顶第 {k} 层超出山墙实体，需要更大的宽度/高度")
                layout["ring"].append((k, hpos, True))

    if gable.arches_role is not None:
        lo6, hi6 = _gable_wall_interior(start, span, 6, eaves)
        right_width = hi6 - cx - 6 + 1 if lo6 <= hi6 and hi6 - cx >= 6 else 0
        left_width = -6 - (lo6 - cx) + 1 if lo6 <= hi6 and lo6 - cx <= -6 else 0
        width = min(5, right_width, left_width)
        if width < 3:
            raise ValueError(f"两侧盲拱需要主厅宽度至少 27 格（当前跨度 {span}），或去掉 arches")
        for left, right in ((6, 6 + width - 1), (-(6 + width - 1), -6)):
            rel_cells: list[tuple[int, int]] = []
            rel_cells.extend((3, rel) for rel in range(left, right + 1))
            for k in range(4, 7):
                rel_cells.extend(((k, left), (k, right)))
            if width == 3:
                rel_cells.append((7, left + 1))
            elif width == 4:
                rel_cells.extend(((7, left + 1), (7, left + 2)))
            else:
                rel_cells.extend(((7, left + 1), (7, left + 3), (8, left + 2)))
            for k, rel in rel_cells:
                lo, hi = _gable_wall_interior(start, span, k, eaves)
                hpos = cx + rel
                if lo > hi or hpos < lo or hpos > hi:
                    raise ValueError(f"两侧盲拱在屋顶第 {k} 层超出山墙实体，需要更宽的山墙")
                layout["arches"].append((k, hpos, True))

    if gable.finial_role is not None:
        # A small gold diamond/keystone under the ridge. Even spans use an
        # even-width lozenge around the half-cell centre; odd spans use an
        # odd-width one. Anchor to the highest layer that still has a gable
        # wall face: tall, steep roofs with deep eaves keep several roof-only
        # cap layers above the masonry triangle, and the finial belongs on the
        # masonry apex rather than on layers where no wall exists. Narrow upper
        # rows clip the width but never shift it.
        top_k = H - 1
        while top_k >= 1:
            lo, hi = _gable_wall_interior(start, span, top_k, eaves)
            if lo <= hi:
                break
            top_k -= 1
        if top_k < 4:
            raise ValueError("顶部菱形饰需要至少四层可用的山墙面，请增大宽度或降低屋檐外挑")
        if span % 2 == 0:
            plan = [(top_k - 3, 2), (top_k - 2, 4), (top_k - 1, 6), (top_k, 4)]
        else:
            plan = [(top_k - 3, 1), (top_k - 2, 3), (top_k - 1, 5), (top_k, 3)]
        for k, wanted in plan:
            lo, hi = _gable_wall_interior(start, span, k, eaves)
            available = hi - lo + 1 if lo <= hi else 0
            width = min(wanted, available)
            if width <= 0:
                raise ValueError(f"顶部菱形饰在屋顶第 {k} 层没有可用的山墙面，需要更大的宽度/高度")
            left = cx - width // 2
            right = left + width - 1
            if left < lo or right > hi:
                raise ValueError(f"顶部菱形饰在屋顶第 {k} 层超出山墙实体，需要更大的宽度/高度")
            for hpos in range(left, right + 1):
                layout["finial"].append((k, hpos, True))
    return layout


def _gable_dormer_layout(module: ModuleAST, roof: RoofSpec) -> dict[str, Any]:
    """Resolve deterministic dormer centres for both slopes of a gable roof.

    A regular dormer is a small gabled bay seven voxels long (into the roof)
    and seven voxels wide at its overhanging eaves.  With ``dormer_crown``
    the middle dormer of a three-dormer row is promoted to a taller, wider
    nine-voxel-deep focal bay while its two neighbours stay small.  Three
    voxel margins at both gable ends keep the row clear of the rose window
    and of the roof silhouette.  Raises ``ValueError`` with a user-facing
    reason when the roof is too low or too short for the requested count.
    """
    if roof.kind != "gable" or roof.dormers <= 0 or roof.height is None:
        raise ValueError("dormers 只能用于带数量的 gable 屋顶")
    x, _y, z = module.at
    w, _wall_h, d = module.size
    minimum_height = 10 if roof.dormer_crown else 8
    if roof.height < minimum_height:
        style = "crown 主次老虎窗" if roof.dormer_crown else "老虎窗"
        raise ValueError(f"{style}需要 gable height ≥ {minimum_height}（当前 {roof.height}）")
    axis = roof.axis or ("z" if d >= w else "x")
    span = w if axis == "z" else d
    start = x if axis == "z" else z
    along_start = z if axis == "z" else x
    along_len = d if axis == "z" else w
    # Lowest body course sits around 30% up the roof.  A regular bay needs
    # six layers above it; a crown bay needs eight so its extra height never
    # pierces the main ridge.
    headroom = 8 if roof.dormer_crown else 6
    k0 = max(2, min(roof.height - headroom, round(roof.height * 0.3)))
    margin = 3
    candidates = list(range(along_start + margin, along_start + along_len - margin))
    if roof.dormers > len(candidates):
        raise ValueError(f"沿屋脊可用长度不足，放不下每坡 {roof.dormers} 个老虎窗")
    centers = _pick_even(candidates, roof.dormers)
    # Regular bays reach half-width 3; a crown bay reaches half-width 4 at
    # its eaves, so it needs one extra block of clearance from its neighbours.
    minimum_gap = 8 if roof.dormer_crown else 7
    if any(b - a < minimum_gap for a, b in zip(centers, centers[1:])):
        raise ValueError(
            f"沿屋脊长 {along_len} 时每坡 {roof.dormers} 个老虎窗会相互重叠；请减少 dormers、增大对应边长，或把 axis 转到更长的方向"
        )
    return {
        "axis": axis,
        "start": start,
        "span": span,
        "along_start": along_start,
        "along_len": along_len,
        "k0": k0,
        "centers": centers,
    }


def _compile_gable_dormers(
    bp: Blueprint,
    module: ModuleAST,
    roof: RoofSpec,
    ctx: _Collector,
    base_y: int,
    wall_mat: int,
    roof_mat: int,
    accent: int | None,
) -> int:
    """Build small gabled dormers on both slopes; returns how many were built.

    Regular bays have a wall-coloured body with a three-wide, two-high
    glazed opening and a seven-layer roof-coloured gable.  In ``crown`` mode
    the middle bay on each slope is wider and taller: a seven-wide body with
    a five-wide, three-high window and a nine-layer gable.  Both sizes use a
    contrasting roof-coloured overhang.  Only the promoted crown bay keeps
    the accent-coloured apex as a focal point; regular bays finish in their
    roof material so they read as part of the slope instead of isolated gold
    marks.  The prism reaches deep enough into the main roof that even its
    top row stays attached to the slope.
    """
    assert roof.dormer_role is not None and roof.dormer_glass_role is not None
    try:
        layout = _gable_dormer_layout(module, roof)
    except ValueError as exc:
        ctx.fail("DSL050", f"{module.kind} {module.id!r} 的 dormers 放不下：{exc}", roof.line)
    axis = layout["axis"]
    start = layout["start"]
    span = layout["span"]
    k0 = layout["k0"]
    eaves = roof.eaves
    dormer_roof = ctx.packed(roof.dormer_role)
    glass = ctx.packed(roof.dormer_glass_role)
    apex = accent if accent is not None else dormer_roof

    def put(u: int, v: int, yy: int, mat: int) -> None:
        if axis == "z":
            bp.set(v, yy, u, mat)
        else:
            bp.set(u, yy, v, mat)

    for side in (-1, 1):
        # side=+1 is the high-coordinate slope (east for axis z, south for
        # axis x); side=-1 is the low-coordinate slope. F is the outermost
        # front voxel, sitting one step beyond the roof at layer k0.
        if side == 1:
            front = start + span + eaves - k0 + 1
        else:
            front = start + k0 - 2 - eaves
        centers = layout["centers"]
        crown_index = len(centers) // 2 if roof.dormer_crown else -1
        for index, center in enumerate(centers):
            is_crown = index == crown_index
            layer_count = 9 if is_crown else 7
            depth_count = 9 if is_crown else 7
            for j in range(layer_count):
                yy = base_y + k0 - 1 + j
                if is_crown and j == 0:
                    offsets = range(-3, 4)
                    mat_for = lambda _off: wall_mat
                elif is_crown and j in (1, 2, 3):
                    offsets = range(-3, 4)
                    mat_for = lambda off: glass if -2 <= off <= 2 else wall_mat
                elif is_crown and j == 4:
                    offsets = range(-4, 5)
                    mat_for = lambda _off: dormer_roof
                elif is_crown and j == 5:
                    offsets = range(-3, 4)
                    mat_for = lambda _off: dormer_roof
                elif is_crown and j == 6:
                    offsets = range(-2, 3)
                    mat_for = lambda _off: dormer_roof
                elif is_crown and j == 7:
                    offsets = range(-1, 2)
                    mat_for = lambda _off: dormer_roof
                elif is_crown:
                    offsets = range(0, 1)
                    mat_for = lambda _off: apex
                elif j == 0:
                    offsets = range(-2, 3)
                    mat_for = lambda _off: wall_mat
                elif j in (1, 2):
                    offsets = range(-2, 3)
                    mat_for = lambda off: glass if -1 <= off <= 1 else wall_mat
                elif j == 3:
                    offsets = range(-3, 4)
                    mat_for = lambda _off: dormer_roof
                elif j == 4:
                    offsets = range(-2, 3)
                    mat_for = lambda _off: dormer_roof
                elif j == 5:
                    offsets = range(-1, 2)
                    mat_for = lambda _off: dormer_roof
                else:
                    offsets = range(0, 1)
                    mat_for = lambda _off: dormer_roof
                for off in offsets:
                    mat = mat_for(off)
                    for depth in range(depth_count):
                        v = front - side * depth
                        put(center + off, v, yy, mat)
    return 2 * roof.dormers


def _compile_gable_relief(
    bp: Blueprint,
    module: ModuleAST,
    roof: RoofSpec,
    ctx: _Collector,
    gable: GableReliefSpec,
    base_y: int,
) -> None:
    """Paint the optional raked-pediment relief onto both gable ends."""
    assert roof.height is not None
    x, _y, z = module.at
    w, _wall_h, d = module.size
    H = roof.height
    axis = roof.axis or ("z" if d >= w else "x")
    span = w if axis == "z" else d
    start = x if axis == "z" else z
    try:
        layout = _gable_relief_layout(start, span, H, roof.eaves, gable)
    except ValueError as exc:
        ctx.fail(
            "DSL050",
            f"{module.kind} {module.id!r} 的 gable 浮雕放不下：{exc}",
            gable.line,
            hint="增大主厅宽度或 roof height，或去掉 gable 中对应的 ring/arches/finial 选项",
        )
    materials = {
        "bands": ctx.packed(gable.bands_role),
        "ring": ctx.packed(gable.ring_role) if gable.ring_role is not None else None,
        "arches": ctx.packed(gable.arches_role) if gable.arches_role is not None else None,
        "finial": ctx.packed(gable.finial_role) if gable.finial_role is not None else None,
    }
    for component in ("bands", "arches", "ring", "finial"):
        mat = materials[component]
        if mat is None:
            continue
        for k, hpos, projects in layout[component]:
            yy = base_y + k - 1
            if axis == "z":
                bp.set(hpos, yy, z, mat)
                bp.set(hpos, yy, z + d - 1, mat)
                if projects:
                    bp.set(hpos, yy, z - 1, mat)
                    bp.set(hpos, yy, z + d, mat)
            else:
                bp.set(x, yy, hpos, mat)
                bp.set(x + w - 1, yy, hpos, mat)
                if projects:
                    bp.set(x - 1, yy, hpos, mat)
                    bp.set(x + w, yy, hpos, mat)


def _compile_roof(
    bp: Blueprint,
    module: ModuleAST,
    roof: RoofSpec,
    ctx: _Collector,
    wall_mat: int | None = None,
    gable: GableReliefSpec | None = None,
) -> int:
    x, y, z = module.at
    w, wall_h, d = module.size
    roof_mat = ctx.packed(roof.role)
    accent = ctx.packed(roof.accent_role) if roof.accent_role is not None else None
    bargeboard = ctx.packed(roof.bargeboard_role) if roof.bargeboard_role is not None else None
    base_y = y + wall_h + 1
    if roof.kind == "gable":
        assert roof.height is not None
        H = roof.height
        axis = roof.axis or ("z" if d >= w else "x")
        span = w if axis == "z" else d
        start = x if axis == "z" else z
        eaves = roof.eaves
        for k in range(1, H + 1):
            inset = k - 1 - eaves
            mat = accent if (k == H and accent is not None) else roof_mat
            yy = base_y + k - 1
            if axis == "z":
                left, right = x + inset, x + w - 1 - inset
                bp.fill(left, yy, z, right, yy, z + d - 1, mat)
            else:
                left, right = z + inset, z + d - 1 - inset
                bp.fill(x, yy, left, x + w - 1, yy, right, mat)
            # Recolour only the two gable ends into real wall masonry. The
            # outer rim and any eaves stay roof-coloured, so the triangle reads
            # as a wall with a roof edge instead of a solid staircase.
            if wall_mat is not None and k < H:
                lo, hi = _gable_wall_interior(start, span, k, eaves)
                if lo <= hi:
                    if axis == "z":
                        bp.fill(lo, yy, z, hi, yy, z, wall_mat)
                        bp.fill(lo, yy, z + d - 1, hi, yy, z + d - 1, wall_mat)
                    else:
                        bp.fill(x, yy, lo, x, yy, hi, wall_mat)
                        bp.fill(x + w - 1, yy, lo, x + w - 1, yy, hi, wall_mat)
            # Optional contrasting bargeboard: recolour only the two sloping
            # rim voxels on each gable face, leaving the ridge cap untouched.
            if bargeboard is not None and k < H:
                if axis == "z":
                    bp.set(left, yy, z, bargeboard)
                    bp.set(right, yy, z, bargeboard)
                    bp.set(left, yy, z + d - 1, bargeboard)
                    bp.set(right, yy, z + d - 1, bargeboard)
                else:
                    bp.set(x, yy, left, bargeboard)
                    bp.set(x, yy, right, bargeboard)
                    bp.set(x + w - 1, yy, left, bargeboard)
                    bp.set(x + w - 1, yy, right, bargeboard)
        if roof.rose_role is not None:
            rose = ctx.packed(roof.rose_role)
            # The rose's own tracery and rim follow the roof material.  Using
            # the optional accent here turned every red rosette into a bright
            # red-and-gold cross and fought the circular outline; the optional
            # ``gable ... ring`` relief adds the projecting stone surround.
            ring = roof_mat
            radius = 4
            kc = max(radius + 1, int(round(H * 0.38)))
            if H < 10 or kc + radius > H - 1 or kc - radius < 1:
                ctx.fail("DSL050", f"{module.kind} {module.id!r} 的山墙玫瑰窗需要 roof height ≥ 10，当前 {H}", roof.line, hint="增加 gable height，或去掉 rose")
            cx = start + span // 2
            for dy in range(-radius, radius + 1):
                k = kc + dy
                yy = base_y + k - 1
                lo, hi = _gable_wall_interior(start, span, k, eaves)
                for dx in range(-radius, radius + 1):
                    dist2 = dx * dx + dy * dy
                    if dist2 > radius * radius:
                        continue
                    hpos = cx + dx
                    if hpos < lo or hpos > hi:
                        ctx.fail("DSL050", f"{module.kind} {module.id!r} 的玫瑰窗在屋顶第 {k} 层超出山墙实体范围，放不下半径 {radius} 的圆窗", roof.line, hint="增大 width/height 或 eaves，或去掉 rose")
                    # Read as a round medallion: a continuous red-glass field
                    # inside a dark rim, with a single dark centre boss.  A
                    # full-width cross here read as a red-and-gold plus sign
                    # and broke the circular silhouette.
                    if dist2 <= 9 and not (dx == 0 and dy == 0):
                        mat = rose
                    else:
                        mat = ring
                    if axis == "z":
                        bp.set(hpos, yy, z, mat)
                        bp.set(hpos, yy, z + d - 1, mat)
                    else:
                        bp.set(x, yy, hpos, mat)
                        bp.set(x + w - 1, yy, hpos, mat)
        if gable is not None:
            _compile_gable_relief(bp, module, roof, ctx, gable, base_y)
        if roof.dormers:
            assert wall_mat is not None
            _compile_gable_dormers(bp, module, roof, ctx, base_y, wall_mat, roof_mat, accent)
        return base_y + H - 1
    if roof.kind == "flat":
        bp.fill(x, base_y, z, x + w - 1, base_y, z + d - 1, roof_mat)
        if accent is not None:
            bp.fill(x, base_y, z, x + w - 1, base_y, z, accent)
            bp.fill(x, base_y, z + d - 1, x + w - 1, base_y, z + d - 1, accent)
            bp.fill(x, base_y, z + 1, x, base_y, z + d - 2, accent)
            bp.fill(x + w - 1, base_y, z + 1, x + w - 1, base_y, z + d - 2, accent)
        return base_y
    # dome
    assert roof.height is not None
    H = roof.height
    eaves = roof.eaves
    ribs = ctx.packed(roof.ribs_role) if roof.ribs_role is not None else None
    ex0, ex1 = x - eaves, x + w - 1 + eaves
    ez0, ez1 = z - eaves, z + d - 1 + eaves
    # The first ring is the broad lower lip / overhanging eaves disc.
    bp.fill(ex0, base_y, ez0, ex1, base_y, ez1, roof_mat)
    cx = x + (w - 1) / 2.0
    cz = z + (d - 1) / 2.0
    radius_max = (w - 1) / 2.0 + eaves
    rib_x, rib_z = x + w // 2, z + d // 2
    for k in range(2, H):
        radius = radius_max * math.sqrt(max(0.0, 1.0 - ((k - 1) / (H - 1)) ** 2))
        yy = base_y + k - 1
        r2 = radius * radius + 1e-9
        for xx in range(ex0, ex1 + 1):
            for zz in range(ez0, ez1 + 1):
                if (xx - cx) ** 2 + (zz - cz) ** 2 <= r2:
                    mat = ribs if (ribs is not None and (xx == rib_x or zz == rib_z)) else roof_mat
                    bp.set(xx, yy, zz, mat)
    top_mat = accent if accent is not None else roof_mat
    bp.set(x + w // 2, base_y + H - 1, z + d // 2, top_mat)
    return base_y + H - 1


# ---------------------------------------------------------------------------
# Hall and tower compilation
# ---------------------------------------------------------------------------


def _window_spec_report(win: WindowSpec) -> dict[str, Any]:
    return {
        "sides": list(win.sides),
        "spacing": win.spacing,
        "width": win.width,
        "height": win.height,
        "role": win.role,
        "tiers": win.tiers,
        "tier_spacing": win.tier_spacing,
        "trim_role": win.trim_role,
        "mullions": win.mullions,
        "arch": win.arch,
        "hood_role": win.hood_role,
    }


def _specs_report(spec: HallSpec | TowerSpec) -> dict[str, Any]:
    """Serialize validated command specs without source locations.

    ``specs`` is an additive, optional section of report schema /1.  It is
    deliberately independent of line numbers and whitespace so downstream
    measurement tools (for example ``taste_score.py``) stay deterministic
    under cosmetic edits to the script.
    """
    m = spec.module
    w, _wall_h, d = m.size
    assert spec.walls is not None and spec.roof is not None
    walls = spec.walls
    roof = spec.roof
    axis = roof.axis or (("z" if d >= w else "x") if roof.kind == "gable" else None)
    stringcourses = getattr(spec, "stringcourses", [])
    first_sc = stringcourses[0] if stringcourses else None
    data: dict[str, Any] = {
        "walls": {
            "role": walls.role,
            "thickness": walls.thickness,
            "plinth_role": walls.plinth_role,
            "plinth_height": walls.plinth_height,
            "cornice_role": walls.cornice_role,
            "cornice_height": walls.cornice_height,
            "quoin_role": walls.quoin_role,
            "quoin_base_role": walls.quoin_base_role,
            "stringcourse_role": first_sc.role if first_sc is not None else None,
            "stringcourse_level": first_sc.level if first_sc is not None else None,
            "stringcourses": [
                {"role": sc.role, "level": sc.level}
                for sc in stringcourses
            ],
        },
        "windows": None,
        "oculi": None,
        "door": None,
        "roof": {
            "kind": roof.kind,
            "role": roof.role,
            "height": roof.height,
            "accent_role": roof.accent_role,
            "axis": axis,
            "eaves": roof.eaves,
            "rose_role": roof.rose_role,
            "ribs_role": roof.ribs_role,
            "bargeboard_role": roof.bargeboard_role,
            "dormers": roof.dormers,
            "dormer_role": roof.dormer_role,
            "dormer_glass_role": roof.dormer_glass_role,
            "dormer_crown": roof.dormer_crown,
        },
        "buttresses": [
            {
                "sides": list(b.sides),
                "spacing": b.spacing,
                "offset": b.offset,
                "role": b.role,
                "width": b.width,
                "height": b.height,
                "cap_role": b.cap_role,
            }
            for b in spec.buttresses
        ],
        "pilasters": [
            {
                "sides": list(p.sides),
                "spacing": p.spacing,
                "offset": p.offset,
                "role": p.role,
                "width": p.width,
                "height": p.height,
                "base_role": p.base_role,
                "cap_role": p.cap_role,
            }
            for p in getattr(spec, "pilasters", [])
        ],
        "gable": (
            {
                "bands_role": spec.gable_relief.bands_role,
                "ring_role": spec.gable_relief.ring_role,
                "arches_role": spec.gable_relief.arches_role,
                "finial_role": spec.gable_relief.finial_role,
            }
            if getattr(spec, "gable_relief", None) is not None
            else None
        ),
    }
    if spec.window_groups:
        # ``windows`` remains the first group for old consumers; new consumers
        # read ``windows_groups`` to see per-facade spacing/height overrides.
        data["windows"] = _window_spec_report(spec.window_groups[0])
        data["windows_groups"] = [_window_spec_report(win) for win in spec.window_groups]
    if spec.oculi is not None:
        oc = spec.oculi
        data["oculi"] = {
            "sides": list(oc.sides),
            "spacing": oc.spacing,
            "size": oc.size,
            "at": oc.at,
            "role": oc.role,
            "trim_role": oc.trim_role,
            "count": oc.count,
        }
    if spec.door is not None:
        door = spec.door
        data["door"] = {
            "side": door.side,
            "width": door.width,
            "height": door.height,
            "role": door.role,
            "arch": door.arch,
        }
    if isinstance(spec, HallSpec):
        data["interior"] = {
            "bookshelves": [
                {"side": b.side, "height": b.height, "role": b.role}
                for b in spec.bookshelves
            ],
            "tables": (
                {"count": spec.tables.count, "role": spec.tables.role}
                if spec.tables is not None
                else None
            ),
            "benches": (
                {"rows": spec.benches.rows, "length": spec.benches.length, "role": spec.benches.role}
                if spec.benches is not None
                else None
            ),
            "chandeliers": (
                {"count": spec.chandeliers.count, "role": spec.chandeliers.role}
                if spec.chandeliers is not None
                else None
            ),
            "planters": [
                {"side": p.side, "count": p.count, "role": p.role}
                for p in spec.planters
            ],
            "tapestries": [
                {"side": t.side, "count": t.count, "role": t.role}
                for t in spec.tapestries
            ],
        }
    return data


_STAIR_METADATA = {"east": 0, "west": 1, "south": 2, "north": 3}
_STAIR_AXES = {
    "east": (1, 0, 0, 1),
    "west": (-1, 0, 0, 1),
    "south": (0, 1, 1, 0),
    "north": (0, -1, 1, 0),
}


def _stair_top_feet(module: ModuleAST, stair: StaircaseSpec) -> tuple[tuple[int, int, int], ...]:
    """Feet cells on the upper landing, ordered by width lane then depth."""
    _x, base_y, _z = module.at
    dx, dz, px, pz = _STAIR_AXES[stair.facing]
    return tuple(
        (
            stair.x + dx * (stair.rise + depth) + px * lane,
            base_y + stair.rise + 1,
            stair.z + dz * (stair.rise + depth) + pz * lane,
        )
        for lane in range(stair.width)
        for depth in range(stair.landing)
    )


def _add_staircases(
    bp: Blueprint,
    module: ModuleAST,
    walls: WallSpec,
    staircases: list[StaircaseSpec],
    ctx: _Collector,
    floor_packed: int,
) -> tuple[set[tuple[int, int, int]], list[dict[str, Any]]]:
    """Validate and place opt-in straight staircases inside one module.

    Geometry is atomic: every cell is checked before the first write.  Each
    lowest tread sits one block above the floor; each next tread is one block
    higher.  A raised solid landing at the last block level gives access to
    the vertical rise without requiring a full upper storey.
    """
    x, y, z = module.at
    w, wall_h, d = module.size
    t = walls.thickness
    xa, xb = x + t, x + w - 1 - t
    za, zb = z + t, z + d - 1 - t
    top_in = y + wall_h

    pending: set[tuple[int, int, int]] = set()
    layouts: list[tuple[StaircaseSpec, dict[tuple[int, int, int], int], list[list[int]], list[list[int]], list[tuple[int, int, int]]]] = []
    for stair in staircases:
        dx, dz, px, pz = _STAIR_AXES[stair.facing]
        stair_mat = ctx.resolved[stair.role].packed | _STAIR_METADATA[stair.facing]
        placements: dict[tuple[int, int, int], int] = {}
        stair_blocks: list[list[int]] = []
        landing_blocks: list[list[int]] = []
        air_checks: list[tuple[int, int, int]] = []
        count = 0

        def require_interior(cell: tuple[int, int, int], what: str) -> None:
            cx, cy, cz = cell
            if not (xa <= cx <= xb and za <= cz <= zb and y + 1 <= cy <= top_in):
                ctx.fail(
                    "DSL042",
                    f"staircase {stair.id!r} 的{what} {cell} 越出 {module.id!r} 室内范围 "
                    f"x={xa}..{xb}, z={za}..{zb}, y={y + 1}..{top_in}",
                    stair.line,
                    hint="at 是最低一级踏步的绝对世界坐标；把梯段、平台、支撑和头顶净空全部移入室内",
                )

        def require_cell(cell: tuple[int, int, int], kind: str, packed: int | None) -> None:
            require_interior(cell, kind)
            if cell in pending or cell in placements:
                ctx.fail(
                    "DSL042",
                    f"staircase {stair.id!r} 的{kind} {cell} 与其它楼梯几何重叠",
                    stair.line,
                    hint="给多条楼梯之间留出互不相交的梯段和平台，或减少宽度/级数",
                )
            if bp.get(*cell) != 0:
                ctx.fail(
                    "DSL042",
                    f"staircase {stair.id!r} 的{kind} {cell} 已被占用或不是空气",
                    stair.line,
                    hint="为楼梯留出从地面到顶层净空的连续空位；必要时避开室内原有装饰或调整 at/朝向",
                )
            if packed is not None:
                placements[cell] = packed

        for lane in range(stair.width):
            approach = (stair.x - dx + px * lane, y + 1, stair.z - dz + pz * lane)
            if approach in pending:
                ctx.fail("DSL042", f"staircase {stair.id!r} 的落脚位置 {approach} 与其它楼梯重叠", stair.line)
            require_cell(approach, "落脚位置", None)
            air_checks.append(approach)
            air_checks.append((approach[0], approach[1] + 1, approach[2]))
            # A one-block step up also needs the player's jump headroom clear.
            air_checks.append((approach[0], approach[1] + 2, approach[2]))
            # A supported ground-level approach is required for every lane.
            support = (approach[0], y, approach[2])
            if bp.get(*support) == 0:
                ctx.fail("DSL042", f"staircase {stair.id!r} 的落脚位置 {approach} 下方没有地面支撑", stair.line)

            for step in range(stair.rise):
                cx = stair.x + dx * step + px * lane
                cz = stair.z + dz * step + pz * lane
                block_y = y + 1 + step
                tread = (cx, block_y, cz)
                require_cell(tread, "踏步", stair_mat)
                stair_blocks.append([cx, block_y, cz])
                count += 1
                # Solid support under every riser, all the way to the floor.
                for sy in range(y + 1, block_y):
                    cell = (cx, sy, cz)
                    require_cell(cell, "支撑", floor_packed)
                # Standing on a straight bottom stair uses its high half at
                # block_y + 1; leave the player's feet and head air above it.
                for hy in range(block_y + 1, y + stair.rise + 3):
                    air_checks.append((cx, hy, cz))

            for depth in range(stair.landing):
                cx = stair.x + dx * (stair.rise + depth) + px * lane
                cz = stair.z + dz * (stair.rise + depth) + pz * lane
                block_y = y + stair.rise
                cell = (cx, block_y, cz)
                require_cell(cell, "平台", floor_packed)
                landing_blocks.append([cx, block_y, cz])
                count += 1
                for sy in range(y + 1, block_y):
                    require_cell((cx, sy, cz), "平台支撑", floor_packed)
                for hy in range(block_y + 1, y + stair.rise + 3):
                    air_checks.append((cx, hy, cz))

        for cell in air_checks:
            if cell in pending or cell in placements:
                ctx.fail(
                    "DSL042",
                    f"staircase {stair.id!r} 的净空 {cell} 被其它楼梯的实体占用",
                    stair.line,
                    hint="楼梯间需要从落脚点到平台上方连续留空；增大梯段间距或降低 rise",
                )
            require_interior(cell, "净空")
            if bp.get(*cell) != 0:
                ctx.fail(
                    "DSL042",
                    f"staircase {stair.id!r} 需要净空 {cell} 但该位置不是空气",
                    stair.line,
                    hint="楼梯脚、每级踏面与上层平台上方都需要连续空气；避开吊灯/既有实体并保证 rise+2 不超过室内高度",
                )
        # Reserve both the solid stair and its approach/headroom, so another
        # staircase cannot occupy air this staircase needs to be climbable.
        pending.update(placements)
        pending.update(air_checks)
        layouts.append((stair, placements, stair_blocks, landing_blocks, air_checks))

    reports: list[dict[str, Any]] = []
    reserved: set[tuple[int, int, int]] = set()
    for stair, placements, stair_blocks, landing_blocks, air_checks in layouts:
        for cell, packed in placements.items():
            bp.set(*cell, packed)
        reserved.update(placements)
        reserved.update(air_checks)
        reports.append(
            {
                "id": stair.id,
                "module": module.id,
                "facing": stair.facing,
                "at": [stair.x, stair.z],
                "rise": stair.rise,
                "width": stair.width,
                "landing": stair.landing,
                "material": ctx.resolved[stair.role].material,
                "first_tread": stair_blocks[0],
                "stairs": stair_blocks,
                "landing_blocks": landing_blocks,
                "top_feet": [list(cell) for cell in _stair_top_feet(module, stair)],
                "block_count": len(placements),
            }
        )
    return reserved, reports


def _compile_hall(bp: Blueprint, spec: HallSpec, ctx: _Collector) -> dict[str, Any]:
    m = spec.module
    assert spec.walls is not None and spec.roof is not None
    x, y, z = m.at
    w, wall_h, d = m.size
    t = spec.walls.thickness
    wall_mat = ctx.packed(spec.walls.role)
    trim_mat = ctx.packed(spec.walls.plinth_role) if spec.walls.plinth_role is not None else None
    cornice_mat = ctx.packed(spec.walls.cornice_role) if spec.walls.cornice_role is not None else None
    cornice_h = spec.walls.cornice_height if cornice_mat is not None else 0
    floor_mat = ctx.packed("floor")
    # Floor and perimeter walls.
    bp.fill(x, y, z, x + w - 1, y, z + d - 1, floor_mat)
    _wall_bands(bp, x, y + 1, z, w, wall_h, d, t, wall_mat, trim_mat, spec.walls.plinth_height, y, cornice_mat, spec.walls.cornice_height)
    _decorate_walls(bp, m, spec.walls, ctx)
    openings = _opening_footprints(spec)
    for sc in spec.stringcourses:
        _add_stringcourse(bp, m, sc.level, ctx.packed(sc.role), openings)
    pilaster_count, pilasters_skipped = _add_pilasters(bp, m, spec.pilasters, ctx, openings)
    buttress_count, buttresses_skipped = _add_buttresses(bp, m, spec.buttresses, ctx, openings)
    hood_count = sum(_carve_windows(bp, m, win, t, ctx, cornice_height=cornice_h) for win in spec.window_groups)
    _carve_oculi(bp, m, spec.oculi, t, ctx)
    _carve_door(bp, m, spec.door, t, ctx)
    top_y = _compile_roof(bp, m, spec.roof, ctx, wall_mat, spec.gable_relief)
    # Interior bounds.
    xa, xb = x + t, x + w - 1 - t
    za, zb = z + t, z + d - 1 - t
    top_in = y + wall_h
    occupied: set[tuple[int, int, int]] = set()
    wall_tones = {wall_mat} | ({trim_mat} if trim_mat is not None else set())
    for extra_role in (spec.walls.cornice_role, spec.walls.quoin_role, spec.walls.quoin_base_role):
        if extra_role is not None:
            wall_tones.add(ctx.packed(extra_role))

    def is_wall(cx: int, cy: int, cz: int) -> bool:
        """True only for real wall masonry, never for glass or an open window."""
        return bp.get(cx, cy, cz) in wall_tones

    def put(cx: int, cy: int, cz: int, mat: int, line: int) -> None:
        if not (xa <= cx <= xb and za <= cz <= zb and y + 1 <= cy <= top_in):
            ctx.fail("DSL042", f"hall {m.id!r} 的内部陈设位置 ({cx},{cy},{cz}) 越出室内范围", line)
        if (cx, cy, cz) in occupied or bp.get(cx, cy, cz) != 0:
            ctx.fail("DSL042", f"hall {m.id!r} 的内部陈设位置 ({cx},{cy},{cz}) 已被占用或不是空气", line, hint="减少数量，或调整同侧的陈设")
        bp.set(cx, cy, cz, mat)
        occupied.add((cx, cy, cz))

    def boundary(side: str, index: int) -> tuple[int, int, int, int]:
        """Return (interior_x, interior_z, wall_x, wall_z) for an index along a side."""
        if side == "west":
            return xa, za + index, xa - 1, za + index
        if side == "east":
            return xb, za + index, xb + 1, za + index
        if side == "north":
            return xa + index, za, xa + index, za - 1
        return xa + index, zb, xa + index, zb + 1

    def side_length(side: str) -> int:
        return (zb - za + 1) if side in ("east", "west") else (xb - xa + 1)

    # Explicit stairs claim their voxels before furniture is arranged, so all
    # later interior placements stay clear instead of overwriting treads.
    stair_cells, staircase_reports = _add_staircases(
        bp, m, spec.walls, spec.staircases, ctx, floor_mat
    )
    occupied.update(stair_cells)

    # Boundary decorations first.
    shelf_columns = 0
    for bs in spec.bookshelves:
        shelf_mat = ctx.packed(bs.role)
        placed = 0
        for idx in range(side_length(bs.side)):
            ix, iz, wx, wz = boundary(bs.side, idx)
            if not all(is_wall(wx, y + dy, wz) for dy in range(1, bs.height + 1)):
                continue
            for dy in range(1, bs.height + 1):
                put(ix, y + dy, iz, shelf_mat, bs.line)
            placed += 1
        if placed == 0:
            ctx.fail("DSL042", f"hall {m.id!r} 的 {bs.side} 侧没有连续实心墙可以放书架", bs.line, hint="避开该侧的门窗，或换一侧")
        shelf_columns += placed

    for ts in spec.tapestries:
        cloth_mat = ctx.packed(ts.role)
        candidates: list[tuple[int, int]] = []
        for idx in range(side_length(ts.side)):
            ix, iz, wx, wz = boundary(ts.side, idx)
            wall_ok = all(is_wall(wx, y + dy, wz) for dy in (2, 3, 4))
            target_ok = all(bp.get(ix, y + dy, iz) == 0 and (ix, y + dy, iz) not in occupied for dy in (2, 3, 4))
            if wall_ok and target_ok:
                candidates.append((ix, iz))
        if len(candidates) < ts.count:
            ctx.fail("DSL042", f"hall {m.id!r} 的 {ts.side} 侧只有 {len(candidates)} 个可挂位置，放不下 {ts.count} 幅挂毯", ts.line, hint="减少数量、换一侧或避开窗洞/其他陈设")
        for ix, iz in _pick_even(candidates, ts.count):
            for dy in (2, 3, 4):
                put(ix, y + dy, iz, cloth_mat, ts.line)

    for ps in spec.planters:
        plant_mat = ctx.packed(ps.role)
        candidates = []
        for idx in range(side_length(ps.side)):
            ix, iz, _wx, _wz = boundary(ps.side, idx)
            if bp.get(ix, y + 1, iz) == 0 and (ix, y + 1, iz) not in occupied:
                candidates.append((ix, iz))
        if len(candidates) < ps.count:
            ctx.fail("DSL042", f"hall {m.id!r} 的 {ps.side} 侧只有 {len(candidates)} 个空位，放不下 {ps.count} 个花槽", ps.line, hint="减少数量或换一侧")
        for ix, iz in _pick_even(candidates, ps.count):
            put(ix, y + 1, iz, plant_mat, ps.line)

    if spec.benches is not None:
        b = spec.benches
        bench_mat = ctx.packed(b.role)
        inner_w = xb - xa + 1
        inner_d = zb - za + 1
        total_depth = (b.rows - 1) * 3 + 1
        if b.length > inner_w or total_depth > inner_d:
            ctx.fail("DSL042", f"hall {m.id!r} 的室内 {inner_w}×{inner_d} 放不下 {b.rows} 排、每排长 {b.length} 的长椅", b.line, hint="减少 rows 或 length")
        start_x = xa + (inner_w - b.length) // 2
        start_z = za + (inner_d - total_depth) // 2
        for row in range(b.rows):
            zz = start_z + row * 3
            cells = [(xx, y + 1, zz) for xx in range(start_x, start_x + b.length)]
            for cell in cells:
                if cell in occupied or bp.get(*cell) != 0:
                    ctx.fail("DSL042", f"hall {m.id!r} 的长椅位置 {cell} 已被占用", b.line, hint="长椅与桌子/边界陈设冲突时减少数量或调整布局")
            for cell in cells:
                put(*cell, bench_mat, b.line)

    if spec.tables is not None:
        tb = spec.tables
        table_mat = ctx.packed(tb.role)
        xs = list(range(xa + 1, xb, 4))
        zs = list(range(za + 1, zb, 3))
        valid: list[tuple[int, int]] = []
        for cz in zs:
            for cx in xs:
                footprint = [(xx, yy, cz) for yy in (y + 1, y + 2) for xx in (cx - 1, cx, cx + 1)]
                if all(xa <= xx <= xb for xx, _, _ in footprint) and all(bp.get(*c) == 0 and c not in occupied for c in footprint):
                    valid.append((cx, cz))
        if len(valid) < tb.count:
            ctx.fail("DSL042", f"hall {m.id!r} 室内只有 {len(valid)} 个可用桌位，放不下 {tb.count} 张桌子", tb.line, hint="减少桌子数量，或减少占地的长椅/边界陈设")
        for cx, cz in _pick_even(valid, tb.count):
            footprint = [(xx, yy, cz) for yy in (y + 1, y + 2) for xx in (cx - 1, cx, cx + 1)]
            occupied.update(footprint)
            bp.set(cx - 1, y + 1, cz, table_mat)
            bp.set(cx + 1, y + 1, cz, table_mat)
            for xx in (cx - 1, cx, cx + 1):
                bp.set(xx, y + 2, cz, table_mat)

    if spec.chandeliers is not None:
        ch = spec.chandeliers
        lamp_mat = ctx.packed(ch.role)
        xc = (xa + xb) // 2
        candidates = [zz for zz in range(za, zb + 1) if bp.get(xc, top_in, zz) == 0 and (xc, top_in, zz) not in occupied]
        if len(candidates) < ch.count:
            ctx.fail("DSL042", f"hall {m.id!r} 顶棚中线只有 {len(candidates)} 个空位，放不下 {ch.count} 盏吊灯", ch.line)
        for zz in _pick_even(candidates, ch.count):
            put(xc, top_in, zz, lamp_mat, ch.line)

    return {
        "id": m.id,
        "kind": "hall",
        "at": list(m.at),
        "size": list(m.size),
        "roof": spec.roof.kind,
        "roof_axis": spec.roof.axis or (("z" if d >= w else "x") if spec.roof.kind == "gable" else None),
        "top_y": top_y,
        "interior": {"x": [xa, xb], "y": [y + 1, top_in], "z": [za, zb]},
        "staircases": staircase_reports,
        "decor": {
            "bookshelves_columns": shelf_columns,
            "tables": spec.tables.count if spec.tables is not None else 0,
            "benches_rows": spec.benches.rows if spec.benches is not None else 0,
            "chandeliers": spec.chandeliers.count if spec.chandeliers is not None else 0,
            "planters": sum(p.count for p in spec.planters),
            "tapestries": sum(t.count for t in spec.tapestries),
        },
        "ornaments": {
            "buttresses": buttress_count,
            "buttresses_skipped": buttresses_skipped,
            "cornice_height": spec.walls.cornice_height if cornice_mat is not None else 0,
            "quoins": spec.walls.quoin_role is not None,
            "quoin_base": spec.walls.quoin_base_role is not None,
            "window_groups": len(spec.window_groups),
            "window_trim": any(win.trim_role is not None for win in spec.window_groups),
            "window_arches": any(win.arch for win in spec.window_groups),
            "window_hoods": hood_count,
            "oculi": spec.oculi.count if spec.oculi is not None else 0,
            "door_arch": spec.door is not None and spec.door.arch,
            "roof_eaves": spec.roof.eaves,
            "rose": spec.roof.rose_role is not None,
            "bargeboard": spec.roof.bargeboard_role is not None,
            "dormers": 2 * spec.roof.dormers,
            "dormer_crown": spec.roof.dormer_crown,
            "stringcourse": bool(spec.stringcourses),
            "stringcourse_level": spec.stringcourses[0].level if spec.stringcourses else 0,
            "stringcourses": len(spec.stringcourses),
            "stringcourse_levels": [sc.level for sc in spec.stringcourses],
            "pilasters": pilaster_count,
            "pilasters_skipped": pilasters_skipped,
            "pilaster_layouts": _pillar_layout_report(m, openings, spec.pilasters),
            "buttress_layouts": _pillar_layout_report(m, openings, spec.buttresses),
            "gable_relief": spec.gable_relief is not None,
            "gable_bands": 2 if spec.gable_relief is not None else 0,
            "gable_rose_frame": spec.gable_relief is not None and spec.gable_relief.ring_role is not None,
            "gable_arches": 4 if spec.gable_relief is not None and spec.gable_relief.arches_role is not None else 0,
            "gable_finial": spec.gable_relief is not None and spec.gable_relief.finial_role is not None,
        },
        "specs": _specs_report(spec),
    }


def _compile_tower(bp: Blueprint, spec: TowerSpec, ctx: _Collector) -> dict[str, Any]:
    m = spec.module
    assert spec.walls is not None and spec.roof is not None
    x, y, z = m.at
    w, wall_h, d = m.size
    t = spec.walls.thickness
    wall_mat = ctx.packed(spec.walls.role)
    trim_mat = ctx.packed(spec.walls.plinth_role) if spec.walls.plinth_role is not None else None
    cornice_mat = ctx.packed(spec.walls.cornice_role) if spec.walls.cornice_role is not None else None
    cornice_h = spec.walls.cornice_height if cornice_mat is not None else 0
    floor_mat = ctx.packed("floor") if "floor" in ctx.resolved else wall_mat
    bp.fill(x, y, z, x + w - 1, y, z + d - 1, floor_mat)
    _wall_bands(bp, x, y + 1, z, w, wall_h, d, t, wall_mat, trim_mat, spec.walls.plinth_height, y, cornice_mat, spec.walls.cornice_height)
    _decorate_walls(bp, m, spec.walls, ctx)
    openings = _opening_footprints(spec)
    for sc in spec.stringcourses:
        _add_stringcourse(bp, m, sc.level, ctx.packed(sc.role), openings)
    pilaster_count, pilasters_skipped = _add_pilasters(bp, m, spec.pilasters, ctx, openings)
    buttress_count, buttresses_skipped = _add_buttresses(bp, m, spec.buttresses, ctx, openings)
    hood_count = sum(_carve_windows(bp, m, win, t, ctx, cornice_height=cornice_h) for win in spec.window_groups)
    _carve_oculi(bp, m, spec.oculi, t, ctx)
    _carve_door(bp, m, spec.door, t, ctx)
    top_y = _compile_roof(bp, m, spec.roof, ctx, wall_mat)
    _, staircase_reports = _add_staircases(bp, m, spec.walls, spec.staircases, ctx, floor_mat)
    return {
        "id": m.id,
        "kind": "tower",
        "at": list(m.at),
        "size": list(m.size),
        "roof": spec.roof.kind,
        "roof_axis": None,
        "top_y": top_y,
        "staircases": staircase_reports,
        "ornaments": {
            "buttresses": buttress_count,
            "buttresses_skipped": buttresses_skipped,
            "cornice_height": spec.walls.cornice_height if cornice_mat is not None else 0,
            "quoins": spec.walls.quoin_role is not None,
            "quoin_base": spec.walls.quoin_base_role is not None,
            "window_groups": len(spec.window_groups),
            "window_trim": any(win.trim_role is not None for win in spec.window_groups),
            "window_arches": any(win.arch for win in spec.window_groups),
            "window_hoods": hood_count,
            "oculi": spec.oculi.count if spec.oculi is not None else 0,
            "door_arch": spec.door is not None and spec.door.arch,
            "roof_eaves": spec.roof.eaves,
            "ribs": spec.roof.ribs_role is not None,
            "stringcourse": bool(spec.stringcourses),
            "stringcourse_level": spec.stringcourses[0].level if spec.stringcourses else 0,
            "stringcourses": len(spec.stringcourses),
            "stringcourse_levels": [sc.level for sc in spec.stringcourses],
            "pilasters": pilaster_count,
            "pilasters_skipped": pilasters_skipped,
            "pilaster_layouts": _pillar_layout_report(m, openings, spec.pilasters),
            "buttress_layouts": _pillar_layout_report(m, openings, spec.buttresses),
        },
        "specs": _specs_report(spec),
    }


def _shared_wall_geometry(
    a: ModuleAST, ta: int, b: ModuleAST, tb: int
) -> tuple[str, int, int, int, int] | None:
    """Return (axis, wall_min, wall_max, tangent_lo, tangent_hi) for a shared wall."""
    ax0, _, az0 = a.at
    ax1, az1 = ax0 + a.size[0] - 1, az0 + a.size[2] - 1
    bx0, _, bz0 = b.at
    bx1, bz1 = bx0 + b.size[0] - 1, bz0 + b.size[2] - 1
    x_lo, x_hi = max(ax0, bx0), min(ax1, bx1)
    z_lo, z_hi = max(az0, bz0), min(az1, bz1)
    if ax1 + 1 == bx0 and z_lo <= z_hi:
        return ("x", ax1 - ta + 1, bx0 + tb - 1, z_lo, z_hi)
    if bx1 + 1 == ax0 and z_lo <= z_hi:
        return ("x", bx1 - tb + 1, ax0 + ta - 1, z_lo, z_hi)
    if az1 + 1 == bz0 and x_lo <= x_hi:
        return ("z", az1 - ta + 1, bz0 + tb - 1, x_lo, x_hi)
    if bz1 + 1 == az0 and x_lo <= x_hi:
        return ("z", bz1 - tb + 1, az0 + ta - 1, x_lo, x_hi)
    return None


def _resolve_openings(
    ast: ScriptAST, specs: list[ModuleSpec], ctx: _Collector
) -> list[OpeningGeometry]:
    by_id = {spec.module.id: spec for spec in specs}
    result: list[OpeningGeometry] = []
    for opening in ast.openings:
        a = by_id.get(opening.a)
        b = by_id.get(opening.b)
        if a is None or b is None:
            missing = opening.a if a is None else opening.b
            ctx.fail(
                "DSL041",
                f"opening {opening.id!r} 引用了不存在的模块 {missing!r}",
                opening.line,
                hint="opening 的 from/to 必须是已声明的 hall 或 tower 模块名",
            )
        assert a is not None and b is not None
        shared = _shared_wall_geometry(a.module, a.walls.thickness, b.module, b.walls.thickness)
        if shared is None:
            ctx.fail(
                "DSL041",
                f"opening {opening.id!r}（{opening.a} → {opening.b}）没有直接贴合的外墙："
                "两个模块必须在 x 或 z 方向相邻且切向有重叠",
                opening.line,
                hint="把两栋模块的网格外边界对齐到相邻 1 格（如 A.x+A.w == B.x），并保留切向重叠",
            )
        assert shared is not None
        axis, wall_min, wall_max, t_lo, t_hi = shared
        usable = [
            spec.module.size[1] - (spec.walls.cornice_height if spec.walls.cornice_role is not None else 0)
            for spec in (a, b)
        ]
        max_height = min(usable)
        width = opening.width if opening.width is not None else 5
        rise = (width - 1) // 2
        if opening.height is not None:
            height = opening.height
            if height > max_height:
                ctx.fail(
                    "DSL041",
                    f"opening {opening.id!r} 的 height {height} 超过共享墙可用净高 {max_height}",
                    opening.line,
                    hint=f"共享墙至少一侧的墙身/檐口只允许最多 {max_height} 格高开口；减小 height 或调整 cornice",
                )
        else:
            height = min(9, max_height)
        if opening.arch and height < max(3, rise + 2):
            ctx.fail(
                "DSL041",
                f"opening {opening.id!r} 宽 {width} 的拱形开口需要至少 {max(3, rise + 2)} 格高，当前为 {height}",
                opening.line,
                hint="增加 height，或取消 arch，或减小 width",
            )
        center = opening.center if opening.center is not None else (t_lo + t_hi) // 2
        start = center - width // 2
        end = center + width // 2
        if start <= t_lo or end >= t_hi:
            ctx.fail(
                "DSL041",
                f"opening {opening.id!r} 宽 {width} 无法放进共享墙重叠段 [{t_lo}, {t_hi}]："
                f"当前占据 [{start}, {end}]，两侧各需保留至少 1 格实心墙垛",
                opening.line,
                hint=f"调整 center 到 [{t_lo + width // 2 + 1}, {t_hi - width // 2 - 1}]，或减小 width/增大模块重叠",
            )
        trim_role = None
        if opening.trim_role is not None:
            trim_role = ctx.role(opening.trim_role, "structural", f"opening {opening.id!r} 的 trim", opening.line)
        result.append(
            OpeningGeometry(
                id=opening.id,
                a=opening.a,
                b=opening.b,
                axis=axis,
                wall_min=wall_min,
                wall_max=wall_max,
                start=start,
                end=end,
                base_y=1,
                height=height,
                arch=opening.arch,
                trim_role=trim_role,
                line=opening.line,
            )
        )
    return result


def _validate_routes(ast: ScriptAST, specs: list[ModuleSpec], ctx: _Collector) -> None:
    module_ids = {spec.module.id for spec in specs}
    stair_ids: set[str] = set()
    for spec in specs:
        for stair in spec.staircases:
            if stair.id in module_ids:
                ctx.fail(
                    "DSL041",
                    f"staircase {stair.id!r} 与已声明模块同名，route 目标会产生歧义",
                    stair.line,
                    hint="给楼梯换一个不与任何模块或其它楼梯重名的名称",
                )
            if stair.id in stair_ids:
                ctx.fail(
                    "DSL041",
                    f"staircase 名称 {stair.id!r} 重复；每条楼梯必须有唯一名称",
                    stair.line,
                    hint="给每条 staircase 换一个唯一名称，route 通过该名称指向它的上层平台",
                )
            stair_ids.add(stair.id)
    for route in ast.routes:
        for target in route.targets:
            if target not in module_ids and target not in stair_ids:
                ctx.fail(
                    "DSL041",
                    f"route {route.id!r} 的目标 {target!r} 既不是已声明模块，也不是 staircase 名称",
                    route.line,
                    hint="route 的目标必须是已声明的 hall/tower 模块名，或某条 staircase 的名称（验证可达其上层平台）",
                )


def _carve_opening(
    bp: Blueprint,
    opening: OpeningGeometry,
    trim_packed: int | None,
) -> int:
    cleared = 0
    rows = opening.rows()
    for y, lo, hi in rows:
        for tangent in range(lo, hi + 1):
            for layer in range(opening.wall_min, opening.wall_max + 1):
                cell = opening.cell(layer, tangent, y)
                if bp.get(*cell) != 0:
                    bp.set(*cell, None)
                    cleared += 1
    if trim_packed is not None:
        faces = (opening.wall_min, opening.wall_max)
        # Jamb strips, including the stepped edges of an arch.
        for y, lo, hi in rows:
            for tangent in (lo - 1, hi + 1):
                for layer in faces:
                    bp.set(*opening.cell(layer, tangent, y), trim_packed)
        # Lintel cap sits on the row immediately above the opening.
        top_y = opening.base_y + opening.height
        _, top_lo, top_hi = rows[-1]
        for tangent in range(top_lo - 1, top_hi + 2):
            for layer in faces:
                bp.set(*opening.cell(layer, tangent, top_y), trim_packed)
    return cleared


def _find_entrance(specs: list[ModuleSpec]) -> EntrancePoint | None:
    for spec in specs:
        door = spec.door
        if door is None:
            continue
        m = spec.module
        x, _, z = m.at
        w, d = m.size[0], m.size[2]
        # Doors are centred on their wall with the same floor-division rule as
        # _carve_door, so the exterior approach cell is exactly outside it.
        if door.side == "south":
            feet = (x + (w - door.width) // 2 + door.width // 2, 1, z + d)
        elif door.side == "north":
            feet = (x + (w - door.width) // 2 + door.width // 2, 1, z - 1)
        elif door.side == "east":
            feet = (x + w, 1, z + (d - door.width) // 2 + door.width // 2)
        else:
            feet = (x - 1, 1, z + (d - door.width) // 2 + door.width // 2)
        return EntrancePoint(module=m.id, side=door.side, feet=feet)
    return None


def _module_accesses(specs: list[ModuleSpec]) -> list[ModuleAccess]:
    result: list[ModuleAccess] = []
    for spec in specs:
        m = spec.module
        x, _, z = m.at
        w, h, d = m.size
        t = spec.walls.thickness
        cornice = spec.walls.cornice_height if spec.walls.cornice_role is not None else 0
        result.append(
            ModuleAccess(
                id=m.id,
                kind="hall" if isinstance(spec, HallSpec) else "tower",
                interior=(x + t, x + w - 1 - t, 1, h - 1 - cornice, z + t, z + d - 1 - t),
            )
        )
    return result


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def compile_script(source: str, budgets: DSLBudgets | None = None) -> CompileResult:
    """Compile DSL text into a dense Blueprint and a deterministic JSON report."""
    budgets = budgets or DSLBudgets()
    ast = parse_script(source, budgets)
    resolved = _validate_palette(ast)
    ctx = _Collector(resolved)
    try:
        specs = _parse_specs(ast, ctx, budgets)
    except _Abort:
        specs = []
    if ctx.diags:
        raise DSLCompileError(ctx.diags)
    if not specs or any(s.top_y == 0 for s in specs):
        raise DSLCompileError([Diagnostic("DSL010", "没有可编译的模块；请检查模块声明和必需命令")])
    staircase_count = sum(len(spec.staircases) for spec in specs)
    if staircase_count > budgets.max_staircases:
        raise DSLCompileError(
            [
                Diagnostic(
                    "DSL060",
                    f"楼梯总数 {staircase_count} 超过当前档位预算 {budgets.max_staircases}",
                    hint="减少楼梯数量，或等待后续更大预算档",
                )
            ]
        )
    max_top = max(s.top_y for s in specs)
    bp = Blueprint(ast.site.width, max_top + 1, ast.site.depth, y_min=0)
    module_reports: list[dict[str, Any]] = []
    navigation_report: dict[str, Any] | None = None
    nav_diags: list[Diagnostic] = []
    cleared_by_opening: dict[str, int] = {}
    try:
        # Site ground and paths.
        bp.fill(0, 0, 0, ast.site.width - 1, 0, ast.site.depth - 1, ctx.packed(ast.site.ground_role))
        for p in ast.site.paths:
            xa, za, xb, zb = _expanded_path(p)
            bp.fill(xa, 0, za, xb, 0, zb, ctx.packed(p.role))
        for spec in specs:
            if isinstance(spec, HallSpec):
                module_reports.append(_compile_hall(bp, spec, ctx))
            else:
                module_reports.append(_compile_tower(bp, spec, ctx))
        # Shared-wall openings are a post-pass: both modules have already
        # built their walls, windows, decorations and furniture.  The opening
        # is authoritative for its voxel volume; the navigation check then
        # verifies that the resulting passage and declared routes are usable.
        opening_geoms = _resolve_openings(ast, specs, ctx)
        _validate_routes(ast, specs, ctx)
        for opening in opening_geoms:
            trim_packed = ctx.packed(opening.trim_role) if opening.trim_role is not None else None
            cleared_by_opening[opening.id] = _carve_opening(bp, opening, trim_packed)
        stair_accesses = [
            StaircaseAccess(
                id=stair.id,
                module=spec.module.id,
                top=_stair_top_feet(spec.module, stair),
            )
            for spec in specs
            for stair in spec.staircases
        ]
        navigation_report, nav_diags = validate_navigation(
            bp,
            JAVA_1_12_2,
            _module_accesses(specs),
            opening_geoms,
            ast.routes,
            _find_entrance(specs),
            staircases=stair_accesses,
        )
    except _Abort:
        pass
    if ctx.diags:
        raise DSLCompileError(ctx.diags)
    if nav_diags:
        raise DSLCompileError(nav_diags)
    assert navigation_report is not None
    for opening_report in navigation_report["openings"]:
        opening_report["cleared_blocks"] = cleared_by_opening.get(opening_report["id"], 0)
    non_air = bp.non_air()
    if non_air > budgets.max_non_air:
        raise DSLCompileError(
            [
                Diagnostic(
                    "DSL060",
                    f"生成的非空方块 {non_air} 超过当前档位预算 {budgets.max_non_air}",
                    hint="减少模块体量、装饰数量，或等待后续更大预算档",
                )
            ]
        )
    counts = bp.counts()
    bounds = bp.bounds()
    materials = [
        {"name": name, "display": palette.display_name(name), "count": int(count)}
        for name, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "dsl_version": DSL_VERSION,
        "script": {"name": ast.name},
        "budgets": asdict(budgets),
        "blueprint": {
            "size": [bp.sx, bp.sy, bp.sz],
            "y_min": bp.y_min,
            "non_air": non_air,
            "bounds": list(bounds) if bounds is not None else None,
        },
        "site": {
            "width": ast.site.width,
            "depth": ast.site.depth,
            "ground": ast.site.ground_role,
            "paths": [
                {
                    "from": [p.x0, 0, p.z0],
                    "to": [p.x1, 0, p.z1],
                    "width": p.width,
                    "material": p.role,
                }
                for p in ast.site.paths
            ],
        },
        "palette": {
            role: {
                "material": r.material,
                "display": palette.display_name(r.material),
                "category": r.category,
            }
            for role, r in resolved.items()
        },
        "modules": module_reports,
        "materials": materials,
        "navigation": navigation_report,
    }
    return CompileResult(bp, report, ast, [])


def compile_file(path: str | Path, budgets: DSLBudgets | None = None) -> CompileResult:
    p = Path(path)
    try:
        source = p.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise DSLCompileError([Diagnostic("DSL001", f"无法读取脚本文件：{exc}")]) from exc
    return compile_script(source, budgets)


def validate_script(source: str, budgets: DSLBudgets | None = None) -> list[Diagnostic]:
    """Return diagnostics; an empty list means the script compiles within budget."""
    try:
        compile_script(source, budgets)
        return []
    except DSLCompileError as exc:
        return list(exc.diagnostics)
