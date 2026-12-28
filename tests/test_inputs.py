from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from toolwise.cli import EXIT_LOAD, EXIT_USAGE, app
from toolwise.engine import check_server
from toolwise.loaders import LoadError, load_json
from toolwise.loaders.live import HeaderError, LiveTarget, load_live, mask, parse_headers

runner = CliRunner()
needs_mcp = pytest.mark.skipif(importlib.util.find_spec("mcp") is None, reason="needs mcp")


def test_json_file_loader(fixtures: Path) -> None:
    server = load_json(fixtures / "tools_list.json")
    assert [t.name for t in server.tools] == ["get_weather", "run"]
    weather = server.tools[0]
    assert weather.origin == "live"
    assert weather.params[0].location.json_pointer == "/tools/0/inputSchema/properties/city"
    rules = {(f.rule_id, f.tool) for f in check_server(server).findings}
    assert ("TW202", "get_weather") in rules  # 'country' is required but missing
    assert ("TW204", "get_weather") in rules  # "One of 'c' or 'f'" in prose
    assert ("TW203", "run") in rules  # 'q' has no type
    assert ("TW202", "run") in rules  # no required list


@pytest.mark.parametrize(
    "content",
    ["not json", '{"nope": 1}', "[1, 2]"],
)
def test_json_file_errors(tmp_path: Path, content: str) -> None:
    path = tmp_path / "t.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(LoadError):
        load_json(path)


def test_bare_list_and_tools_object(tmp_path: Path) -> None:
    for payload in ([{"name": "a"}], {"tools": [{"name": "a"}]}):
        path = tmp_path / "t.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        assert [t.name for t in load_json(path).tools] == ["a"]


def test_parse_headers_reads_env() -> None:
    headers = parse_headers(["Authorization=env:TOKEN", "X-Team=core"], {"TOKEN": "Bearer s3cret"})
    assert headers == {"Authorization": "Bearer s3cret", "X-Team": "core"}
    assert mask("failed with Bearer s3cret", headers) == "failed with ****"


@pytest.mark.parametrize("spec", ["nonsense", "=x", "A=env:MISSING"])
def test_parse_headers_errors(spec: str) -> None:
    with pytest.raises(HeaderError):
        parse_headers([spec], {})


def test_curl_style_header_never_prints_the_secret() -> None:
    result = runner.invoke(
        app,
        [
            "check",
            "--url",
            "http://127.0.0.1:9/mcp",
            "--header",
            "Authorization: Bearer sk-SECRET1",
        ],
    )
    assert result.exit_code == EXIT_USAGE
    assert "SECRET1" not in result.output and "Bearer" not in result.output


def test_mask_hides_short_values() -> None:
    assert mask("token=ab", {"X": "ab"}) == "token=****"


def test_only_one_live_source(fixtures: Path) -> None:
    result = runner.invoke(
        app, ["check", "--stdio", "x", "--from-json", str(fixtures / "tools_list.json")]
    )
    assert result.exit_code == EXIT_USAGE


@pytest.mark.skipif(
    "mcp" not in sys.modules and importlib.util.find_spec("mcp") is None,
    reason="needs mcp",
)
def test_live_stdio_server(fixtures: Path) -> None:
    command = f'"{sys.executable}" "{fixtures / "live_server.py"}"'
    server = load_live(LiveTarget(stdio=command, timeout=60))
    assert [t.name for t in server.tools] == ["delete_note", "list_notes"]
    rules = {(f.rule_id, f.tool) for f in check_server(server).findings}
    assert ("TW401", "delete_note") in rules
    assert ("TW101", "delete_note") in rules
    assert not any(tool == "list_notes" for _, tool in rules)
    # resources/list, resources/templates/list and prompts/list, never read or get
    assert [(r.uri, r.template) for r in server.resources] == [
        ("notes://all", False),
        ("notes://{note_id}", True),
    ]
    assert [(p.name, [a.name for a in p.arguments]) for p in server.prompts] == [
        ("summarize_notes", ["tag"])
    ]
    pointers = {(f.rule_id, f.location.json_pointer) for f in check_server(server).findings}
    assert ("TW501", "/resources/0") in pointers
    assert ("TW502", "/resourceTemplates/0") in pointers
    assert ("TW512", "/prompts/0/arguments/0") in pointers


@needs_mcp
def test_live_cli_and_fix_suggestions(fixtures: Path) -> None:
    command = f'"{sys.executable}" "{fixtures / "live_server.py"}"'
    result = runner.invoke(app, ["check", "--stdio", command, "--fix", "--timeout", "60"])
    assert "Live mode cannot edit code" in result.output
    assert "/tools/0" in result.output


@needs_mcp
def test_live_bad_command_is_load_error() -> None:
    result = runner.invoke(
        app, ["check", "--stdio", "definitely-not-a-command-xyz", "--timeout", "10"]
    )
    assert result.exit_code == EXIT_LOAD


@needs_mcp
def test_import_mode_merges_source_locations(fixtures: Path) -> None:
    from toolwise.loaders.imported import load_imported

    server = load_imported(str(fixtures / "live_server.py"))
    delete = server.tools[0]
    assert delete.name == "delete_note"
    assert delete.location.file is not None and delete.location.line == 17
    assert delete.input_schema is not None
    assert {r.uri for r in server.resources} == {"notes://all", "notes://{note_id}"}
    assert [p.name for p in server.prompts] == ["summarize_notes"]


@pytest.fixture
def http_server(fixtures: Path):  # type: ignore[no-untyped-def]
    import socket
    import subprocess
    import time

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen(
        [sys.executable, str(fixtures / "live_server.py"), "http", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.2)
    yield f"http://127.0.0.1:{port}/mcp"
    proc.terminate()
    proc.wait(timeout=10)


@needs_mcp
def test_live_http_server(http_server: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TW_TEST_TOKEN", "abc123")
    result = runner.invoke(
        app,
        [
            "check",
            "--url",
            http_server,
            "--header",
            "Authorization=env:TW_TEST_TOKEN",
            "--format",
            "json",
        ],
    )
    report = json.loads(result.output)
    assert {f["tool"] for f in report["findings"] if f["tool"]} == {"delete_note"}
    assert report["counts"] == {"tools": 2, "resources": 2, "prompts": 1}
    assert "abc123" not in result.output


@needs_mcp
def test_live_http_unreachable_is_load_error() -> None:
    result = runner.invoke(app, ["check", "--url", "http://127.0.0.1:9/mcp", "--timeout", "5"])
    assert result.exit_code == EXIT_LOAD


def test_split_command_on_windows_drops_quotes() -> None:
    from toolwise.loaders.live import split_command

    command = r'"C:\Program Files\Python\python.exe" "D:\a\server.py" --flag'
    assert split_command(command, windows=True) == [
        r"C:\Program Files\Python\python.exe",
        r"D:\a\server.py",
        "--flag",
    ]
    assert split_command("node 'build/index.js'", windows=False) == ["node", "build/index.js"]


class _Page:
    def __init__(self, items: list[object], cursor: str | None, field: str) -> None:
        setattr(self, field, items)
        self.next_cursor = cursor


class _Item:
    def __init__(self, data: dict[str, object]) -> None:
        self.data = data

    def model_dump(self, **_: object) -> dict[str, object]:
        return self.data


class _Session:
    """Fake client session: two pages of tools, no resources or prompts capability."""

    def __init__(self, capabilities: object) -> None:
        self.calls: list[str] = []
        self.capabilities = capabilities

    async def initialize(self) -> object:
        return type("Init", (), {"capabilities": self.capabilities})()

    async def list_tools(self, params: object = None) -> _Page:
        self.calls.append("tools")
        if params is None:
            return _Page([_Item({"name": "a"})], "next", "tools")
        return _Page([_Item({"name": "b"})], None, "tools")

    async def list_resources(self, params: object = None) -> _Page:
        self.calls.append("resources")
        return _Page([_Item({"uri": "x://1", "name": "one"})], None, "resources")

    async def list_resource_templates(self, params: object = None) -> _Page:
        self.calls.append("templates")
        return _Page([_Item({"uriTemplate": "x://{id}", "name": "t"})], None, "resource_templates")

    async def list_prompts(self, params: object = None) -> _Page:
        self.calls.append("prompts")
        return _Page([], None, "prompts")


@needs_mcp
def test_live_lists_only_advertised_capabilities() -> None:
    import anyio

    from toolwise.loaders.live import _collect

    bare = _Session(type("Caps", (), {"tools": object(), "resources": None, "prompts": None})())
    listed = anyio.run(_collect, bare)
    assert [t["name"] for t in listed["tools"]] == ["a", "b"]
    assert bare.calls == ["tools", "tools"]
    assert listed["resources"] == listed["prompts"] == []

    caps = {"tools": object(), "resources": object(), "prompts": object()}
    full = _Session(type("Caps", (), caps)())
    listed = anyio.run(_collect, full)
    assert full.calls == ["tools", "tools", "resources", "templates", "prompts"]
    assert listed["resourceTemplates"] == [{"uriTemplate": "x://{id}", "name": "t"}]


class _Unsupported(Exception):
    """Stands in for McpError / MCPError: carries an ``error.code``."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.error = type("ErrorData", (), {"code": code})()


@needs_mcp
def test_live_skips_tools_list_when_tools_are_not_advertised() -> None:
    import anyio

    from toolwise.loaders.live import _collect

    prompts_only = _Session(type("Caps", (), {"tools": None, "resources": None, "prompts": 1})())
    listed = anyio.run(_collect, prompts_only)
    assert prompts_only.calls == ["prompts"] and listed["tools"] == []


@needs_mcp
def test_live_tolerates_missing_resource_templates_method() -> None:
    import anyio

    from toolwise.loaders.live import METHOD_NOT_FOUND, _collect

    class NoTemplates(_Session):
        async def list_resource_templates(self, params: object = None) -> _Page:
            self.calls.append("templates")
            raise _Unsupported(METHOD_NOT_FOUND)

    session = NoTemplates(type("Caps", (), {"tools": 1, "resources": 1, "prompts": None})())
    listed = anyio.run(_collect, session)
    assert listed["resources"] == [{"uri": "x://1", "name": "one"}]
    assert listed["resourceTemplates"] == []

    class Broken(_Session):
        async def list_resource_templates(self, params: object = None) -> _Page:
            raise _Unsupported(-32603)  # an internal error is still an error

    with pytest.raises(_Unsupported):
        anyio.run(_collect, Broken(type("Caps", (), {"tools": 1, "resources": 1})()))


LOW_LEVEL_RESOURCES_ONLY = """
import anyio
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server


async def list_resources(ctx, params):
    return types.ListResourcesResult(resources=[types.Resource(uri="file:///a", name="a")])


server = Server("resources-only", on_list_resources=list_resources)


async def main():
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


anyio.run(main)
"""


@needs_mcp
def test_live_low_level_server_with_only_resources(tmp_path: Path) -> None:
    pytest.importorskip("mcp.server.lowlevel")
    import inspect

    from mcp.server.lowlevel import Server

    if "on_list_resources" not in inspect.signature(Server.__init__).parameters:
        pytest.skip("needs the mcp 2.x low-level Server")
    script = tmp_path / "server.py"
    script.write_text(LOW_LEVEL_RESOURCES_ONLY, encoding="utf-8")
    server = load_live(LiveTarget(stdio=f'"{sys.executable}" "{script}"', timeout=60))
    assert server.tools == [] and [r.uri for r in server.resources] == ["file:///a"]


def test_live_errors_name_the_real_cause() -> None:
    """anyio task groups wrap the real error; the message shows the inner one."""
    from toolwise.loaders.live import _innermost

    class Group(Exception):  # stands in for ExceptionGroup, which 3.10 does not have
        def __init__(self, message: str, exceptions: list[BaseException]) -> None:
            super().__init__(message)
            self.exceptions = tuple(exceptions)

    inner = ConnectionError("403 Forbidden")
    group = Group("unhandled errors in a TaskGroup", [inner])
    assert _innermost(Group("outer", [group])) is inner
    plain = ValueError("x")
    assert _innermost(plain) is plain
