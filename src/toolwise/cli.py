"""Command line interface: ``toolwise check``, ``toolwise rules``, ``toolwise explain``."""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Annotated

import typer

from toolwise import __version__
from toolwise.config import Config, ConfigError, load_config
from toolwise.engine import check_server
from toolwise.loaders import LoadError, load_static
from toolwise.model import Severity
from toolwise.report import render_json, render_text
from toolwise.rules import all_rules

# Exit codes (SRS FR-OUT-2)
EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_USAGE = 2
EXIT_LOAD = 3

app = typer.Typer(
    help="Check the quality of MCP tool definitions.",
    no_args_is_help=True,
    add_completion=False,
)


class OutputFormat(str, Enum):
    text = "text"
    json = "json"


def _version(value: bool) -> None:
    if value:
        typer.echo(f"toolwise {__version__}")
        raise typer.Exit()


@app.callback()
def _root(
    version: Annotated[
        bool, typer.Option("--version", callback=_version, is_eager=True, help="Show the version.")
    ] = False,
) -> None:
    """toolwise: like ruff, for MCP tool definitions."""


@app.command()
def check(
    target: Annotated[
        str | None,
        typer.Argument(help="Server source: path.py, path.py:server or package.module:server."),
    ] = None,
    output_format: Annotated[
        OutputFormat, typer.Option("--format", "-f", help="Output format.")
    ] = OutputFormat.text,
    min_score: Annotated[
        int | None, typer.Option(min=0, max=100, help="Fail if the score is below this.")
    ] = None,
    fail_on: Annotated[
        Severity | None, typer.Option(help="Lowest severity that fails the run.")
    ] = None,
    select: Annotated[
        list[str] | None, typer.Option(help="Only run these rule ids or prefixes (e.g. TW1).")
    ] = None,
    ignore: Annotated[
        list[str] | None, typer.Option(help="Skip these rule ids or prefixes.")
    ] = None,
    config_path: Annotated[
        Path | None, typer.Option("--config", exists=True, dir_okay=False, help="Config file.")
    ] = None,
) -> None:
    """Check a server's tools and print findings and a score."""
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(EXIT_USAGE) from exc

    config = _merge(config, select=select, ignore=ignore, min_score=min_score, fail_on=fail_on)
    resolved_target = target or config.target
    if not resolved_target:
        typer.echo("No target given. Pass one, or set `target` in [tool.toolwise].", err=True)
        raise typer.Exit(EXIT_USAGE)

    try:
        server = load_static(resolved_target)
    except LoadError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_LOAD) from exc

    result = check_server(server, config)
    rendered = render_json(result) if output_format is OutputFormat.json else render_text(result)
    typer.echo(rendered)
    raise typer.Exit(EXIT_FINDINGS if result.failed(config.fail_on, config.min_score) else EXIT_OK)


@app.command("rules")
def list_rules() -> None:
    """List every rule with its id, severity and whether it can be fixed."""
    for rule in all_rules():
        typer.echo(f"{rule.id}  {rule.name:<28} {rule.severity.value:<8} fix: {rule.fixable}")


@app.command()
def explain(rule_id: Annotated[str, typer.Argument(help="Rule id, e.g. TW201.")]) -> None:
    """Explain one rule."""
    rules = {r.id: r for r in all_rules()}
    rule = rules.get(rule_id.upper())
    if rule is None:
        typer.echo(f"Unknown rule '{rule_id}'. Run `toolwise rules` to see them all.", err=True)
        raise typer.Exit(EXIT_USAGE)
    typer.echo(f"{rule.id} {rule.name} ({rule.category}, default {rule.severity.value})")
    typer.echo(rule.summary)
    typer.echo(f"Fix: {rule.fixable}")


def _merge(
    config: Config,
    *,
    select: list[str] | None,
    ignore: list[str] | None,
    min_score: int | None,
    fail_on: Severity | None,
) -> Config:
    updates: dict[str, object] = {}
    if select:
        updates["select"] = [s.upper() for s in select]
    if ignore:
        updates["ignore"] = [*config.ignore, *(i.upper() for i in ignore)]
    if min_score is not None:
        updates["min_score"] = min_score
    if fail_on is not None:
        updates["fail_on"] = fail_on
    return config.model_copy(update=updates)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
