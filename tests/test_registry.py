"""``toolwise check --registry``, against registry responses in tests/fixtures/registry."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from toolwise import cli, registry
from toolwise.cli import EXIT_LOAD, EXIT_USAGE, app
from toolwise.loaders.live import LiveTarget
from toolwise.model import ServerModel, ToolDef

runner = CliRunner()
REGISTRY = Path(__file__).parent / "fixtures" / "registry"


def entry(name: str) -> Any:
    return json.loads((REGISTRY / f"{name}.json").read_text(encoding="utf-8"))


@pytest.fixture
def fetched(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Answers the registry with a fixture; records the URLs asked for."""
    state: dict[str, Any] = {"urls": [], "answer": None}

    def fake(url: str, timeout: float = 20.0) -> Any:
        state["urls"].append(url)
        if isinstance(state["answer"], Exception):
            raise state["answer"]
        return state["answer"]

    monkeypatch.setattr(registry, "fetch", fake)
    return state


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch) -> list[LiveTarget]:
    seen: list[LiveTarget] = []

    def fake(target: LiveTarget) -> ServerModel:
        seen.append(target)
        tool = ToolDef(name="get_forecast", description="Get a forecast.", origin="live")
        return ServerModel(source=target.describe(), tools=[tool])

    monkeypatch.setattr(cli, "load_live", fake)
    return seen


def test_name_becomes_an_encoded_latest_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TOOLWISE_REGISTRY_URL", raising=False)
    assert registry.entry_url("io.modelcontextprotocol/everything") == (
        "https://registry.modelcontextprotocol.io/v0.1/servers/"
        "io.modelcontextprotocol%2Feverything/versions/latest"
    )
    monkeypatch.setenv("TOOLWISE_REGISTRY_URL", "https://sub.example.org/")
    assert registry.entry_url("a/b").startswith("https://sub.example.org/v0.1/servers/a%2Fb/")
    assert registry.entry_url("https://x.example/e.json") == "https://x.example/e.json"
    with pytest.raises(registry.RegistryError):
        registry.entry_url("no-slash")


def test_remote_is_checked_in_live_mode(fetched: dict[str, Any], live: list[LiveTarget]) -> None:
    fetched["answer"] = entry("remote")
    result = runner.invoke(app, ["check", "--registry", "io.example/weather", "-f", "json"])
    assert fetched["urls"][0].endswith("/servers/io.example%2Fweather/versions/latest")
    assert [t.url for t in live] == ["https://weather.example.com/mcp"]  # not the sse remote
    assert live[0].stdio is None
    assert "checking its remote https://weather.example.com/mcp" in result.output
    data = json.loads(result.output[result.output.index("{") :])
    assert data["counts"]["tools"] == 1


def test_list_response_with_one_server(fetched: dict[str, Any], live: list[LiveTarget]) -> None:
    fetched["answer"] = entry("list")
    runner.invoke(app, ["check", "--registry", "https://r.example/v0.1/servers?search=weather"])
    assert live[0].url == "https://weather.example.com/mcp"


def test_packages_are_explained_not_run(fetched: dict[str, Any], live: list[LiveTarget]) -> None:
    fetched["answer"] = entry("packages")
    result = runner.invoke(app, ["check", "--registry", "io.github.example/notes"])
    assert result.exit_code == EXIT_LOAD
    assert live == []
    out = result.output
    assert "io.github.example/notes 0.4.1" in out
    assert "Registry status: deprecated" in out
    assert "git clone --depth 1 -- https://github.com/example/mcp-servers server-src" in out
    assert "cd server-src/src/notes" in out
    assert "toolwise check --stdio 'npx -y @example/notes-mcp@0.4.1'" in out
    assert "toolwise check --stdio 'uvx notes-mcp==0.4.1'" in out
    assert "toolwise check --stdio 'docker run -i --rm docker.io/example/notes-mcp:0.4.1'" in out
    assert "Example.Notes" not in out  # no known command for nuget
    assert "notes-http" not in out  # not a stdio package
    assert "this RUNS the package" in out


def test_remote_that_needs_a_header(
    fetched: dict[str, Any], live: list[LiveTarget], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CRM", "token")
    fetched["answer"] = entry("remote_auth")
    result = runner.invoke(app, ["check", "--registry", "com.example/crm"])
    assert result.exit_code == EXIT_LOAD
    assert live == []
    assert "has URL variables" in result.output
    assert "--header Authorization=env:VAR" in result.output

    result = runner.invoke(
        app, ["check", "--registry", "com.example/crm", "--header", "Authorization=env:CRM"]
    )
    assert [t.url for t in live] == ["https://mcp.crm.example.com/mcp"]


def test_registry_errors(fetched: dict[str, Any]) -> None:
    fetched["answer"] = registry.RegistryError("Not found in the registry: x")
    result = runner.invoke(app, ["check", "--registry", "a/b"])
    assert result.exit_code == EXIT_LOAD
    assert "Not found in the registry" in result.output
    for bad in ({"servers": []}, [], {"server": {"title": "no name"}}):
        fetched["answer"] = bad
        assert runner.invoke(app, ["check", "--registry", "a/b"]).exit_code == EXIT_LOAD
    fetched["answer"] = {"server": {"name": "a/b"}}
    result = runner.invoke(app, ["check", "--registry", "a/b"])
    assert "lists no repository, package or remote" in result.output


def test_registry_usage_errors() -> None:
    for args in (["server.py"], ["--url", "https://x.example/mcp"]):
        result = runner.invoke(app, ["check", *args, "--registry", "a/b"])
        assert result.exit_code == EXIT_USAGE


class _Response(io.BytesIO):
    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def test_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    def answer(body: bytes) -> None:
        monkeypatch.setattr(registry.urllib.request, "urlopen", lambda *a, **k: _Response(body))

    answer(b'{"server": {"name": "a/b"}}')
    assert registry.fetch("https://r.example/x") == {"server": {"name": "a/b"}}
    answer(b"<html>")
    with pytest.raises(registry.RegistryError, match="did not return JSON"):
        registry.fetch("https://r.example/x")
    answer(b" " * (registry.MAX_RESPONSE_BYTES + 1))
    with pytest.raises(registry.RegistryError, match="larger than"):
        registry.fetch("https://r.example/x")
    with pytest.raises(registry.RegistryError, match="Only http"):
        registry.fetch("file:///etc/passwd")

    def fail(code: int | None) -> None:
        def raiser(*args: object, **kwargs: object) -> None:
            if code is None:
                raise urllib.error.URLError("no route")
            raise urllib.error.HTTPError("https://r.example/x", code, "x", {}, None)  # type: ignore[arg-type]

        monkeypatch.setattr(registry.urllib.request, "urlopen", raiser)

    for code, match in ((404, "Not found"), (500, "HTTP 500"), (None, "Could not reach")):
        fail(code)
        with pytest.raises(registry.RegistryError, match=match):
            registry.fetch("https://r.example/x")


def test_lookup_parses_a_bare_server_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "fetch", lambda url, timeout=20.0: entry("remote")["server"])
    found = registry.lookup("io.example/weather")
    assert found.status is None
    assert found.repository_url == "https://github.com/example/weather-mcp"
    assert [r.type for r in found.remotes] == ["sse", "streamable-http"]
    assert registry.explain(found).count("toolwise check") >= 2
    assert "sse remote https://weather.example.com/sse is not supported" in registry.explain(found)


def test_fetch_survives_malformed_responses(monkeypatch: pytest.MonkeyPatch) -> None:
    for body in (b"\xff\xfe{", b"[" * 100_000):  # not UTF-8; nested past the recursion limit
        monkeypatch.setattr(
            registry.urllib.request, "urlopen", lambda *a, b=body, **k: _Response(b)
        )
        with pytest.raises(registry.RegistryError, match="did not return JSON"):
            registry.fetch("https://r.example/x")

    def cut_off(*args: object, **kwargs: object) -> None:
        raise registry.http.client.RemoteDisconnected("closed")

    monkeypatch.setattr(registry.urllib.request, "urlopen", cut_off)
    with pytest.raises(registry.RegistryError, match="Could not reach"):
        registry.fetch("https://r.example/x")
    monkeypatch.undo()
    with pytest.raises(registry.RegistryError, match="Not a valid registry URL"):
        registry.fetch("http://[::1")


def test_hostile_entry_gives_quoted_commands() -> None:
    hostile = {
        "server": {
            "name": "a/b\x1b[2J",
            "repository": {"url": "--upload-pack=touch /tmp/x", "subfolder": "../../etc"},
            "packages": [
                {"registryType": "npm", "identifier": "x; rm -rf ~", "version": "1$(id)"},
            ],
            "remotes": [
                {
                    "type": "streamable-http",
                    "url": "https://e.example/$(id)",
                    "headers": [{"name": "A\x1b]0;x", "isRequired": True}],
                }
            ],
        }
    }
    text = registry.explain(registry.parse_entry(hostile))
    assert "\x1b" not in text
    assert "git clone --depth 1 -- '--upload-pack=touch /tmp/x' server-src" in text
    assert "     cd server-src\n" in text  # a subfolder with .. is not offered
    assert "toolwise check --stdio 'npx -y '\"'\"'x; rm -rf ~@1$(id)'\"'\"''" in text
    assert "--url 'https://e.example/$(id)'" in text


def test_secret_header_counts_as_needed() -> None:
    """Shape of the live GitHub entry: the Authorization header has isSecret and no
    isRequired. Without the header the remote refuses, so it must be asked for."""
    entry = registry.parse_entry(
        {
            "server": {
                "name": "io.github.github/github-mcp-server",
                "version": "2.4.2",
                "remotes": [
                    {
                        "type": "streamable-http",
                        "url": "https://api.githubcopilot.com/mcp/",
                        "headers": [{"name": "Authorization", "isSecret": True}],
                    }
                ],
            },
            "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active"}},
        }
    )
    assert entry.remotes[0].required_headers == ["Authorization"]
    optional = registry.parse_entry(
        {
            "server": {
                "name": "a/b",
                "remotes": [
                    {
                        "type": "streamable-http",
                        "url": "https://example.com/mcp",
                        "headers": [{"name": "X-Trace", "isSecret": False}],
                    }
                ],
            }
        }
    )
    assert optional.remotes[0].required_headers == []
