from __future__ import annotations

import ast
import shutil
from pathlib import Path

from typer.testing import CliRunner

from toolwise.cli import app
from toolwise.config import Config
from toolwise.engine import check_server
from toolwise.fix import plan_fixes, write_fixes
from toolwise.loaders import load_static

runner = CliRunner()


def _check(path: Path, **cfg: object) -> object:
    return check_server(load_static(str(path)), Config.model_validate(cfg))


def _copy(fixtures: Path, tmp_path: Path, name: str = "bad_server.py") -> Path:
    target = tmp_path / name
    shutil.copy(fixtures / name, target)
    return target


def test_fix_round_trip_removes_safe_findings(fixtures: Path, tmp_path: Path) -> None:
    path = _copy(fixtures, tmp_path)
    before = _check(path)
    fixes = plan_fixes(before)  # type: ignore[arg-type]
    assert write_fixes(fixes) == 2
    after = _check(path)
    safe_after = [f for f in after.findings if f.fix == "safe"]  # type: ignore[attr-defined]
    assert safe_after == []
    assert len(after.findings) == len(before.findings) - 2  # type: ignore[attr-defined]
    ast.parse(path.read_text(encoding="utf-8"))


def test_fix_keeps_comments_and_logic(fixtures: Path, tmp_path: Path) -> None:
    path = _copy(fixtures, tmp_path)
    write_fixes(plan_fixes(_check(path)))  # type: ignore[arg-type]
    text = path.read_text(encoding="utf-8")
    assert "# toolwise: disable=TW201" in text
    assert "return order_id" in text
    assert "Field(description=\"The order's id" in text or "Field(description='The order" in text
    assert '@mcp.tool(annotations={"destructiveHint": True})' in text
    assert '@mcp.tool(description="Search")' in text  # TW402 is never auto-fixed


def test_fix_adds_missing_imports(tmp_path: Path) -> None:
    path = tmp_path / "s.py"
    path.write_text(
        "from mcp.server.fastmcp import FastMCP\n\nmcp = FastMCP('x')\n\n\n@mcp.tool\n"
        "def get_user(user_id: int) -> str:\n"
        '    """Get a user. Use when asked. Returns the name.\n\n    Args:\n'
        '        user_id: Numeric user id.\n    """\n    return ""\n',
        encoding="utf-8",
    )
    write_fixes(plan_fixes(_check(path)))  # type: ignore[arg-type]
    text = path.read_text(encoding="utf-8")
    assert "from typing import Annotated" in text
    assert "from pydantic import Field" in text
    assert 'user_id: Annotated[int, Field(description="Numeric user id.")]' in text
    assert "readOnlyHint" not in text
    assert [f.rule_id for f in _check(path).findings] == ["TW402"]  # type: ignore[attr-defined]


def test_fix_extends_existing_annotated_and_field_default(tmp_path: Path) -> None:
    path = tmp_path / "s.py"
    path.write_text(
        "from typing import Annotated\nfrom pydantic import Field\n"
        "from mcp.server.fastmcp import FastMCP\n"
        "from mcp.types import ToolAnnotations\n\nmcp = FastMCP('x')\n\n\n"
        "@mcp.tool(annotations=ToolAnnotations(title='Remove'))\n"
        "def remove_tag(tag: Annotated[str, 'meta'], n: int = Field(default=1)) -> None:\n"
        '    """Remove a tag. Use when cleaning up.\n\n    Args:\n'
        '        tag: Tag name.\n        n: How many to remove.\n    """\n',
        encoding="utf-8",
    )
    write_fixes(plan_fixes(_check(path)))  # type: ignore[arg-type]
    text = path.read_text(encoding="utf-8")
    assert "tag: Annotated[str, 'meta', Field(description=\"Tag name.\")]" in text
    assert 'n: int = Field(default=1, description="How many to remove.")' in text
    assert "ToolAnnotations(title='Remove', destructiveHint=True)" in text


def test_fix_strips_invisible_characters(tmp_path: Path) -> None:
    path = tmp_path / "s.py"
    path.write_text(
        "from fastmcp import FastMCP\nmcp = FastMCP('x')\n\n"
        "@mcp.tool(annotations={'readOnlyHint': True})\n"
        "def show_status() -> str:\n"
        '    """Show status.\u200b Use when asked. Returns text."""\n    return ""\n',
        encoding="utf-8",
    )
    write_fixes(plan_fixes(_check(path)))  # type: ignore[arg-type]
    assert "\u200b" not in path.read_text(encoding="utf-8")


def test_param_without_annotation_is_skipped(tmp_path: Path) -> None:
    path = tmp_path / "s.py"
    path.write_text(
        "from mcp.server.fastmcp import FastMCP\nmcp = FastMCP('x')\n\n"
        "@mcp.tool(annotations={'readOnlyHint': True})\n"
        "def show_item(item):\n"
        '    """Show one item. Use when asked. Returns it.\n\n'
        '    Args:\n        item: The item id.\n    """\n',
        encoding="utf-8",
    )
    fixes = plan_fixes(_check(path))  # type: ignore[arg-type]
    assert fixes and fixes[0].skipped and not fixes[0].changed


def test_cli_diff_writes_nothing(fixtures: Path, tmp_path: Path) -> None:
    path = _copy(fixtures, tmp_path)
    original = path.read_text(encoding="utf-8")
    result = runner.invoke(app, ["check", str(path), "--diff"])
    assert "+@mcp.tool(annotations=" in result.output
    assert path.read_text(encoding="utf-8") == original


def test_cli_fix_reports_remaining(fixtures: Path, tmp_path: Path) -> None:
    path = _copy(fixtures, tmp_path)
    result = runner.invoke(app, ["check", str(path), "--fix"])
    assert "Fixed 2 issues." in result.output
    assert "TW401" not in result.output
    assert "TW101" in result.output  # not safely fixable, still reported


def test_fix_only_touches_the_tool_not_a_same_named_helper(tmp_path: Path) -> None:
    path = tmp_path / "s.py"
    path.write_text(
        "from mcp.server.fastmcp import FastMCP\nmcp = FastMCP('x')\n\n\n"
        "class Helper:\n    def delete_order(self, order_id: str) -> None:\n        pass\n\n\n"
        "@mcp.tool()\ndef delete_order(order_id: str) -> str:\n"
        '    """Delete an order. Use when asked. Returns the id.\n\n    Args:\n'
        '        order_id: Order id.\n    """\n    return order_id\n',
        encoding="utf-8",
    )
    write_fixes(plan_fixes(_check(path)))  # type: ignore[arg-type]
    text = path.read_text(encoding="utf-8")
    assert "    def delete_order(self, order_id: str) -> None:" in text
    assert (
        'def delete_order(order_id: Annotated[str, Field(description="Order id.")]) -> str:' in text
    )


def test_invisible_strip_leaves_body_strings_alone(tmp_path: Path) -> None:
    path = tmp_path / "s.py"
    path.write_text(
        "from fastmcp import FastMCP\nmcp = FastMCP('x')\n\n"
        "@mcp.tool(description='Split text.\u200b Use when asked. Returns parts.')\n"
        "def split_text(text: str) -> str:\n"
        "    return text.split('\u200b')[0]\n",
        encoding="utf-8",
    )
    write_fixes(plan_fixes(_check(path)))  # type: ignore[arg-type]
    text = path.read_text(encoding="utf-8")
    assert "description='Split text. Use when asked. Returns parts.'" in text
    assert "text.split('\u200b')" in text


def test_diff_goes_to_stderr_and_is_relative(fixtures: Path, tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    path = _copy(fixtures, tmp_path)
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["check", path.name, "--diff", "--format", "json"])
    import json

    json.loads(result.stdout)  # stdout stays valid JSON
    assert "--- a/bad_server.py" in result.stderr


def test_hint_fix_is_skipped_for_call_registered_tools(tmp_path: Path) -> None:
    path = tmp_path / "s.py"
    path.write_text(
        "from fastmcp import FastMCP\nmcp = FastMCP('x')\n\n"
        "def delete_item(item_id: str) -> str:\n    return item_id\n\n"
        "mcp.tool(delete_item)\n",
        encoding="utf-8",
    )
    fixes = plan_fixes(_check(path))  # type: ignore[arg-type]
    assert not any(f.changed for f in fixes)
    assert any("registered with a call" in reason for f in fixes for _, reason in f.skipped)
