"""Plugin rules from the ``toolwise.rules`` entry point group, using the example rule pack in
examples/toolwise-plugin-example. Entry points are injected through importlib.metadata, so
the test does not need the package installed."""

from __future__ import annotations

import importlib.metadata
import json
import logging
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from toolwise import rules as registry
from toolwise.cli import EXIT_FINDINGS, EXIT_OK, app

EXAMPLE_SRC = Path(__file__).parents[1] / "examples" / "toolwise-plugin-example" / "src"
PLUGIN_MODULES = (
    "toolwise_plugin_example",
    "crashing_plugin",
    "broken_plugin",
    "junk_plugin",
    "dimension_plugin",
)
runner = CliRunner()

SERVER = '''
from fastmcp import FastMCP

mcp = FastMCP("orders")


@mcp.tool()
def search_orders(status: str) -> str:
    """Search orders by status. TODO: say what it returns.

    Args:
        status: Order status to filter by, for example 'open'.
    """
    return status
'''

CRASHING = """
from toolwise.model import Severity
from toolwise.rules import tool_rule


@tool_rule(id="ZZ001", name="always-crashes", category="description",
           severity=Severity.ERROR, summary="Crashes on purpose.")
def always_crashes(tool, ctx):
    raise RuntimeError("plugin bug")
    yield
"""

JUNK = """
from toolwise.model import Severity
from toolwise.rules import tool_rule


@tool_rule(id="ZZ002", name="yields-junk", category="description",
           severity=Severity.ERROR, summary="Yields a string.")
def yields_junk(tool, ctx):
    yield "not a finding"
"""

BAD_DIMENSION = """
from toolwise.model import Severity
from toolwise.rules import tool_rule


@tool_rule(id="ZZ003", name="bad-dimension", category="description",
           severity=Severity.ERROR, summary="Unknown dimension.", dimension="speed")
def bad_dimension(tool, ctx):
    yield from ()
"""

Install = Callable[..., None]


@pytest.fixture
def install_plugins(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Install]:
    registry.all_rules()  # built-in rules registered with the real entry points
    saved = dict(registry.REGISTRY)
    for rule_id in [r.id for r in saved.values() if r.plugin is not None]:
        del registry.REGISTRY[rule_id]  # a plugin installed in this environment
    for name in list(sys.modules):
        if name.startswith(PLUGIN_MODULES):
            del sys.modules[name]
    (tmp_path / "crashing_plugin.py").write_text(CRASHING, encoding="utf-8")
    (tmp_path / "broken_plugin.py").write_text("raise ImportError('missing dep')\n")
    (tmp_path / "junk_plugin.py").write_text(JUNK, encoding="utf-8")
    (tmp_path / "dimension_plugin.py").write_text(BAD_DIMENSION, encoding="utf-8")
    monkeypatch.syspath_prepend(str(EXAMPLE_SRC))
    monkeypatch.syspath_prepend(str(tmp_path))
    original = importlib.metadata.entry_points

    def install(*modules: str) -> None:
        eps = [
            importlib.metadata.EntryPoint(name=m.split(".")[0], value=m, group="toolwise.rules")
            for m in modules
        ]

        def fake(**kwargs: object) -> object:
            if kwargs.get("group") == "toolwise.rules":
                return eps
            return original(**kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(importlib.metadata, "entry_points", fake)
        registry._plugins_loaded = False

    yield install
    registry.REGISTRY.clear()
    registry.REGISTRY.update(saved)
    registry._plugins_loaded = True
    for name in list(sys.modules):
        if name.startswith(PLUGIN_MODULES):
            del sys.modules[name]


@pytest.fixture
def server(tmp_path: Path) -> str:
    path = tmp_path / "server.py"
    path.write_text(SERVER, encoding="utf-8")
    return str(path)


def test_plugin_rules_are_listed(install_plugins: Install) -> None:
    install_plugins("toolwise_plugin_example.rules")
    result = runner.invoke(app, ["rules"])
    assert result.exit_code == EXIT_OK
    lines = [line for line in result.output.splitlines() if line.startswith("EX")]
    assert [line.split()[0] for line in lines] == ["EX001", "EX002"]
    assert all("(plugin toolwise_plugin_example.rules)" in line for line in lines)
    explained = runner.invoke(app, ["explain", "ex001"])
    assert "From the plugin module toolwise_plugin_example.rules" in explained.output
    assert "docs/rules.md" not in explained.output


def test_plugin_findings_in_reports(install_plugins: Install, server: str) -> None:
    install_plugins("toolwise_plugin_example.rules")
    result = runner.invoke(app, ["check", server, "--format", "json"])
    data = json.loads(result.output)
    ex = [f for f in data["findings"] if f["rule_id"] == "EX001"]
    assert len(ex) == 1
    assert ex[0]["tool"] == "search_orders"
    assert "'TODO'" in ex[0]["message"]
    assert data["score"]["per_tool"]["search_orders"] < 100

    sarif = json.loads(runner.invoke(app, ["check", server, "--format", "sarif"]).output)
    rules = {r["id"]: r for r in sarif["runs"][0]["tool"]["driver"]["rules"]}
    assert rules["EX001"]["properties"]["plugin"] == "toolwise_plugin_example.rules"
    assert "helpUri" not in rules["EX001"]
    assert "helpUri" in rules["TW101"]
    assert any(r["ruleId"] == "EX001" for r in sarif["runs"][0]["results"])


def test_plugin_rules_can_be_selected_and_ignored(install_plugins: Install, server: str) -> None:
    install_plugins("toolwise_plugin_example.rules")
    only = runner.invoke(app, ["check", server, "--select", "EX", "--format", "json"])
    assert {f["rule_id"] for f in json.loads(only.output)["findings"]} == {"EX001"}
    assert only.exit_code == EXIT_OK  # a warning does not fail with fail-on error
    ignored = runner.invoke(app, ["check", server, "--ignore", "EX001", "--format", "json"])
    ids = {f["rule_id"] for f in json.loads(ignored.output)["findings"]}
    assert "EX001" not in ids
    assert ids  # the built-in rules still ran


def test_rule_options_reach_plugin_rules(
    install_plugins: Install, server: str, tmp_path: Path
) -> None:
    install_plugins("toolwise_plugin_example.rules")
    config = tmp_path / "toolwise.toml"
    config.write_text('select = ["EX002"]\n[rule-options.EX002]\nmax-tools = 0\n')
    result = runner.invoke(app, ["check", server, "--config", str(config), "--format", "json"])
    findings = json.loads(result.output)["findings"]
    assert [f["rule_id"] for f in findings] == ["EX002"]
    assert "more than 0" in findings[0]["message"]


def test_crashing_plugin_rule_is_an_internal_error(install_plugins: Install, server: str) -> None:
    install_plugins("toolwise_plugin_example.rules", "crashing_plugin")
    result = runner.invoke(app, ["check", server, "--format", "json"])
    data = json.loads(result.output)
    assert len(data["internal_errors"]) == 1
    assert data["internal_errors"][0].startswith("ZZ001 (always-crashes) crashed")
    assert "plugin bug" in data["internal_errors"][0]
    assert any(f["rule_id"] == "EX001" for f in data["findings"])  # the others still ran
    assert any(f["rule_id"].startswith("TW") for f in data["findings"])
    assert result.exit_code == EXIT_FINDINGS


def test_plugin_that_fails_to_import_is_logged(
    install_plugins: Install, server: str, caplog: pytest.LogCaptureFixture
) -> None:
    install_plugins("broken_plugin", "toolwise_plugin_example.rules")
    with caplog.at_level(logging.ERROR, logger="toolwise.rules"):
        result = runner.invoke(app, ["check", server, "--format", "json"])
    assert "Could not load rule plugin broken_plugin" in caplog.text
    data = json.loads(result.output)
    assert data["internal_errors"] == []
    assert any(f["rule_id"] == "EX001" for f in data["findings"])


def test_plugin_rule_that_yields_junk_is_an_internal_error(
    install_plugins: Install, server: str
) -> None:
    install_plugins("junk_plugin", "toolwise_plugin_example.rules")
    result = runner.invoke(app, ["check", server, "--format", "json"])
    data = json.loads(result.output)
    assert data["internal_errors"] == [
        "ZZ002 (yields-junk) crashed: TypeError('yielded str, not a Finding')"
    ]
    assert any(f["rule_id"] == "EX001" for f in data["findings"])
    assert result.exit_code == EXIT_FINDINGS


def test_plugin_rule_with_unknown_dimension_is_not_loaded(
    install_plugins: Install, caplog: pytest.LogCaptureFixture
) -> None:
    install_plugins("dimension_plugin")
    with caplog.at_level(logging.ERROR, logger="toolwise.rules"):
        result = runner.invoke(app, ["rules"])
    assert "unknown dimension 'speed'" in caplog.text
    assert "ZZ003" not in result.output


def test_crashing_plugin_rule_fails_a_base_comparison(
    install_plugins: Install, server: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    folder = Path(server).parent
    for args in (["init", "-q"], ["add", "server.py"], ["commit", "-qm", "a"]):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=folder, check=True
        )
    monkeypatch.chdir(folder)
    install_plugins("crashing_plugin")
    result = runner.invoke(app, ["check", "server.py", "--base", "HEAD"])
    assert "internal error: ZZ001 (always-crashes) crashed" in result.output
    assert result.exit_code == EXIT_FINDINGS
