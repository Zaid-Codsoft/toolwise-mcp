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
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from toolwise.loaders.errors import LoadError
from toolwise.loaders.parsing import parse_source
from toolwise.loaders.project import MAX_DEPTH, Module, Project, Registration
from toolwise.model import ParamDef, PromptDef, ResourceDef, ServerModel, SourceLocation, ToolDef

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


def load_static(
    target: str, cwd: Path | None = None, sources: Mapping[Path, str] | None = None
) -> ServerModel:
    """Load every tool registered in the target file, following imports inside the project,
    without running any of it. TypeScript and JavaScript files go to the TypeScript loader.
    ``sources`` holds unsaved editor text that replaces what is on disk."""
    cwd = cwd or Path.cwd()
    from toolwise.loaders.typescript import is_typescript_target, load_typescript

    if is_typescript_target(target):
        return load_typescript(target, cwd, sources)
    spec, attr = split_target(target)
    if attr is not None and is_typescript_target(spec):
        raise LoadError(
            f"TypeScript and JavaScript targets are a file path only: use '{spec}' "
            "(every server in the file and its imports is read)"
        )
    path, attr = resolve_target(target, cwd)
    overrides = {p.resolve(): text for p, text in (sources or {}).items()}
    try:
        resolved = path.resolve()
        source = overrides[resolved] if resolved in overrides else path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise LoadError(f"Could not read {path}: {exc}") from exc
    try:
        tree = parse_source(source, str(path))
    except SyntaxError as exc:
        raise LoadError(f"Could not parse {path}: {exc.msg} (line {exc.lineno})") from exc
    except (ValueError, RecursionError, MemoryError) as exc:  # null bytes, nested too deeply
        raise LoadError(f"Could not parse {path}: {type(exc).__name__}") from exc

    server_names = _find_server_names(tree)
    if attr is not None:
        if attr not in server_names:
            raise LoadError(f"No FastMCP server named '{attr}' is assigned in {path}")
        server_names = {attr}

    project = Project(path, cwd, overrides)
    entry = project.module(path) or Module(
        path=path.resolve(), tree=tree, lines=source.splitlines(), imports={}
    )
    found: list[Registration] = []
    visited: set[tuple[Path, int, frozenset[str], str]] = {
        (entry.path, -1, frozenset({name}), "mount") for name in server_names
    }
    _collect(project, entry, server_names, entry.tree, 0, visited, found)

    tools: list[ToolDef] = []
    prompts: list[PromptDef] = []
    resources: list[ResourceDef] = []
    seen: set[tuple[Path, int, int, str, str]] = set()
    target_parses = _parses_docstrings(tree)
    for reg in found:
        key = (reg.module.path, reg.function.lineno, reg.function.col_offset, reg.prefix, reg.kind)
        if key in seen:
            continue
        seen.add(key)
        parses = target_parses or _parses_docstrings(reg.module.tree)
        shown = _display_path(reg.module.path, cwd)
        with _module_context(reg.module, reg.registered_in, project):
            if reg.kind == "prompt":
                prompt = _read_prompt(
                    reg.function, reg.registration, reg.module.lines, shown, parses
                )
                if reg.prefix:
                    prompt = prompt.model_copy(update={"name": f"{reg.prefix}_{prompt.name}"})
                prompts.append(prompt)
                continue
            if reg.kind == "resource":
                resources.append(
                    _read_resource(reg.function, reg.registration, reg.module.lines, shown, parses)
                )
                continue
            tool = _read_tool(reg.function, reg.registration, reg.module.lines, shown)
        if reg.prefix:
            tool = tool.model_copy(update={"name": f"{reg.prefix}_{tool.name}"})
        if parses:
            tool = _with_docstring_descriptions(tool, ast.get_docstring(reg.function))
        tools.append(tool)
    if not (tools or prompts or resources):  # a silent "0 tools, score 100" would pass CI
        raise LoadError(
            f"No tools found in {path}. toolwise looks for @<server>.tool functions, "
            "<server>.tool(fn) / add_tool(fn) calls, Tool.from_function(...) objects and "
            "mounted servers, also in modules imported from this project. If tools are "
            "registered another way, try --import or a live mode."
        )
    return ServerModel(
        source=str(_display_path(path, cwd)), tools=tools, prompts=prompts, resources=resources
    )


@contextmanager
def _module_context(
    module: Module, registered_in: Module | None = None, project: Project | None = None
) -> Iterator[None]:
    """Module-level constants and aliases of the file a tool is defined in, plus those of the
    file that registers it (``mcp.tool(fn, description=DESC)`` in another module), which win.
    UPPER_CASE string constants imported from other project files are known too."""
    consts = _imported_constants(project, module) if project is not None else {}
    consts.update(_module_constants(module.tree))
    exprs = _module_expressions(module.tree)
    if registered_in is not None and registered_in.path != module.path:
        consts = {**consts, **_module_constants(registered_in.tree)}
        exprs = {**exprs, **_module_expressions(registered_in.tree)}
    constants = _CONSTANTS.set(consts)
    expressions = _EXPRESSIONS.set(exprs)
    try:
        yield
    finally:
        _CONSTANTS.reset(constants)
        _EXPRESSIONS.reset(expressions)


def _imported_constants(project: Project, module: Module) -> dict[str, str]:
    """``from .constants import LIMIT_TEXT``: string constants defined in another project file.
    Only UPPER_CASE names, one level deep, so the walk stays small."""
    found: dict[str, str] = {}
    for local, (dotted, attr, level) in module.imports.items():
        if attr is None or not local.isupper():
            continue
        path = project.resolve(module, dotted, level)
        other = project.module(path) if path is not None else None
        if other is None or other.path == module.path:
            continue
        text = _module_constants(other.tree).get(attr)
        if text is not None:
            found[local] = text
    return found


def _collect(
    project: Project,
    module: Module,
    server_names: set[str],
    scope: ast.AST,
    depth: int,
    visited: set[tuple[Path, int, frozenset[str], str]],
    out: list[Registration],
    prefix: str = "",
) -> None:
    """Find tools registered on ``server_names`` inside ``scope`` and wherever it leads."""
    key = (module.path, id(scope), frozenset(server_names), prefix)
    if depth > MAX_DEPTH or key in visited:
        return
    visited.add(key)
    for kind in KINDS:
        for fn, reg in _tool_functions(scope, server_names, kind):
            out.append(Registration(module, fn, reg, prefix, kind=kind))

    local_defs = {
        n.name for n in ast.walk(scope) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for call in ast.walk(scope):
        if not isinstance(call, ast.Call):
            continue
        func = call.func
        call_kind = _call_kind(func, server_names)
        if call_kind is not None and call.args:
            kind = call_kind
            arg = call.args[0]
            # mcp.add_tool(x_tool) or mcp.add_tool(x_tool.fn, x_tool.name, ...)
            holder = arg.value if isinstance(arg, ast.Attribute) and arg.attr == "fn" else arg
            tool_object = (
                _tool_object(project, module, scope, holder.id, kind)
                if isinstance(holder, ast.Name)
                else None
            )
            if tool_object is not None:  # x_tool = Tool.from_function(...); mcp.add_tool(x_tool)
                _add_from_function(project, tool_object[0], tool_object[1], prefix, out, kind)
            elif (isinstance(arg, ast.Name) and arg.id not in local_defs) or (
                isinstance(arg, ast.Attribute)  # mod.fn, but not self.method
                and not (isinstance(arg.value, ast.Name) and arg.value.id == "self")
            ):
                _add_function(project, module, arg, call, prefix, out, kind)
            elif isinstance(arg, ast.Call) and _is_tool_from_function(arg, kind):
                _add_from_function(project, module, arg, prefix, out, kind)
        elif _is_server_attr(func, _MOUNT_CALLS, server_names) and call.args:
            _follow_mount(project, module, call, depth, visited, out, prefix)
        else:
            _follow_server_argument(project, module, call, server_names, depth, visited, out)

    for kind in KINDS:
        _tool_object_loops(project, module, scope, server_names, prefix, out, kind)
    _getattr_loops(project, module, scope, server_names, prefix, out)
    if scope is module.tree:
        _side_effect_imports(project, module, server_names, depth, visited, out, prefix)


def _add_function(
    project: Project,
    module: Module,
    ref: ast.expr,
    registration: ast.expr,
    prefix: str,
    out: list[Registration],
    kind: str = "tool",
) -> None:
    found = project.definition(module, ref)
    if found is not None and isinstance(found[1], (ast.FunctionDef, ast.AsyncFunctionDef)):
        out.append(
            Registration(found[0], found[1], registration, prefix, registered_in=module, kind=kind)
        )


def _add_from_function(
    project: Project,
    module: Module,
    call: ast.Call,
    prefix: str,
    out: list[Registration],
    kind: str = "tool",
) -> None:
    """``Tool.from_function(fn, name=..., description=...)``, also ``Prompt`` and ``Resource``."""
    ref = next((kw.value for kw in call.keywords if kw.arg == "fn"), None)
    if ref is None and call.args:
        ref = call.args[0]
    if not isinstance(ref, ast.Name):
        return
    local = next(
        (
            n
            for n in ast.walk(module.tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == ref.id
        ),
        None,
    )
    if local is not None:
        out.append(Registration(module, local, call, prefix, kind=kind))
    else:
        _add_function(project, module, ref, call, prefix, out, kind)


def _tool_object(
    project: Project, module: Module, scope: ast.AST, name: str, kind: str = "tool"
) -> tuple[Module, ast.Call] | None:
    """The ``Tool.from_function(...)`` call a name is bound to, here or where it is imported
    from, or None when the name is something else."""
    for node in ast.walk(scope):  # a local x_tool = Tool.from_function(...)
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == name for t in node.targets)
            and isinstance(node.value, ast.Call)
            and _is_tool_from_function(node.value, kind)
        ):
            return module, node.value
    value = module.top_level(name)
    if isinstance(value, ast.Call) and _is_tool_from_function(value, kind):
        return module, value
    if value is None:
        found = project.import_of(module, name)
        if found is not None and found[1] is not None:
            source = found[0].top_level(found[1])
            if isinstance(source, ast.Call) and _is_tool_from_function(source, kind):
                return found[0], source
    return None


def _tool_object_loops(
    project: Project,
    module: Module,
    scope: ast.AST,
    server_names: set[str],
    prefix: str,
    out: list[Registration],
    kind: str = "tool",
) -> None:
    """``for t in all_tools: mcp.add_tool(t)`` or ``mcp.add_tool(t.fn, t.name, ...)``, where the
    list holds ``Tool.from_function(...)`` objects. Only lists that reach this server count."""
    for loop in ast.walk(scope):
        if not (isinstance(loop, ast.For) and isinstance(loop.target, ast.Name)):
            continue
        var = loop.target.id
        registers = any(
            isinstance(call, ast.Call)
            and _call_kind(call.func, server_names) == kind
            and call.args
            and (
                (isinstance(call.args[0], ast.Name) and call.args[0].id == var)
                or (
                    isinstance(call.args[0], ast.Attribute)
                    and isinstance(call.args[0].value, ast.Name)
                    and call.args[0].value.id == var
                )
            )
            for call in ast.walk(loop)
        )
        if not registers:
            continue
        lists: list[ast.expr] = []
        literal = _resolve_list(module, scope, loop.iter)
        if literal is not None:
            lists.append(literal)
        else:  # filtered first (tools_to_register = [t for t in all_tools if ...]): use the
            # module-level lists of tool objects that this module defines
            lists.extend(
                node.value
                for node in module.tree.body
                if isinstance(node, ast.Assign) and isinstance(node.value, (ast.List, ast.Tuple))
            )
        for seq in lists:
            assert isinstance(seq, (ast.List, ast.Tuple))
            for element in seq.elts:
                if isinstance(element, ast.Name):
                    found = _tool_object(project, module, module.tree, element.id, kind)
                    if found is not None:
                        _add_from_function(project, found[0], found[1], prefix, out, kind)


def _resolve_list(module: Module, scope: ast.AST, node: ast.expr) -> ast.expr | None:
    if isinstance(node, (ast.List, ast.Tuple)):
        return node
    if isinstance(node, ast.Name):
        value = module.top_level(node.id)
        if isinstance(value, (ast.List, ast.Tuple)):
            return value
        for assign in ast.walk(scope):  # a list assigned inside the function that loops
            if (
                isinstance(assign, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == node.id for t in assign.targets)
                and isinstance(assign.value, (ast.List, ast.Tuple))
                and assign.value.elts  # `selected = []` filled later: use the module's lists
            ):
                return assign.value
    return None


def _side_effect_imports(
    project: Project,
    module: Module,
    server_names: set[str],
    depth: int,
    visited: set[tuple[Path, int, frozenset[str], str]],
    out: list[Registration],
    prefix: str,
) -> None:
    """``import app.tools`` in the server module, where ``app/tools.py`` does
    ``from app.server import mcp`` and decorates functions with ``@mcp.tool``."""
    for dotted, attr, level in module.imports.values():
        targets: list[Path] = []
        if attr is None:
            path = project.resolve(module, dotted, level)
            if path is not None:
                targets.append(path)
        else:
            path = project.resolve(module, f"{dotted}.{attr}" if dotted else attr, level)
            if path is not None:
                targets.append(path)
        for path in targets:
            other = project.module(path)
            if other is None or other.path == module.path:
                continue
            aliases = {
                name
                for name, (src_dotted, src_attr, src_level) in other.imports.items()
                if src_attr in server_names
                and project.resolve(other, src_dotted, src_level) == module.path
            }
            if aliases:
                _collect(project, other, aliases, other.tree, depth + 1, visited, out, prefix)


def _follow_mount(
    project: Project,
    module: Module,
    call: ast.Call,
    depth: int,
    visited: set[tuple[Path, int, frozenset[str], str]],
    out: list[Registration],
    prefix: str,
) -> None:
    """``mcp.mount(sub_server, prefix=...)``: the sub-server's tools, with the prefix."""
    sub = call.args[0]
    if not isinstance(sub, ast.Name):
        return
    given = next(
        (_str_value(kw.value) for kw in call.keywords if kw.arg in {"prefix", "namespace"}), None
    )
    if given is None and len(call.args) > 1:
        given = _str_value(call.args[1])
    new_prefix = "_".join(p for p in (prefix, given or "") if p)
    if sub.id in _find_server_names(module.tree):
        mod, name = module, sub.id
    else:
        found = project.import_of(module, sub.id)
        if found is None or found[1] is None:
            return
        mod, name = found[0], found[1]
    mounted = (mod.path, -1, frozenset({name}), "mount")  # each server is mounted once
    if mounted in visited:
        return
    visited.add(mounted)
    _collect(project, mod, {name}, mod.tree, depth + 1, visited, out, new_prefix)


def _follow_server_argument(
    project: Project,
    module: Module,
    call: ast.Call,
    server_names: set[str],
    depth: int,
    visited: set[tuple[Path, int, frozenset[str], str]],
    out: list[Registration],
) -> None:
    """``register_tools(mcp)`` or ``SomeTools(mcp, ...)``: follow the server into the callee."""
    index = next(
        (i for i, a in enumerate(call.args) if isinstance(a, ast.Name) and a.id in server_names),
        None,
    )
    keyword = next(
        (
            kw.arg
            for kw in call.keywords
            if kw.arg and isinstance(kw.value, ast.Name) and kw.value.id in server_names
        ),
        None,
    )
    if index is None and keyword is None:
        return
    found = project.definition(module, call.func)
    if found is None:
        return
    mod, target = found
    if isinstance(target, (ast.FunctionDef, ast.AsyncFunctionDef)):
        param = _parameter(target, index, keyword, skip_first=False)
        if param:
            _collect(project, mod, {param}, target, depth + 1, visited, out)
    elif isinstance(target, ast.ClassDef):
        init = next(
            (
                n
                for n in target.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "__init__"
            ),
            None,
        )
        param = _parameter(init, index, keyword, skip_first=True) if init else None
        if init is None or not param:
            return
        names = {param}
        for node in ast.walk(init):  # self.mcp = mcp
            if (
                isinstance(node, ast.Assign)
                and isinstance(node.value, ast.Name)
                and node.value.id == param
            ):
                names.update(t.attr for t in node.targets if isinstance(t, ast.Attribute))
        _collect(project, mod, names, target, depth + 1, visited, out)


def _parameter(
    fn: FunctionNode, index: int | None, keyword: str | None, *, skip_first: bool
) -> str | None:
    params = [a.arg for a in [*fn.args.posonlyargs, *fn.args.args]]
    if skip_first:
        params = params[1:]
    if keyword is not None:
        names = params + [a.arg for a in fn.args.kwonlyargs]
        return keyword if keyword in names else None
    if index is not None and index < len(params):
        return params[index]
    return None


def _getattr_loops(
    project: Project,
    module: Module,
    scope: ast.AST,
    server_names: set[str],
    prefix: str,
    out: list[Registration],
) -> None:
    """``for m in (a, b): for name in m.__all__: mcp.tool(getattr(m, name))``."""
    for outer in ast.walk(scope):
        if not (
            isinstance(outer, ast.For)
            and isinstance(outer.target, ast.Name)
            and isinstance(outer.iter, (ast.Tuple, ast.List))
        ):
            continue
        for inner in ast.walk(outer):
            if not (
                isinstance(inner, ast.For)
                and isinstance(inner.target, ast.Name)
                and isinstance(inner.iter, ast.Attribute)
                and inner.iter.attr == "__all__"
                and isinstance(inner.iter.value, ast.Name)
                and inner.iter.value.id == outer.target.id
            ):
                continue
            for call in ast.walk(inner):
                if not (
                    isinstance(call, ast.Call)
                    and _is_server_attr(call.func, _REGISTER_CALLS, server_names)
                    and call.args
                    and isinstance(call.args[0], ast.Call)
                    and _call_name(call.args[0].func) == "getattr"
                ):
                    continue
                for element in outer.iter.elts:
                    mod = project.module_of(module, element)
                    if mod is None:
                        continue
                    for name in mod.dunder_all():
                        _add_function(
                            project, mod, ast.Name(id=name, ctx=ast.Load()), call, prefix, out
                        )


_DOC_SECTION_RE = re.compile(
    r"^\s*(Args|Arguments|Parameters|Params|Other Parameters|Returns?|Yields?|Raises|"
    r"Examples?|Notes?|Warnings?|See Also|References|Attributes|Keyword Args)\s*:?\s*$"
    r"|^\s*:(param|type|returns?|rtype|raises?)\b",
    re.IGNORECASE,
)


def _docstring_summary(docstring: str) -> str:
    """The text before the first structured section, which is what standalone fastmcp
    sends as the tool description (the sections go into the schema or are dropped)."""
    lines = docstring.splitlines()
    for i, line in enumerate(lines):
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        numpy_header = bool(line.strip()) and set(nxt.strip()) == {"-"}
        if _DOC_SECTION_RE.match(line) or numpy_header:
            return "\n".join(lines[:i]).strip()
    return docstring.strip()


def _with_docstring_descriptions(tool: ToolDef, docstring: str | None = None) -> ToolDef:
    update: dict[str, Any] = {}
    if docstring and tool.description == docstring:
        update["description"] = _docstring_summary(docstring) or None
    params = [
        p.model_copy(update={"description": p.doc_description})
        if not p.description and p.doc_description
        else p
        for p in tool.params
    ]
    update["params"] = params
    return tool.model_copy(update=update)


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
KINDS = ("tool", "prompt", "resource")
# decorator names, registration calls and from_function classes for each kind of object
_DECORATORS = {"tool": {"tool"}, "prompt": {"prompt"}, "resource": {"resource"}}
_CALLS = {
    "tool": _REGISTER_CALLS,
    "prompt": {"prompt", "add_prompt"},
    "resource": {"add_resource", "add_template"},
}
_CLASSES = {
    "tool": {"Tool", "FunctionTool"},
    "prompt": {"Prompt", "FunctionPrompt"},
    "resource": {"Resource", "FunctionResource", "ResourceTemplate", "FunctionResourceTemplate"},
}


def _call_kind(func: ast.expr, server_names: set[str]) -> str | None:
    """``tool`` for ``mcp.tool(...)`` / ``mcp.add_tool(...)``, ``prompt`` for ``mcp.prompt`` /
    ``mcp.add_prompt``, ``resource`` for ``mcp.add_resource`` / ``mcp.add_template``."""
    for kind in KINDS:
        if _is_server_attr(func, _CALLS[kind], server_names):
            return kind
    return None


_MOUNT_CALLS = {"mount", "import_server"}
_FROM_FUNCTION = "from_function"


def _is_tool_from_function(node: ast.expr, kind: str = "tool") -> bool:
    """``Tool.from_function(...)`` (or ``Prompt`` / ``Resource`` for those kinds)."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == _FROM_FUNCTION
        and _call_name(node.func.value) in _CLASSES[kind]
    )


def _is_server_attr(node: ast.expr, attrs: set[str], server_names: set[str]) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr in attrs
        and (owner := _owner_name(node.value)) is not None
        and (not server_names or owner in server_names)
    )


def _tool_functions(
    tree: ast.AST, server_names: set[str], kind: str = "tool"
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
            if _is_server_attr(target, _DECORATORS[kind], server_names):
                seen.add(id(node))
                yield node, decorator
                break
    calls = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and _is_server_attr(n.func, _CALLS[kind], server_names)
        and n.args
        and (
            isinstance(n.args[0], ast.Name)
            or (  # mcp.tool(self.method) inside a class
                isinstance(n.args[0], ast.Attribute)
                and isinstance(n.args[0].value, ast.Name)
                and n.args[0].value.id == "self"
            )
        )
    ]
    for call in sorted(calls, key=lambda c: (c.lineno, c.col_offset)):
        arg = call.args[0]
        name = arg.id if isinstance(arg, ast.Name) else arg.attr  # type: ignore[attr-defined]
        func = functions.get(name)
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


def _registration_args(node: FunctionNode, registration: ast.expr) -> list[ast.expr]:
    """Positional arguments that are not the function: ``@mcp.prompt("name")`` gives
    ``["name"]``, and so do ``Prompt.from_function(fn, "name")`` and ``mcp.prompt(fn, "name")``."""
    if not isinstance(registration, ast.Call):
        return []
    if registration in node.decorator_list:
        return list(registration.args)
    return list(registration.args[1:])


def _header_and_location(
    node: FunctionNode, lines: list[str], path: Path, docstring: str
) -> tuple[frozenset[str], SourceLocation]:
    first_line = min([node.lineno, *(d.lineno for d in node.decorator_list)])
    return (
        _suppressions(lines, first_line, node, docstring),
        SourceLocation(file=path, line=node.lineno, column=node.col_offset + 1),
    )


def _read_prompt(
    node: FunctionNode, registration: ast.expr, lines: list[str], path: Path, parses: bool
) -> PromptDef:
    """A prompt as the server lists it: name, description and arguments from the signature.
    Prompt arguments get the same ``Field(description=...)`` descriptions as tool parameters."""
    kwargs = _decorator_kwargs(registration)
    positional = _registration_args(node, registration)
    docstring = ast.get_docstring(node)
    description = _str_value(kwargs.get("description"))
    if description is None and docstring:
        description = _docstring_summary(docstring) if parses else docstring
    name = (
        _str_value(kwargs.get("name"))
        or (_str_value(positional[0]) if positional else None)
        or node.name
    )
    doc_params = _docstring_params(docstring or "")
    arguments = list(_read_params(node, doc_params, path))
    if parses:
        arguments = [
            a.model_copy(update={"description": a.doc_description})
            if not a.description and a.doc_description
            else a
            for a in arguments
        ]
    suppressed, location = _header_and_location(node, lines, path, docstring or "")
    return PromptDef(
        name=name,
        description=description or None,
        title=_str_value(kwargs.get("title")),
        arguments=arguments,
        suppressed=suppressed,
        location=location,
        origin="static",
        function_name=node.name,
    )


UNKNOWN_URI = "<unknown uri>"
"""Shown as ``<unknown uri: function>``, so two such resources keep separate scores."""


def _read_resource(
    node: FunctionNode, registration: ast.expr, lines: list[str], path: Path, parses: bool
) -> ResourceDef:
    """``@mcp.resource("weather://{city}")`` or ``Resource.from_function(fn, uri=...)``.
    A URI with ``{...}`` makes it a resource template."""
    kwargs = _decorator_kwargs(registration)
    positional = _registration_args(node, registration)
    docstring = ast.get_docstring(node)
    uri = _str_value(kwargs.get("uri") or kwargs.get("uri_template"))
    if uri is None and positional:
        uri = _str_value(positional[0])
    uri = uri or f"{UNKNOWN_URI[:-1]}: {node.name}>"
    description = _str_value(kwargs.get("description"))
    if description is None and docstring:
        description = _docstring_summary(docstring) if parses else docstring
    params = list(_read_params(node, _docstring_params(docstring or ""), path))
    if parses:
        params = [
            p.model_copy(update={"description": p.doc_description})
            if not p.description and p.doc_description
            else p
            for p in params
        ]
    suppressed, location = _header_and_location(node, lines, path, docstring or "")
    return ResourceDef(
        uri=uri,
        name=_str_value(kwargs.get("name")) or node.name,
        description=description or None,
        title=_str_value(kwargs.get("title")),
        mime_type=_str_value(kwargs.get("mime_type")),
        template="{" in uri,
        params=params,
        suppressed=suppressed,
        location=location,
        origin="static",
        function_name=node.name,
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
        if left is None and right is None:
            return None
        # "Known text " + SOMETHING_UNKNOWN: keep what is known, as for f-strings
        return (left if left is not None else "...") + (right if right is not None else "...")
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
