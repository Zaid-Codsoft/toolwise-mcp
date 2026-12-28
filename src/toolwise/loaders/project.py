"""Following imports inside the project, so tools registered from other modules are found.

Everything here is static: files are parsed with ``ast`` and never imported. Only files under
the project's own roots are read (the target's top package's parent folder, the current folder
and ``./src``), never ``site-packages``. The walk is capped (``MAX_FILES``, ``MAX_DEPTH``) and is
safe against import cycles.

Patterns this covers, beyond ``@mcp.tool`` in the target file:

* ``register_tools(mcp)`` / ``SomeTools(mcp, ...)`` where the function or class lives in another
  module and registers tools on the parameter it receives (``@param.tool``, ``param.tool(fn)``,
  ``param.tool(self.method)``)
* ``mcp.tool(fn)`` / ``mcp.add_tool(fn)`` with ``fn`` imported from another module
* ``mcp.add_tool(Tool.from_function(fn, ...))`` and ``x_tool = Tool.from_function(fn, ...)``
  objects, in the target or imported into it
* ``mcp.mount(sub_server)`` / ``mcp.import_server(sub_server)`` with an optional prefix
* ``for m in (mod_a, mod_b): for name in m.__all__: mcp.tool(getattr(m, name))``
"""

from __future__ import annotations

import ast
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from toolwise.loaders.parsing import parse_source

MAX_FILES = 50
MAX_FILE_BYTES = 1_000_000
_PROJECT_MARKERS = ("pyproject.toml", "setup.cfg", "setup.py", ".git")
MAX_DEPTH = 5
_FROM_FUNCTION = "from_function"
_MOUNT_CALLS = {"mount", "import_server"}
_EXCLUDED_PARTS = {"site-packages", "dist-packages", ".venv", "venv", "node_modules", ".tox"}

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass
class Module:
    path: Path
    tree: ast.Module
    lines: list[str]
    # local name -> (dotted module, attribute or None for a module import, relative level)
    imports: dict[str, tuple[str, str | None, int]] = field(default_factory=dict)

    def top_level(self, name: str) -> ast.AST | None:
        """The function, class or assigned value bound to ``name`` at module level."""
        for node in self.tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.name == name:
                    return node
            elif isinstance(node, ast.Assign):
                if any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
                    return node.value
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == name
                and node.value is not None
            ):
                return node.value
        return None

    def dunder_all(self) -> list[str]:
        value = self.top_level("__all__")
        if isinstance(value, (ast.List, ast.Tuple)):
            return [
                e.value
                for e in value.elts
                if isinstance(e, ast.Constant) and isinstance(e.value, str)
            ]
        return []


def _read_imports(tree: ast.Module) -> dict[str, tuple[str, str | None, int]]:
    imports: dict[str, tuple[str, str | None, int]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    continue
                imports[alias.asname or alias.name] = (node.module or "", alias.name, node.level)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    imports[alias.asname] = (alias.name, None, 0)
                else:
                    imports[alias.name] = (alias.name, None, 0)  # used as a.b.c.func
    return imports


@dataclass
class Registration:
    """A tool function found somewhere in the project and how it was registered."""

    module: Module
    function: FunctionNode
    registration: ast.expr
    prefix: str = ""
    # the module whose code registers the tool, when that is not where it is defined
    registered_in: Module | None = None
    kind: str = "tool"
    """"tool", "prompt" or "resource"."""


def _project_root(entry: Path, chain: list[Path]) -> Path:
    """The nearest folder above the target with pyproject.toml, setup.cfg, setup.py or .git;
    without one, the folder that holds the target's top package. Never / or the home folder."""
    home = Path.home().resolve()
    for folder in [entry.parent, *entry.parents]:
        if folder in {Path(folder.anchor), home}:
            break
        if any((folder / marker).exists() for marker in _PROJECT_MARKERS):
            return folder
    return (chain[-1] if chain else entry.parent).resolve()


class Project:
    def __init__(self, entry: Path, cwd: Path, sources: Mapping[Path, str] | None = None) -> None:
        self.entry = entry.resolve()
        # unsaved editor text (language server) that replaces what is on disk
        self.sources = {p.resolve(): text for p, text in (sources or {}).items()}
        # every folder that holds a package on the way up from the target is a possible
        # import root (a stray __init__.py higher up must not hide the real one)
        chain = []
        folder = self.entry.parent
        while (folder / "__init__.py").exists() and folder.parent != folder:
            chain.append(folder.parent)
            folder = folder.parent
        self.project_root = _project_root(self.entry, chain)
        candidates = [*chain, self.entry.parent, cwd, cwd / "src"]
        self.roots: list[Path] = []
        for root in candidates:
            resolved = root.resolve()
            inside = resolved == self.project_root or self.project_root in resolved.parents
            if resolved.is_dir() and inside and resolved not in self.roots:
                self.roots.append(resolved)
        self._cache: dict[Path, Module | None] = {}
        self.unresolved: list[str] = []

    # -- files ---------------------------------------------------------------------------

    def module(self, path: Path) -> Module | None:
        path = path.resolve()
        if path in self._cache:
            return self._cache[path]
        if len(self._cache) >= MAX_FILES or not self._allowed(path):
            return None
        try:
            if path in self.sources:
                source = self.sources[path]
            elif path.stat().st_size > MAX_FILE_BYTES:
                self._cache[path] = None
                return None
            else:
                source = path.read_text(encoding="utf-8")
            tree = parse_source(source, str(path))
        except (OSError, SyntaxError, UnicodeDecodeError, ValueError, RecursionError, MemoryError):
            self._cache[path] = None
            return None
        mod = Module(path=path, tree=tree, lines=source.splitlines(), imports=_read_imports(tree))
        self._cache[path] = mod
        return mod

    def _allowed(self, path: Path) -> bool:
        # path is already resolved, so a symlink that points outside the project is refused
        if _EXCLUDED_PARTS & set(path.parts):
            return False
        if not (path == self.project_root or self.project_root in path.parents):
            return False
        return any(path == r or r in path.parents for r in self.roots)

    def _module_file(self, base: Path, dotted: str) -> Path | None:
        parts = [p for p in dotted.split(".") if p]
        target = base.joinpath(*parts) if parts else base
        for candidate in (target.with_suffix(".py"), target / "__init__.py"):
            if parts and candidate.is_file():
                return candidate
        if not parts and (base / "__init__.py").is_file():
            return base / "__init__.py"
        return None

    def resolve(self, origin: Module, dotted: str, level: int) -> Path | None:
        if level:
            base = origin.path.parent
            for _ in range(level - 1):
                base = base.parent
            return self._module_file(base, dotted)
        for root in self.roots:
            found = self._module_file(root, dotted)
            if found is not None:
                return found
        return None

    def import_of(self, origin: Module, name: str) -> tuple[Module, str | None] | None:
        """Where an imported local name comes from: (module, name in it) or (module, None)."""
        entry = origin.imports.get(name)
        if entry is None:
            return None
        dotted, attr, level = entry
        if attr is not None:
            submodule = self.resolve(origin, f"{dotted}.{attr}" if dotted else attr, level)
            if submodule is not None and (mod := self.module(submodule)) is not None:
                return mod, None
            path = self.resolve(origin, dotted, level)
            mod = self.module(path) if path is not None else None
            return (mod, attr) if mod is not None else None
        path = self.resolve(origin, dotted, level)
        mod = self.module(path) if path is not None else None
        return (mod, None) if mod is not None else None

    def definition(
        self, origin: Module, node: ast.expr, depth: int = 0
    ) -> tuple[Module, ast.AST] | None:
        """Follow a name (``fn``, ``mod.fn``, ``a.b.fn``) to where it is defined."""
        if depth > MAX_DEPTH:
            return None
        if isinstance(node, ast.Name):
            local = origin.top_level(node.id)
            if local is not None:
                return origin, local
            found = self.import_of(origin, node.id)
            if found is None:
                return None
            mod, attr = found
            if attr is None:
                return None
            return self.definition(mod, ast.Name(id=attr, ctx=ast.Load()), depth + 1)
        if isinstance(node, ast.Attribute):
            prefix = ast.unparse(node.value)
            found = self.import_of(origin, prefix)
            if found is None and "." in prefix:
                path = self.resolve(origin, prefix, 0)
                dotted_mod = self.module(path) if path is not None else None
                found = (dotted_mod, None) if dotted_mod is not None else None
            if found is None:
                return None
            mod, attr = found
            if attr is not None:  # from pkg import sub; sub.fn where sub is a name in pkg
                return None
            return self.definition(mod, ast.Name(id=node.attr, ctx=ast.Load()), depth + 1)
        return None

    def module_of(self, origin: Module, node: ast.expr) -> Module | None:
        """The module a name refers to (``import pkg.mod as m`` / ``from pkg import mod``)."""
        key = ast.unparse(node)
        found = self.import_of(origin, key)
        if found is not None and found[1] is None:
            return found[0]
        return None
