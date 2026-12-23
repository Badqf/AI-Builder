"""Target-aware traversal checks for Blueprint DSL v1.

This module is deliberately independent from the DSL parser/compiler.  It
works on a dense :class:`Blueprint` and a small movement profile, so the same
checker can validate compiled scripts, hand-authored blueprints or future
world-imported voxel data.

The target profile models vanilla Minecraft Java 1.12.2 movement for
full-cube blocks and straight bottom stairs: a player is 0.6 blocks wide and
1.8 blocks tall (therefore two empty blocks are needed above a support), can
jump up one block and can safely step down up to three blocks.  Generated
staircases place one ascending stair per consecutive voxel level; the BFS
climbs them as half-block treads with one-block feet states on their high
sides.  Slabs, fences, water and source-level entity dimensions remain
outside this checker.
"""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
from typing import Any

from dsl_core import Diagnostic, OpeningAST, RouteAST


@dataclass(frozen=True)
class MovementProfile:
    id: str
    minecraft_version: str
    scope: str
    collision_model: str
    player_width: float
    player_height: float
    required_headroom: int
    max_step_up: int
    max_drop: int


JAVA_1_12_2 = MovementProfile(
    id="minecraft-java-1.12.2-vanilla",
    minecraft_version="1.12.2",
    scope="vanilla",
    collision_model="full_cube_blocks_and_straight_stairs",
    player_width=0.6,
    player_height=1.8,
    required_headroom=2,
    max_step_up=1,
    max_drop=3,
)


@dataclass(frozen=True)
class OpeningGeometry:
    """Resolved voxel geometry of one shared-wall opening."""

    id: str
    a: str
    b: str
    axis: str
    wall_min: int
    wall_max: int
    start: int
    end: int
    base_y: int
    height: int
    arch: bool
    trim_role: str | None
    line: int

    @property
    def width(self) -> int:
        return self.end - self.start + 1

    @property
    def center_tangent(self) -> int:
        return self.start + self.width // 2

    def rows(self) -> list[tuple[int, int, int]]:
        """Return ``(y, tangent_lo, tangent_hi)`` for each carved row."""
        rise = (self.width - 1) // 2
        result: list[tuple[int, int, int]] = []
        for dy in range(self.height):
            inset = max(0, dy - (self.height - 1 - rise)) if self.arch else 0
            result.append((self.base_y + dy, self.start + inset, self.end - inset))
        return result

    def cell(self, layer: int, tangent: int, y: int) -> tuple[int, int, int]:
        if self.axis == "x":
            return (layer, y, tangent)
        return (tangent, y, layer)

    def center_cell(self, y: int) -> tuple[int, int, int]:
        return self.cell(self.wall_min, self.center_tangent, y)

    def to_report(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "from": self.a,
            "to": self.b,
            "wall_axis": self.axis,
            "wall_range": [self.wall_min, self.wall_max],
            "span": [self.start, self.end],
            "width": self.width,
            "floor_y": self.base_y - 1,
            "base_y": self.base_y,
            "height": self.height,
            "arch": self.arch,
            "trim": self.trim_role,
        }


@dataclass(frozen=True)
class ModuleAccess:
    id: str
    kind: str
    # Inclusive interior bounds: x0, x1, y0, y1, z0, z1.
    interior: tuple[int, int, int, int, int, int]

    def contains(self, state: tuple[int, int, int]) -> bool:
        x, y, z = state
        x0, x1, y0, y1, z0, z1 = self.interior
        return x0 <= x <= x1 and y0 <= y <= y1 and z0 <= z <= z1


@dataclass(frozen=True)
class EntrancePoint:
    module: str
    side: str
    feet: tuple[int, int, int]

    def to_dict(self) -> dict[str, Any]:
        return {"module": self.module, "side": self.side, "feet": list(self.feet)}


@dataclass(frozen=True)
class StaircaseAccess:
    """Walkable upper-landing feet cells of one declared staircase."""

    id: str
    module: str
    top: tuple[tuple[int, int, int], ...]

    def contains(self, state: tuple[int, int, int]) -> bool:
        return state in self.top


def _inside(bp: Any, x: int, y: int, z: int) -> bool:
    return bool(bp.inside(x, y, z))


def _solid(bp: Any, x: int, y: int, z: int) -> bool:
    return _inside(bp, x, y, z) and bp.get(x, y, z) != 0


def _air(bp: Any, x: int, y: int, z: int) -> bool:
    return _inside(bp, x, y, z) and bp.get(x, y, z) == 0


def _clear_column(bp: Any, x: int, y: int, z: int, count: int) -> bool:
    return all(_air(bp, x, y + offset, z) for offset in range(count))


def _can_stand(bp: Any, profile: MovementProfile, state: tuple[int, int, int]) -> bool:
    x, y, z = state
    return _solid(bp, x, y - 1, z) and _clear_column(bp, x, y, z, profile.required_headroom)


def _explore(
    bp: Any,
    profile: MovementProfile,
    start: tuple[int, int, int],
) -> tuple[dict[tuple[int, int, int], tuple[int, int, int] | None], list[tuple[int, int, int]]]:
    """Breadth-first walk over supported feet positions."""
    pred: dict[tuple[int, int, int], tuple[int, int, int] | None] = {start: None}
    order: list[tuple[int, int, int]] = []
    if not _can_stand(bp, profile, start):
        return pred, order
    queue: deque[tuple[int, int, int]] = deque([start])
    order.append(start)
    while queue:
        state = queue.popleft()
        x, y, z = state
        for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, nz = x + dx, z + dz
            candidates: list[tuple[int, int, int]] = []
            # Walk straight ahead on the same floor.
            if _can_stand(bp, profile, (nx, y, nz)):
                candidates.append((nx, y, nz))
            # Jump up one full block: the source needs headroom for the jump,
            # and the destination needs a solid step plus two air blocks.
            if profile.max_step_up >= 1 and _clear_column(bp, x, y, z, profile.required_headroom + 1):
                up = (nx, y + 1, nz)
                if _solid(bp, nx, y, nz) and _can_stand(bp, profile, up):
                    candidates.append(up)
            # Step off a ledge and fall onto a lower supported floor.
            for drop in range(1, profile.max_drop + 1):
                down = (nx, y - drop, nz)
                vertical_clearance = y + profile.required_headroom - down[1]
                if _can_stand(bp, profile, down) and _clear_column(bp, nx, down[1], nz, vertical_clearance):
                    candidates.append(down)
            for nxt in candidates:
                if nxt not in pred:
                    pred[nxt] = state
                    order.append(nxt)
                    queue.append(nxt)
    return pred, order


def _path_to(
    pred: dict[tuple[int, int, int], tuple[int, int, int] | None],
    goal: tuple[int, int, int],
) -> list[list[int]]:
    path: list[list[int]] = []
    current: tuple[int, int, int] | None = goal
    while current is not None:
        path.append([current[0], current[1], current[2]])
        current = pred[current]
    path.reverse()
    return path


def validate_navigation(
    bp: Any,
    profile: MovementProfile,
    modules: list[ModuleAccess],
    openings: list[OpeningGeometry],
    routes: list[RouteAST],
    entrance: EntrancePoint | None,
    staircases: list[StaircaseAccess] | tuple[StaircaseAccess, ...] = (),
) -> tuple[dict[str, Any], list[Diagnostic]]:
    """Check opening clearance and declared routes from the exterior door.

    Returns ``(navigation_report, diagnostics)``.  The report is also produced
    for failed checks so callers/tests can inspect exact blocked coordinates.
    """
    diagnostics: list[Diagnostic] = []
    opening_reports: list[dict[str, Any]] = []
    for opening in openings:
        report = opening.to_report()
        status = "passed"
        blocked_at: list[int] | None = None
        if opening.height < profile.required_headroom:
            status = "insufficient_headroom"
            cell = opening.center_cell(opening.base_y)
            diagnostics.append(
                Diagnostic(
                    "DSL043",
                    f"opening {opening.id!r}（{opening.a} → {opening.b}）净空不足：高 {opening.height} 格，"
                    f"{profile.id} 需要至少 {profile.required_headroom} 格头脚净空；中心坐标 {cell}",
                    opening.line,
                    hint="把 opening height 提高到至少 2；默认高度 9 会按两栋墙的可用净高自动收口",
                )
            )
        else:
            tangent = opening.center_tangent
            for layer in range(opening.wall_min, opening.wall_max + 1):
                support = opening.cell(layer, tangent, opening.base_y - 1)
                if not _solid(bp, *support):
                    status = "missing_support"
                    blocked_at = list(support)
                    diagnostics.append(
                        Diagnostic(
                            "DSL043",
                            f"opening {opening.id!r}（{opening.a} → {opening.b}）中心通道缺少地面支撑："
                            f"坐标 {support} 不是实心方块",
                            opening.line,
                            hint="保留共享墙底部连续地面；不要在开口内挖掉 y=0 地板",
                        )
                    )
                    break
                for offset in range(profile.required_headroom):
                    cell = opening.cell(layer, tangent, opening.base_y + offset)
                    if not _air(bp, *cell):
                        status = "blocked"
                        blocked_at = list(cell)
                        diagnostics.append(
                            Diagnostic(
                                "DSL043",
                                f"opening {opening.id!r}（{opening.a} → {opening.b}）被封堵："
                                f"中心通道坐标 {cell} 不是空气（{profile.required_headroom} 格净高要求）",
                                opening.line,
                                hint="移开挡住共享墙开口的方块；开口必须在整段墙厚内保持至少 2 格净空，"
                                "家具、装饰或后加墙体都不得封死通道",
                            )
                        )
                        break
                if status != "passed":
                    break
        report["clearance"] = status
        report["blocked_at"] = blocked_at
        opening_reports.append(report)

    module_map = {module.id: module for module in modules}
    staircase_map = {stair.id: stair for stair in staircases}
    route_reports: list[dict[str, Any]] = []
    pred: dict[tuple[int, int, int], tuple[int, int, int] | None] = {}
    order: list[tuple[int, int, int]] = []
    if routes:
        if entrance is None:
            for route in routes:
                diagnostics.append(
                    Diagnostic(
                        "DSL041",
                        f"route {route.id!r} 声明从 entrance 出发，但没有任何模块带外部 door",
                        route.line,
                        hint="给临街主立面加一个 door，或删除 route 声明",
                    )
                )
                route_reports.append(
                    {"id": route.id, "from": route.start, "targets": [
                        {
                            "id": target,
                            "kind": "module" if target in module_map else ("staircase" if target in staircase_map else None),
                            "reachable": False,
                            "steps": None,
                            "path": [],
                        }
                        for target in route.targets
                    ]}
                )
        else:
            pred, order = _explore(bp, profile, entrance.feet)
            if not order:
                diagnostics.append(
                    Diagnostic(
                        "DSL044",
                        f"入口外侧起点 {entrance.feet}（{entrance.module} 的 {entrance.side} 门）无法站立："
                        f"需要下方实心支撑和脚、头共 {profile.required_headroom} 格空气",
                        routes[0].line,
                        hint="确保门外有落地地面和至少 2 格净空，且入口没有被方块堵住",
                    )
                )
    for route in routes:
        target_reports: list[dict[str, Any]] = []
        for target in route.targets:
            module = module_map.get(target)
            staircase = staircase_map.get(target)
            if module is None and staircase is None:
                diagnostics.append(
                    Diagnostic(
                        "DSL041",
                        f"route {route.id!r} 的目标 {target!r} 不是已声明的模块或 staircase",
                        route.line,
                        hint="目标必须是已声明的 hall/tower 模块名，或 staircase 名称",
                    )
                )
                target_reports.append({"id": target, "kind": None, "reachable": False, "steps": None, "path": []})
                continue
            if module is not None:
                goal = next((state for state in order if module.contains(state)), None)
                kind = "module"
                goal_desc = f"模块 {target!r}（{module.kind}）"
            else:
                assert staircase is not None
                top = set(staircase.top)
                goal = next((state for state in order if state in top), None)
                kind = "staircase"
                goal_desc = f"楼梯 {target!r} 的上层平台"
            if goal is None:
                start_desc = f"入口起点 {entrance.feet}" if entrance is not None else "入口"
                diagnostics.append(
                    Diagnostic(
                        "DSL044",
                        f"route {route.id!r} 从 {route.start} 无法到达{goal_desc}："
                        f"{start_desc}，已探索 {len(order)} 个可站立格，目标内未发现可达落点",
                        route.line,
                        hint="检查入口门洞、共享墙 opening 与楼梯落脚点是否被封堵或净空不足；"
                        "确认通道至少留有 2 格高、支撑完整，楼梯前方可进入且家具没有堵住路线",
                    )
                )
                target_reports.append({"id": target, "kind": kind, "reachable": False, "steps": None, "path": []})
            else:
                path = _path_to(pred, goal)
                target_reports.append(
                    {"id": target, "kind": kind, "reachable": True, "steps": len(path) - 1, "path": path}
                )
        route_reports.append({"id": route.id, "from": route.start, "targets": target_reports})

    if not routes:
        status = "not_requested"
    else:
        passed = bool(route_reports) and all(
            target["reachable"] for route in route_reports for target in route["targets"]
        )
        status = "passed" if passed else "failed"
    report = {
        "status": status,
        "profile": asdict(profile),
        "entrance": entrance.to_dict() if entrance is not None else None,
        "openings": opening_reports,
        "routes": route_reports,
    }
    return report, diagnostics
