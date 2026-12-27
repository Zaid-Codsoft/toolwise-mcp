"""Static loader: reads FastMCP / MCP Python SDK tools from source with ``ast`` only.

It never imports or runs the user's code. It finds functions decorated with
``@<server>.tool`` or ``@<server>.tool(...)`` where ``<server>`` is assigned from a
``FastMCP(...)`` call, and reads what FastMCP would put in the tool definition:
the name, the description (``description=`` or the docstring), parameter types and
``Field(description=...)`` descriptions, and ``annotations=``.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from toolwise.loaders.errors import LoadError
from toolwise.model import ParamDef, ServerModel, SourceLocation, ToolDef

# rule ids separated by commas, never across a line break
_SUPPRESS_RE = re.compile(r"toolwise:[ \t]*disable=([A-Za-z0-9_]+(?:[ \t]*,[ \t]*[A-Za-z0-9_]+)*)")
_ARGS_HEADER_RE = re.compile(r"^\s*(Args|Arguments|Parameters|Params)\s*:\s*$")
_ARG_LINE_RE = re.compile(r"^\s*(\*{0,2}\w+)\s*(\([^)]*\))?\s*:\s*(.*)$")
_RETURNS_HEADER_RE = re.compile(r"^\s*(Returns|Return|Yields)\s*:\s*(.*)$")
_SECTION_RE = re.compile(r"^\s*[A-Z][A-Za-z ]+:\s*$")
_UNTYPED = {"Any", "typing.Any", "object", "t.Any"}
SERVER_CLASSES = {"FastMCP", "MCPServer"}  # fastmcp / mcp 1.x, and mcp 2.x
_SKIPPED_PARAMS = {"self", "cls"}
_CONTEXT_TYPES = ("Context",)


_ATTR_RE = re.compile(r"^(?P<spec>.+):(?P<attr>[A-Za-z_][A-Za-z0-9_]*)$")


def split_target(target: str) -> tuple[str, str | None]:
    """Split ``spec:attr``. A Windows drive (``C:\\x\\server.py``) is not an attribute."""
    match = _ATTR_RE.match(target)
    if match is None or re.fullmatch(r"[A-Za-z]", match["spec"]):
        return target, None
    return match["spec"], match["attr"]


def resolve_target(target: str, cwd: Path | None = None) -> tuple[Path, str | None]:
    """Turn ``path.py``, ``path.py:attr`` or ``pkg.module:attr`` into (file, attr).

    Module paths are resolved by looking for files on disk, never by importing.
    """
    cwd = cwd or Path.cwd()
    spec, attr_name = split_target(target)

    candidate = Path(spec)
    if not candidate.is_absolute():
        candidate = cwd / candidate
    if candidate.suffix == ".py" or candidate.exists():
        if not candidate.is_file():
            raise LoadError(f"Not a Python file: {spec}")
        return candidate, attr_name

    parts = spec.split(".")
    roots: Iterable[Path] = [cwd, cwd / "src", *(Path(p) for p in sys.path if p)]
    for root in roots:
        module_file = root.joinpath(*parts).with_suffix(".py")
        if module_file.is_file():
            return module_file, attr_name
        package_init = root.joinpath(*parts, "__init__.py")
        if package_init.is_file():
            return package_init, attr_name
    raise LoadError(
        f"Could not find module '{spec}' (looked in the current folder, src/ and sys.path)"
    )


def load_static(target: str, cwd: Path | None = None) -> ServerModel:
    """Load every tool registered in the target file without running it."""
    path, attr = resolve_target(target, cwd)
    try:
        source = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise LoadError(f"Could not read {path}: {exc}") from exc
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        raise LoadError(f"Could not parse {path}: {exc.msg} (line {exc.lineno})") from exc

    server_names = _find_server_names(tree)
    if attr is not None:
        if attr not in server_names:
            raise LoadError(f"No FastMCP server named '{attr}' is assigned in {path}")
        server_names = {attr}

    lines = source.splitlines()
    display_path = _display_path(path, cwd or Path.cwd())
    tools = [
        _read_tool(node, decorator, lines, display_path)
        for node, decorator in _tool_functions(tree, server_names)
    ]
    if not tools:  # a silent "0 tools, score 100" would pass CI by mistake
        raise LoadError(
            f"No tools found in {path}. toolwise looks for functions decorated with "
            "@<server>.tool where <server> is a FastMCP or MCPServer instance. "
            "If tools are registered another way, try --import or a live mode."
        )
    return ServerModel(source=str(display_path), tools=tools)


def _display_path(path: Path, cwd: Path) -> Path:
    try:
        return path.resolve().relative_to(cwd.resolve())
    except ValueError:
        return path


def _server_classes(tree: ast.Module) -> set[str]:
    """``FastMCP`` and ``MCPServer``, plus any alias they are imported under."""
    classes = set(SERVER_CLASSES)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name in SERVER_CLASSES and alias.asname:
                    classes.add(alias.asname)
    return classes


def _find_server_names(tree: ast.Module) -> set[str]:
    """Names assigned from a ``FastMCP(...)`` or ``MCPServer(...)`` call (also ``mod.FastMCP``).

    ``self.mcp = FastMCP(...)`` registers ``mcp``, matching decorators like ``@self.mcp.tool``.
    """
    classes = _server_classes(tree)
    names: set[str] = set()
    for node in ast.walk(tree):
        value: ast.expr | None
        targets: list[ast.expr]
        if isinstance(node, ast.Assign):
            value, targets = node.value, list(node.targets)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            value, targets = node.value, [node.target]
        else:
            continue
        if isinstance(value, ast.Call) and _call_name(value.func) in classes:
            for t in targets:
                if isinstance(t, ast.Name):
                    names.add(t.id)
                elif isinstance(t, ast.Attribute):
                    names.add(t.attr)
    return names


def _call_name(func: ast.expr) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


def _tool_functions(
    tree: ast.Module, server_names: set[str]
) -> Iterable[tuple[FunctionNode, ast.expr]]:
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            if (
                isinstance(target, ast.Attribute)
                and target.attr == "tool"
                and (owner := _owner_name(target.value)) is not None
                and (not server_names or owner in server_names)
            ):
                yield node, decorator
                break


def _owner_name(node: ast.expr) -> str | None:
    """``mcp`` for ``@mcp.tool``, and also for ``@self.mcp.tool`` or ``@app.mcp.tool``."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _read_tool(node: FunctionNode, decorator: ast.expr, lines: list[str], path: Path) -> ToolDef:
    kwargs = _decorator_kwargs(decorator)
    docstring = ast.get_docstring(node)
    description = _str_value(kwargs.get("description"))
    if description is None and docstring:
        description = docstring
    positional = decorator.args[0] if isinstance(decorator, ast.Call) and decorator.args else None
    name = _str_value(kwargs.get("name")) or _str_value(positional) or node.name
    doc_params = _docstring_params(docstring or "")
    params = list(_read_params(node, doc_params, path))
    first_line = min([node.lineno, *(d.lineno for d in node.decorator_list)])
    return ToolDef(
        name=name,
        description=description,
        title=_str_value(kwargs.get("title")),
        params=params,
        annotations=_annotations(kwargs.get("annotations")),
        suppressed=_suppressions(lines, first_line, node, docstring or ""),
        location=SourceLocation(file=path, line=node.lineno, column=node.col_offset + 1),
        origin="static",
        function_name=node.name,
        returns_description=_docstring_returns(docstring or ""),
        return_annotation=ast.unparse(node.returns) if node.returns is not None else None,
    )


def _decorator_kwargs(decorator: ast.expr) -> dict[str, ast.expr]:
    if not isinstance(decorator, ast.Call):
        return {}
    return {kw.arg: kw.value for kw in decorator.keywords if kw.arg is not None}


def _str_value(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _annotations(node: ast.expr | None) -> dict[str, Any]:
    """Read ``annotations={...}`` or ``annotations=ToolAnnotations(...)``."""
    result: dict[str, Any] = {}
    if isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values, strict=True):
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                result[key.value] = _literal(value)
    elif isinstance(node, ast.Call):
        for kw in node.keywords:
            if kw.arg is not None:
                result[kw.arg] = _literal(kw.value)
    return result


def _literal(node: ast.expr) -> Any:
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return ast.unparse(node)


def _read_params(node: FunctionNode, doc_params: dict[str, str], path: Path) -> Iterable[ParamDef]:
    args = node.args
    positional = [*args.posonlyargs, *args.args]
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults))
    defaults.extend(args.defaults)
    pairs: list[tuple[ast.arg, ast.expr | None]] = list(zip(positional, defaults, strict=True))
    pairs.extend(zip(args.kwonlyargs, args.kw_defaults, strict=True))

    for arg, default in pairs:
        if arg.arg in _SKIPPED_PARAMS or _is_context(arg.annotation):
            continue
        base = _base_type(arg.annotation)
        yield ParamDef(
            name=arg.arg,
            annotation=ast.unparse(arg.annotation) if arg.annotation is not None else None,
            required=default is None or _is_required_field(default),
            description=_field_description(arg.annotation) or _field_description(default),
            doc_description=doc_params.get(arg.arg),
            has_type=base is not None and ast.unparse(base) not in _UNTYPED,
            enum=_literal_values(base),
            location=SourceLocation(file=path, line=arg.lineno, column=arg.col_offset + 1),
        )


def _base_type(annotation: ast.expr | None) -> ast.expr | None:
    """The type inside ``Annotated[T, ...]``, or the annotation itself."""
    if isinstance(annotation, ast.Subscript) and _call_name(annotation.value) == "Annotated":
        inner = annotation.slice
        return inner.elts[0] if isinstance(inner, ast.Tuple) and inner.elts else inner
    return annotation


def _literal_values(node: ast.expr | None) -> list[Any] | None:
    """Values of ``Literal[...]``, also inside ``Optional[...]`` or ``X | None``."""
    if node is None:
        return None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _literal_values(node.left) or _literal_values(node.right)
    if isinstance(node, ast.Subscript):
        name = _call_name(node.value)
        items = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        if name == "Literal":
            return [_literal(item) for item in items]
        if name in {"Optional", "Union"}:
            for item in items:
                found = _literal_values(item)
                if found:
                    return found
    return None


def _is_context(annotation: ast.expr | None) -> bool:
    if annotation is None:
        return False
    text = ast.unparse(annotation)
    return any(
        text == t or text.endswith("." + t) or text.startswith(t + "[") for t in _CONTEXT_TYPES
    )


def _is_field_call(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Call) and _call_name(node.func) == "Field"


def _is_required_field(default: ast.expr) -> bool:
    """``Field(...)`` or ``Field(description=...)`` with no default means required."""
    if not _is_field_call(default):
        return False
    assert isinstance(default, ast.Call)
    if default.args:
        first = default.args[0]
        return isinstance(first, ast.Constant) and first.value is Ellipsis
    return not any(kw.arg in {"default", "default_factory"} for kw in default.keywords)


def _field_description(node: ast.expr | None) -> str | None:
    """Description from ``Field(description=...)``, directly or inside ``Annotated[...]``."""
    if node is None:
        return None
    if _is_field_call(node):
        assert isinstance(node, ast.Call)
        for kw in node.keywords:
            if kw.arg == "description":
                return _str_value(kw.value)
        return None
    if isinstance(node, ast.Subscript) and _call_name(node.value) == "Annotated":
        items = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        for item in items[1:]:
            found = _field_description(item)
            if found:
                return found
    return None


def _docstring_params(docstring: str) -> dict[str, str]:
    """Parameter descriptions from a Google-style ``Args:`` section."""
    params: dict[str, str] = {}
    in_args = False
    current: str | None = None
    base_indent: int | None = None
    for raw in docstring.splitlines():
        if _ARGS_HEADER_RE.match(raw):
            in_args, current, base_indent = True, None, None
            continue
        if not in_args:
            continue
        if not raw.strip():
            current = None
            continue
        indent = len(raw) - len(raw.lstrip())
        if base_indent is None:
            base_indent = indent
        if indent < base_indent:
            in_args = False
            continue
        match = _ARG_LINE_RE.match(raw)
        if indent == base_indent and match:
            current = match.group(1).lstrip("*")
            params[current] = match.group(3).strip()
        elif current is not None:
            params[current] = f"{params[current]} {raw.strip()}".strip()
    return {name: text for name, text in params.items() if text}


def _docstring_returns(docstring: str) -> str | None:
    """Text of a Google-style ``Returns:`` section."""
    collected: list[str] = []
    in_returns = False
    for raw in docstring.splitlines():
        match = _RETURNS_HEADER_RE.match(raw)
        if match:
            in_returns = True
            if match.group(2).strip():
                collected.append(match.group(2).strip())
            continue
        if in_returns:
            if not raw.strip() or _SECTION_RE.match(raw) or _ARGS_HEADER_RE.match(raw):
                if collected:
                    break
                continue
            collected.append(raw.strip())
    text = " ".join(collected).strip()
    return text or None


def _suppressions(
    lines: list[str], first_line: int, node: FunctionNode, docstring: str
) -> frozenset[str]:
    """Rule ids from ``# toolwise: disable=...`` on the decorators, def line or docstring."""
    header_end = node.body[0].lineno - 1 if node.body else node.lineno
    header = "\n".join(lines[first_line - 1 : max(header_end, node.lineno)])
    found: set[str] = set()
    for text in (header, docstring):
        for match in _SUPPRESS_RE.finditer(text):
            found.update(part.strip().upper() for part in match.group(1).split(",") if part.strip())
    return frozenset(found)
