"""Static loader: reads FastMCP / MCP Python SDK tools from source with ``ast`` only.

It never imports or runs the user's code. It finds functions decorated with
``@<server>.tool`` or ``@<server>.tool(...)`` where ``<server>`` is assigned from a
``FastMCP(...)`` call, and reads what FastMCP would put in the tool definition:
the name, the description (``description=`` or the docstring), parameter types and
``Field(description=...)`` descriptions, and ``annotations=``.
"""

from __future__ import annotations

import ast
import inspect
import re
import sys
import textwrap
from collections.abc import Iterable
from contextvars import ContextVar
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
    constants_token = _CONSTANTS.set(_module_constants(tree))
    expressions_token = _EXPRESSIONS.set(_module_expressions(tree))
    try:
        tools = [
            _read_tool(node, decorator, lines, display_path)
            for node, decorator in _tool_functions(tree, server_names)
        ]
    finally:
        _CONSTANTS.reset(constants_token)
        _EXPRESSIONS.reset(expressions_token)
    if _parses_docstrings(tree):
        tools = [_with_docstring_descriptions(t) for t in tools]
    if not tools:  # a silent "0 tools, score 100" would pass CI by mistake
        raise LoadError(
            f"No tools found in {path}. toolwise looks for functions decorated with "
            "@<server>.tool where <server> is a FastMCP or MCPServer instance. "
            "If tools are registered another way, try --import or a live mode."
        )
    return ServerModel(source=str(display_path), tools=tools)


def _with_docstring_descriptions(tool: ToolDef) -> ToolDef:
    params = [
        p.model_copy(update={"description": p.doc_description})
        if not p.description and p.doc_description
        else p
        for p in tool.params
    ]
    return tool.model_copy(update={"params": params})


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


_REGISTER_CALLS = {"tool", "add_tool"}


def _is_server_attr(node: ast.expr, attrs: set[str], server_names: set[str]) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr in attrs
        and (owner := _owner_name(node.value)) is not None
        and (not server_names or owner in server_names)
    )


def _tool_functions(
    tree: ast.Module, server_names: set[str]
) -> Iterable[tuple[FunctionNode, ast.expr]]:
    """Tool functions with the decorator or call that registers them.

    Covers ``@mcp.tool`` / ``@mcp.tool(...)`` and, for functions defined in the same file,
    ``mcp.tool(fn, ...)`` and ``mcp.add_tool(fn, ...)``.
    """
    functions: dict[str, FunctionNode] = {}
    seen: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        functions.setdefault(node.name, node)
        for decorator in node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            if _is_server_attr(target, {"tool"}, server_names):
                seen.add(id(node))
                yield node, decorator
                break
    calls = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and _is_server_attr(n.func, _REGISTER_CALLS, server_names)
        and n.args
        and isinstance(n.args[0], ast.Name)
    ]
    for call in sorted(calls, key=lambda c: (c.lineno, c.col_offset)):
        arg = call.args[0]
        assert isinstance(arg, ast.Name)
        func = functions.get(arg.id)
        if func is not None and id(func) not in seen:
            seen.add(id(func))
            yield func, call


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
        registered_by="decorator" if decorator in node.decorator_list else "call",
        description=description,
        title=_str_value(kwargs.get("title")),
        params=params,
        annotations=_annotations(kwargs.get("annotations")),
        annotations_by_name=isinstance(kwargs.get("annotations"), ast.Name),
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


# module-level string constants of the file being loaded, so description=SOME_CONSTANT works
_CONSTANTS: ContextVar[dict[str, str] | None] = ContextVar("toolwise_constants", default=None)


# module-level ``NAME = <expression>`` of the file being loaded: type aliases such as
# ``RepoPath = Annotated[str, Field(description=...)]`` and ``READ_ONLY = ToolAnnotations(...)``
_EXPRESSIONS: ContextVar[dict[str, ast.expr] | None] = ContextVar("toolwise_exprs", default=None)


def _module_expressions(tree: ast.Module) -> dict[str, ast.expr]:
    found: dict[str, ast.expr] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            continue
        if isinstance(target, ast.Name):
            found[target.id] = value
    return found


def _resolve(node: ast.expr | None) -> ast.expr | None:
    """Follow a module-level name to the expression it was assigned, a few steps deep."""
    names = _EXPRESSIONS.get() or {}
    for _ in range(5):
        if isinstance(node, ast.Name) and node.id in names:
            node = names[node.id]
        else:
            break
    return node


def _module_constants(tree: ast.Module) -> dict[str, str]:
    """``NAME = "text"`` at module level, in order, so later constants can use earlier ones."""
    found: dict[str, str] = {}
    token = _CONSTANTS.set(found)
    try:
        for node in tree.body:
            target: ast.expr | None = None
            value: ast.expr | None = None
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                target, value = node.targets[0], node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                target, value = node.target, node.value
            if isinstance(target, ast.Name) and value is not None:
                text = _str_value(value)
                if text is not None:
                    found[target.id] = text
    finally:
        _CONSTANTS.reset(token)
    return found


def _str_value(node: ast.expr | None) -> str | None:
    """A string known without running code: a literal, "a" + "b", a module constant,
    or textwrap.dedent / inspect.cleandoc / .strip() of one of those."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return (_CONSTANTS.get() or {}).get(node.id)
    if isinstance(node, ast.JoinedStr):  # f-string: known parts kept, unknown ones as "..."
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            elif isinstance(value, ast.FormattedValue):
                known = _str_value(value.value)
                parts.append(known if known is not None else "...")
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _str_value(node.left), _str_value(node.right)
        return left + right if left is not None and right is not None else None
    if isinstance(node, ast.Call) and len(node.args) == 1 and not node.keywords:
        inner = _str_value(node.args[0])
        if inner is None:
            return None
        name = _call_name(node.func)
        if name == "dedent":
            return textwrap.dedent(inner)
        if name == "cleandoc":
            return inspect.cleandoc(inner)
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "strip"
        and not node.args
    ):
        inner = _str_value(node.func.value)
        return inner.strip() if inner is not None else None
    return None


DYNAMIC_ANNOTATIONS = "_dynamic"

_HINT_KEYS = {
    "read_only_hint": "readOnlyHint",
    "destructive_hint": "destructiveHint",
    "idempotent_hint": "idempotentHint",
    "open_world_hint": "openWorldHint",
}


def _annotations(node: ast.expr | None) -> dict[str, Any]:
    """Read ``annotations={...}`` or ``annotations=ToolAnnotations(...)``, also through a
    module-level constant, with snake_case keys (``read_only_hint``) mapped to camelCase."""
    node = _resolve(node)
    result: dict[str, Any] = {}
    if node is not None and not (
        isinstance(node, ast.Dict)
        or (isinstance(node, ast.Call) and _call_name(node.func) == "ToolAnnotations")
    ):
        # built at runtime (a helper call or an imported name): unknown, so hint rules skip it
        return {DYNAMIC_ANNOTATIONS: ast.unparse(node)}
    if isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values, strict=True):
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                result[_HINT_KEYS.get(key.value, key.value)] = _literal(value)
    elif isinstance(node, ast.Call):
        for kw in node.keywords:
            if kw.arg is not None:
                result[_HINT_KEYS.get(kw.arg, kw.arg)] = _literal(kw.value)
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
        resolved = _resolve(arg.annotation)  # a module-level alias such as RepoPath
        base = _base_type(resolved)
        yield ParamDef(
            name=arg.arg,
            annotation=ast.unparse(arg.annotation) if arg.annotation is not None else None,
            required=default is None or _is_required_field(default),
            description=_field_description(resolved) or _field_description(default),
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
    """``Context``, ``mcp.Context``, ``Context[...]``, also inside ``Optional[...]``,
    ``Context | None`` or ``Annotated[Context, ...]``."""
    if annotation is None:
        return False
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
        return _is_context(annotation.left) or _is_context(annotation.right)
    if isinstance(annotation, ast.Subscript) and _call_name(annotation.value) in {
        "Optional",
        "Annotated",
        "Union",
    }:
        inner = annotation.slice
        items = inner.elts if isinstance(inner, ast.Tuple) else [inner]
        if _call_name(annotation.value) == "Annotated":
            items = items[:1]
        return any(_is_context(item) for item in items)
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
    for match in _SPHINX_PARAM_RE.finditer(docstring):
        params.setdefault(match.group(1), " ".join(match.group(2).split()))
    return {name: text for name, text in params.items() if text}


_SPHINX_PARAM_RE = re.compile(
    r"^\s*:param\s+(?:[\w\[\], .|]+\s+)?(\w+):\s*(.+?)(?=^\s*:|\Z)", re.M | re.S
)


def _parses_docstrings(tree: ast.Module) -> bool:
    """True when the server uses the standalone ``fastmcp`` package, which copies docstring
    parameter descriptions (Google, NumPy, Sphinx) into the input schema. The official SDK's
    FastMCP / MCPServer do not."""
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.ImportFrom)
            and node.module
            and node.level == 0
            and (node.module == "fastmcp" or node.module.startswith("fastmcp."))
        ):
            return True
        if isinstance(node, ast.Import) and any(
            a.name == "fastmcp" or a.name.startswith("fastmcp.") for a in node.names
        ):
            return True
    return False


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
