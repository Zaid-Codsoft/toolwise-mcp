"""Language server: ``toolwise lsp`` shows findings in the editor as you type.

It speaks the Language Server Protocol over stdin/stdout (pygls, the optional ``lsp`` extra).
When a Python file (or a TypeScript / JavaScript file, with the ``ts`` extra) that defines an
MCP server is opened, changed or saved, the file is checked with the static loaders and the
findings are published as diagnostics: on that file, and on the project files its tools come
from. Unsaved text in open editors is used instead of what is on disk. User code is never
imported or run.

Code actions:

* a quick fix for each safe fix (the same edit ``toolwise check --fix`` makes), Python only
* "Fix all safe toolwise problems" for the whole file (``source.fixAll.toolwise``)
* "Disable ID for tool 'name'", which adds ``# toolwise: disable=ID`` (``//`` in TypeScript)
  to the tool's line, or appends the id to the comment that is already there
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lsprotocol import types

from toolwise import __version__
from toolwise.config import Config, ConfigError, load_config
from toolwise.engine import CheckResult, check_server
from toolwise.loaders import LoadError, load_static
from toolwise.loaders.typescript import TS_SUFFIXES
from toolwise.model import Finding, Severity, SourceLocation

log = logging.getLogger(__name__)

SOURCE = "toolwise"
DOCS_URL = "https://github.com/Zaid-Codsoft/toolwise-mcp/blob/main/docs/rules.md"
DEBOUNCE_SECONDS = 0.5
FIX_ALL_KIND = f"{types.CodeActionKind.SourceFixAll.value}.toolwise"

_SEVERITY = {
    Severity.ERROR: types.DiagnosticSeverity.Error,
    Severity.WARNING: types.DiagnosticSeverity.Warning,
    Severity.INFO: types.DiagnosticSeverity.Information,
}
# a quick look before parsing: files that cannot hold an MCP server are skipped
_PY_HINT = re.compile(r"FastMCP|MCPServer|\bmcp\b|\.tool\b")
_TS_HINT = re.compile(
    r"modelcontextprotocol|McpServer|registerTool|registerPrompt|registerResource"
)
_SUPPRESS_RE = re.compile(r"toolwise:[ \t]*disable=[A-Za-z0-9_]+(?:[ \t]*,[ \t]*[A-Za-z0-9_]+)*")
# LSP lines end at \n, \r\n or \r only (str.splitlines also splits at U+2028, form feed, ...)
_LINE_BREAK_RE = re.compile(r"\r\n|\r|\n")
# nodes a line comment cannot be appended inside of
_TS_TOKENS = {"string", "template_string", "comment", "regex"}


def split_lines(text: str) -> list[str]:
    """The lines of ``text`` as the editor numbers them."""
    return _LINE_BREAK_RE.split(text)


def units(text: str, encoding: str = "utf-16") -> int:
    """Length of ``text`` in the position encoding the client and server agreed on."""
    if encoding == "utf-8":
        return len(text.encode("utf-8"))
    if encoding == "utf-32":
        return len(text)
    return len(text.encode("utf-16-le")) // 2


def typescript_available() -> bool:
    return importlib.util.find_spec("tree_sitter_typescript") is not None


def supported(path: Path) -> bool:
    suffix = path.suffix.lower()
    if suffix == ".py":
        return True
    return suffix in TS_SUFFIXES and typescript_available()


def _looks_like_server(path: Path, text: str) -> bool:
    hint = _PY_HINT if path.suffix.lower() == ".py" else _TS_HINT
    return hint.search(text) is not None


@dataclass
class Analysis:
    """One check of one entry file."""

    path: Path
    cwd: Path
    result: CheckResult
    texts: dict[Path, str] = field(default_factory=dict)
    encoding: str = "utf-16"
    """Position encoding of the editor (LSP default UTF-16)."""

    def file_of(self, location: SourceLocation) -> Path:
        if location.file is None:
            return self.path
        file = location.file if location.file.is_absolute() else self.cwd / location.file
        return file.resolve()

    def text_of(self, path: Path) -> str:
        if path not in self.texts:
            try:
                self.texts[path] = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                self.texts[path] = ""
        return self.texts[path]


def analyze(
    path: Path, text: str, open_texts: Mapping[Path, str] | None = None, root: Path | None = None
) -> Analysis | None:
    """Check one file as a server entry point. None when it holds no MCP server."""
    path = path.resolve()
    if not supported(path) or not _looks_like_server(path, text):
        return None
    texts = {p.resolve(): t for p, t in (open_texts or {}).items()}
    texts[path] = text
    cwd = root.resolve() if root is not None and root.resolve() in path.parents else path.parent
    try:
        config = load_config(start=path.parent)
    except ConfigError as exc:
        log.warning("toolwise config ignored: %s", exc)
        config = Config()
    try:
        server = load_static(str(path), cwd=cwd, sources=texts)
    except LoadError:
        return None
    except Exception:  # a crash in a loader must not take the editor down
        log.exception("toolwise could not check %s", path)
        return None
    return Analysis(path=path, cwd=cwd, result=check_server(server, config), texts=texts)


def _range(
    text: str, location: SourceLocation, python: bool = False, encoding: str = "utf-16"
) -> types.Range:
    """The LSP range of a finding: from its column to the end of its line. Python columns are
    UTF-8 byte offsets (``ast``), TypeScript columns count characters; the editor counts in
    ``encoding`` units."""
    lines = split_lines(text)
    line = max((location.line or 1) - 1, 0)
    if line >= len(lines):
        line = max(len(lines) - 1, 0)
    content = lines[line] if lines else ""
    column = max((location.column or 1) - 1, 0) if location.line is not None else 0
    if python:
        index = len(content.encode("utf-8")[:column].decode("utf-8", "ignore"))
    else:
        index = min(column, len(content))
    start = units(content[:index], encoding)
    end = max(units(content, encoding), start)
    return types.Range(
        start=types.Position(line=line, character=start),
        end=types.Position(line=line, character=end),
    )


def diagnostic(
    finding: Finding, text: str, python: bool = False, encoding: str = "utf-16"
) -> types.Diagnostic:
    return types.Diagnostic(
        range=_range(text, finding.location, python, encoding),
        message=finding.message,
        severity=_SEVERITY[finding.severity],
        code=finding.rule_id,
        code_description=types.CodeDescription(href=f"{DOCS_URL}#{finding.rule_id.lower()}"),
        source=SOURCE,
        data={"rule": finding.rule_id, "fix": finding.fix},
    )


def diagnostics(analysis: Analysis) -> dict[Path, list[types.Diagnostic]]:
    """Diagnostics by file: the entry file always gets a list, even an empty one."""
    found: dict[Path, list[types.Diagnostic]] = {analysis.path: []}
    for finding in analysis.result.findings:
        file = analysis.file_of(finding.location)
        found.setdefault(file, []).append(
            diagnostic(finding, analysis.text_of(file), file.suffix == ".py", analysis.encoding)
        )
    return found


# -- code actions -----------------------------------------------------------------------------


def _findings_at(
    analysis: Analysis, path: Path, line_range: types.Range, wanted: Sequence[types.Diagnostic]
) -> list[tuple[Finding, types.Diagnostic | None]]:
    """Findings in ``path`` that match the diagnostics the editor sent (or that sit on the
    requested lines when it sent none of ours)."""
    out: list[tuple[Finding, types.Diagnostic | None]] = []
    ours = [d for d in wanted if d.source == SOURCE]
    for finding in analysis.result.findings:
        if analysis.file_of(finding.location) != path:
            continue
        line = max((finding.location.line or 1) - 1, 0)
        match = next(
            (d for d in ours if d.code == finding.rule_id and d.range.start.line == line), None
        )
        if match is not None or (not ours and line_range.start.line <= line <= line_range.end.line):
            out.append((finding, match))
    return out


def _whole_file_edit(uri: str, old: str, new: str, encoding: str = "utf-16") -> types.WorkspaceEdit:
    lines = split_lines(old)
    end = types.Position(line=len(lines) - 1, character=units(lines[-1], encoding))
    edit = types.TextEdit(range=types.Range(start=types.Position(0, 0), end=end), new_text=new)
    return types.WorkspaceEdit(changes={uri: [edit]})


def _fixed_text(analysis: Analysis, path: Path, findings: list[Finding]) -> str | None:
    if path.suffix != ".py":
        return None
    from toolwise.fix import plan_fixes

    result = CheckResult(analysis.result.server, findings, analysis.result.score)
    for item in plan_fixes(result, root=analysis.cwd, sources=analysis.texts):
        if item.path.resolve() == path and item.changed and item.applied:
            return item.fixed
    return None


def _item_location(analysis: Analysis, finding: Finding) -> tuple[SourceLocation, str] | None:
    """Where the tool, resource or prompt a finding is about is defined, and its name."""
    server = analysis.result.server
    if finding.tool is not None:
        for tool in server.tools:
            if tool.name == finding.tool and (
                tool.location == finding.location
                or any(p.location == finding.location for p in tool.params)
            ):
                return tool.location, f"tool '{tool.name}'"
        for tool in server.tools:
            if tool.name == finding.tool:
                return tool.location, f"tool '{tool.name}'"
    if finding.resource is not None:
        for resource in server.resources:
            if resource.uri == finding.resource:
                return resource.location, f"resource '{resource.uri}'"
    if finding.prompt is not None:
        for prompt in server.prompts:
            if prompt.name == finding.prompt:
                return prompt.location, f"prompt '{prompt.name}'"
    return None


def _ts_line_ends_in_token(text: str, line: int, suffix: str) -> bool:
    """True when the end of ``line`` is inside a string, template literal, regex or block
    comment that goes on past it, so a ``//`` comment there would become part of it."""
    from toolwise.loaders.typescript import _parser_for

    source = text.encode("utf-8")
    root = _parser_for(suffix).parse(source).root_node
    column = len(split_lines(text)[line].encode("utf-8"))
    node = root.descendant_for_point_range((line, column), (line, column))
    while node is not None:
        if node.type in _TS_TOKENS and node.start_point[0] <= line < node.end_point[0]:
            return True
        node = node.parent
    return False


def disable_edit(
    text: str, line: int, rule_id: str, python: bool, suffix: str = ".ts", encoding: str = "utf-16"
) -> types.TextEdit | None:
    """Add ``rule_id`` to the suppression comment on ``line`` (0-based), or a new comment."""
    lines = split_lines(text)
    if line >= len(lines):
        return None
    content = lines[line]
    above = lines[line - 1] if line > 0 else ""
    targets = [(line, content)]
    if not python and above.strip().startswith("//"):
        targets.append((line - 1, above))  # a comment line written by this action before
    for number, candidate in targets:
        match = _SUPPRESS_RE.search(candidate)
        if match is None:
            continue
        if re.search(rf"\b{re.escape(rule_id)}\b", match.group(0)):
            return None
        at = types.Position(line=number, character=units(candidate[: match.end()], encoding))
        return types.TextEdit(range=types.Range(start=at, end=at), new_text=f",{rule_id}")
    if not python and _ts_line_ends_in_token(text, line, suffix):
        # the line ends inside a multi-line string: put the comment on its own line above it,
        # which still sits inside the statement the suppression is read from
        indent = content[: len(content) - len(content.lstrip())]
        at = types.Position(line=line, character=0)
        return types.TextEdit(
            range=types.Range(start=at, end=at),
            new_text=f"{indent}// toolwise: disable={rule_id}\n",
        )
    marker = "#" if python else "//"
    at = types.Position(line=line, character=units(content, encoding))
    return types.TextEdit(
        range=types.Range(start=at, end=at), new_text=f"  {marker} toolwise: disable={rule_id}"
    )


def code_actions(
    analysis: Analysis,
    uri: str,
    path: Path,
    line_range: types.Range,
    wanted: Sequence[types.Diagnostic],
) -> list[types.CodeAction]:
    path = path.resolve()
    actions: list[types.CodeAction] = []
    text = analysis.text_of(path)
    seen_disable: set[tuple[str, int]] = set()
    for finding, diag in _findings_at(analysis, path, line_range, wanted):
        diags = [diag] if diag is not None else None
        if finding.fix == "safe":
            fixed = _fixed_text(analysis, path, [finding])
            if fixed is not None:
                actions.append(
                    types.CodeAction(
                        title=f"Fix {finding.rule_id} ({finding.rule_name})",
                        kind=types.CodeActionKind.QuickFix,
                        diagnostics=diags,
                        edit=_whole_file_edit(uri, text, fixed, analysis.encoding),
                        is_preferred=True,
                    )
                )
        item = _item_location(analysis, finding)
        if item is None:
            continue
        location, label = item
        if analysis.file_of(location) != path or location.line is None:
            continue
        key = (finding.rule_id, location.line)
        if key in seen_disable:
            continue
        seen_disable.add(key)
        edit = disable_edit(
            text,
            location.line - 1,
            finding.rule_id,
            path.suffix == ".py",
            path.suffix.lower(),
            analysis.encoding,
        )
        if edit is not None:
            actions.append(
                types.CodeAction(
                    title=f"Disable {finding.rule_id} for {label}",
                    kind=types.CodeActionKind.QuickFix,
                    diagnostics=diags,
                    edit=types.WorkspaceEdit(changes={uri: [edit]}),
                )
            )
    safe = [
        f
        for f in analysis.result.findings
        if f.fix == "safe" and analysis.file_of(f.location) == path
    ]
    fixed_all = _fixed_text(analysis, path, safe) if safe else None
    if fixed_all is not None:
        actions.append(
            types.CodeAction(
                title="Fix all safe toolwise problems",
                kind=FIX_ALL_KIND,
                edit=_whole_file_edit(uri, text, fixed_all, analysis.encoding),
            )
        )
    return actions


# -- server -----------------------------------------------------------------------------------


class ToolwiseServer:
    """Editor state and the LSP handlers. ``ls`` is a pygls ``LanguageServer`` (or anything
    with the same ``workspace`` and ``text_document_publish_diagnostics``)."""

    def __init__(self, ls: Any, debounce: float = DEBOUNCE_SECONDS) -> None:
        self.ls = ls
        self.debounce = debounce
        self._pending: dict[str, asyncio.Task[None]] = {}
        # entry uri -> uris it published diagnostics to, so stale ones are cleared
        self._published: dict[str, set[str]] = {}

    # -- helpers --

    def _encoding(self) -> str:
        """The position encoding agreed with the client: UTF-16 unless it chose another."""
        value = getattr(self.ls.workspace, "position_encoding", None)
        value = getattr(value, "value", value)
        return value if value in {"utf-8", "utf-16", "utf-32"} else "utf-16"

    def _analyze(self, path: Path, text: str) -> Analysis | None:
        analysis = analyze(path, text, self._open_texts(), self._root())
        if analysis is not None:
            analysis.encoding = self._encoding()
        return analysis

    def _root(self) -> Path | None:
        root = getattr(self.ls.workspace, "root_path", None)
        return Path(root) if root else None

    def _open_texts(self) -> dict[Path, str]:
        from pygls.uris import to_fs_path

        texts: dict[Path, str] = {}
        documents = getattr(self.ls.workspace, "text_documents", {}) or {}
        for uri, doc in documents.items():
            fs_path = to_fs_path(uri)
            if fs_path:
                texts[Path(fs_path)] = doc.source
        return texts

    def _document(self, uri: str) -> tuple[Path, str] | None:
        from pygls.uris import to_fs_path

        fs_path = to_fs_path(uri)
        if not fs_path:
            return None
        return Path(fs_path), self.ls.workspace.get_text_document(uri).source

    def _publish(self, uri: str, items: list[types.Diagnostic]) -> None:
        self.ls.text_document_publish_diagnostics(
            types.PublishDiagnosticsParams(uri=uri, diagnostics=items)
        )

    # -- linting --

    def lint(self, uri: str) -> None:
        from pygls.uris import from_fs_path

        document = self._document(uri)
        if document is None:
            return
        path, text = document
        analysis = self._analyze(path, text)
        published: set[str] = set()
        if analysis is not None:
            for file, items in diagnostics(analysis).items():
                file_uri = uri if file == path.resolve() else (from_fs_path(str(file)) or "")
                if file_uri:
                    self._publish(file_uri, items)
                    published.add(file_uri)
        for stale in sorted(self._published.get(uri, set()) - published):
            self._publish(stale, [])
        self._published[uri] = published

    def schedule(self, uri: str, delay: float | None = None) -> None:
        """Lint after ``delay`` seconds; a newer change to the same file restarts the wait."""
        wait = self.debounce if delay is None else delay
        previous = self._pending.pop(uri, None)
        if previous is not None:
            previous.cancel()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # no loop (direct calls in tests): lint now
            self.lint(uri)
            return
        self._pending[uri] = loop.create_task(self._later(uri, wait))

    async def _later(self, uri: str, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
            self.lint(uri)
        except asyncio.CancelledError:
            pass
        finally:
            if self._pending.get(uri) is asyncio.current_task():
                self._pending.pop(uri, None)

    # -- handlers --

    def did_open(self, params: types.DidOpenTextDocumentParams) -> None:
        self.schedule(params.text_document.uri, 0)

    def did_change(self, params: types.DidChangeTextDocumentParams) -> None:
        self.schedule(params.text_document.uri)

    def did_save(self, params: types.DidSaveTextDocumentParams) -> None:
        self.schedule(params.text_document.uri, 0)

    def did_close(self, params: types.DidCloseTextDocumentParams) -> None:
        uri = params.text_document.uri
        pending = self._pending.pop(uri, None)
        if pending is not None:
            pending.cancel()
        for published in self._published.pop(uri, {uri}):
            self._publish(published, [])

    def code_action(self, params: types.CodeActionParams) -> list[types.CodeAction]:
        uri = params.text_document.uri
        document = self._document(uri)
        if document is None:
            return []
        path, text = document
        analysis = self._analyze(path, text)
        if analysis is None:
            return []
        actions = code_actions(analysis, uri, path, params.range, params.context.diagnostics)
        only = params.context.only
        if only:
            actions = [a for a in actions if a.kind and any(a.kind.startswith(k) for k in only)]
        return actions


def build_server() -> tuple[Any, ToolwiseServer]:
    """The pygls language server with the toolwise handlers registered, and the handlers."""
    from pygls.lsp.server import LanguageServer

    ls = LanguageServer("toolwise", __version__)
    handlers = ToolwiseServer(ls)

    @ls.feature(types.TEXT_DOCUMENT_DID_OPEN)
    def _open(params: types.DidOpenTextDocumentParams) -> None:
        handlers.did_open(params)

    @ls.feature(types.TEXT_DOCUMENT_DID_CHANGE)
    def _change(params: types.DidChangeTextDocumentParams) -> None:
        handlers.did_change(params)

    @ls.feature(types.TEXT_DOCUMENT_DID_SAVE)
    def _save(params: types.DidSaveTextDocumentParams) -> None:
        handlers.did_save(params)

    @ls.feature(types.TEXT_DOCUMENT_DID_CLOSE)
    def _close(params: types.DidCloseTextDocumentParams) -> None:
        handlers.did_close(params)

    @ls.feature(
        types.TEXT_DOCUMENT_CODE_ACTION,
        types.CodeActionOptions(
            code_action_kinds=[types.CodeActionKind.QuickFix, FIX_ALL_KIND],
        ),
    )
    def _code_action(params: types.CodeActionParams) -> list[types.CodeAction]:
        return handlers.code_action(params)

    return ls, handlers


def serve() -> None:  # pragma: no cover - runs until the editor closes the pipe
    build_server()[0].start_io()
