"""Core types for MC-Builder's constrained Blueprint DSL v1.

The DSL is data, not executable code.  This module intentionally contains no
filesystem, network or dynamic-evaluation helpers.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


DSL_VERSION = 1
REPORT_SCHEMA = "mc-builder.blueprint-dsl-report/1"


@dataclass(frozen=True)
class Diagnostic:
    """One machine-readable compiler diagnostic."""

    code: str
    message: str
    line: int | None = None
    column: int | None = None
    hint: str | None = None

    def format(self) -> str:
        where = f"第 {self.line} 行" if self.line else "全局"
        text = f"{self.code} {where}：{self.message}"
        if self.hint:
            text += f"（{self.hint}）"
        return text

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "line": self.line,
            "column": self.column,
            "hint": self.hint,
        }


class DSLCompileError(ValueError):
    """Raised when a script cannot be parsed, validated or compiled."""

    def __init__(self, diagnostics: list[Diagnostic]):
        self.diagnostics = list(diagnostics)
        super().__init__("\n".join(d.format() for d in self.diagnostics))


@dataclass(frozen=True)
class DSLBudgets:
    """Resource bounds for the first (T1 small/medium) DSL tier.

    They are deliberately conservative.  Larger tiers should introduce their
    own explicit budget profiles after dense benchmarks, not silently relax
    validation.
    """

    max_script_chars: int = 65_536
    max_statements: int = 600
    max_site_width: int = 96
    max_site_depth: int = 96
    max_modules: int = 8
    max_paths: int = 4
    max_openings: int = 8
    max_routes: int = 4
    max_staircases: int = 8
    max_non_air: int = 60_000
    max_hall_width: int = 64
    max_hall_depth: int = 64
    max_wall_height: int = 24
    max_tower_width: int = 24
    max_tower_height: int = 48
    world_max_y: int = 255


@dataclass(frozen=True)
class Token:
    kind: str
    value: str | int
    line: int
    column: int

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "value": self.value}


@dataclass
class Statement:
    """A line-level AST node. ``children`` is not None for a ``{ ... }`` block."""

    keyword: str
    args: tuple[Token, ...]
    line: int
    children: list["Statement"] | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "keyword": self.keyword,
            "args": [token.to_dict() for token in self.args],
            "line": self.line,
        }
        if self.children is not None:
            data["children"] = [child.to_dict() for child in self.children]
        return data


@dataclass(frozen=True)
class PaletteEntry:
    role: str
    material: str
    line: int


@dataclass(frozen=True)
class PathAST:
    x0: int
    z0: int
    x1: int
    z1: int
    width: int
    role: str
    line: int


@dataclass
class SiteAST:
    width: int
    depth: int
    ground_role: str
    ground_line: int
    paths: list[PathAST]
    line: int


@dataclass
class ModuleAST:
    kind: str
    id: str
    at: tuple[int, int, int]
    size: tuple[int, int, int]
    commands: list[Statement]
    line: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "id": self.id,
            "at": list(self.at),
            "size": list(self.size),
            "line": self.line,
            "commands": [command.to_dict() for command in self.commands],
        }


@dataclass(frozen=True)
class OpeningAST:
    """A high-level, traversable passage through a shared module wall."""

    id: str
    a: str
    b: str
    center: int | None
    width: int | None
    height: int | None
    arch: bool
    trim_role: str | None
    line: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "from": self.a,
            "to": self.b,
            "center": self.center,
            "width": self.width,
            "height": self.height,
            "arch": self.arch,
            "trim": self.trim_role,
            "line": self.line,
        }


@dataclass(frozen=True)
class RouteAST:
    """A declared reachability requirement from the exterior entrance."""

    id: str
    start: str
    targets: tuple[str, ...]
    line: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "from": self.start,
            "targets": list(self.targets),
            "line": self.line,
        }


@dataclass
class ScriptAST:
    name: str
    version: int
    palette: dict[str, PaletteEntry]
    palette_line: int
    site: SiteAST
    modules: list[ModuleAST]
    line: int
    openings: list[OpeningAST] = field(default_factory=list)
    routes: list[RouteAST] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dsl_version": self.version,
            "script": {"name": self.name, "line": self.line},
            "palette": {
                role: {"material": entry.material, "line": entry.line}
                for role, entry in self.palette.items()
            },
            "site": {
                "width": self.site.width,
                "depth": self.site.depth,
                "ground": self.site.ground_role,
                "line": self.site.line,
                "paths": [
                    {
                        "from": [p.x0, 0, p.z0],
                        "to": [p.x1, 0, p.z1],
                        "width": p.width,
                        "material": p.role,
                        "line": p.line,
                    }
                    for p in self.site.paths
                ],
            },
            "modules": [module.to_dict() for module in self.modules],
            "openings": [opening.to_dict() for opening in self.openings],
            "routes": [route.to_dict() for route in self.routes],
        }


@dataclass
class CompileResult:
    blueprint: Any
    report: dict[str, Any]
    ast: ScriptAST
    diagnostics: list[Diagnostic] = field(default_factory=list)
