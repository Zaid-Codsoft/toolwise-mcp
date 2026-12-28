"""Language server: diagnostics, code actions and the pygls wiring."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

pytest.importorskip("pygls")

from lsprotocol import types

from toolwise import lsp
from toolwise.cli import app

SERVER = '''from mcp.server.fastmcp import FastMCP

mcp = FastMCP("demo")


@mcp.tool()
def delete_order(order_id: str) -> str:
    """Delete an order. Returns a confirmation.

    Args:
        order_id: The order to delete, for example o_123.
    """
    return order_id


@mcp.tool()
def run(code: str) -> str:  # toolwise: disable=TW302
    return code
'''

TS_SERVER = """import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
const server = new McpServer({ name: "x", version: "1" });
server.registerTool("remove_item", {
  description: "Remove an item. Returns nothing.",
  inputSchema: { id: z.string() },
}, async () => ({ content: [] }));
"""


def _everything(path: Path) -> types.Range:
    return types.Range(start=types.Position(0, 0), end=types.Position(len(SERVER.splitlines()), 0))


def _apply(text: str, edits: list[types.TextEdit]) -> str:
    lines = text.split("\n")
    for edit in sorted(edits, key=lambda e: (e.range.start.line, e.range.start.character))[::-1]:
        start, end = edit.range.start, edit.range.end
        before = "\n".join([*lines[: start.line], lines[start.line][: start.character]])
        after = "\n".join([lines[end.line][end.character :], *lines[end.line + 1 :]])
        lines = (before + edit.new_text + after).split("\n")
    return "\n".join(lines)


def test_analyze_skips_files_without_a_server(tmp_path: Path) -> None:
    plain = tmp_path / "util.py"
    plain.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    assert lsp.analyze(plain, plain.read_text(encoding="utf-8")) is None
    hinted = tmp_path / "other.py"
    assert lsp.analyze(hinted, "import mcp\n") is None  # mentions mcp, but no tools
    assert lsp.analyze(tmp_path / "notes.txt", "FastMCP") is None


def test_diagnostics_for_unsaved_text(tmp_path: Path) -> None:
    path = tmp_path / "server.py"
    path.write_text("# empty on disk\n", encoding="utf-8")
    analysis = lsp.analyze(path, SERVER, root=tmp_path)
    assert analysis is not None
    found = lsp.diagnostics(analysis)[path.resolve()]
    by_code = {d.code: d for d in found}
    tw401 = by_code["TW401"]
    assert tw401.severity == types.DiagnosticSeverity.Warning
    assert tw401.source == "toolwise"
    assert tw401.code_description is not None
    assert tw401.code_description.href.endswith("docs/rules.md#tw401")
    assert tw401.range.start.line == 6
    assert "TW302" not in by_code  # disabled in the source
    assert by_code["TW201"].severity == types.DiagnosticSeverity.Error


def test_quick_fix_and_fix_all(tmp_path: Path) -> None:
    path = tmp_path / "server.py"
    path.write_text(SERVER, encoding="utf-8")
    analysis = lsp.analyze(path, SERVER, root=tmp_path)
    assert analysis is not None
    uri = path.as_uri()
    actions = lsp.code_actions(analysis, uri, path, _everything(path), [])
    titles = [a.title for a in actions]
    assert "Fix TW401 (missing-destructive-hint)" in titles
    assert "Fix all safe toolwise problems" in titles
    fix_all = next(a for a in actions if a.kind == lsp.FIX_ALL_KIND)
    assert fix_all.edit is not None and fix_all.edit.changes is not None
    fixed = _apply(SERVER, fix_all.edit.changes[uri])
    assert '"destructiveHint": True' in fixed
    assert "Field(description=" in fixed
    assert path.read_text(encoding="utf-8") == SERVER  # nothing is written


def test_disable_actions(tmp_path: Path) -> None:
    path = tmp_path / "server.py"
    path.write_text(SERVER, encoding="utf-8")
    analysis = lsp.analyze(path, SERVER, root=tmp_path)
    assert analysis is not None
    uri = path.as_uri()
    diags = lsp.diagnostics(analysis)[path.resolve()]
    wanted = [d for d in diags if d.code == "TW401"]
    actions = lsp.code_actions(analysis, uri, path, wanted[0].range, wanted)
    disable = next(a for a in actions if a.title.startswith("Disable TW401"))
    assert disable.diagnostics == wanted
    assert disable.edit is not None and disable.edit.changes is not None
    text = _apply(SERVER, disable.edit.changes[uri])
    assert "def delete_order(order_id: str) -> str:  # toolwise: disable=TW401" in text
    again = lsp.analyze(path, text, root=tmp_path)
    assert again is not None
    assert not [f for f in again.result.findings if f.rule_id == "TW401"]

    run_line = SERVER.splitlines().index("def run(code: str) -> str:  # toolwise: disable=TW302")
    edit = lsp.disable_edit(SERVER, run_line, "TW104", python=True)
    assert edit is not None
    assert "disable=TW302,TW104" in _apply(SERVER, [edit])
    assert lsp.disable_edit(SERVER, run_line, "TW302", python=True) is None
    assert lsp.disable_edit(SERVER, 999, "TW104", python=True) is None


def test_typescript_diagnostics_and_disable(tmp_path: Path) -> None:
    pytest.importorskip("tree_sitter_typescript")
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    path = tmp_path / "server.ts"
    path.write_text(TS_SERVER, encoding="utf-8")
    analysis = lsp.analyze(path, TS_SERVER, root=tmp_path)
    assert analysis is not None
    found = {d.code: d for d in lsp.diagnostics(analysis)[path.resolve()]}
    assert found["TW401"].data == {"rule": "TW401", "fix": "none"}
    actions = lsp.code_actions(analysis, path.as_uri(), path, found["TW401"].range, [])
    assert not [a for a in actions if a.title.startswith("Fix")]
    disable = next(a for a in actions if a.title == "Disable TW401 for tool 'remove_item'")
    assert disable.edit is not None and disable.edit.changes is not None
    text = _apply(TS_SERVER, disable.edit.changes[path.as_uri()])
    assert 'server.registerTool("remove_item", {  // toolwise: disable=TW401' in text


class _Doc:
    def __init__(self, source: str) -> None:
        self.source = source


class _Workspace:
    def __init__(self, root: Path) -> None:
        self.root_path = str(root)
        self.text_documents: dict[str, _Doc] = {}

    def get_text_document(self, uri: str) -> _Doc:
        return self.text_documents[uri]


class _FakeLS:
    def __init__(self, root: Path) -> None:
        self.workspace = _Workspace(root)
        self.published: list[types.PublishDiagnosticsParams] = []

    def text_document_publish_diagnostics(self, params: types.PublishDiagnosticsParams) -> None:
        self.published.append(params)


def _path(uri: str) -> Path:
    from pygls.uris import to_fs_path

    fs_path = to_fs_path(uri)
    assert fs_path is not None
    return Path(fs_path).resolve()


def _text_doc(uri: str) -> types.TextDocumentItem:
    return types.TextDocumentItem(uri=uri, language_id="python", version=1, text="")


def test_handlers_publish_and_clear(tmp_path: Path) -> None:
    path = tmp_path / "server.py"
    path.write_text(SERVER, encoding="utf-8")
    uri = path.as_uri()
    fake = _FakeLS(tmp_path)
    fake.workspace.text_documents[uri] = _Doc(SERVER)
    server = lsp.ToolwiseServer(fake, debounce=0)
    server.did_open(types.DidOpenTextDocumentParams(text_document=_text_doc(uri)))
    assert fake.published[-1].uri == uri
    assert {d.code for d in fake.published[-1].diagnostics} >= {"TW401", "TW201"}

    fake.workspace.text_documents[uri] = _Doc("x = 1\n")  # the server is gone
    server.did_save(
        types.DidSaveTextDocumentParams(text_document=types.TextDocumentIdentifier(uri=uri))
    )
    assert fake.published[-1].diagnostics == []

    fake.workspace.text_documents[uri] = _Doc(SERVER)
    params = types.CodeActionParams(
        text_document=types.TextDocumentIdentifier(uri=uri),
        range=_everything(path),
        context=types.CodeActionContext(diagnostics=[], only=[lsp.FIX_ALL_KIND]),
    )
    actions = server.code_action(params)
    assert [a.title for a in actions] == ["Fix all safe toolwise problems"]

    server.did_close(
        types.DidCloseTextDocumentParams(text_document=types.TextDocumentIdentifier(uri=uri))
    )
    assert fake.published[-1].uri == uri and fake.published[-1].diagnostics == []
    fake.workspace.text_documents[uri] = _Doc("x = 1\n")
    assert server.code_action(params) == []


def test_findings_in_imported_files_are_published_there(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    entry = tmp_path / "app" / "server.py"
    entry.write_text(
        "from mcp.server.fastmcp import FastMCP\nfrom app.tools import register\n\n"
        "mcp = FastMCP('x')\nregister(mcp)\n",
        encoding="utf-8",
    )
    tools = tmp_path / "app" / "tools.py"
    tools.write_text(
        "def register(server):\n    @server.tool()\n    def drop_table(name: str) -> str:\n"
        "        return name\n",
        encoding="utf-8",
    )
    fake = _FakeLS(tmp_path)
    uri = entry.as_uri()
    fake.workspace.text_documents[uri] = _Doc(entry.read_text(encoding="utf-8"))
    server = lsp.ToolwiseServer(fake, debounce=0)
    server.lint(uri)
    published = {_path(p.uri): p.diagnostics for p in fake.published}
    assert published[entry.resolve()] == []
    assert {d.code for d in published[tools.resolve()]} >= {"TW401", "TW201"}

    entry.write_text("x = 1\n", encoding="utf-8")
    fake.workspace.text_documents[uri] = _Doc("x = 1\n")
    server.lint(uri)  # the tools file's diagnostics are cleared too
    last = {_path(p.uri): p.diagnostics for p in fake.published[-2:]}
    assert last == {entry.resolve(): [], tools.resolve(): []}


def test_changes_are_debounced(tmp_path: Path) -> None:
    path = tmp_path / "server.py"
    path.write_text(SERVER, encoding="utf-8")
    uri = path.as_uri()
    fake = _FakeLS(tmp_path)
    fake.workspace.text_documents[uri] = _Doc(SERVER)
    server = lsp.ToolwiseServer(fake, debounce=0.05)
    change = types.DidChangeTextDocumentParams(
        text_document=types.VersionedTextDocumentIdentifier(uri=uri, version=2),
        content_changes=[],
    )

    async def scenario() -> None:
        for _ in range(5):
            server.did_change(change)
        await asyncio.sleep(1.0)
        server.did_change(change)
        server.did_close(
            types.DidCloseTextDocumentParams(text_document=types.TextDocumentIdentifier(uri=uri))
        )
        await asyncio.sleep(0.1)

    asyncio.run(scenario())
    lints = [p for p in fake.published if p.diagnostics]
    assert len(lints) == 1  # five quick changes, one check; the change before close never ran


def test_build_server_registers_features() -> None:
    ls, handlers = lsp.build_server()
    assert isinstance(handlers, lsp.ToolwiseServer)
    assert handlers.ls is ls


def test_cli_lsp_without_the_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "toolwise.lsp", None)
    result = CliRunner().invoke(app, ["lsp"])
    assert result.exit_code == 2
    assert "lsp extra" in result.output


def _rpc(proc: subprocess.Popen[bytes], message: dict[str, Any]) -> None:
    body = json.dumps(message).encode()
    assert proc.stdin is not None
    proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
    proc.stdin.flush()


def _read(proc: subprocess.Popen[bytes]) -> dict[str, Any]:
    assert proc.stdout is not None
    length = 0
    while True:
        line = proc.stdout.readline()
        if line in (b"\r\n", b""):
            break
        key, _, value = line.decode().partition(":")
        if key.strip().lower() == "content-length":
            length = int(value)
    data: dict[str, Any] = json.loads(proc.stdout.read(length))
    return data


def test_end_to_end_over_stdio(tmp_path: Path) -> None:
    path = tmp_path / "server.py"
    path.write_text(SERVER, encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-c", "from toolwise.cli import main; main()", "lsp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    try:
        _rpc(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"processId": None, "rootUri": tmp_path.as_uri(), "capabilities": {}},
            },
        )
        reply = _read(proc)
        kinds = reply["result"]["capabilities"]["codeActionProvider"]["codeActionKinds"]
        assert lsp.FIX_ALL_KIND in kinds
        _rpc(proc, {"jsonrpc": "2.0", "method": "initialized", "params": {}})
        _rpc(
            proc,
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {
                    "textDocument": {
                        "uri": path.as_uri(),
                        "languageId": "python",
                        "version": 1,
                        "text": SERVER,
                    }
                },
            },
        )
        message = _read(proc)
        while message.get("method") != "textDocument/publishDiagnostics":
            message = _read(proc)
        codes = {d["code"] for d in message["params"]["diagnostics"]}
        assert "TW401" in codes
        _rpc(proc, {"jsonrpc": "2.0", "id": 2, "method": "shutdown"})
        while _read(proc).get("id") != 2:
            pass
        _rpc(proc, {"jsonrpc": "2.0", "method": "exit"})
        proc.wait(timeout=20)
    finally:
        if proc.poll() is None:
            proc.kill()


# -- fixes from the review of the language server -------------------------------------------


def test_ranges_count_utf16_units_and_python_byte_columns(tmp_path: Path) -> None:
    # Python columns are UTF-8 byte offsets; the editor counts UTF-16 units by default
    py = SERVER.replace(
        "def delete_order(order_id: str)", "def delete_order(é: str, order_id: str)"
    )
    path = tmp_path / "server.py"
    path.write_text(py, encoding="utf-8")
    analysis = lsp.analyze(path, py, root=tmp_path)
    assert analysis is not None
    line = py.splitlines().index("def delete_order(é: str, order_id: str) -> str:")
    diags = [d for d in lsp.diagnostics(analysis)[path.resolve()] if d.code == "TW201"]
    starts = sorted(d.range.start.character for d in diags if d.range.start.line == line)
    assert starts == [17, 25]  # 'é' and 'order_id', in characters
    # TypeScript columns count characters; an emoji is two UTF-16 units
    pytest.importorskip("tree_sitter_typescript")
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    ts = TS_SERVER.replace(
        'server.registerTool("remove_item"', '/* 😀 */ server.registerTool("remove_item"'
    )
    ts_path = tmp_path / "server.ts"
    analysis = lsp.analyze(ts_path, ts, root=tmp_path)
    assert analysis is not None
    tw401 = next(d for d in lsp.diagnostics(analysis)[ts_path.resolve()] if d.code == "TW401")
    name_line = ts.splitlines()[tw401.range.start.line]
    assert tw401.range.start.character == len(name_line[: name_line.index('"remove')]) + 1
    assert tw401.range.end.character == len(name_line) + 1
    analysis.encoding = "utf-32"  # a client that negotiated code points
    tw401 = next(d for d in lsp.diagnostics(analysis)[ts_path.resolve()] if d.code == "TW401")
    assert tw401.range.start.character == name_line.index('"remove')


def test_ranges_split_lines_like_the_editor() -> None:
    text = 'x = "a\u2028b"\nsecond line\n'
    location = lsp.SourceLocation(line=2, column=1)
    assert lsp._range(text, location).start.line == 1
    assert lsp._range(text, location).end.character == len("second line")
    assert lsp.split_lines("a\r\nb\rc\nd") == ["a", "b", "c", "d"]


def test_whole_file_edit_ends_after_the_last_character() -> None:
    edit = lsp._whole_file_edit("file:///x.py", "a = 1\nb = '😀😀'", "new")
    assert edit.changes is not None
    end = edit.changes["file:///x.py"][0].range.end
    assert (end.line, end.character) == (1, len("b = ''") + 4)


def test_disable_never_writes_into_a_template_literal(tmp_path: Path) -> None:
    pytest.importorskip("tree_sitter_typescript")
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    ts = (
        'import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";\n'
        'import { z } from "zod";\n'
        'const server = new McpServer({ name: "x", version: "1" });\n'
        '  server.tool("remove_item", `Remove an item.\n'
        "Returns nothing.`, { id: z.string() }, async () => ({ content: [] }));\n"
    )
    path = tmp_path / "server.ts"
    uri = path.as_uri()
    for rule_id in ("TW401", "TW106"):
        analysis = lsp.analyze(path, ts, root=tmp_path)
        assert analysis is not None
        everything = types.Range(start=types.Position(0, 0), end=types.Position(9, 0))
        actions = lsp.code_actions(analysis, uri, path, everything, [])
        action = next(a for a in actions if a.title == f"Disable {rule_id} for tool 'remove_item'")
        assert action.edit is not None and action.edit.changes is not None
        ts = _apply(ts, action.edit.changes[uri])
    assert "  // toolwise: disable=TW401,TW106\n  server.tool(" in ts
    assert "`Remove an item.\nReturns nothing.`" in ts  # the description is unchanged
    again = lsp.analyze(path, ts, root=tmp_path)
    assert again is not None
    assert not {"TW401", "TW106"} & {f.rule_id for f in again.result.findings}
    tool = again.result.server.tools[0]
    assert tool.description == "Remove an item.\nReturns nothing."


def test_server_uses_the_negotiated_position_encoding(tmp_path: Path) -> None:
    handlers = lsp.ToolwiseServer(_FakeLS(tmp_path))
    assert handlers._encoding() == "utf-16"
    handlers.ls.workspace.position_encoding = types.PositionEncodingKind.Utf8
    assert handlers._encoding() == "utf-8"
