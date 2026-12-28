from __future__ import annotations

from pathlib import Path

from toolwise.docs_gen import EXAMPLES, main, render
from toolwise.rules import Rule, all_rules

ROOT = Path(__file__).resolve().parent.parent


def builtin_rules() -> list[Rule]:
    """Built-in rules only, so an installed rule pack does not change these tests."""
    return [r for r in all_rules() if r.plugin is None]


def test_every_rule_has_examples() -> None:
    assert {r.id for r in builtin_rules()} == set(EXAMPLES)


def test_rules_doc_is_up_to_date() -> None:
    assert (ROOT / "docs" / "rules.md").read_text(encoding="utf-8") == render(builtin_rules()), (
        "docs/rules.md is stale: run `python -m toolwise.docs_gen`"
    )


def test_check_mode(tmp_path: Path) -> None:
    path = tmp_path / "rules.md"
    assert main(["--check", "--path", str(path)]) == 1
    assert main(["--path", str(path)]) == 0
    assert main(["--check", "--path", str(path)]) == 0
