"""Build the toolwise scoreboard: docs/scoreboard.md and docs/scoreboard.json.

For every server in scripts/scoreboard.toml this shallow-clones its repository into a cache
folder (only the folders the servers live in are checked out), reads the server with toolwise
in static mode and writes one row: tools, score, the most common findings, the commit and its
date. Servers are never installed, built, imported or run.

    python scripts/scoreboard.py                       # refresh the cache and write docs/
    python scripts/scoreboard.py --offline             # use the cache as it is
    python scripts/scoreboard.py --strict              # exit 1 if any server does not load

The output has no timestamp of its own, so it only changes when a server or toolwise changes.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

from toolwise import __version__
from toolwise.config import Config
from toolwise.engine import check_server
from toolwise.loaders import LoadError, load_static
from toolwise.model import ServerModel, Severity

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "scripts" / "scoreboard.toml"
DEFAULT_CACHE = ROOT / ".scoreboard-cache"
DEFAULT_OUT = ROOT / "docs"
TOP_FINDINGS = 3


@dataclass
class Entry:
    name: str
    repo: str
    root: str
    paths: list[str]
    language: str
    url: str = ""
    """Clone URL; defaults to https://github.com/<repo>. Tests point it at a local repo."""

    @property
    def clone_url(self) -> str:
        return self.url or f"https://github.com/{self.repo}"


@dataclass
class Row:
    entry: Entry
    commit: str = ""
    date: str = ""
    tools: int = 0
    resources: int = 0
    prompts: int = 0
    score: int | None = None
    errors: int = 0
    top: list[tuple[str, int]] = field(default_factory=list)
    problem: str = ""

    def as_json(self) -> dict[str, Any]:
        return {
            "name": self.entry.name,
            "repo": self.entry.repo,
            "root": self.entry.root,
            "paths": self.entry.paths,
            "language": self.entry.language,
            "commit": self.commit,
            "date": self.date,
            "tools": self.tools,
            "resources": self.resources,
            "prompts": self.prompts,
            "score": self.score,
            "errors": self.errors,
            "top_findings": [{"rule_id": r, "count": n} for r, n in self.top],
            "problem": self.problem or None,
        }


def read_entries(path: Path) -> list[Entry]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    entries = []
    for raw in data.get("server", []):
        try:
            entries.append(
                Entry(
                    name=raw["name"],
                    repo=raw["repo"],
                    root=raw.get("root", "."),
                    paths=list(raw["paths"]),
                    language=raw.get("language", "Python"),
                    url=raw.get("url", ""),
                )
            )
        except (KeyError, TypeError) as exc:
            raise SystemExit(f"{path}: bad [[server]] entry {raw!r}: {exc}") from exc
    return entries


def git(args: list[str], cwd: Path | None = None) -> str:
    done = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False, timeout=900
    )
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def checkout(repo: str, url: str, folders: list[str], cache: Path, offline: bool) -> Path:
    """A shallow, sparse clone of ``repo`` with ``folders`` checked out."""
    target = cache / repo.replace("/", "__")
    if not (target / ".git").is_dir():
        if offline:
            raise RuntimeError(f"{repo} is not in the cache ({target})")
        target.parent.mkdir(parents=True, exist_ok=True)
        git(
            ["clone", "--quiet", "--depth", "1", "--filter=blob:none", "--sparse", url, str(target)]
        )
    elif not offline:
        git(["fetch", "--quiet", "--depth", "1", "--filter=blob:none", "origin", "HEAD"], target)
        git(["reset", "--quiet", "--hard", "FETCH_HEAD"], target)
    wanted = sorted({f for f in folders if f not in ("", ".")})
    if len(wanted) < len(set(folders)):
        git(["sparse-checkout", "disable"], target)
    else:
        git(["sparse-checkout", "set", *wanted], target)
    return target


def score(entry: Entry, checkout_dir: Path) -> Row:
    row = Row(entry)
    row.commit = git(["rev-parse", "--short=7", "HEAD"], checkout_dir)
    row.date = git(["log", "-1", "--format=%cs", "HEAD"], checkout_dir)
    root = checkout_dir / entry.root
    merged = ServerModel(source=entry.name)
    try:
        for path in entry.paths:
            server = load_static(path, cwd=root)
            merged.tools.extend(server.tools)
            merged.resources.extend(server.resources)
            merged.prompts.extend(server.prompts)
    except LoadError as exc:
        row.problem = str(exc).replace(str(checkout_dir), entry.repo)
        return row
    result = check_server(merged, Config())  # default rules; the repo's own config is ignored
    row.tools, row.resources, row.prompts = (
        len(merged.tools),
        len(merged.resources),
        len(merged.prompts),
    )
    row.score = result.score.total
    row.errors = result.count(Severity.ERROR)
    counts = Counter(f.rule_id for f in result.findings)
    row.top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_FINDINGS]
    if result.internal_errors:
        row.problem = "; ".join(result.internal_errors)
    return row


def build(entries: list[Entry], cache: Path, offline: bool) -> list[Row]:
    by_repo: dict[str, list[Entry]] = {}
    for entry in entries:
        by_repo.setdefault(entry.repo, []).append(entry)
    rows: list[Row] = []
    for repo, group in by_repo.items():
        try:
            directory = checkout(repo, group[0].clone_url, [e.root for e in group], cache, offline)
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            rows.extend(Row(e, problem=f"could not clone: {exc}") for e in group)
            continue
        for entry in group:
            print(f"  {entry.name}", file=sys.stderr)
            rows.append(score(entry, directory))
    return sort_rows(rows)


def sort_rows(rows: list[Row]) -> list[Row]:
    return sorted(rows, key=lambda r: (r.score is None, -(r.score or 0), r.entry.name))


def _link(row: Row) -> str:
    entry = row.entry
    ref = row.commit or "HEAD"
    folder = "" if entry.root in ("", ".") else entry.root.rstrip("/") + "/"
    return f"https://github.com/{entry.repo}/blob/{ref}/{folder}{entry.paths[0]}"


def render_markdown(rows: list[Row]) -> str:
    loaded = [r for r in rows if r.score is not None]
    lines = [
        "# toolwise scoreboard",
        "",
        "toolwise scores for public MCP servers, read from source in static mode (nothing is",
        "installed, built or run). A score says how clearly a server's tools, parameters,",
        "resources and prompts are described for an LLM: whether a model can tell what each tool",
        "does, when to use it, what to pass and what comes back. **It does not measure whether a",
        "server works, how well it is built, or whether it is safe to use.** Many careful servers",
        "score below 90 because their descriptions do not say when to use a tool or what it",
        "returns.",
        "",
        f"Generated by toolwise {__version__} with the default rules, from the latest commit of",
        "each repository on the date shown. Refreshed weekly by",
        "[a workflow](../.github/workflows/scoreboard.yml); the server list is",
        "[scripts/scoreboard.toml](../scripts/scoreboard.toml). Rules are explained in",
        "[rules.md](rules.md). To add a server, open a pull request that adds it to the list.",
        "",
        f"{len(loaded)} server{'s' if len(loaded) != 1 else ''}.",
        "",
        "| Server | Language | Tools | Score | Most common findings | Commit | Date |",
        "| --- | --- | ---: | ---: | --- | --- | --- |",
    ]
    for row in loaded:
        top = ", ".join(f"{rule} ({count})" for rule, count in row.top) or "none"
        tools = str(row.tools)
        extra = []
        if row.resources:
            extra.append(f"{row.resources} resource{'s' if row.resources != 1 else ''}")
        if row.prompts:
            extra.append(f"{row.prompts} prompt{'s' if row.prompts != 1 else ''}")
        if extra:
            tools += f" (+{', '.join(extra)})"
        lines.append(
            f"| [{row.entry.name}]({_link(row)}) | {row.entry.language} | {tools} | "
            f"{row.score} | {top} | `{row.commit}` | {row.date} |"
        )
    failed = [r for r in rows if r.score is None]
    if failed:
        lines += ["", "## Not loaded", ""]
        for row in failed:
            lines.append(f"- {row.entry.name}: {row.problem}")
    return "\n".join(lines) + "\n"


def render_json(rows: list[Row]) -> str:
    payload = {"toolwise_version": __version__, "servers": [r.as_json() for r in rows]}
    return json.dumps(payload, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Folder for the output.")
    parser.add_argument("--offline", action="store_true", help="Do not clone or fetch.")
    parser.add_argument("--strict", action="store_true", help="Fail if a server does not load.")
    args = parser.parse_args(argv)

    rows = build(read_entries(args.config), args.cache, args.offline)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "scoreboard.md").write_text(render_markdown(rows), encoding="utf-8")
    (args.out / "scoreboard.json").write_text(render_json(rows), encoding="utf-8")
    failed = [r for r in rows if r.score is None]
    print(
        f"Wrote {args.out / 'scoreboard.md'}: {len(rows) - len(failed)} servers, "
        f"{len(failed)} not loaded",
        file=sys.stderr,
    )
    for row in failed:
        print(f"  not loaded: {row.entry.name}: {row.problem}", file=sys.stderr)
    return 1 if args.strict and failed else 0


if __name__ == "__main__":
    sys.exit(main())
