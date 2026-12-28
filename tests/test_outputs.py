from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from toolwise.api import check
from toolwise.cli import EXIT_FINDINGS, EXIT_OK, EXIT_USAGE, app

runner = CliRunner()


def test_sarif_shape(fixtures: Path) -> None:
    result = runner.invoke(app, ["check", str(fixtures / "bad_server.py"), "--format", "sarif"])
    sarif = json.loads(result.output)
    assert sarif["version"] == "2.1.0"
    run = sarif["runs"][0]
    rule_ids = [r["id"] for r in run["tool"]["driver"]["rules"] if r["id"].startswith("TW")]
    assert "TW201" in rule_ids and len(rule_ids) == 22
    first = run["results"][0]
    assert first["level"] in {"error", "warning", "note"}
    region = first["locations"][0]["physicalLocation"]["region"]
    assert region["startLine"] >= 1
    assert run["tool"]["driver"]["rules"][first["ruleIndex"]]["id"] == first["ruleId"]


def test_sarif_live_findings_use_logical_locations(fixtures: Path) -> None:
    result = runner.invoke(
        app, ["check", "--from-json", str(fixtures / "tools_list.json"), "--format", "sarif"]
    )
    res = json.loads(result.output)["runs"][0]["results"][0]
    assert res["locations"][0]["logicalLocations"][0]["fullyQualifiedName"].startswith("/tools/")


def test_github_annotations(fixtures: Path) -> None:
    result = runner.invoke(app, ["check", str(fixtures / "bad_server.py"), "--format", "github"])
    lines = result.output.strip().splitlines()
    assert lines[0].startswith("::error file=") or lines[0].startswith("::warning file=")
    assert "line=" in lines[0] and "title=TW" in lines[0]
    assert lines[-1].startswith("::notice title=toolwise score::Score ")


def test_baseline_hides_known_findings(fixtures: Path, tmp_path: Path) -> None:
    bad = str(fixtures / "bad_server.py")
    base = tmp_path / "baseline.json"
    wrote = runner.invoke(app, ["check", bad, "--write-baseline", str(base)])
    assert wrote.exit_code == EXIT_OK and base.exists()
    again = runner.invoke(app, ["check", bad, "--baseline", str(base)])
    assert again.exit_code == EXIT_OK, again.output
    assert "TW101" not in again.output


def test_bad_baseline(tmp_path: Path, fixtures: Path) -> None:
    base = tmp_path / "b.json"
    base.write_text('{"version": 99}', encoding="utf-8")
    result = runner.invoke(app, ["check", str(fixtures / "bad_server.py"), "--baseline", str(base)])
    assert result.exit_code == EXIT_USAGE


def test_badge_and_score(fixtures: Path, tmp_path: Path) -> None:
    out = tmp_path / "badge.svg"
    result = runner.invoke(app, ["badge", str(fixtures / "good_server.py"), "-o", str(out)])
    assert result.exit_code == 0
    assert "100/100" in out.read_text(encoding="utf-8") and out.read_text(
        encoding="utf-8"
    ).startswith("<svg")
    scored = runner.invoke(app, ["score", str(fixtures / "good_server.py")])
    assert scored.output.startswith("100/100 (purpose 100")


def test_python_api(fixtures: Path) -> None:
    good = check(str(fixtures / "good_server.py"))
    assert good.score.total == 100
    bad = check(from_json=fixtures / "tools_list.json")
    assert bad.findings


def test_json_has_dimensions(fixtures: Path) -> None:
    result = runner.invoke(app, ["check", str(fixtures / "bad_server.py"), "--format", "json"])
    assert result.exit_code == EXIT_FINDINGS
    dims = json.loads(result.output)["score"]["dimensions"]
    assert set(dims) == {
        "purpose",
        "parameters",
        "usage",
        "output",
        "behavior",
        "conciseness",
        "safety",
    }


def test_init_writes_config(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    result = runner.invoke(app, ["init", "server.py:mcp"])
    assert result.exit_code == 0
    text = (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    assert "[project]" in text and 'target = "server.py:mcp"' in text
    assert (tmp_path / ".pre-commit-config.yaml").exists()
    again = runner.invoke(app, ["init", "server.py:mcp"])
    assert "left it alone" in again.output
