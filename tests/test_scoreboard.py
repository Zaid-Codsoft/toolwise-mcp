"""scripts/scoreboard.py, run against a local git repository."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "scoreboard.py"

SERVER = """from mcp.server.fastmcp import FastMCP

mcp = FastMCP("x")


@mcp.tool()
def run(query: str) -> str:
    return query
"""


@pytest.fixture(scope="module")
def scoreboard() -> ModuleType:
    spec = importlib.util.spec_from_file_location("scoreboard", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["scoreboard"] = module
    spec.loader.exec_module(module)
    return module


def git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def upstream(tmp_path: Path) -> Path:
    repo = tmp_path / "upstream"
    (repo / "servers" / "one").mkdir(parents=True)
    (repo / "servers" / "one" / "server.py").write_text(SERVER, encoding="utf-8")
    (repo / "other").mkdir()
    (repo / "other" / "big.txt").write_text("not needed\n")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    return repo


def test_scoreboard_end_to_end(scoreboard: ModuleType, upstream: Path, tmp_path: Path) -> None:
    config = tmp_path / "scoreboard.toml"
    config.write_text(
        f"""
[[server]]
name = "one"
repo = "example/upstream"
url = "{upstream.as_uri()}"
root = "servers/one"
paths = ["server.py"]
language = "Python"

[[server]]
name = "missing"
repo = "example/upstream"
url = "{upstream.as_uri()}"
root = "servers/two"
paths = ["server.py"]
""",
        encoding="utf-8",
    )
    out, cache = tmp_path / "out", tmp_path / "cache"
    args = ["--config", str(config), "--cache", str(cache), "--out", str(out)]
    assert scoreboard.main(args) == 0
    assert scoreboard.main([*args, "--strict"]) == 1  # "missing" does not load
    checkout = cache / "example__upstream"
    assert not (checkout / "other" / "big.txt").exists()  # sparse: only the server folders

    data = json.loads((out / "scoreboard.json").read_text(encoding="utf-8"))
    one, missing = data["servers"]
    assert one["name"] == "one"
    assert one["tools"] == 1
    assert one["score"] < 50
    assert one["errors"] == 2
    assert [f["rule_id"] for f in one["top_findings"]] == ["TW101", "TW104", "TW201"]
    assert len(one["commit"]) == 7
    assert missing["score"] is None
    assert missing["problem"]

    md = (out / "scoreboard.md").read_text(encoding="utf-8")
    assert "It does not measure whether a" in md
    assert "\n1 server.\n" in md
    assert f"https://github.com/example/upstream/blob/{one['commit']}/servers/one/server.py" in md
    assert "## Not loaded" in md
    assert "- missing:" in md

    before = md
    assert scoreboard.main([*args, "--offline"]) == 0
    assert (out / "scoreboard.md").read_text(encoding="utf-8") == before  # no timestamps


def test_offline_without_cache(scoreboard: ModuleType, upstream: Path, tmp_path: Path) -> None:
    entry = scoreboard.Entry("one", "example/upstream", "servers/one", ["server.py"], "Python")
    rows = scoreboard.build([entry], tmp_path / "empty-cache", offline=True)
    assert rows[0].score is None
    assert "not in the cache" in rows[0].problem


def test_bad_config(scoreboard: ModuleType, tmp_path: Path) -> None:
    config = tmp_path / "bad.toml"
    config.write_text('[[server]]\nname = "x"\n')
    with pytest.raises(SystemExit):
        scoreboard.read_entries(config)


def test_the_real_list_is_valid(scoreboard: ModuleType) -> None:
    entries = scoreboard.read_entries(scoreboard.DEFAULT_CONFIG)
    assert 20 <= len(entries) <= 40
    assert len({e.name for e in entries}) == len(entries)
    assert {e.language for e in entries} == {"Python", "TypeScript"}
