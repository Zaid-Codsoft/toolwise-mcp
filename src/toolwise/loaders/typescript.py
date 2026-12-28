"""Static loader for TypeScript and JavaScript MCP servers (``@modelcontextprotocol/sdk``).

Source files are parsed with tree-sitter and never run. The loader reads what ``McpServer``
would put in each definition:

* ``server.tool(name, description?, paramsShape?, annotations?, handler)`` (every overload)
* ``server.registerTool(name, { title, description, inputSchema, outputSchema, annotations },
  handler)``
* ``server.resource(name, uri | new ResourceTemplate(...), metadata?, handler)`` and
  ``server.registerResource(name, uri | template, config, handler)``
* ``server.prompt(name, description?, argsSchema?, handler)`` and
  ``server.registerPrompt(name, { title, description, argsSchema }, handler)``

Zod shapes are read for parameters: ``.describe("...")`` gives the description,
``.optional()`` / ``.nullish()`` / ``.default(x)`` make a parameter optional, ``z.enum([...])``
and ``z.literal(x)`` give the allowed values. Plain JSON Schema objects work too. Values may be
literals, template literals, ``+`` concatenations, ``[...].join(sep)`` and ``const`` names in
the same file or imported from another file of the project. Small helper functions that return
a zod schema (``function pathArg(what) { return z.string().describe(what) }``) are followed.

A value toolwise cannot read is never reported as missing: a parameter it cannot read is left
out, and a description it cannot read turns the description rules off for that tool.

Relative imports (``./tools/echo.js`` is ``./tools/echo.ts`` on disk) are followed inside the
project: the nearest folder above the entry with package.json, tsconfig.json or .git. Files
under node_modules are never read, and the walk is capped in files and size.
"""

from __future__ import annotations

import re
import textwrap
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from toolwise.loaders.errors import LoadError
from toolwise.model import ParamDef, PromptDef, ResourceDef, ServerModel, SourceLocation, ToolDef

if TYPE_CHECKING:
    from tree_sitter import Node, Parser

TS_SUFFIXES = frozenset({".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"})
"""File extensions the TypeScript loader handles."""

MAX_FILES = 200
MAX_FILE_BYTES = 1_000_000
MAX_DEPTH = 25
_PROJECT_MARKERS = ("package.json", "tsconfig.json", "jsconfig.json", ".git")
_EXCLUDED_PARTS = {"node_modules", ".git", "dist", "build", "out", ".next"}

INSTALL_HINT = (
    'TypeScript and JavaScript support needs the ts extra: pip install "toolwise-mcp[ts]"'
)

_SUPPRESS_RE = re.compile(r"toolwise:[ \t]*disable=([A-Za-z0-9_]+(?:[ \t]*,[ \t]*[A-Za-z0-9_]+)*)")
_TOOL_METHODS = {"tool", "registerTool"}
_RESOURCE_METHODS = {"resource", "registerResource"}
_PROMPT_METHODS = {"prompt", "registerPrompt"}
# the old API names are short, so they only count in files that use the MCP SDK
_GENERIC_METHODS = {"tool", "resource", "prompt"}
_ANNOTATION_KEYS = {"title", "readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}
# rules that read the description: off when the description is there but cannot be read
_DESCRIPTION_RULES = frozenset({"TW101", "TW102", "TW103", "TW104", "TW106", "TW305"})
_UNTYPED_ZOD = {"any", "unknown"}
_OPTIONAL_MODIFIERS = {"optional", "nullish", "default", "prefault", "catch"}
_WRAPPERS = {
    "parenthesized_expression",
    "as_expression",
    "satisfies_expression",
    "non_null_expression",
    "type_assertion",
}
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}
_UNKNOWN = "..."
_DECLARATIONS = {"variable_declarator", "function_declaration", "generator_function_declaration"}


def is_typescript_target(target: str) -> bool:
    """True when the target is a TypeScript or JavaScript file."""
    return Path(target).suffix.lower() in TS_SUFFIXES


def _parser_for(suffix: str) -> Parser:
    try:
        import tree_sitter_javascript
        import tree_sitter_typescript
        from tree_sitter import Language, Parser
    except ImportError as exc:
        raise LoadError(INSTALL_HINT) from exc
    if suffix in {".ts", ".mts", ".cts"}:
        language = Language(tree_sitter_typescript.language_typescript())
    elif suffix == ".tsx":
        language = Language(tree_sitter_typescript.language_tsx())
    else:
        language = Language(tree_sitter_javascript.language())
    return Parser(language)


# -- files and imports ------------------------------------------------------------------------


@dataclass
class TsModule:
    path: Path
    source: bytes
    root: Node
    # local name -> (resolved file or None for a package, imported name; "*" for a namespace)
    imports: dict[str, tuple[Path | None, str]] = field(default_factory=dict)
    zod_names: set[str] = field(default_factory=set)
    uses_sdk: bool = False
    _decls: dict[str, list[Node]] | None = None
    _line_starts: list[int] | None = None
    _lines: list[str] | None = None

    def text(self, node: Node) -> str:
        return self.source[node.start_byte : node.end_byte].decode("utf-8", "replace")

    def declarations(self) -> dict[str, list[Node]]:
        """Every ``const`` / ``let`` / ``var`` and function declared in the file, by name."""
        if self._decls is None:
            decls: dict[str, list[Node]] = {}
            for node in _walk(self.root):
                name: Node | None = None
                if node.type == "variable_declarator" or node.type in {
                    "function_declaration",
                    "generator_function_declaration",
                    "enum_declaration",
                }:
                    name = node.child_by_field_name("name")
                if name is not None and name.type == "identifier":
                    decls.setdefault(self.text(name), []).append(node)
            self._decls = decls
        return self._decls

    def location(self, node: Node, display: Path) -> SourceLocation:
        row, _ = node.start_point
        if self._line_starts is None:
            starts = [0]
            starts.extend(i + 1 for i, byte in enumerate(self.source) if byte == 0x0A)
            self._line_starts = starts
        line_start = self._line_starts[row] if row < len(self._line_starts) else 0
        column = len(self.source[line_start : node.start_byte].decode("utf-8", "replace")) + 1
        return SourceLocation(file=display, line=row + 1, column=column)

    def lines(self) -> list[str]:
        """Lines as tree-sitter counts them: split at \\n only, so a U+2028 or form feed inside
        a string does not shift the line numbers."""
        if self._lines is None:
            text = self.source.decode("utf-8", "replace")
            self._lines = [line.removesuffix("\r") for line in text.split("\n")]
        return self._lines


def _walk(node: Node) -> Iterator[Node]:
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.children))


def _project_root(entry: Path) -> Path:
    home = Path.home().resolve()
    for folder in [entry.parent, *entry.parents]:
        if folder in {Path(folder.anchor), home}:
            break
        if any((folder / marker).exists() for marker in _PROJECT_MARKERS):
            return folder
    return entry.parent


class TsProject:
    """The files of one TypeScript project that toolwise may read."""

    def __init__(self, entry: Path, sources: Mapping[Path, str] | None = None) -> None:
        self.entry = entry.resolve()
        self.root = _project_root(self.entry)
        self.sources = {p.resolve(): text for p, text in (sources or {}).items()}
        self._cache: dict[Path, TsModule | None] = {}

    def allowed(self, path: Path) -> bool:
        relative = path.relative_to(self.root).parts if self.root in path.parents else None
        if path != self.entry and relative is None:
            return False
        return not (_EXCLUDED_PARTS & set(relative or ()))

    def module(self, path: Path) -> TsModule | None:
        path = path.resolve()
        if path in self._cache:
            return self._cache[path]
        if len(self._cache) >= MAX_FILES or not self.allowed(path):
            return None
        self._cache[path] = None  # cycle-safe: a file is parsed at most once
        try:
            if path in self.sources:
                data = self.sources[path].encode("utf-8")
            else:
                if path.stat().st_size > MAX_FILE_BYTES:
                    return None
                data = path.read_bytes()
        except OSError:
            return None
        if len(data) > MAX_FILE_BYTES:
            return None
        tree = _parser_for(path.suffix.lower()).parse(data)
        mod = TsModule(path=path, source=data, root=tree.root_node)
        self._cache[path] = mod
        self._read_imports(mod)
        return mod

    def resolve(self, origin: Path, spec: str) -> Path | None:
        """``./tools/echo.js`` -> ``tools/echo.ts`` (or .tsx, .js, ``/index.ts``)."""
        if not spec.startswith("."):
            return None
        base = (origin.parent / spec).resolve()
        suffix = base.suffix.lower()
        stem = base.with_suffix("") if suffix in TS_SUFFIXES else base
        if suffix in {".js", ".jsx"}:
            candidates = [stem.with_suffix(s) for s in (".ts", ".tsx", ".js", ".jsx")]
        elif suffix in {".mjs", ".mts"}:
            candidates = [stem.with_suffix(".mts"), stem.with_suffix(".mjs")]
        elif suffix in {".cjs", ".cts"}:
            candidates = [stem.with_suffix(".cts"), stem.with_suffix(".cjs")]
        elif suffix in TS_SUFFIXES:
            candidates = [base]
        else:
            exts = (".ts", ".tsx", ".mts", ".js", ".mjs", ".cjs", ".jsx")
            candidates = [base.with_name(base.name + e) for e in exts]
            candidates += [base / f"index{e}" for e in exts]
        for candidate in candidates:
            if candidate.is_file() and self.allowed(candidate.resolve()):
                return candidate.resolve()
        return None

    def _read_imports(self, mod: TsModule) -> None:
        text = mod.source.decode("utf-8", "replace")
        mod.uses_sdk = "modelcontextprotocol" in text or "McpServer" in text
        mod.zod_names.add("z")
        for node in mod.root.children:
            if node.type in {"lexical_declaration", "variable_declaration"}:
                self._read_requires(mod, node)
                continue
            if node.type != "import_statement":
                continue
            require = next((c for c in node.children if c.type == "import_require_clause"), None)
            if require is not None:  # import x = require("./x")
                ident = next((c for c in require.children if c.type == "identifier"), None)
                spec = _plain_string(mod, require.child_by_field_name("source"))
                if ident is not None and spec is not None:
                    mod.imports[mod.text(ident)] = (self.resolve(mod.path, spec), "*")
                continue
            source = node.child_by_field_name("source")
            spec = _plain_string(mod, source) if source is not None else None
            if spec is None:
                continue
            is_zod = spec == "zod" or spec.startswith("zod/")
            target = self.resolve(mod.path, spec)
            for clause in node.children:
                if clause.type != "import_clause":
                    continue
                for part in clause.children:
                    if part.type == "identifier":  # default import
                        local = mod.text(part)
                        mod.imports[local] = (target, "default")
                        if is_zod:
                            mod.zod_names.add(local)
                    elif part.type == "namespace_import":
                        ident = next((c for c in part.children if c.type == "identifier"), None)
                        if ident is not None:
                            mod.imports[mod.text(ident)] = (target, "*")
                            if is_zod:
                                mod.zod_names.add(mod.text(ident))
                    elif part.type == "named_imports":
                        for spec_node in part.children:
                            if spec_node.type != "import_specifier":
                                continue
                            name = spec_node.child_by_field_name("name")
                            alias = spec_node.child_by_field_name("alias")
                            if name is None:
                                continue
                            imported = mod.text(name)
                            local = mod.text(alias) if alias is not None else imported
                            mod.imports[local] = (target, imported)
                            if is_zod and imported == "z":
                                mod.zod_names.add(local)

    def _read_requires(self, mod: TsModule, node: Node) -> None:
        """``const x = require("./x")`` and ``const { a, b: c } = require("./x")`` (CommonJS)."""
        for decl in node.named_children:
            if decl.type != "variable_declarator":
                continue
            name = decl.child_by_field_name("name")
            value = decl.child_by_field_name("value")
            spec = _required_spec(mod, value)
            if name is None or spec is None:
                continue
            target = self.resolve(mod.path, spec)
            is_zod = spec == "zod" or spec.startswith("zod/")
            if name.type == "identifier":
                mod.imports[mod.text(name)] = (target, "*")
                if is_zod:
                    mod.zod_names.add(mod.text(name))
                continue
            if name.type != "object_pattern":
                continue
            for part in name.named_children:
                if part.type == "shorthand_property_identifier_pattern":
                    imported = local = mod.text(part)
                elif part.type == "pair_pattern":
                    key = part.child_by_field_name("key")
                    alias = part.child_by_field_name("value")
                    if key is None or alias is None or alias.type != "identifier":
                        continue
                    imported, local = mod.text(key), mod.text(alias)
                else:
                    continue
                mod.imports[local] = (target, imported)
                if is_zod and imported == "z":
                    mod.zod_names.add(local)

    def imported_files(self, mod: TsModule) -> list[Path]:
        """Files this module imports or re-exports (type-only imports are skipped)."""
        found: list[Path] = []
        for node in _walk(mod.root):
            spec_node: Node | None = None
            if node.type in {"import_statement", "export_statement"}:
                if any(c.type == "type" for c in node.children):
                    continue
                spec_node = node.child_by_field_name("source")
                require = next(
                    (c for c in node.children if c.type == "import_require_clause"), None
                )
                if require is not None:
                    spec_node = require.child_by_field_name("source")
            elif node.type == "call_expression":
                func = node.child_by_field_name("function")
                args = node.child_by_field_name("arguments")
                if (
                    func is not None
                    and args is not None
                    and (func.type == "import" or mod.text(func) == "require")
                ):
                    spec_node = next((a for a in args.named_children), None)
            if spec_node is None:
                continue
            spec = _plain_string(mod, spec_node)
            if spec is None:
                continue
            path = self.resolve(mod.path, spec)
            if path is not None and path not in found:
                found.append(path)
        return found


# -- values -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Scope:
    """Where an expression is evaluated: its module and the helper-function arguments bound."""

    module: TsModule
    env: Mapping[str, tuple[Node, Scope]] = field(default_factory=dict)


@dataclass
class ZodInfo:
    kind: str
    description: str | None = None
    description_unknown: bool = False
    optional: bool = False
    enum: list[Any] | None = None
    shape: dict[str, tuple[Node, Scope]] | None = None


class Evaluator:
    """Reads constant values out of the syntax tree, following names and helper functions."""

    def __init__(self, project: TsProject) -> None:
        self.project = project

    # -- names --

    def lookup(self, name: str, scope: Scope, at: Node, depth: int) -> tuple[Node, Scope] | None:
        """The expression a name is bound to: a helper argument, a declaration in the file, or
        an export of another project file."""
        if depth > MAX_DEPTH:
            return None
        if name in scope.env:
            return scope.env[name]
        mod = scope.module
        if _is_parameter(name, at, mod):
            return None  # a function parameter: its value is only known at run time
        candidates = mod.declarations().get(name, [])
        best = _closest_declaration(candidates, at)
        if best is not None and not (
            best.type == "variable_declarator"
            and _required_spec(mod, best.child_by_field_name("value")) is not None
        ):
            if best.type == "variable_declarator":
                value = best.child_by_field_name("value")
                return (value, Scope(mod)) if value is not None else None
            return best, Scope(mod)
        imported = mod.imports.get(name)
        if imported is None or imported[0] is None:
            return None
        other = self.project.module(imported[0])
        if other is None:
            return None
        if imported[1] == "*":  # const x = require("./x") with module.exports = <value>
            return self._cjs_exports(other).get(_CJS_WHOLE)
        return self.exported(other, imported[1], depth + 1)

    def exported(self, mod: TsModule, name: str, depth: int) -> tuple[Node, Scope] | None:
        if depth > MAX_DEPTH:
            return None
        if name == "default":
            found = self._default_export(mod, depth)
            if found is not None:
                return found
        for decl in mod.declarations().get(name, []):
            if _top_level(decl):
                if decl.type == "variable_declarator":
                    value = decl.child_by_field_name("value")
                    return (value, Scope(mod)) if value is not None else None
                return decl, Scope(mod)
        local = self._local_export_alias(mod, name)  # const a = ...; export { a as b }
        if local is not None and local != name:
            return self.lookup(local, Scope(mod), mod.root, depth + 1)
        cjs = self._cjs_exports(mod).get(name)  # module.exports = { a } / exports.a = ...
        if cjs is not None:
            return cjs
        imported = mod.imports.get(name)  # import { X } from "./a"; export { X }
        if imported is not None and imported[0] is not None and imported[1] not in {"*"}:
            other = self.project.module(imported[0])
            if other is not None:
                return self.exported(other, imported[1], depth + 1)
        for node in mod.root.children:  # export * from "./a" / export { X } from "./a"
            if node.type != "export_statement":
                continue
            source = node.child_by_field_name("source")
            spec = _plain_string(mod, source) if source is not None else None
            if spec is None:
                continue
            # exported name -> name in the other file: export { a as b } from "./a"
            names: dict[str, str] = {}
            for clause in node.children:
                if clause.type != "export_clause":
                    continue
                for spec_node in clause.children:
                    if spec_node.type != "export_specifier":
                        continue
                    original = spec_node.child_by_field_name("name") or spec_node
                    alias = spec_node.child_by_field_name("alias")
                    names[mod.text(alias or original)] = mod.text(original)
            if any(c.type == "namespace_export" for c in node.children):
                continue  # export * as ns from "./a" exports ns only
            if names and name not in names:
                continue
            path = self.project.resolve(mod.path, spec)
            other = self.project.module(path) if path is not None else None
            if other is not None:
                found = self.exported(other, names.get(name, name), depth + 1)
                if found is not None:
                    return found
        return None

    def _default_export(self, mod: TsModule, depth: int) -> tuple[Node, Scope] | None:
        """``export default <value>`` or ``export default function ...``."""
        for node in mod.root.children:
            if node.type != "export_statement" or not any(
                c.type == "default" for c in node.children
            ):
                continue
            value = node.child_by_field_name("value") or node.child_by_field_name("declaration")
            if value is not None:
                return value, Scope(mod)
        return None

    def _local_export_alias(self, mod: TsModule, name: str) -> str | None:
        """The local name behind ``export { local as name }`` (no ``from``)."""
        for node in mod.root.children:
            if node.type != "export_statement" or node.child_by_field_name("source") is not None:
                continue
            for clause in node.children:
                if clause.type != "export_clause":
                    continue
                for spec in clause.children:
                    if spec.type != "export_specifier":
                        continue
                    local = spec.child_by_field_name("name")
                    alias = spec.child_by_field_name("alias")
                    if local is not None and mod.text(alias or local) == name:
                        return mod.text(local)
        return None

    def _cjs_exports(self, mod: TsModule) -> dict[str, tuple[Node, Scope]]:
        """CommonJS exports: ``module.exports = { a, b }``, ``module.exports.a = ...`` and
        ``exports.a = ...`` at the top level. ``module.exports = <value>`` is kept as a whole."""
        found: dict[str, tuple[Node, Scope]] = {}
        for node in mod.root.children:
            expr = node.named_children[0] if node.type == "expression_statement" else None
            if expr is None or expr.type != "assignment_expression":
                continue
            left = expr.child_by_field_name("left")
            right = expr.child_by_field_name("right")
            if left is None or right is None:
                continue
            target = mod.text(left).replace(" ", "")
            if target == "module.exports":
                found[_CJS_WHOLE] = (right, Scope(mod))
                if self.deref(right, Scope(mod))[0].type == "object":
                    found.update(self.object_entries(right, Scope(mod)))
            elif target.startswith(("module.exports.", "exports.")):
                key = target.rsplit(".", 1)[1]
                if key.isidentifier():
                    found[key] = (right, Scope(mod))
        return found

    def deref(self, node: Node, scope: Scope, depth: int = 0) -> tuple[Node, Scope]:
        """Follow names and strip ``as`` / parentheses until something concrete is left."""
        while depth <= MAX_DEPTH:
            depth += 1
            if node.type in _WRAPPERS:
                inner = node.named_children[0] if node.named_children else None
                if inner is None:
                    break
                node = inner
                continue
            if node.type in {"identifier", "shorthand_property_identifier"}:
                found = self.lookup(scope.module.text(node), scope, node, depth)
                if found is None:
                    break
                node, scope = found
                continue
            if node.type == "member_expression":
                found = self._namespace_member(node, scope, depth)
                if found is None:
                    break
                node, scope = found
                continue
            break
        return node, scope

    def _namespace_member(self, node: Node, scope: Scope, depth: int) -> tuple[Node, Scope] | None:
        """``ns.NAME`` with ``import * as ns from "./x"``, or ``OBJ.key`` of a const object."""
        obj = node.child_by_field_name("object")
        prop = node.child_by_field_name("property")
        if obj is None or prop is None or prop.type != "property_identifier":
            return None
        key = scope.module.text(prop)
        if obj.type == "identifier":
            imported = scope.module.imports.get(scope.module.text(obj))
            if imported is not None and imported[1] == "*" and imported[0] is not None:
                other = self.project.module(imported[0])
                return self.exported(other, key, depth + 1) if other is not None else None
        target, target_scope = self.deref(obj, scope, depth + 1)
        if target.type == "object":
            return self.object_entries(target, target_scope, depth + 1).get(key)
        return None

    # -- strings --

    def string(self, node: Node | None, scope: Scope, depth: int = 0) -> str | None:
        """The string value, with ``...`` for parts that cannot be read; None when nothing
        of it can be read."""
        if node is None or depth > MAX_DEPTH:
            return None
        node, scope = self.deref(node, scope, depth + 1)
        mod = scope.module
        if node.type == "string":
            return _string_literal(mod, node)
        if node.type == "template_string":
            return self._template(node, scope, depth)
        if node.type == "binary_expression":
            op = node.child_by_field_name("operator")
            if op is None or mod.text(op) != "+":
                return None
            left = self.string(node.child_by_field_name("left"), scope, depth + 1)
            right = self.string(node.child_by_field_name("right"), scope, depth + 1)
            if left is None and right is None:
                return None
            return (left if left is not None else _UNKNOWN) + (
                right if right is not None else _UNKNOWN
            )
        if node.type == "call_expression":
            return self._string_call(node, scope, depth)
        if node.type == "number":
            return mod.text(node)
        return None

    def _template(self, node: Node, scope: Scope, depth: int) -> str:
        mod = scope.module
        parts: list[str] = []
        for child in node.children:
            if child.type == "string_fragment":
                # line breaks in a template literal are always \n, also in a CRLF file
                parts.append(mod.text(child).replace("\r\n", "\n").replace("\r", "\n"))
            elif child.type == "escape_sequence":
                parts.append(_unescape(mod.text(child)))
            elif child.type == "template_substitution":
                inner = child.named_children[0] if child.named_children else None
                value = self.string(inner, scope, depth + 1)
                parts.append(value if value is not None else _UNKNOWN)
        return "".join(parts)

    def _string_call(self, node: Node, scope: Scope, depth: int) -> str | None:
        func = node.child_by_field_name("function")
        args = node.child_by_field_name("arguments")
        mod = scope.module
        if func is None:
            return None
        if func.type == "member_expression":
            obj = func.child_by_field_name("object")
            prop = func.child_by_field_name("property")
            method = mod.text(prop) if prop is not None else ""
            if obj is None:
                return None
            if method == "join":
                items, item_scope = self.deref(obj, scope, depth + 1)
                if items.type != "array":
                    return None
                arg = args.named_children[0] if args is not None and args.named_children else None
                sep = self.string(arg, scope, depth + 1) if arg is not None else ","
                values = [self.string(i, item_scope, depth + 1) for i in items.named_children]
                if all(v is None for v in values):
                    return None
                return (sep or "").join(v if v is not None else _UNKNOWN for v in values)
            if method in {"trim", "trimStart", "trimEnd"}:
                value = self.string(obj, scope, depth + 1)
                if value is None:
                    return None
                return {"trim": value.strip(), "trimStart": value.lstrip()}.get(
                    method, value.rstrip()
                )
            return None
        if func.type == "identifier" and mod.text(func) in {"dedent", "outdent"}:
            if args is not None and args.type == "template_string":  # dedent`...`
                text_node: Node | None = args
            else:
                text_node = (
                    args.named_children[0] if args is not None and args.named_children else None
                )
            value = self.string(text_node, scope, depth + 1)
            return textwrap.dedent(value).strip() if value is not None else None
        returned = self.call_result(node, scope, depth)
        return self.string(returned[0], returned[1], depth + 1) if returned else None

    # -- objects and literals --

    def object_entries(
        self, node: Node, scope: Scope, depth: int = 0
    ) -> dict[str, tuple[Node, Scope]]:
        """Keys of an object literal (spreads and shorthand properties followed)."""
        entries: dict[str, tuple[Node, Scope]] = {}
        if depth > MAX_DEPTH:
            return entries
        node, scope = self.deref(node, scope, depth + 1)
        if node.type == "member_expression":  # Schema.shape
            obj = node.child_by_field_name("object")
            prop = node.child_by_field_name("property")
            if obj is not None and prop is not None and scope.module.text(prop) == "shape":
                info = self.zod(obj, scope, depth + 1)
                if info is not None and info.shape is not None:
                    return dict(info.shape)
            return entries
        if node.type != "object":
            return entries
        mod = scope.module
        for child in node.named_children:
            if child.type == "pair":
                key = child.child_by_field_name("key")
                value = child.child_by_field_name("value")
                if key is None or value is None:
                    continue
                if key.type in {"string", "template_string"}:
                    name = self.string(key, scope, depth + 1)
                elif key.type == "computed_property_name":
                    inner = key.named_children[0] if key.named_children else None
                    name = self.string(inner, scope, depth + 1)
                else:
                    name = mod.text(key)
                if name is not None:
                    entries[name] = (value, scope)
            elif child.type == "shorthand_property_identifier":
                entries[mod.text(child)] = (child, scope)
            elif child.type == "spread_element":
                inner = child.named_children[0] if child.named_children else None
                if inner is not None:
                    entries.update(self.object_entries(inner, scope, depth + 1))
            elif child.type == "method_definition":
                name_node = child.child_by_field_name("name")
                if name_node is not None:
                    entries[mod.text(name_node)] = (child, scope)
        return entries

    def is_object(self, node: Node, scope: Scope) -> bool:
        return self.deref(node, scope)[0].type == "object"

    def literal(self, node: Node | None, scope: Scope, depth: int = 0) -> Any:
        """A JSON-like value, or ``_Missing`` when it cannot be read."""
        if node is None or depth > MAX_DEPTH:
            return MISSING
        node, scope = self.deref(node, scope, depth + 1)
        kind = node.type
        if kind in {"true", "false"}:
            return kind == "true"
        if kind in {"null", "undefined"} or (
            kind == "identifier" and scope.module.text(node) == "undefined"
        ):
            return None
        if kind == "number":
            text = scope.module.text(node).replace("_", "")
            try:
                return int(text, 0) if text.isdigit() or text.startswith("0x") else float(text)
            except ValueError:
                return MISSING
        if kind == "unary_expression":
            inner = self.literal(node.child_by_field_name("argument"), scope, depth + 1)
            op = node.child_by_field_name("operator")
            if op is not None and scope.module.text(op) == "-" and isinstance(inner, (int, float)):
                return -inner
            return MISSING
        if kind in {"string", "template_string", "binary_expression", "call_expression"}:
            value = self.string(node, scope, depth + 1)
            return value if value is not None else MISSING
        if kind == "array":
            return [self.literal(item, scope, depth + 1) for item in node.named_children]
        if kind == "object":
            return {
                key: self.literal(value, value_scope, depth + 1)
                for key, (value, value_scope) in self.object_entries(node, scope, depth + 1).items()
            }
        return MISSING

    # -- helper functions --

    def call_result(self, node: Node, scope: Scope, depth: int) -> tuple[Node, Scope] | None:
        """What a call to a small project function returns, with its arguments bound:
        ``pathArg("The file")`` where ``function pathArg(what) { return z.string()... }``."""
        if depth > MAX_DEPTH:
            return None
        func = node.child_by_field_name("function")
        args = node.child_by_field_name("arguments")
        if func is None or args is None or func.type != "identifier":
            return None
        found = self.lookup(scope.module.text(func), scope, func, depth + 1)
        if found is None:
            return None
        target, target_scope = self.deref(found[0], found[1], depth + 1)
        if target.type not in {"function_declaration", "arrow_function", "function_expression"}:
            return None
        body = target.child_by_field_name("body")
        if body is None:
            return None
        if body.type == "statement_block":
            returns = [c for c in body.named_children if c.type == "return_statement"]
            if len(returns) != 1 or not returns[0].named_children:
                return None
            body = returns[0].named_children[0]
        names = _parameter_names(target, target_scope.module)
        env = dict(target_scope.env)
        for name, arg in zip(names, args.named_children, strict=False):
            if name is not None:
                env[name] = (arg, scope)
        return body, Scope(target_scope.module, env)

    # -- zod --

    def zod(self, node: Node | None, scope: Scope, depth: int = 0) -> ZodInfo | None:
        """Read a zod schema expression: its type, description, optionality and enum values."""
        if node is None or depth > MAX_DEPTH:
            return None
        node, scope = self.deref(node, scope, depth + 1)
        if node.type != "call_expression":
            return None
        func = node.child_by_field_name("function")
        args = node.child_by_field_name("arguments")
        arg_nodes = list(args.named_children) if args is not None else []
        if func is None:
            return None
        mod = scope.module
        if func.type == "identifier":
            returned = self.call_result(node, scope, depth + 1)
            return self.zod(returned[0], returned[1], depth + 1) if returned else None
        if func.type != "member_expression":
            return None
        obj = func.child_by_field_name("object")
        prop = func.child_by_field_name("property")
        if obj is None or prop is None:
            return None
        method = mod.text(prop)
        if self._is_zod_namespace(obj, scope):
            return self._zod_base(method, arg_nodes, scope, depth)
        inner = self.zod(obj, scope, depth + 1)
        if inner is None:
            return None
        return self._zod_modifier(inner, method, arg_nodes, scope, depth)

    def _is_zod_namespace(self, node: Node, scope: Scope) -> bool:
        mod = scope.module
        if node.type == "identifier":
            return mod.text(node) in mod.zod_names and mod.text(node) not in scope.env
        if node.type == "member_expression":  # z.coerce.number()
            obj = node.child_by_field_name("object")
            prop = node.child_by_field_name("property")
            return (
                obj is not None
                and prop is not None
                and mod.text(prop) == "coerce"
                and self._is_zod_namespace(obj, scope)
            )
        return False

    def _zod_base(self, method: str, args: list[Node], scope: Scope, depth: int) -> ZodInfo:
        info = ZodInfo(kind=method)
        if method in {"enum", "literal"} and args:
            value = self.literal(args[0], scope, depth + 1)
            if method == "literal" and value is not MISSING:
                info.enum = [value]
            elif isinstance(value, list) and value and all(v is not MISSING for v in value):
                info.enum = value
            elif (
                isinstance(value, dict) and value and all(v is not MISSING for v in value.values())
            ):
                info.enum = list(value.values())  # z.enum({ A: "a" }) in zod 4
        elif method == "nativeEnum" and args:
            info.enum = self.enum_values(args[0], scope, depth + 1)
        elif method in {"object", "strictObject", "looseObject"}:
            info.kind = "object"
            info.shape = self.object_entries(args[0], scope, depth + 1) if args else {}
        elif method in {"optional", "nullish"} and args:  # z.optional(z.string())
            inner = self.zod(args[0], scope, depth + 1)
            if inner is not None:
                inner.optional = True
                return inner
            info.kind = "unknown_optional"
            info.optional = True
        elif method in {"union", "discriminatedUnion"} and args:
            options_node, options_scope = self.deref(args[-1], scope, depth + 1)
            if options_node.type == "array":
                options = [
                    self.zod(o, options_scope, depth + 1) for o in options_node.named_children
                ]
                values: list[Any] = []
                for option in options:
                    if option is None or option.kind != "literal" or option.enum is None:
                        values = []
                        break
                    values.extend(option.enum)
                info.enum = values or None
        if method in {"string", "email", "url", "uuid"} and args:
            self._read_params_description(info, args[0], scope, depth)
        return info

    def enum_values(self, node: Node, scope: Scope, depth: int) -> list[Any] | None:
        """Values of a TypeScript ``enum`` or a const object, as ``z.nativeEnum`` takes them;
        None when any value cannot be read."""
        target, target_scope = self.deref(node, scope, depth + 1)
        values: list[Any] = []
        if target.type == "object":
            value = self.literal(target, target_scope, depth + 1)
            values = list(value.values()) if isinstance(value, dict) else []
        elif target.type == "enum_declaration":
            body = target.child_by_field_name("body")
            following: Any = 0  # members without a value count up from the last number
            for member in body.named_children if body is not None else []:
                if member.type == "enum_assignment":
                    value = self.literal(member.child_by_field_name("value"), target_scope, depth)
                elif member.type == "property_identifier":
                    value = following
                else:
                    continue
                if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                    return None  # MISSING too: a computed member
                following = value + 1 if not isinstance(value, str) else MISSING
                values.append(value)
        if not values or any(v is MISSING or isinstance(v, (dict, list)) for v in values):
            return None
        return values

    def _read_params_description(self, info: ZodInfo, node: Node, scope: Scope, depth: int) -> None:
        """``z.string({ description: "..." })`` (zod 3 params)."""
        entries = self.object_entries(node, scope, depth + 1)
        if "description" in entries:
            value_node, value_scope = entries["description"]
            text = self.string(value_node, value_scope, depth + 1)
            info.description = text
            info.description_unknown = text is None

    def _zod_modifier(
        self, info: ZodInfo, method: str, args: list[Node], scope: Scope, depth: int
    ) -> ZodInfo:
        if method == "describe":
            text = self.string(args[0], scope, depth + 1) if args else None
            info.description = text
            info.description_unknown = text is None
        elif method == "meta" and args:
            entries = self.object_entries(args[0], scope, depth + 1)
            if "description" in entries:
                value_node, value_scope = entries["description"]
                text = self.string(value_node, value_scope, depth + 1)
                info.description = text
                info.description_unknown = text is None
        elif method in _OPTIONAL_MODIFIERS:
            info.optional = True
        elif method == "array":
            info = ZodInfo(kind="array", description=None)
        elif method == "or":
            info = ZodInfo(kind="union", description=info.description, optional=info.optional)
        elif method in {"extend", "merge", "safeExtend"} and info.shape is not None and args:
            other = self.zod(args[0], scope, depth + 1) if method == "merge" else None
            extra = (
                other.shape
                if other is not None and other.shape is not None
                else self.object_entries(args[0], scope, depth + 1)
            )
            info.shape = {**info.shape, **extra}
        elif method in {"pick", "omit"} and info.shape is not None and args:
            keys = set(self.object_entries(args[0], scope, depth + 1))
            info.shape = {k: v for k, v in info.shape.items() if (k in keys) == (method == "pick")}
        elif method == "partial" and info.shape is not None:
            info.shape = {
                k: (v[0], Scope(v[1].module, {**v[1].env, _PARTIAL: (v[0], v[1])}))
                for k, v in info.shape.items()
            }
        elif method == "required" and info.shape is not None:
            info.shape = {
                k: (v[0], Scope(v[1].module, {n: e for n, e in v[1].env.items() if n != _PARTIAL}))
                for k, v in info.shape.items()
            }
        return info

    # -- schemas --

    def shape(self, node: Node | None, scope: Scope, depth: int = 0) -> Shape | None:
        """Parameters of an ``inputSchema`` / ``argsSchema`` / params shape: a raw zod shape
        (``{ a: z.string() }``), ``z.object({...})``, ``Schema.shape``, a JSON Schema object,
        or any of those wrapped in a converter call (``zodToJsonSchema(Schema)``)."""
        if node is None or depth > MAX_DEPTH:
            return None
        node, scope = self.deref(node, scope, depth + 1)
        if node.type == "object":
            entries = self.object_entries(node, scope, depth + 1)
            if "properties" in entries and "type" in entries:
                return Shape(json_schema=self.literal(node, scope, depth + 1))
            return Shape(entries=entries)
        if node.type == "member_expression":
            obj = node.child_by_field_name("object")
            prop = node.child_by_field_name("property")
            if prop is not None and scope.module.text(prop) == "shape" and obj is not None:
                info = self.zod(obj, scope, depth + 1)
                if info is not None and info.shape is not None:
                    return Shape(entries=info.shape)
            return None
        if node.type == "call_expression":
            info = self.zod(node, scope, depth + 1)
            if info is not None:
                return Shape(entries=info.shape) if info.shape is not None else None
            args = node.child_by_field_name("arguments")
            first = args.named_children[0] if args is not None and args.named_children else None
            if first is not None:  # jsonSchema2020(shape), zodToJsonSchema(Schema)
                return self.shape(first, scope, depth + 1)
        return None


_PARTIAL = "\0partial"
_CJS_WHOLE = "\0module.exports"


class _Missing:
    def __repr__(self) -> str:
        return "MISSING"


MISSING: Any = _Missing()


@dataclass
class Shape:
    entries: dict[str, tuple[Node, Scope]] | None = None
    json_schema: Any = None


def _closest_declaration(candidates: list[Node], at: Node) -> Node | None:
    """Of several declarations with one name, the one whose scope holds ``at`` most closely."""
    if len(candidates) == 1:
        return candidates[0]
    best: Node | None = None
    best_start = -1
    for decl in candidates:
        scope = decl.parent
        while scope is not None and scope.type not in {"statement_block", "program", "class_body"}:
            scope = scope.parent
        if scope is None:
            continue
        if scope.start_byte <= at.start_byte < scope.end_byte and scope.start_byte > best_start:
            best, best_start = decl, scope.start_byte
    return best


def _is_parameter(name: str, at: Node, mod: TsModule) -> bool:
    node = at.parent
    while node is not None:
        if node.type in {
            "function_declaration",
            "arrow_function",
            "function_expression",
            "method_definition",
        } and name in _parameter_names(node, mod):
            return True
        node = node.parent
    return False


def _top_level(decl: Node) -> bool:
    parent = decl.parent
    while parent is not None and parent.type in {
        "lexical_declaration",
        "variable_declaration",
        "export_statement",
    }:
        parent = parent.parent
    return parent is not None and parent.type == "program"


def _parameter_names(func: Node, mod: TsModule) -> list[str | None]:
    params = func.child_by_field_name("parameters")
    if params is None:  # x => ...
        single = func.child_by_field_name("parameter")
        return [mod.text(single)] if single is not None else []
    names: list[str | None] = []
    for param in params.named_children:
        if param.type == "identifier":
            names.append(mod.text(param))
        elif param.type in {"required_parameter", "optional_parameter", "assignment_pattern"}:
            pattern = param.child_by_field_name("pattern") or param.child_by_field_name("left")
            pattern = pattern or (param.named_children[0] if param.named_children else None)
            ok = pattern is not None and pattern.type == "identifier"
            names.append(mod.text(pattern) if ok and pattern is not None else None)
        else:
            names.append(None)
    return names


def _unescape(text: str) -> str:
    body = text[1:]
    if not body:
        return text
    if body[0] in _ESCAPES:
        return _ESCAPES[body[0]]
    if body[0] == "u":
        digits = body[2:-1] if body.startswith("u{") else body[1:5]
        try:
            return chr(int(digits, 16))
        except ValueError:
            return text
    if body[0] == "x":
        try:
            return chr(int(body[1:3], 16))
        except ValueError:
            return text
    if body[0] in "\r\n":  # line continuation
        return ""
    return body


def _string_literal(mod: TsModule, node: Node) -> str:
    parts: list[str] = []
    for child in node.children:
        if child.type == "string_fragment":
            parts.append(mod.text(child))
        elif child.type == "escape_sequence":
            parts.append(_unescape(mod.text(child)))
    return "".join(parts)


def _required_spec(mod: TsModule, node: Node | None) -> str | None:
    """``"./x"`` of ``require("./x")``, else None."""
    if node is None or node.type != "call_expression":
        return None
    func = node.child_by_field_name("function")
    args = node.child_by_field_name("arguments")
    if func is None or args is None or mod.text(func) != "require" or not args.named_children:
        return None
    return _plain_string(mod, args.named_children[0])


def _plain_string(mod: TsModule, node: Node | None) -> str | None:
    if node is None:
        return None
    if node.type == "string":
        return _string_literal(mod, node)
    if node.type == "template_string" and not any(
        c.type == "template_substitution" for c in node.children
    ):
        return "".join(mod.text(c) for c in node.children if c.type == "string_fragment")
    return None


# -- registrations ----------------------------------------------------------------------------


@dataclass
class Registration:
    kind: str  # "tool", "resource" or "prompt"
    method: str
    call: Node
    args: list[Node]
    module: TsModule


def _registrations(mod: TsModule) -> Iterator[Registration]:
    for node in _walk(mod.root):
        if node.type != "call_expression":
            continue
        func = node.child_by_field_name("function")
        args = node.child_by_field_name("arguments")
        if func is None or args is None or func.type != "member_expression":
            continue
        prop = func.child_by_field_name("property")
        if prop is None:
            continue
        method = mod.text(prop)
        if method in _GENERIC_METHODS and not mod.uses_sdk:
            continue
        arg_nodes = [a for a in args.named_children if a.type != "comment"]
        if len(arg_nodes) < 2:
            continue
        if method in _TOOL_METHODS:
            kind = "tool"
        elif method in _RESOURCE_METHODS:
            kind = "resource"
        elif method in _PROMPT_METHODS:
            kind = "prompt"
        else:
            continue
        yield Registration(kind, method, node, arg_nodes, mod)


def _statement_of(node: Node) -> Node:
    current = node
    while current.parent is not None and current.parent.type not in {
        "program",
        "statement_block",
        "class_body",
        "switch_body",
    }:
        current = current.parent
    return current


def _suppressions(reg: Registration) -> frozenset[str]:
    """``// toolwise: disable=ID`` on the line above the statement, or on any line from the
    statement's start to the tool name."""
    lines = reg.module.lines()
    statement = _statement_of(reg.call)
    first = statement.start_point[0]
    last = reg.args[0].end_point[0]
    text_lines = lines[first : last + 1]
    above = first - 1
    while above >= 0 and lines[above].strip().startswith(("//", "/*", "*")):
        text_lines.insert(0, lines[above])
        above -= 1
    found: set[str] = set()
    for match in _SUPPRESS_RE.finditer("\n".join(text_lines)):
        found.update(p.strip().upper() for p in match.group(1).split(",") if p.strip())
    return frozenset(found)


class _Reader:
    def __init__(self, project: TsProject, cwd: Path) -> None:
        self.project = project
        self.cwd = cwd
        self.ev = Evaluator(project)

    def display(self, path: Path) -> Path:
        try:
            return path.relative_to(self.cwd.resolve())
        except ValueError:
            return path

    def loc(self, mod: TsModule, node: Node) -> SourceLocation:
        return mod.location(node, self.display(mod.path))

    def params(self, shape: Shape | None) -> list[ParamDef]:
        if shape is None:
            return []
        if shape.entries is None:
            return self._json_params(shape.json_schema)
        params: list[ParamDef] = []
        for name, (node, scope) in shape.entries.items():
            info = self.ev.zod(node, scope)
            if info is None:
                continue  # cannot be read: never report it as undocumented
            partial = _PARTIAL in scope.env
            params.append(
                ParamDef(
                    name=name,
                    annotation=f"z.{info.kind}()",
                    required=not (info.optional or partial),
                    description=info.description if not info.description_unknown else _UNKNOWN,
                    has_type=info.kind not in _UNTYPED_ZOD,
                    enum=info.enum,
                    location=self.loc(scope.module, _key_node(node)),
                )
            )
        return params

    def _json_params(self, schema: Any) -> list[ParamDef]:
        if not isinstance(schema, dict):
            return []
        properties = schema.get("properties")
        required = schema.get("required")
        required_names = (
            {r for r in required if isinstance(r, str)} if isinstance(required, list) else set()
        )
        params: list[ParamDef] = []
        if not isinstance(properties, dict):
            return params
        for name, prop in properties.items():
            if not isinstance(prop, dict):
                continue
            description = prop.get("description")
            enum = prop.get("enum")
            kind = prop.get("type")
            params.append(
                ParamDef(
                    name=name,
                    annotation=kind if isinstance(kind, str) else None,
                    required=name in required_names,
                    description=description
                    if isinstance(description, str)
                    else (_UNKNOWN if description is MISSING else None),
                    has_type=any(k in prop for k in ("type", "anyOf", "oneOf", "enum", "$ref")),
                    enum=enum if isinstance(enum, list) and MISSING not in enum else None,
                )
            )
        return params

    def text_of(self, entries: dict[str, tuple[Node, Scope]], key: str) -> tuple[str | None, bool]:
        """(value, unknown): unknown is True when the key is there but cannot be read."""
        if key not in entries:
            return None, False
        node, scope = entries[key]
        value = self.ev.string(node, scope)
        if value is None:
            literal = self.ev.literal(node, scope)
            if literal is None:  # description: undefined / null
                return None, False
            return None, True
        return value, False

    def annotations(self, node: Node | None, scope: Scope) -> dict[str, Any]:
        if node is None:
            return {}
        value = self.ev.literal(node, scope)
        if not isinstance(value, dict):
            return {"_dynamic": True}
        result = {k: v for k, v in value.items() if v is not MISSING and v is not None}
        if any(v is MISSING for v in value.values()):
            result["_dynamic"] = True
        return result

    def tool(self, reg: Registration) -> ToolDef | None:
        mod, args = reg.module, reg.args
        scope = Scope(mod)
        name = self.ev.string(args[0], scope)
        if name is None or _UNKNOWN in name:
            return None  # a name passed in by a wrapper function: nothing to check
        description: str | None = None
        unknown_description = False
        title: str | None = None
        params: list[ParamDef] = []
        annotations: dict[str, Any] = {}
        output_schema: dict[str, Any] | None = None
        if reg.method == "registerTool":
            config = self.ev.object_entries(args[1], scope)
            if not config and not self.ev.is_object(args[1], scope):
                return None
            description, unknown_description = self.text_of(config, "description")
            title = self.text_of(config, "title")[0]
            if "inputSchema" in config:
                params = self.params(self.ev.shape(*config["inputSchema"]))
            if "outputSchema" in config:
                out = self.ev.shape(*config["outputSchema"])
                props: dict[str, Any] = (
                    {k: {} for k in (out.entries or {})} if out is not None else {}
                )
                output_schema = {"type": "object", "properties": props}
            if "annotations" in config:
                annotations = self.annotations(*config["annotations"])
        else:
            rest = args[1:-1]  # the last argument is the handler
            if rest and self.ev.string(rest[0], scope) is not None:
                description = self.ev.string(rest[0], scope)
                rest = rest[1:]
            elif rest and not self._readable_object(rest[0], scope):
                # a description built at run time, or a value from outside the project
                unknown_description = True
                rest = rest[1:]
            if rest:
                first = rest[0]
                if self._looks_like_annotations(first, scope) and len(rest) == 1:
                    annotations = self.annotations(first, scope)
                else:
                    params = self.params(self.ev.shape(first, scope))
                    if len(rest) > 1:
                        annotations = self.annotations(rest[1], scope)
        if "title" in annotations:
            title = title or (
                annotations["title"] if isinstance(annotations["title"], str) else None
            )
            annotations = {k: v for k, v in annotations.items() if k != "title"}
        suppressed = _suppressions(reg)
        if unknown_description:
            suppressed |= _DESCRIPTION_RULES
            description = description or _UNKNOWN
        return ToolDef(
            name=name,
            description=description,
            title=title,
            params=params,
            annotations=annotations,
            suppressed=suppressed,
            location=self.loc(mod, args[0]),
            origin="static",
            language="typescript",
            registered_by="call",
            output_schema=output_schema,
        )

    def _readable_object(self, node: Node, scope: Scope) -> bool:
        return self.ev.deref(node, scope)[0].type == "object" or (
            self.ev.shape(node, scope) is not None
        )

    def _looks_like_annotations(self, node: Node, scope: Scope) -> bool:
        entries = self.ev.object_entries(node, scope)
        if not entries:
            return False
        return set(entries) <= _ANNOTATION_KEYS and all(
            self.ev.zod(value, value_scope) is None for value, value_scope in entries.values()
        )

    def resource(self, reg: Registration) -> ResourceDef | None:
        mod, args = reg.module, reg.args
        scope = Scope(mod)
        name = self.ev.string(args[0], scope)
        if name is None or len(args) < 3:
            return None
        uri_node, uri_scope = self.ev.deref(args[1], scope)
        template = uri_node.type == "new_expression"
        if template:
            ctor_args = uri_node.child_by_field_name("arguments")
            first = (
                ctor_args.named_children[0]
                if ctor_args is not None and ctor_args.named_children
                else None
            )
            uri = self.ev.string(first, uri_scope)
        else:
            uri = self.ev.string(uri_node, uri_scope)
        metadata: dict[str, tuple[Node, Scope]] = {}
        if len(args) >= 4:
            metadata = self.ev.object_entries(args[2], scope)
        description, unknown = self.text_of(metadata, "description")
        mime = self.text_of(metadata, "mimeType")[0]
        title = self.text_of(metadata, "title")[0]
        suppressed = _suppressions(reg)
        if unknown:
            suppressed |= {"TW501", "TW502"}
        return ResourceDef(
            uri=uri or f"<unknown uri: {name}>",
            name=name,
            description=description,
            title=title,
            mime_type=mime,
            template=template,
            suppressed=suppressed,
            location=self.loc(mod, args[0]),
            origin="static",
            language="typescript",
        )

    def prompt(self, reg: Registration) -> PromptDef | None:
        mod, args = reg.module, reg.args
        scope = Scope(mod)
        name = self.ev.string(args[0], scope)
        if name is None or _UNKNOWN in name:
            return None
        description: str | None = None
        unknown = False
        title: str | None = None
        arguments: list[ParamDef] = []
        if reg.method == "registerPrompt":
            config = self.ev.object_entries(args[1], scope)
            description, unknown = self.text_of(config, "description")
            title = self.text_of(config, "title")[0]
            if "argsSchema" in config:
                arguments = self.params(self.ev.shape(*config["argsSchema"]))
        else:
            rest = args[1:-1]
            if rest and self.ev.string(rest[0], scope) is not None:
                description = self.ev.string(rest[0], scope)
                rest = rest[1:]
            elif rest and not self._readable_object(rest[0], scope):
                unknown = True
                rest = rest[1:]
            if rest:
                arguments = self.params(self.ev.shape(rest[0], scope))
        suppressed = _suppressions(reg)
        if unknown:
            suppressed |= {"TW511"}
        return PromptDef(
            name=name,
            description=description,
            title=title,
            arguments=arguments,
            suppressed=suppressed,
            location=self.loc(mod, args[0]),
            origin="static",
            language="typescript",
        )


def _key_node(value: Node) -> Node:
    """The key of the ``pair`` a shape value belongs to, for the parameter's location."""
    parent = value.parent
    if parent is not None and parent.type == "pair":
        key = parent.child_by_field_name("key")
        if key is not None:
            return key
    return value


def load_typescript(
    target: str, cwd: Path | None = None, sources: Mapping[Path, str] | None = None
) -> ServerModel:
    """Load the tools, resources and prompts registered in a TypeScript or JavaScript file and
    the project files it imports, without running any of it. ``sources`` holds unsaved editor
    text that replaces what is on disk."""
    cwd = cwd or Path.cwd()
    path = Path(target)
    if not path.is_absolute():
        path = cwd / path
    path = path.resolve()
    if not path.is_file() and path not in {p.resolve() for p in (sources or {})}:
        raise LoadError(f"Not a file: {target}")
    project = TsProject(path, sources)
    entry = project.module(path)
    if entry is None:
        raise LoadError(f"Could not read {target} (missing, too large or not allowed)")
    if entry.root.has_error and not any(True for _ in _registrations(entry)):
        raise LoadError(f"Could not parse {target}")

    reader = _Reader(project, cwd)
    tools: list[ToolDef] = []
    resources: list[ResourceDef] = []
    prompts: list[PromptDef] = []
    seen: set[tuple[Path, str, str]] = set()
    queue = [entry]
    visited = {entry.path}
    while queue:
        mod = queue.pop(0)
        for reg in _registrations(mod):
            # the same definition registered in two branches (if modern ... else ...) is one
            # tool to a client, not a duplicate
            key = (mod.path, reg.kind, " ".join(mod.text(a) for a in reg.args[:-1]))
            if key in seen:
                continue
            seen.add(key)
            if reg.kind == "tool":
                tool = reader.tool(reg)
                if tool is not None:
                    tools.append(tool)
            elif reg.kind == "resource":
                resource = reader.resource(reg)
                if resource is not None:
                    resources.append(resource)
            else:
                prompt = reader.prompt(reg)
                if prompt is not None:
                    prompts.append(prompt)
        for imported in project.imported_files(mod):
            if imported in visited:
                continue
            visited.add(imported)
            next_mod = project.module(imported)
            if next_mod is not None:
                queue.append(next_mod)
    if not (tools or resources or prompts):
        raise LoadError(
            f"No tools found in {target}. toolwise looks for server.tool(...), "
            "server.registerTool(...), resource and prompt registrations from "
            "@modelcontextprotocol/sdk, also in project files this file imports. If tools are "
            "registered another way, try a live mode (--stdio or --url)."
        )
    return ServerModel(
        source=str(reader.display(path)), tools=tools, resources=resources, prompts=prompts
    )
