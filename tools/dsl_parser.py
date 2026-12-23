"""Tokenizer, line-level tree builder and parser for Blueprint DSL v1.

The parser is deliberately small and dependency-free.  It produces plain AST
objects; it never executes source text.
"""
from __future__ import annotations

from pathlib import Path

from dsl_core import (
    DSL_VERSION,
    DSLBudgets,
    DSLCompileError,
    Diagnostic,
    ModuleAST,
    OpeningAST,
    PaletteEntry,
    PathAST,
    RouteAST,
    ScriptAST,
    SiteAST,
    Statement,
    Token,
)


_PUNCTUATION = {"{", "}", "(", ")", ",", "="}


def _diag(
    code: str,
    message: str,
    line: int | None = None,
    column: int | None = None,
    hint: str | None = None,
) -> DSLCompileError:
    return DSLCompileError([Diagnostic(code, message, line, column, hint)])


def _tokenize_line(raw: str, line_no: int) -> list[Token]:
    tokens: list[Token] = []
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "#":
            break
        col = i + 1
        if ch in _PUNCTUATION:
            tokens.append(Token(ch, ch, line_no, col))
            i += 1
            continue
        if ch == '"':
            j = i + 1
            buf: list[str] = []
            closed = False
            while j < n:
                c = raw[j]
                if c == "\\":
                    if j + 1 >= n:
                        break
                    nxt = raw[j + 1]
                    if nxt not in ('"', "\\"):
                        raise _diag(
                            "DSL001",
                            f"字符串中的转义 \\{nxt} 不受支持",
                            line_no,
                            j + 1,
                            "只支持 \\\" 和 \\\\",
                        )
                    buf.append(nxt)
                    j += 2
                    continue
                if c == '"':
                    closed = True
                    j += 1
                    break
                buf.append(c)
                j += 1
            if not closed:
                raise _diag("DSL001", "字符串缺少结束的双引号", line_no, col)
            tokens.append(Token("STRING", "".join(buf), line_no, col))
            i = j
            continue
        if ch.isdigit() or (ch == "-" and i + 1 < n and raw[i + 1].isdigit()):
            j = i + 1
            while j < n and raw[j].isdigit():
                j += 1
            tokens.append(Token("INT", int(raw[i:j]), line_no, col))
            i = j
            continue
        if ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (raw[j].isalnum() or raw[j] == "_"):
                j += 1
            tokens.append(Token("IDENT", raw[i:j], line_no, col))
            i = j
            continue
        raise _diag("DSL001", f"无法识别的字符 {ch!r}", line_no, col)
    return tokens


def _build_tree(source: str, budgets: DSLBudgets) -> list[Statement]:
    if not isinstance(source, str):
        raise _diag("DSL001", "脚本必须是文本")
    if len(source) > budgets.max_script_chars:
        raise _diag(
            "DSL060",
            f"脚本长度 {len(source)} 字符超过预算 {budgets.max_script_chars}",
            None,
            None,
            "拆分或精简脚本；不要通过删除注释以外的方式绕过预算",
        )
    root: list[Statement] = []
    stack: list[list[Statement]] = [root]
    open_lines: list[int] = []
    count = 0
    for line_no, raw in enumerate(source.replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1):
        tokens = _tokenize_line(raw, line_no)
        if not tokens:
            continue
        if tokens[0].kind == "}":
            if len(tokens) != 1:
                raise _diag("DSL001", "右花括号必须独占一行", line_no, tokens[0].column)
            if len(stack) == 1:
                raise _diag("DSL001", "多余的右花括号 }", line_no, tokens[0].column)
            stack.pop()
            open_lines.pop()
            continue
        close_idx = [i for i, t in enumerate(tokens) if t.kind == "}"]
        if close_idx:
            raise _diag("DSL001", "右花括号必须独占一行", line_no, tokens[close_idx[0]].column)
        open_idx = [i for i, t in enumerate(tokens) if t.kind == "{"]
        if tokens[0].kind != "IDENT":
            raise _diag("DSL001", "语句必须以关键字开头", line_no, tokens[0].column)
        count += 1
        if count > budgets.max_statements:
            raise _diag(
                "DSL060",
                f"语句数量超过预算 {budgets.max_statements}",
                line_no,
                tokens[0].column,
            )
        if open_idx:
            if open_idx != [len(tokens) - 1]:
                raise _diag(
                    "DSL001",
                    "左花括号 { 必须位于行末，且一行只能开始一个块",
                    line_no,
                    tokens[open_idx[0]].column,
                )
            header = tokens[:-1]
            node = Statement(str(header[0].value), tuple(header[1:]), line_no, [])
            stack[-1].append(node)
            stack.append(node.children)  # type: ignore[arg-type]
            open_lines.append(line_no)
        else:
            stack[-1].append(Statement(str(tokens[0].value), tuple(tokens[1:]), line_no))
    if len(stack) != 1:
        raise _diag(
            "DSL001",
            f"第 {open_lines[-1]} 行开始的块没有闭合，缺少 }}",
            open_lines[-1],
        )
    return root


def _need(tokens: tuple[Token, ...] | list[Token], i: int, what: str, line: int) -> Token:
    if i >= len(tokens):
        raise _diag("DSL001", f"此处缺少 {what}", line)
    return tokens[i]


def _ident(tokens: tuple[Token, ...] | list[Token], i: int, what: str, line: int) -> str:
    tok = _need(tokens, i, what, line)
    if tok.kind != "IDENT":
        raise _diag("DSL001", f"此处需要 {what}，实际是 {tok.value!r}", line, tok.column)
    return str(tok.value)


def _int(tokens: tuple[Token, ...] | list[Token], i: int, what: str, line: int) -> int:
    tok = _need(tokens, i, what, line)
    if tok.kind != "INT":
        raise _diag("DSL001", f"此处需要 {what}（整数），实际是 {tok.value!r}", line, tok.column)
    return int(tok.value)


def _symbol(tokens: tuple[Token, ...] | list[Token], i: int, symbol: str, line: int) -> Token:
    tok = _need(tokens, i, f"符号 {symbol}", line)
    if tok.kind != symbol:
        raise _diag("DSL001", f"此处需要 {symbol}，实际是 {tok.value!r}", line, tok.column)
    return tok


def _end(tokens: tuple[Token, ...] | list[Token], used: int, line: int, usage: str) -> None:
    if used != len(tokens):
        tok = tokens[used]
        raise _diag("DSL001", f"多余的内容 {tok.value!r}；正确写法：{usage}", line, tok.column)


def _parse_script_header(stmt: Statement) -> tuple[str, int]:
    args = stmt.args
    usage = 'script "脚本标题" version 1'
    if len(args) != 3 or args[0].kind != "STRING":
        raise _diag("DSL001", f"script 写法错误；正确写法：{usage}", stmt.line)
    name = str(args[0].value).strip()
    if not name or len(name) > 64:
        raise _diag("DSL012", "脚本标题必须为 1–64 个字符", stmt.line, args[0].column)
    if args[1].kind != "IDENT" or args[1].value != "version" or args[2].kind != "INT":
        raise _diag("DSL001", f"script 写法错误；正确写法：{usage}", stmt.line, args[1].column)
    version = int(args[2].value)
    if version != DSL_VERSION:
        raise _diag(
            "DSL003",
            f"不支持的 DSL 版本 {version}；当前只支持 version {DSL_VERSION}",
            stmt.line,
            args[2].column,
        )
    return name, version


def _parse_palette(block: Statement, budgets: DSLBudgets) -> dict[str, PaletteEntry]:
    entries: dict[str, PaletteEntry] = {}
    for child in block.children or []:
        if child.children is not None:
            raise _diag("DSL001", "palette 内不支持嵌套块", child.line)
        usage = "角色 = 材料名"
        args = child.args
        if len(args) != 2 or args[0].kind != "=" or args[1].kind != "IDENT":
            raise _diag("DSL001", f"palette 条目写法错误；正确写法：{usage}", child.line)
        role = str(child.keyword)
        material = str(args[1].value)
        if role in entries:
            raise _diag(
                "DSL011",
                f"角色 {role!r} 在第 {entries[role].line} 行已经定义",
                child.line,
            )
        entries[role] = PaletteEntry(role, material, child.line)
    if not entries:
        raise _diag("DSL010", "palette 不能为空，至少定义一个颜色角色", block.line)
    return entries


def _parse_point(args: tuple[Token, ...], i: int, line: int) -> tuple[tuple[int, int, int], int]:
    _symbol(args, i, "(", line)
    x = _int(args, i + 1, "x 坐标", line)
    _symbol(args, i + 2, ",", line)
    y = _int(args, i + 3, "y 坐标", line)
    _symbol(args, i + 4, ",", line)
    z = _int(args, i + 5, "z 坐标", line)
    _symbol(args, i + 6, ")", line)
    return (x, y, z), i + 7


def _parse_site(block: Statement, budgets: DSLBudgets) -> SiteAST:
    usage = "site 宽 x 深 { ... }"
    args = block.args
    if len(args) != 3 or args[0].kind != "INT" or args[1].kind != "IDENT" or args[1].value.lower() != "x" or args[2].kind != "INT":
        raise _diag("DSL001", f"site 写法错误；正确写法：{usage}", block.line)
    width, depth = int(args[0].value), int(args[2].value)
    if width <= 0 or depth <= 0:
        raise _diag("DSL012", "site 宽和深必须是正整数", block.line)
    if width > budgets.max_site_width or depth > budgets.max_site_depth:
        raise _diag(
            "DSL060",
            f"site {width} x {depth} 超过当前档位上限 {budgets.max_site_width} x {budgets.max_site_depth}",
            block.line,
            hint="当前是 T1 小/中型档；更大规模留给后续分块预算档",
        )
    ground_role: str | None = None
    ground_line = block.line
    paths: list[PathAST] = []
    for child in block.children or []:
        if child.children is not None:
            raise _diag("DSL001", "site 内不支持嵌套块", child.line)
        cargs = child.args
        if child.keyword == "ground":
            if len(cargs) != 2 or cargs[0].kind != "=" or cargs[1].kind != "IDENT":
                raise _diag("DSL001", "ground 写法应为：ground = 角色名", child.line)
            if ground_role is not None:
                raise _diag("DSL011", f"ground 已在第 {ground_line} 行定义", child.line)
            ground_role = str(cargs[1].value)
            ground_line = child.line
            continue
        if child.keyword == "path":
            path_usage = "path from (x, 0, z) to (x, 0, z) width 奇数 material 角色名"
            try:
                i = 0
                if _ident(cargs, i, "from", child.line) != "from":
                    raise _diag("DSL001", f"path 写法错误；正确写法：{path_usage}", child.line)
                (x0, y0, z0), i = _parse_point(cargs, i + 1, child.line)
                if _ident(cargs, i, "to", child.line) != "to":
                    raise _diag("DSL001", f"path 写法错误；正确写法：{path_usage}", child.line)
                (x1, y1, z1), i = _parse_point(cargs, i + 1, child.line)
                if _ident(cargs, i, "width", child.line) != "width":
                    raise _diag("DSL001", f"path 写法错误；正确写法：{path_usage}", child.line)
                width_px = _int(cargs, i + 1, "path 宽度", child.line)
                i += 2
                if _ident(cargs, i, "material", child.line) != "material":
                    raise _diag("DSL001", f"path 写法错误；正确写法：{path_usage}", child.line)
                role = _ident(cargs, i + 1, "path 材料角色", child.line)
                _end(cargs, i + 2, child.line, path_usage)
            except DSLCompileError:
                raise
            if y0 != 0 or y1 != 0:
                raise _diag("DSL012", "path 目前只支持铺在地面 y=0", child.line)
            if x0 != x1 and z0 != z1:
                raise _diag("DSL012", "path 目前只支持水平或垂直的直线", child.line)
            if x0 == x1 and z0 == z1:
                raise _diag("DSL012", "path 起点和终点不能相同", child.line)
            if width_px < 1 or width_px > 9 or width_px % 2 == 0:
                raise _diag("DSL012", "path 宽度必须是 1–9 的奇数", child.line)
            paths.append(PathAST(x0, z0, x1, z1, width_px, role, child.line))
            if len(paths) > budgets.max_paths:
                raise _diag("DSL060", f"path 数量超过预算 {budgets.max_paths}", child.line)
            continue
        raise _diag("DSL002", f"site 内未知命令 {child.keyword!r}，只支持 ground 和 path", child.line)
    if ground_role is None:
        raise _diag("DSL010", "site 缺少 ground = 角色名", block.line)
    return SiteAST(width, depth, ground_role, ground_line, paths, block.line)


def _parse_module(block: Statement) -> ModuleAST:
    usage = "module hall|tower 名称 at (x, y, z) size (宽, 高, 深) { ... }"
    args = block.args
    try:
        kind = _ident(args, 0, "模块类型 hall 或 tower", block.line)
        module_id = _ident(args, 1, "模块名称", block.line)
        if _ident(args, 2, "at", block.line) != "at":
            raise _diag("DSL001", f"module 写法错误；正确写法：{usage}", block.line)
        at, i = _parse_point(args, 3, block.line)
        if _ident(args, i, "size", block.line) != "size":
            raise _diag("DSL001", f"module 写法错误；正确写法：{usage}", block.line)
        size, i = _parse_point(args, i + 1, block.line)
        _end(args, i, block.line, usage)
    except DSLCompileError:
        raise
    if kind not in ("hall", "tower"):
        raise _diag("DSL002", f"未知模块类型 {kind!r}，当前只支持 hall 和 tower", block.line)
    if len(module_id) > 32:
        raise _diag("DSL012", "模块名称最长 32 个字符", block.line)
    if any(v <= 0 for v in size):
        raise _diag("DSL012", f"模块 {module_id!r} 的宽、高、深必须是正整数", block.line)
    for command in block.children or []:
        if command.children is not None:
            raise _diag("DSL001", "module 内的积木命令不支持再嵌套花括号", command.line)
    return ModuleAST(kind, module_id, at, size, list(block.children or []), block.line)


def _parse_opening(stmt: Statement) -> OpeningAST:
    usage = (
        "opening <名称> from <模块A> to <模块B> "
        "[center <坐标>] [width <奇数>] [height <高>] [arch] [trim <结构角色>]"
    )
    args = stmt.args
    if stmt.children is not None:
        raise _diag("DSL001", f"opening 不能使用花括号；正确写法：{usage}", stmt.line)
    try:
        opening_id = _ident(args, 0, "开口名称", stmt.line)
        if _ident(args, 1, "from", stmt.line) != "from":
            raise _diag("DSL001", f"opening 写法错误；正确写法：{usage}", stmt.line)
        a = _ident(args, 2, "共享墙一侧模块名", stmt.line)
        if _ident(args, 3, "to", stmt.line) != "to":
            raise _diag("DSL001", f"opening 写法错误；正确写法：{usage}", stmt.line)
        b = _ident(args, 4, "共享墙另一侧模块名", stmt.line)
        i = 5
        center: int | None = None
        width: int | None = None
        height: int | None = None
        arch = False
        trim_role: str | None = None
        if i < len(args) and args[i].kind == "IDENT" and args[i].value == "center":
            center = _int(args, i + 1, "开口中心坐标", stmt.line)
            i += 2
        if i < len(args) and args[i].kind == "IDENT" and args[i].value == "width":
            width = _int(args, i + 1, "开口宽度", stmt.line)
            i += 2
        if i < len(args) and args[i].kind == "IDENT" and args[i].value == "height":
            height = _int(args, i + 1, "开口高度", stmt.line)
            i += 2
        if i < len(args) and args[i].kind == "IDENT" and args[i].value == "arch":
            arch = True
            i += 1
        if i < len(args) and args[i].kind == "IDENT" and args[i].value == "trim":
            trim_role = _ident(args, i + 1, "开口拱框结构角色", stmt.line)
            i += 2
        _end(args, i, stmt.line, usage)
    except DSLCompileError:
        raise
    if len(opening_id) > 32:
        raise _diag("DSL012", "开口名称最长 32 个字符", stmt.line)
    if a == b:
        raise _diag("DSL012", "opening 的两侧模块不能相同", stmt.line)
    if width is not None and (width < 3 or width > 9 or width % 2 == 0):
        raise _diag("DSL012", "opening 宽度必须是 3–9 的奇数", stmt.line)
    if height is not None and not (1 <= height <= 32):
        raise _diag("DSL012", "opening 高度必须在 1–32；低于 2 的高会被可达性校验拒绝", stmt.line)
    effective_width = width if width is not None else 5
    rise = (effective_width - 1) // 2
    if arch and height is not None and height < max(3, rise + 2):
        raise _diag(
            "DSL012",
            f"arch 开口高至少为 {max(3, rise + 2)}（宽 {effective_width} 的尖拱需要完整收分）",
            stmt.line,
        )
    return OpeningAST(opening_id, a, b, center, width, height, arch, trim_role, stmt.line)


def _parse_route(stmt: Statement) -> RouteAST:
    usage = "route <名称> from entrance to <模块名> [<模块名> ...]"
    args = stmt.args
    if stmt.children is not None:
        raise _diag("DSL001", f"route 不能使用花括号；正确写法：{usage}", stmt.line)
    route_id = _ident(args, 0, "路线名称", stmt.line)
    if _ident(args, 1, "from", stmt.line) != "from":
        raise _diag("DSL001", f"route 写法错误；正确写法：{usage}", stmt.line)
    start = _ident(args, 2, "路线起点", stmt.line)
    if _ident(args, 3, "to", stmt.line) != "to":
        raise _diag("DSL001", f"route 写法错误；正确写法：{usage}", stmt.line)
    if len(args) < 5:
        raise _diag("DSL001", "route 至少需要一个目标模块", stmt.line)
    targets: list[str] = []
    for i in range(4, len(args)):
        targets.append(_ident(args, i, "路线目标模块名", stmt.line))
    if len(route_id) > 32:
        raise _diag("DSL012", "路线名称最长 32 个字符", stmt.line)
    if start != "entrance":
        raise _diag("DSL012", "route 当前只支持从 entrance（外部正门）出发", stmt.line)
    if len(set(targets)) != len(targets):
        raise _diag("DSL012", "route 的目标模块不能重复", stmt.line)
    return RouteAST(route_id, start, tuple(targets), stmt.line)


def parse_script(source: str, budgets: DSLBudgets | None = None) -> ScriptAST:
    """Parse DSL source into an AST, raising DSLCompileError with a location."""
    budgets = budgets or DSLBudgets()
    nodes = _build_tree(source, budgets)
    if not nodes:
        raise _diag("DSL010", "脚本为空，至少需要 script、palette、site 和一个 module")
    first = nodes[0]
    if first.keyword != "script" or first.children is not None:
        raise _diag("DSL010", "脚本必须以 script \"标题\" version 1 开头", first.line)
    name, version = _parse_script_header(first)
    palette: dict[str, PaletteEntry] | None = None
    palette_line = 0
    site: SiteAST | None = None
    modules: list[ModuleAST] = []
    module_ids: dict[str, int] = {}
    openings: list[OpeningAST] = []
    opening_ids: dict[str, int] = {}
    routes: list[RouteAST] = []
    route_ids: dict[str, int] = {}
    for node in nodes[1:]:
        if node.keyword == "script":
            raise _diag("DSL011", "script 只能声明一次且必须位于第一行", node.line)
        if node.keyword == "palette":
            if node.children is None:
                raise _diag("DSL012", "palette 必须使用 { ... } 包围条目", node.line)
            if palette is not None:
                raise _diag("DSL011", f"palette 已在第 {palette_line} 行声明", node.line)
            palette = _parse_palette(node, budgets)
            palette_line = node.line
            continue
        if node.keyword == "site":
            if node.children is None:
                raise _diag("DSL012", "site 必须使用 { ... } 包围命令", node.line)
            if site is not None:
                raise _diag("DSL011", f"site 已在第 {site.line} 行声明", node.line)
            site = _parse_site(node, budgets)
            continue
        if node.keyword == "module":
            if node.children is None:
                raise _diag("DSL012", "module 必须使用 { ... } 包围积木命令", node.line)
            module = _parse_module(node)
            if module.id in module_ids:
                raise _diag(
                    "DSL011",
                    f"模块名称 {module.id!r} 已在第 {module_ids[module.id]} 行使用",
                    node.line,
                )
            module_ids[module.id] = node.line
            modules.append(module)
            if len(modules) > budgets.max_modules:
                raise _diag("DSL060", f"module 数量超过预算 {budgets.max_modules}", node.line)
            continue
        if node.keyword == "opening":
            opening = _parse_opening(node)
            if opening.id in opening_ids:
                raise _diag(
                    "DSL011",
                    f"开口名称 {opening.id!r} 已在第 {opening_ids[opening.id]} 行使用",
                    node.line,
                )
            opening_ids[opening.id] = node.line
            openings.append(opening)
            if len(openings) > budgets.max_openings:
                raise _diag("DSL060", f"opening 数量超过预算 {budgets.max_openings}", node.line)
            continue
        if node.keyword == "route":
            route = _parse_route(node)
            if route.id in route_ids:
                raise _diag(
                    "DSL011",
                    f"路线名称 {route.id!r} 已在第 {route_ids[route.id]} 行使用",
                    node.line,
                )
            route_ids[route.id] = node.line
            routes.append(route)
            if len(routes) > budgets.max_routes:
                raise _diag("DSL060", f"route 数量超过预算 {budgets.max_routes}", node.line)
            continue
        raise _diag(
            "DSL002",
            f"未知顶层声明 {node.keyword!r}，只允许 palette、site、module、opening、route",
            node.line,
        )
    if palette is None:
        raise _diag("DSL010", "缺少 palette { ... } 颜色角色声明")
    if site is None:
        raise _diag("DSL010", "缺少 site 宽 x 深 { ... } 场地声明")
    if not modules:
        raise _diag("DSL010", "至少需要一个 module hall 或 module tower")
    return ScriptAST(name, version, palette, palette_line, site, modules, first.line, openings, routes)


def parse_script_file(path: str | Path, budgets: DSLBudgets | None = None) -> ScriptAST:
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise _diag("DSL001", f"无法读取脚本文件：{exc}") from exc
    return parse_script(text, budgets)
