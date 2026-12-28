"""Command line interface: ``check``, ``diff``, ``score``, ``badge``, ``rules``, ``explain``,
``lsp`` and ``init``."""

from __future__ import annotations

import difflib
import sys
import tempfile
from collections.abc import Callable
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from toolwise import __version__
from toolwise.baseline import BaselineError, filter_new, read_baseline, write_baseline
from toolwise.compare import (
    CompareError,
    Comparison,
    Snapshot,
    compare,
    export_ref,
    read_report,
    render_github_comparison,
    render_json_comparison,
    repo_root,
)
from toolwise.compare import render_text as render_comparison_text
from toolwise.config import Config, ConfigError, load_config
from toolwise.engine import CheckResult, check_server
from toolwise.loaders import LoadError, load_json, load_static
from toolwise.loaders.live import (
    DEFAULT_TIMEOUT,
    HeaderError,
    LiveTarget,
    load_live,
    parse_headers,
)
from toolwise.loaders.static import resolve_target, split_target
from toolwise.loaders.typescript import is_typescript_target
from toolwise.model import ServerModel, Severity
from toolwise.report import render_badge, render_github, render_json, render_sarif, render_text
from toolwise.rules import all_rules

if TYPE_CHECKING:
    from toolwise.llm import DescriptionProvider

# Exit codes (SRS FR-OUT-2)
EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_USAGE = 2
EXIT_LOAD = 3

DOCS_URL = "https://github.com/Zaid-Codsoft/toolwise-mcp/blob/main/docs/rules.md"

app = typer.Typer(
    help="Check and fix the quality of MCP tool definitions.",
    no_args_is_help=True,
    add_completion=False,
)


class OutputFormat(str, Enum):
    text = "text"
    json = "json"
    sarif = "sarif"
    github = "github"


RENDERERS: dict[OutputFormat, Callable[[CheckResult], str]] = {
    OutputFormat.text: render_text,
    OutputFormat.json: render_json,
    OutputFormat.sarif: render_sarif,
    OutputFormat.github: render_github,
}

TargetArg = Annotated[
    str | None,
    typer.Argument(help="Server source: path.py, path.py:server or package.module:server."),
]
StdioOpt = Annotated[
    str | None,
    typer.Option("--stdio", help='Live mode: command that starts the server, e.g. "python s.py".'),
]
UrlOpt = Annotated[str | None, typer.Option("--url", help="Live mode: Streamable HTTP endpoint.")]
HeaderOpt = Annotated[
    list[str] | None,
    typer.Option("--header", help="HTTP header NAME=env:VAR (or NAME=value). Repeatable."),
]
JsonOpt = Annotated[
    Path | None, typer.Option("--from-json", help="Check a saved tools/list JSON file.")
]
ImportOpt = Annotated[
    bool,
    typer.Option("--import", help="Import the app for full accuracy. This RUNS its module code."),
]
TimeoutOpt = Annotated[
    float, typer.Option("--timeout", min=1, help="Seconds to wait for a live server.")
]
ConfigOpt = Annotated[
    Path | None, typer.Option("--config", exists=True, dir_okay=False, help="Config file.")
]
SelectOpt = Annotated[list[str] | None, typer.Option(help="Only these rule ids or prefixes.")]
IgnoreOpt = Annotated[list[str] | None, typer.Option(help="Skip these rule ids or prefixes.")]
RegistryOpt = Annotated[
    str | None,
    typer.Option(
        "--registry",
        help="Look the server up in the MCP Registry (name like io.github.owner/server, or URL).",
    ),
]
FailOnRegressionOpt = Annotated[
    bool,
    typer.Option(
        "--fail-on-regression", help="Exit 1 when the score drops or a new error appears."
    ),
]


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
    target: TargetArg = None,
    output_format: Annotated[
        OutputFormat, typer.Option("--format", "-f", help="Output format.")
    ] = OutputFormat.text,
    fix: Annotated[bool, typer.Option("--fix", help="Apply safe fixes to the source.")] = False,
    diff: Annotated[
        bool, typer.Option("--diff", help="Show safe fixes as a diff; write nothing.")
    ] = False,
    fix_unsafe: Annotated[
        bool,
        typer.Option(
            "--fix-unsafe",
            help="Also apply fixes that change types (str to Literal[...]); shows the diff. "
            "With --diff, only shows it.",
        ),
    ] = False,
    llm_rewrite: Annotated[
        bool, typer.Option("--llm-rewrite", help="Draft better descriptions with an LLM (opt-in).")
    ] = False,
    yes: Annotated[bool, typer.Option("--yes", help="Write LLM rewrites without asking.")] = False,
    min_score: Annotated[
        int | None, typer.Option(min=0, max=100, help="Fail if the score is below this.")
    ] = None,
    fail_on: Annotated[
        Severity | None, typer.Option(help="Lowest severity that fails the run.")
    ] = None,
    select: SelectOpt = None,
    ignore: IgnoreOpt = None,
    baseline: Annotated[
        Path | None, typer.Option(help="Only report findings that are not in this baseline file.")
    ] = None,
    write_baseline_to: Annotated[
        Path | None, typer.Option("--write-baseline", help="Save current findings as a baseline.")
    ] = None,
    stdio: StdioOpt = None,
    url: UrlOpt = None,
    header: HeaderOpt = None,
    from_json: JsonOpt = None,
    import_app: ImportOpt = False,
    timeout: TimeoutOpt = DEFAULT_TIMEOUT,
    config_path: ConfigOpt = None,
    registry: RegistryOpt = None,
    base: Annotated[
        str | None,
        typer.Option(
            "--base",
            help="Compare with the same target at this git ref (or a saved JSON report).",
        ),
    ] = None,
    fail_on_regression: FailOnRegressionOpt = False,
) -> None:
    """Check a server's tools and print findings and a score."""
    config = _config(
        config_path, select=select, ignore=ignore, min_score=min_score, fail_on=fail_on
    )
    if fail_on_regression and base is None:
        typer.echo("--fail-on-regression needs --base (or use `toolwise diff`).", err=True)
        raise typer.Exit(EXIT_USAGE)
    if base is not None:
        _check_base_usage(
            stdio,
            url,
            from_json,
            registry,
            import_app,
            output_format,
            baseline,
            fix or diff or fix_unsafe or llm_rewrite or write_baseline_to is not None,
        )
    if registry is not None:
        if stdio or url or from_json or target:
            typer.echo(
                "--registry cannot be combined with a target, --stdio, --url or --from-json.",
                err=True,
            )
            raise typer.Exit(EXIT_USAGE)
        url = _registry_url(registry, header, timeout)

    def load() -> tuple[ServerModel, bool]:
        return _load(target, config, stdio, url, header, from_json, import_app, timeout)

    server, editable = load()
    result = check_server(server, config)

    if base is not None:
        before = _base_snapshot(target or config.target or "", base, config)
        comparison = compare(before, Snapshot.from_result(result))
        typer.echo(COMPARISON_RENDERERS[output_format](comparison))
        for err in result.internal_errors:  # a crashed rule hides findings: say so
            typer.echo(f"internal error: {err}", err=True)
        raise typer.Exit(_comparison_exit(comparison, fail_on_regression, config, result))

    if write_baseline_to is not None:
        count = write_baseline(result, write_baseline_to)
        typer.echo(f"Wrote {count} findings to baseline {write_baseline_to}", err=True)
        raise typer.Exit(EXIT_OK)

    if fix or diff or fix_unsafe:
        write = fix or (fix_unsafe and not diff)
        _run_fixes(result, editable, write=write, show_diff=diff or fix_unsafe, unsafe=fix_unsafe)
        if write and editable:
            server, _ = load()
            result = check_server(server, config)

    if llm_rewrite:
        if not editable:
            typer.echo("--llm-rewrite edits source code; it needs a Python target.", err=True)
            raise typer.Exit(EXIT_USAGE)
        if _run_llm(result, yes):
            server, _ = load()
            result = check_server(server, config)

    if baseline is not None:
        try:
            known = read_baseline(baseline)
        except BaselineError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(EXIT_USAGE) from exc
        result = CheckResult(
            result.server, filter_new(result.findings, known), result.score, result.internal_errors
        )

    typer.echo(RENDERERS[output_format](result))
    raise typer.Exit(EXIT_FINDINGS if result.failed(config.fail_on, config.min_score) else EXIT_OK)


@app.command("diff")
def diff_reports(
    old: Annotated[Path, typer.Argument(help="JSON report of the base (toolwise check -f json).")],
    new: Annotated[Path, typer.Argument(help="JSON report to compare with it.")],
    output_format: Annotated[
        OutputFormat, typer.Option("--format", "-f", help="Output format (no sarif).")
    ] = OutputFormat.text,
    fail_on_regression: FailOnRegressionOpt = False,
) -> None:
    """Compare two saved JSON reports: score change per tool, new and fixed findings."""
    if output_format == OutputFormat.sarif:
        typer.echo("diff prints text, json or github, not sarif.", err=True)
        raise typer.Exit(EXIT_USAGE)
    try:
        comparison = compare(read_report(old), read_report(new))
    except CompareError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_USAGE) from exc
    typer.echo(COMPARISON_RENDERERS[output_format](comparison))
    raise typer.Exit(EXIT_FINDINGS if fail_on_regression and comparison.regressed else EXIT_OK)


@app.command()
def score(
    target: TargetArg = None,
    stdio: StdioOpt = None,
    url: UrlOpt = None,
    header: HeaderOpt = None,
    from_json: JsonOpt = None,
    import_app: ImportOpt = False,
    timeout: TimeoutOpt = DEFAULT_TIMEOUT,
    config_path: ConfigOpt = None,
    select: SelectOpt = None,
    ignore: IgnoreOpt = None,
) -> None:
    """Print only the score and its dimensions."""
    config = _config(config_path, select=select, ignore=ignore)
    server, _ = _load(target, config, stdio, url, header, from_json, import_app, timeout)
    result = check_server(server, config)
    dims = ", ".join(f"{k} {v}" for k, v in result.score.dimensions.items())
    typer.echo(f"{result.score.total}/100 ({dims})")


@app.command()
def badge(
    target: TargetArg = None,
    output: Annotated[Path, typer.Option("--output", "-o", help="Where to write the SVG.")] = Path(
        "toolwise-badge.svg"
    ),
    from_json: JsonOpt = None,
    config_path: ConfigOpt = None,
    select: SelectOpt = None,
    ignore: IgnoreOpt = None,
) -> None:
    """Write an SVG badge with the server's score."""
    config = _config(config_path, select=select, ignore=ignore)
    server, _ = _load(target, config, None, None, None, from_json, False, DEFAULT_TIMEOUT)
    result = check_server(server, config)
    output.write_text(render_badge(result.score.total), encoding="utf-8")
    typer.echo(f"Wrote {output} (score {result.score.total}/100)")


@app.command("rules")
def list_rules() -> None:
    """List every rule with its id, severity and whether it can be fixed."""
    for rule in all_rules():
        line = f"{rule.id}  {rule.name:<28} {rule.severity.value:<8} fix: {rule.fixable}"
        if rule.plugin:
            line += f"  (plugin {rule.plugin})"
        typer.echo(line)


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
    typer.echo(f"Score dimension: {rule.dimension}. Fix: {rule.fixable}")
    if rule.plugin:
        typer.echo(f"From the plugin module {rule.plugin}.")
    else:
        typer.echo(f"Docs: {DOCS_URL}#{rule.id.lower()}")


@app.command()
def lsp() -> None:
    """Start the language server on stdin/stdout, for editors (needs the lsp extra)."""
    try:
        from toolwise.lsp import serve
    except ImportError as exc:
        typer.echo(
            f'toolwise lsp needs the lsp extra: pip install "toolwise-mcp[lsp]" ({exc})', err=True
        )
        raise typer.Exit(EXIT_USAGE) from exc
    serve()


INIT_CONFIG = """
[tool.toolwise]
target = "{target}"
min-score = 80
fail-on = "error"
"""

INIT_PRECOMMIT = """repos:
  - repo: https://github.com/Zaid-Codsoft/toolwise-mcp
    rev: main  # pin to a release tag once one exists
    hooks:
      - id: toolwise
"""


def _precommit() -> str:
    return INIT_PRECOMMIT


@app.command()
def init(
    target: Annotated[str, typer.Argument(help="Your server, e.g. my_server/main.py:mcp.")],
) -> None:
    """Add a [tool.toolwise] section to pyproject.toml and a pre-commit config."""
    pyproject = Path("pyproject.toml")
    existing = pyproject.read_text(encoding="utf-8") if pyproject.exists() else ""
    if "[tool.toolwise]" in existing:
        typer.echo("pyproject.toml already has [tool.toolwise]; left it alone.")
    else:
        text = existing.rstrip() + "\n" + INIT_CONFIG.format(target=target)
        pyproject.write_text(text.lstrip("\n"), encoding="utf-8")
        typer.echo("Added [tool.toolwise] to pyproject.toml")
    precommit = Path(".pre-commit-config.yaml")
    if precommit.exists():
        typer.echo(".pre-commit-config.yaml exists; add this hook to it:\n" + _precommit())
    else:
        precommit.write_text(_precommit(), encoding="utf-8")
        typer.echo("Wrote .pre-commit-config.yaml")


# -- helpers ------------------------------------------------------------------------------

COMPARISON_RENDERERS: dict[OutputFormat, Callable[[Comparison], str]] = {
    OutputFormat.text: render_comparison_text,
    OutputFormat.json: render_json_comparison,
    OutputFormat.github: render_github_comparison,
}


def _check_base_usage(
    stdio: str | None,
    url: str | None,
    from_json: Path | None,
    registry: str | None,
    import_app: bool,
    output_format: OutputFormat,
    baseline: Path | None,
    edits: bool,
) -> None:
    problem = None
    if stdio or url or from_json or registry or import_app:
        problem = "--base compares source targets; it cannot be used with live, JSON or --import"
    elif output_format == OutputFormat.sarif:
        problem = "--base prints text, json or github, not sarif"
    elif baseline is not None or edits:
        problem = "--base cannot be combined with --baseline, --write-baseline or fixes"
    if problem:
        typer.echo(problem + ".", err=True)
        raise typer.Exit(EXIT_USAGE)


def _comparison_exit(
    comparison: Comparison, fail_on_regression: bool, config: Config, result: CheckResult
) -> int:
    """With --base, findings that were already there do not fail the run: only a regression
    (with --fail-on-regression), a crashed rule or a score under --min-score does."""
    if fail_on_regression and comparison.regressed:
        return EXIT_FINDINGS
    if result.internal_errors:
        return EXIT_FINDINGS
    if config.min_score is not None and result.score.total < config.min_score:
        return EXIT_FINDINGS
    return EXIT_OK


def _base_snapshot(target: str, ref: str, config: Config) -> Snapshot:
    """The target as it was at ``ref``, or a saved JSON report when ``ref`` is one."""
    as_file = Path(ref)
    if as_file.suffix == ".json" and as_file.is_file():
        try:
            return read_report(as_file)
        except CompareError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(EXIT_USAGE) from exc
    cwd = Path.cwd().resolve()
    spec, attr = split_target(target)
    try:
        if is_typescript_target(spec):
            head_file = (cwd / spec).resolve()
        else:
            head_file = resolve_target(target, cwd)[0].resolve()
        root = repo_root(head_file.parent)
        relative = head_file.relative_to(root)
        cwd_relative = cwd.relative_to(root) if cwd.is_relative_to(root) else relative.parent
    except (LoadError, CompareError, ValueError) as exc:
        typer.echo(f"error: --base needs a target inside a git repository: {exc}", err=True)
        raise typer.Exit(EXIT_USAGE) from exc
    with tempfile.TemporaryDirectory(prefix="toolwise-base-") as tmp:
        folder = Path(tmp)
        try:
            export_ref(ref, root, folder)
        except CompareError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(EXIT_USAGE) from exc
        base_file = folder / relative
        if not base_file.is_file():
            typer.echo(
                f"{relative.as_posix()} does not exist at {ref}; every tool is new.", err=True
            )
            return Snapshot.missing(target)
        base_cwd = folder / cwd_relative
        base_cwd.mkdir(parents=True, exist_ok=True)
        base_target = str(base_file) + (f":{attr}" if attr else "")
        try:
            server = load_static(base_target, cwd=base_cwd)
        except LoadError as exc:
            message = str(exc).replace(str(folder), f"<{ref}>")
            typer.echo(
                f"Could not load the target at {ref} ({message}); every tool is new.", err=True
            )
            return Snapshot.missing(target)
        base_result = check_server(server, config)
        for err in base_result.internal_errors:
            typer.echo(f"internal error at {ref}: {err}", err=True)
        return Snapshot.from_result(base_result)


def _registry_url(name_or_url: str, header: list[str] | None, timeout: float) -> str:
    """The URL to check in live mode, or exit after printing how to check the entry."""
    from toolwise.registry import RegistryError, explain, lookup

    try:
        entry = lookup(name_or_url, timeout)
    except RegistryError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_LOAD) from exc
    remote = entry.checkable_remote()
    if remote is not None and (header or not remote.required_headers):
        typer.echo(f"{entry.name}: checking its remote {remote.url} in live mode.", err=True)
        return remote.url
    typer.echo(explain(entry))
    raise typer.Exit(EXIT_LOAD)


def _config(
    path: Path | None,
    *,
    select: list[str] | None = None,
    ignore: list[str] | None = None,
    min_score: int | None = None,
    fail_on: Severity | None = None,
) -> Config:
    try:
        config = load_config(path)
    except ConfigError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(EXIT_USAGE) from exc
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


def _load(
    target: str | None,
    config: Config,
    stdio: str | None,
    url: str | None,
    header: list[str] | None,
    from_json: Path | None,
    import_app: bool,
    timeout: float,
) -> tuple[ServerModel, bool]:
    """Load the server. The bool says whether findings point at editable Python source."""
    if sum(bool(x) for x in (stdio, url, from_json)) > 1:
        typer.echo("Use only one of --stdio, --url and --from-json.", err=True)
        raise typer.Exit(EXIT_USAGE)
    try:
        if from_json is not None:
            return load_json(from_json), False
        if stdio or url:
            live = LiveTarget(stdio=stdio, url=url, headers=parse_headers(header), timeout=timeout)
            return load_live(live), False
        resolved = target or config.target
        if not resolved:
            typer.echo("No target given. Pass one, or set `target` in [tool.toolwise].", err=True)
            raise typer.Exit(EXIT_USAGE)
        typescript = is_typescript_target(split_target(resolved)[0])
        if import_app:
            if typescript:
                typer.echo("--import works for Python servers only.", err=True)
                raise typer.Exit(EXIT_USAGE)
            from toolwise.loaders.imported import load_imported

            return load_imported(resolved), True
        return load_static(resolved), not typescript
    except HeaderError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_USAGE) from exc
    except LoadError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_LOAD) from exc


def _run_fixes(
    result: CheckResult, editable: bool, *, write: bool, show_diff: bool, unsafe: bool = False
) -> None:
    safe = [f for f in result.findings if f.fix == "safe" or (unsafe and f.fix == "unsafe")]
    if not editable and is_typescript_target(result.server.source):
        typer.echo(
            "--fix edits Python source only; TypeScript and JavaScript files are not changed.",
            err=True,
        )
        return
    if not editable:
        typer.echo("Live mode cannot edit code. Suggested safe fixes:", err=True)
        for f in safe:
            typer.echo(f"  {f.rule_id} {f.tool}: {f.message}", err=True)
        return
    from toolwise.fix import plan_fixes, write_fixes

    fixes = plan_fixes(result, unsafe=unsafe)
    if show_diff:  # stderr, so --format json/sarif on stdout stays valid
        for item in fixes:
            if item.changed:
                typer.echo(item.diff(), nl=False, err=True)
    for item in fixes:
        for finding, reason in item.skipped:
            typer.echo(f"skipped {finding.rule_id} ({finding.tool}): {reason}", err=True)
    if write:
        count = write_fixes(fixes)
        typer.echo(f"Fixed {count} issue{'s' if count != 1 else ''}.", err=True)
    held = sum(1 for f in result.findings if f.fix == "unsafe")
    if held and not unsafe:
        typer.echo(
            f"{held} more fix{'es' if held != 1 else ''} change types and need --fix-unsafe "
            "(preview with --diff --fix-unsafe).",
            err=True,
        )


def _relative(path: Path) -> str:
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _run_llm(result: CheckResult, yes: bool) -> bool:
    """Returns True when at least one file was changed."""
    from toolwise.llm import LLMError, apply_rewrite, plan_rewrites

    rewrites = plan_rewrites(result)
    if not rewrites:
        typer.echo("No description problems an LLM rewrite could help with.", err=True)
        return False
    typer.echo(
        f"toolwise will send {len(rewrites)} tool(s) to the LLM provider: each tool's name, "
        "current description, findings and the source code below.",
        err=True,
    )
    for rw in rewrites:
        typer.echo(f"\n--- {rw.tool.name} ({rw.path}) ---\n{rw.request.code}", err=True)
    if not yes:
        if not sys.stdin.isatty():
            typer.echo(
                "\nNothing was sent. Re-run with --yes to send this code and review the diff.",
                err=True,
            )
            return False
        if not typer.confirm("\nSend this code to the LLM provider?", err=True):
            typer.echo("Nothing was sent.", err=True)
            return False
    try:
        provider = provider_factory()
    except LLMError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(EXIT_USAGE) from exc
    changed = False
    for rw in rewrites:
        try:
            new = provider.rewrite(rw.request)
        except LLMError as exc:
            typer.echo(f"{rw.tool.name}: {exc}", err=True)
            continue
        original = rw.path.read_text(encoding="utf-8")
        updated = apply_rewrite(original, rw.tool.function_name or rw.tool.name, new)
        if updated == original:
            continue
        shown = _relative(rw.path)
        lines = difflib.unified_diff(
            original.splitlines(keepends=True),
            updated.splitlines(keepends=True),
            fromfile=f"a/{shown}",
            tofile=f"b/{shown}",
        )
        typer.echo("".join(lines), nl=False, err=True)
        if yes or (
            sys.stdin.isatty() and typer.confirm(f"Write the new description of {rw.tool.name}?")
        ):
            rw.path.write_text(updated, encoding="utf-8")
            changed = True
    return changed


def _default_provider() -> DescriptionProvider:
    from toolwise.llm import AnthropicProvider

    return AnthropicProvider()


# Tests swap this for a fake provider.
provider_factory: Callable[[], DescriptionProvider] = _default_provider


def main() -> None:
    app()


if __name__ == "__main__":
    main()
