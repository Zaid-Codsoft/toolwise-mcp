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
    assert {f["tool"] for f in report["findings"]} == {"delete_note"}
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
