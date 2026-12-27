from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from toolwise import cli
from toolwise.llm import AnthropicProvider, LLMError, RewriteRequest, apply_rewrite

runner = CliRunner()


class FakeProvider:
    def __init__(self) -> None:
        self.requests: list[RewriteRequest] = []

    def rewrite(self, request: RewriteRequest) -> str:
        self.requests.append(request)
        return (
            f"Does {request.tool} things. Use this when you need {request.tool}. Returns a string."
        )


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeProvider:
    provider = FakeProvider()
    monkeypatch.setattr(cli, "provider_factory", lambda: provider)
    return provider


def test_rewrite_needs_yes_when_not_interactive(
    fixtures: Path, tmp_path: Path, fake: FakeProvider
) -> None:
    path = tmp_path / "s.py"
    shutil.copy(fixtures / "bad_server.py", path)
    original = path.read_text(encoding="utf-8")
    result = runner.invoke(cli.app, ["check", str(path), "--llm-rewrite"])
    assert "toolwise will send 4 tool(s)" in result.output
    assert "def delete_order(order_id: str) -> str:" in result.output  # the code is shown
    assert "Nothing was sent" in result.output
    assert fake.requests == []  # no --yes and no TTY: nothing sent
    assert path.read_text(encoding="utf-8") == original


def test_rewrite_with_yes_writes_and_keeps_args(
    fixtures: Path, tmp_path: Path, fake: FakeProvider
) -> None:
    path = tmp_path / "s.py"
    shutil.copy(fixtures / "bad_server.py", path)
    result = runner.invoke(
        cli.app, ["check", str(path), "--llm-rewrite", "--yes", "--select", "TW1"]
    )
    text = path.read_text(encoding="utf-8")
    assert '"""Does run things. Use this when you need run. Returns a string."""' in text
    assert 'description="Does search_orders things.' in text
    assert "order_id: The order's id" in text  # Args section kept
    assert "TW101" not in result.output
    sent = {r.tool for r in fake.requests}
    assert {"run", "search_orders", "delete_order"} <= sent
    assert all("def " in r.code for r in fake.requests)


def test_rewrite_refuses_live_targets(fixtures: Path, fake: FakeProvider) -> None:
    result = runner.invoke(
        cli.app, ["check", "--from-json", str(fixtures / "tools_list.json"), "--llm-rewrite"]
    )
    assert result.exit_code == cli.EXIT_USAGE
    assert fake.requests == []


def test_anthropic_provider_needs_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY"):
        AnthropicProvider()


def test_apply_rewrite_inserts_docstring() -> None:
    src = "@mcp.tool\ndef r(x):\n    return x\n"
    assert '    """New text."""\n    return x' in apply_rewrite(src, "r", "New text.")
