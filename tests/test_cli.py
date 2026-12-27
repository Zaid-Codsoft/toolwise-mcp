from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from toolwise.cli import EXIT_FINDINGS, EXIT_LOAD, EXIT_OK, EXIT_USAGE, app

runner = CliRunner()


def test_check_bad_server_fails(fixtures: Path) -> None:
    result = runner.invoke(app, ["check", str(fixtures / "bad_server.py")])
    assert result.exit_code == EXIT_FINDINGS
    assert "TW101 error" in result.output
    assert "Score" in result.output


def test_check_good_server_passes(fixtures: Path) -> None:
    result = runner.invoke(app, ["check", str(fixtures / "good_server.py")])
    assert result.exit_code == EXIT_OK, result.output
    assert "Score 100/100 for 2 tools" in result.output


def test_json_output(fixtures: Path) -> None:
    result = runner.invoke(app, ["check", str(fixtures / "bad_server.py"), "--format", "json"])
    data = json.loads(result.output)
    assert data["schema_version"] == 1
    assert data["summary"]["error"] >= 1
    assert {"rule_id", "severity", "message", "location", "fix"} <= set(data["findings"][0])


def test_min_score_and_fail_on(fixtures: Path) -> None:
    bad = str(fixtures / "bad_server.py")
    only_warnings = runner.invoke(app, ["check", bad, "--select", "TW302", "--fail-on", "error"])
    assert only_warnings.exit_code == EXIT_OK
    low = runner.invoke(app, ["check", bad, "--select", "TW302", "--min-score", "100"])
    assert low.exit_code == EXIT_FINDINGS


def test_missing_target_is_a_load_error(tmp_path: Path) -> None:
    result = runner.invoke(app, ["check", str(tmp_path / "nope.py")])
    assert result.exit_code == EXIT_LOAD


def test_no_target_is_a_usage_error(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["check"])
    assert result.exit_code == EXIT_USAGE


def test_target_from_pyproject(tmp_path: Path, monkeypatch, fixtures: Path) -> None:  # type: ignore[no-untyped-def]
    (tmp_path / "pyproject.toml").write_text(
        f'[tool.toolwise]\ntarget = "{(fixtures / "good_server.py").as_posix()}"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["check"])
    assert result.exit_code == EXIT_OK, result.output


def test_invalid_config(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    (tmp_path / "toolwise.toml").write_text('min-score = "high"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["check", "x.py"])
    assert result.exit_code == EXIT_USAGE


def test_rules_and_explain() -> None:
    listed = runner.invoke(app, ["rules"])
    assert listed.exit_code == 0 and "TW201" in listed.output
    explained = runner.invoke(app, ["explain", "tw201"])
    assert explained.exit_code == 0 and "missing-param-description" in explained.output
    unknown = runner.invoke(app, ["explain", "TW000"])
    assert unknown.exit_code == EXIT_USAGE
