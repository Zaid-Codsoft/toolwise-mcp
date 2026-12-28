"""Comparison mode: ``toolwise diff`` and ``toolwise check --base``, with a temporary git repo."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from toolwise.cli import EXIT_FINDINGS, EXIT_OK, EXIT_USAGE, app
from toolwise.compare import (
    CompareError,
    Snapshot,
    compare,
    export_ref,
    read_report,
    render_github_comparison,
    render_text,
)

runner = CliRunner()

GOOD_TOOL = '''

@mcp.tool(annotations={"readOnlyHint": True})
def get_order(order_id: Annotated[str, Field(description="Order id, e.g. 'o_123'.")]) -> str:
    """Look up one order. Use this when you have an order id.

    Returns the order status. Raises an error if the order does not exist.
    """
    return order_id
'''

BAD_TOOL = """

@mcp.tool()
def run(query: str) -> str:
    return query
"""

HEADER = """from typing import Annotated

from mcp.server.fastmcp import FastMCP
from pydantic import Field

mcp = FastMCP("orders")
"""


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def commit(repo: Path, files: dict[str, str], message: str) -> None:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    commit(root, {"server.py": HEADER + GOOD_TOOL, "pyproject.toml": "[project]\nname='x'\n"}, "a")
    monkeypatch.chdir(root)
    return root


def test_check_base_reports_new_findings_and_regression(repo: Path) -> None:
    commit(repo, {"server.py": HEADER + GOOD_TOOL + BAD_TOOL}, "add run")
    result = runner.invoke(app, ["check", "server.py", "--base", "HEAD~1"])
    assert result.exit_code == EXIT_OK, result.output  # no --fail-on-regression
    assert "Score 100 -> " in result.output
    assert "tool run: new, " in result.output
    assert "TW101" in result.output
    assert "Regression: the score dropped and " in result.output

    gated = runner.invoke(app, ["check", "server.py", "--base", "HEAD~1", "--fail-on-regression"])
    assert gated.exit_code == EXIT_FINDINGS


def test_check_base_reports_fixed_findings(repo: Path) -> None:
    commit(repo, {"server.py": HEADER + GOOD_TOOL + BAD_TOOL}, "add run")
    commit(repo, {"server.py": HEADER + GOOD_TOOL}, "remove run")
    result = runner.invoke(
        app, ["check", "server.py", "--base", "HEAD~1", "--fail-on-regression", "-f", "json"]
    )
    assert result.exit_code == EXIT_OK, result.output
    data = json.loads(result.output)
    assert data["head"]["score"] == 100
    assert data["delta"] > 0
    assert data["regressed"] is False
    assert data["new_findings"] == []
    assert {f["rule_id"] for f in data["fixed_findings"]} >= {"TW101", "TW201"}
    assert {
        "kind": "tool",
        "name": "run",
        "before": data["changes"][0]["before"],
        "after": None,
    } in data["changes"]


def test_check_base_github_output(repo: Path) -> None:
    commit(repo, {"server.py": HEADER + GOOD_TOOL + BAD_TOOL}, "add run")
    result = runner.invoke(app, ["check", "server.py", "--base", "HEAD~1", "-f", "github"])
    lines = result.output.strip().splitlines()
    assert lines[-1].startswith("::notice title=toolwise score::Score 100 -> ")
    assert any(line.startswith("::error file=server.py,line=") for line in lines)
    assert all("TW1" not in line or "server.py" in line for line in lines[:-1])


def test_unchanged_target_has_no_changes(repo: Path) -> None:
    result = runner.invoke(app, ["check", "server.py:mcp", "--base", "HEAD"])
    assert result.exit_code == EXIT_OK
    assert result.output.startswith("Score 100 -> 100 (0)")
    assert "New findings: 0" in result.output


def test_base_follows_imports_inside_the_project(repo: Path) -> None:
    tools = "from typing import Annotated\nfrom pydantic import Field\n\n\ndef register(mcp):" + (
        GOOD_TOOL.replace("\n", "\n    ").replace("@mcp", "@mcp")
    )
    main = "from mcp.server.fastmcp import FastMCP\nfrom pkg.tools import register\n\n"
    main += 'mcp = FastMCP("x")\nregister(mcp)\n'
    commit(repo, {"pkg/__init__.py": "", "pkg/tools.py": tools, "pkg/main.py": main}, "pkg")
    commit(
        repo,
        {
            "pkg/tools.py": tools.replace(
                "Annotated[str, Field(description=\"Order id, e.g. 'o_123'.\")]", "str"
            )
        },
        "worse",
    )
    result = runner.invoke(app, ["check", "pkg/main.py", "--base", "HEAD~1", "-f", "json"])
    data = json.loads(result.output)
    assert data["base"]["score"] == 100
    assert data["head"]["score"] < 100
    assert data["new_findings"]


def test_base_from_a_subfolder(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    commit(repo, {"sub/server.py": HEADER + GOOD_TOOL}, "sub")
    commit(repo, {"sub/server.py": HEADER + GOOD_TOOL + BAD_TOOL}, "sub bad")
    monkeypatch.chdir(repo / "sub")
    result = runner.invoke(app, ["check", "server.py", "--base", "HEAD~1", "-f", "json"])
    data = json.loads(result.output)
    assert data["new_findings"][0]["location"]["file"] == "server.py"


def test_target_missing_at_base_is_new(repo: Path) -> None:
    commit(repo, {"other.py": HEADER + GOOD_TOOL}, "new server")
    result = runner.invoke(app, ["check", "other.py", "--base", "HEAD~1", "--fail-on-regression"])
    assert result.exit_code == EXIT_OK, result.output
    assert "Score 100/100 (new; not present at the base)" in result.output
    assert "does not exist at HEAD~1" in result.output


def test_target_that_did_not_load_at_base(repo: Path) -> None:
    commit(repo, {"server.py": "def broken(:\n"}, "broken")
    commit(repo, {"server.py": HEADER + GOOD_TOOL}, "fixed")
    result = runner.invoke(app, ["check", "server.py", "--base", "HEAD~1"])
    assert result.exit_code == EXIT_OK
    assert "Could not load the target at HEAD~1" in result.output
    assert "<HEAD~1>" in result.output or "server.py" in result.output


def test_typescript_target_at_base(repo: Path) -> None:
    pytest.importorskip("tree_sitter_typescript")
    ts = (
        'import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";\n'
        'const server = new McpServer({ name: "x", version: "1" });\n'
        'server.registerTool("run", { description: "DESC" }, async () => ({ content: [] }));\n'
    )
    good = (
        "Run a saved report by name. Use this when the user asks for a report. "
        "Returns the report text, or an error if it does not exist."
    )
    commit(repo, {"index.ts": ts.replace("DESC", good)}, "ts")
    commit(repo, {"index.ts": ts.replace("DESC", "Run")}, "ts worse")
    result = runner.invoke(app, ["check", "index.ts", "--base", "HEAD~1", "-f", "json"])
    data = json.loads(result.output)
    assert data["delta"] < 0
    assert data["regressed"] is True  # the score dropped, though no new error


def test_min_score_still_applies_with_base(repo: Path) -> None:
    commit(repo, {"server.py": HEADER + GOOD_TOOL + BAD_TOOL}, "bad")
    result = runner.invoke(app, ["check", "server.py", "--base", "HEAD", "--min-score", "99"])
    assert result.exit_code == EXIT_FINDINGS
    ok = runner.invoke(app, ["check", "server.py", "--base", "HEAD"])
    assert ok.exit_code == EXIT_OK  # the same findings at the base do not fail the run


def test_base_can_be_a_saved_report(repo: Path, tmp_path: Path) -> None:
    saved = tmp_path / "base.json"
    saved.write_text(runner.invoke(app, ["check", "server.py", "-f", "json"]).output)
    commit(repo, {"server.py": HEADER + GOOD_TOOL + BAD_TOOL}, "bad")
    result = runner.invoke(app, ["check", "server.py", "--base", str(saved), "-f", "json"])
    assert json.loads(result.output)["base"]["score"] == 100
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    assert runner.invoke(app, ["check", "server.py", "--base", str(bad)]).exit_code == EXIT_USAGE


@pytest.mark.parametrize(
    "args",
    [
        ["--base", "NOT_A_REF"],
        ["--base", "--output"],
        ["--base", "HEAD", "-f", "sarif"],
        ["--base", "HEAD", "--fix"],
        ["--base", "HEAD", "--stdio", "python x.py"],
        ["--fail-on-regression"],
    ],
)
def test_base_usage_errors(repo: Path, args: list[str]) -> None:
    result = runner.invoke(app, ["check", "server.py", *args])
    assert result.exit_code == EXIT_USAGE, result.output


def test_base_needs_a_git_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "server.py").write_text(HEADER + GOOD_TOOL)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    result = runner.invoke(app, ["check", "server.py", "--base", "HEAD"])
    assert result.exit_code == EXIT_USAGE
    assert "inside a git repository" in result.output


def test_export_ref_writes_only_source_files(repo: Path, tmp_path: Path) -> None:
    files = {
        "a.py": "x = 1\n",
        "README.md": "no",
        "node_modules/m/index.js": "no",
        "web/index.ts": "let a = 1;\n",
        "web/package.json": "{}",
    }
    commit(repo, files, "files")
    if os.name != "nt":
        (repo / "link.py").symlink_to(repo / "a.py")
        commit(repo, {}, "link")
    out = tmp_path / "out"
    out.mkdir()
    count = export_ref("HEAD", repo, out)
    written = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
    assert written == ["a.py", "pyproject.toml", "server.py", "web/index.ts", "web/package.json"]
    assert count == len(written)
    assert (out / "a.py").read_text() == "x = 1\n"


def test_diff_command(tmp_path: Path, fixtures: Path) -> None:
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    old.write_text(
        runner.invoke(app, ["check", str(fixtures / "good_server.py"), "-f", "json"]).output
    )
    new.write_text(
        runner.invoke(app, ["check", str(fixtures / "bad_server.py"), "-f", "json"]).output
    )
    result = runner.invoke(app, ["diff", str(old), str(new)])
    assert result.exit_code == EXIT_OK
    assert "Score 100 -> " in result.output
    assert "removed, was 100" in result.output
    gated = runner.invoke(app, ["diff", str(old), str(new), "--fail-on-regression"])
    assert gated.exit_code == EXIT_FINDINGS
    back = runner.invoke(app, ["diff", str(new), str(old), "--fail-on-regression", "-f", "json"])
    assert back.exit_code == EXIT_OK
    assert json.loads(back.output)["new_findings"] == []
    github = runner.invoke(app, ["diff", str(old), str(new), "-f", "github"])
    assert "::notice title=toolwise score::" in github.output


def test_diff_errors(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    other = tmp_path / "other.json"
    other.write_text('{"score": {"total": "x"}}')
    for args in (
        [str(bad), str(bad)],
        [str(other), str(other)],
        [str(tmp_path / "missing.json"), str(bad)],
        [str(bad), str(bad), "-f", "sarif"],
    ):
        assert runner.invoke(app, ["diff", *args]).exit_code == EXIT_USAGE


def _finding(rule: str, severity: str = "warning", tool: str = "t") -> dict[str, object]:
    return {
        "rule_id": rule,
        "rule_name": "name",
        "severity": severity,
        "message": f"{rule} on {tool}",
        "tool": tool,
        "location": {"file": None, "line": None, "column": None, "json_pointer": "/tools/0"},
    }


def test_duplicate_findings_are_counted() -> None:
    base = Snapshot("s", 90, {"t": 90}, [_finding("TW102")])
    head = Snapshot("s", 80, {"t": 80}, [_finding("TW102"), _finding("TW102")])
    result = compare(base, head)
    assert len(result.new) == 1
    assert result.fixed == []
    assert result.regressed
    assert "Regression: the score dropped." in render_text(result)


def test_new_error_without_score_drop_is_a_regression() -> None:
    base = Snapshot("s", 50, {"t": 50}, [_finding("TW101", "error"), _finding("TW102")])
    head = Snapshot("s", 50, {"t": 50}, [_finding("TW201", "error"), _finding("TW102")])
    result = compare(base, head)
    assert result.regressed
    assert "Regression: 1 new error." in render_text(result)
    github = render_github_comparison(result)
    assert github.splitlines()[0] == "::error title=TW201 name::TW201 on t"
    assert "/tools/0" in render_text(result)


def test_resources_and_prompts_changes() -> None:
    base = Snapshot("s", 100, {}, [], per_resource={"r://a": 100}, per_prompt={"p": 90})
    head = Snapshot("s", 100, {}, [], per_resource={"r://a": 80}, per_prompt={"p": 90})
    result = compare(base, head)
    assert [(c.kind, c.name, c.delta) for c in result.changes] == [("resource", "r://a", -20)]


def test_read_report_errors(tmp_path: Path) -> None:
    with pytest.raises(CompareError):
        read_report(tmp_path / "nope.json")
    listed = tmp_path / "list.json"
    listed.write_text("[]")
    with pytest.raises(CompareError, match="not a toolwise JSON report"):
        read_report(listed)


def test_bad_ref_is_a_usage_error(repo: Path) -> None:
    for ref, message in (
        ("nosuch", "Unknown git ref or not a commit: nosuch"),
        ("HEAD:server.py", "Unknown git ref or not a commit"),
        ("--output=x", "Not a git ref"),
        ("-x", "Not a git ref"),
    ):
        result = runner.invoke(app, ["check", "server.py", f"--base={ref}"])
        assert result.exit_code == EXIT_USAGE, result.output
        assert message in result.output
    assert not (repo / "x").exists()


@pytest.mark.skipif(os.name == "nt", reason="the commit itself needs a POSIX file system")
def test_export_ref_keeps_files_inside_dest(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    real_joinpath = Path.joinpath

    def windows_like(self: Path, *parts: str) -> Path:  # "..\\x.py" as Windows reads it
        return real_joinpath(self, *(p for part in parts for p in part.split("\\")))

    commit(repo, {"a\\..\\..\\escaped.py": "x = 1\n"}, "backslash name")
    monkeypatch.setattr(Path, "joinpath", windows_like)
    export_ref("HEAD", repo, out)
    monkeypatch.undo()
    assert not (tmp_path / "escaped.py").exists()
    assert (out / "server.py").is_file()


def test_export_ref_skips_names_the_file_system_refuses(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    real = Path.write_bytes

    def refuse(self: Path, data: bytes) -> int:
        if self.name == "pyproject.toml":
            raise OSError("reserved name")
        return real(self, data)

    monkeypatch.setattr(Path, "write_bytes", refuse)
    assert export_ref("HEAD", repo, out) == 1
    assert (out / "server.py").is_file()


def test_export_ref_with_a_missing_blob(repo: Path, tmp_path: Path) -> None:
    sha = git(repo, "rev-parse", "HEAD:server.py")
    obj = repo / ".git" / "objects" / sha[:2] / sha[2:]
    obj.chmod(0o644)
    obj.unlink()
    with pytest.raises(CompareError, match="not in the git object store"):
        export_ref("HEAD", repo, tmp_path)


def test_reports_with_wrong_types_are_refused_or_cleaned(tmp_path: Path) -> None:
    path = tmp_path / "r.json"
    for report in (
        {"score": {"total": True}, "findings": []},
        {"score": {"total": 5, "per_tool": {"a": "x"}}, "findings": []},
        {"score": {"total": 5, "per_prompt": [1]}, "findings": []},
    ):
        path.write_text(json.dumps(report))
        with pytest.raises(CompareError, match="not a toolwise JSON report"):
            read_report(path)
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(CompareError, match="not valid JSON"):
        read_report(path)

    base = Snapshot("s", 5, {}, [])
    odd = [
        {"rule_id": "TW1", "message": "a", "severity": "error", "location": "server.py"},
        {"rule_id": "TW2", "message": "b", "location": {"file": "s.py", "line": "1::error ::x"}},
    ]
    path.write_text(json.dumps({"score": {"total": 5}, "findings": odd}))
    result = compare(base, read_report(path))
    assert "<server>" in render_text(result)
    github = render_github_comparison(result)
    assert "::error title=TW1::a" in github
    assert "::notice file=s.py,title=TW2::b" in github
