"""--fix-unsafe, config presets, TW305 limits and description constants from other files."""

from __future__ import annotations

import ast
import textwrap
from pathlib import Path

import pytest
from typer.testing import CliRunner

from toolwise.cli import EXIT_FINDINGS, EXIT_OK, app
from toolwise.config import Config
from toolwise.engine import check_server
from toolwise.fix import plan_fixes
from toolwise.loaders import load_static
from toolwise.model import ServerModel, Severity, ToolDef
from toolwise.rules.schema import enum_values_from_prose

runner = CliRunner()

ENUM_SERVER = '''
from typing import Annotated, Optional

from mcp.server.fastmcp import FastMCP
from pydantic import Field

mcp = FastMCP("orders")


@mcp.tool(annotations={"readOnlyHint": True})
def list_orders(
    status: Annotated[str, Field(description="One of open, shipped or cancelled.")],
    unit: Annotated[Optional[str], Field(description="Unit: 'c', 'f' or 'k'.")] = None,
    sort: Annotated[str | None, Field(description="Either 'asc' or 'desc'.")] = "desc",
    mode: Annotated[str, Field(description="One of fast, slow.")] = "bogus",
    size: Annotated[int, Field(description="One of 1, 2 or 3.")] = 1,
    region: Annotated[str, Field(description="One of the regions in the docs.")] = "eu",
) -> str:
    """List orders. Use when asked. Returns order ids."""
    return ""
'''


def _server(tmp_path: Path, body: str = ENUM_SERVER) -> Path:
    path = tmp_path / "server.py"
    path.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
    return path


def test_enum_fix_is_unsafe_only_when_values_are_readable(tmp_path: Path) -> None:
    result = check_server(load_static(str(_server(tmp_path))))
    fixes = {
        f.location.line: f.fix for f in result.findings if f.rule_id == "TW204"
    }  # by line: status 11, unit 12, sort 13, mode 14, size 15, region 16
    assert fixes == {11: "unsafe", 12: "unsafe", 13: "unsafe", 14: "unsafe", 15: "none", 16: "none"}


def test_plain_fix_never_changes_types(tmp_path: Path) -> None:
    path = _server(tmp_path)
    original = path.read_text(encoding="utf-8")
    result = runner.invoke(app, ["check", str(path), "--fix"])
    assert path.read_text(encoding="utf-8") == original
    assert "need --fix-unsafe" in result.output


def test_fix_unsafe_writes_literals_and_imports(tmp_path: Path) -> None:
    path = _server(tmp_path)
    result = runner.invoke(app, ["check", str(path), "--fix-unsafe"])
    text = path.read_text(encoding="utf-8")
    ast.parse(text)
    assert 'Literal["open", "shipped", "cancelled"]' in text
    assert 'Optional[Literal["c", "f", "k"]]' in text
    assert 'Literal["asc", "desc"] | None' in text
    assert "from typing import Literal" in text or "Literal, Annotated" in text
    assert "mode: Annotated[str," in text  # default "bogus" is not a listed value
    assert "skipped TW204 (list_orders): default value is not one of the listed values" in (
        result.output
    )
    assert "+    status: Annotated[Literal" in result.output  # the diff is shown
    after = check_server(load_static(str(path)))
    assert sorted(f.location.line for f in after.findings if f.rule_id == "TW204") == [14, 15, 16]


def test_diff_with_fix_unsafe_writes_nothing(tmp_path: Path) -> None:
    path = _server(tmp_path)
    original = path.read_text(encoding="utf-8")
    result = runner.invoke(app, ["check", str(path), "--diff", "--fix-unsafe"])
    assert path.read_text(encoding="utf-8") == original
    assert "Literal[" in result.output


def test_literal_import_not_duplicated(tmp_path: Path) -> None:
    body = ENUM_SERVER.replace(
        "from typing import Annotated, Optional", "from typing import Annotated, Literal, Optional"
    )
    path = _server(tmp_path, body)
    result = check_server(load_static(str(path)))
    fixed = plan_fixes(result, unsafe=True)[0].fixed
    assert fixed.count("Literal,") == 1 and "from typing import Literal\n" not in fixed
    assert plan_fixes(result) == []  # nothing safe to do


def test_plain_str_and_unhandled_types(tmp_path: Path) -> None:
    body = '''
    from typing import Union
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("x")


    @mcp.tool(annotations={"readOnlyHint": True})
    def pick(color: str, shade: Union[str, int] = "dark") -> str:
        """Pick a colour. Use when asked. Returns it.

        Args:
            color: One of red, green.
            shade: One of dark, light.
        """
        return color
    '''
    path = _server(tmp_path, body)
    result = check_server(load_static(str(path)))
    fixes = plan_fixes(result, unsafe=True)
    # TW201 moves the docstring text into Field(...), TW204 changes only the plain str
    assert 'color: Annotated[Literal["red", "green"], Field(' in fixes[0].fixed
    assert "shade: Annotated[Union[str, int], Field(" in fixes[0].fixed


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("One of open, shipped or cancelled.", ["open", "shipped", "cancelled"]),
        ("Type: 'pdf', 'docx', or 'ppt'", ["pdf", "docx", "ppt"]),
        ("Valid values ACTIVE / BLACKHOLE", ["ACTIVE", "BLACKHOLE"]),
        ("Must be one of `json`, `text`", None),  # mentions JSON: could be nested values
        ("Language (e.g., 'en', 'es', 'fr')", None),
        ("Attribute names (`provider`, `model`, ...)", None),
        ("Supported values: 'creative commons', 'mit', 'apache'", None),
        ("Statuses inside the JSON filter: 'A', 'B'", None),
        ("Either ascending or descending by date", None),
        ("One of the regions listed in the docs.", None),
    ],
)
def test_enum_values_from_prose(text: str, expected: list[str] | None) -> None:
    assert enum_values_from_prose(text) == expected


# -- presets ---------------------------------------------------------------------------


def test_presets() -> None:
    default = Config()
    assert default.preset == "recommended" and default.fail_on == Severity.ERROR
    strict = Config.model_validate({"preset": "strict"})
    assert strict.fail_on == Severity.WARNING and strict.min_score == 85
    assert strict.severity["TW103"] == Severity.WARNING
    refined = Config.model_validate(
        {"preset": "strict", "min-score": 70, "severity": {"TW402": "info"}}
    )
    assert refined.min_score == 70 and refined.severity["TW402"] == Severity.INFO
    minimal = Config.model_validate({"preset": "minimal"})
    assert minimal.is_enabled("TW101") and minimal.is_enabled("TW401")
    assert minimal.is_enabled("TW403") and not minimal.is_enabled("TW103")
    assert not minimal.is_enabled("TW305")
    picked = Config.model_validate({"preset": "minimal", "select": ["TW103"]})
    assert picked.is_enabled("TW103")


def test_preset_from_config_file(tmp_path: Path, monkeypatch, fixtures: Path) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.chdir(tmp_path)
    good = str(fixtures / "good_server.py")
    bad = str(fixtures / "bad_server.py")
    (tmp_path / "toolwise.toml").write_text('preset = "minimal"\n', encoding="utf-8")
    minimal = runner.invoke(app, ["check", bad, "--format", "json"])
    assert '"TW103"' not in minimal.output and '"TW401"' in minimal.output
    (tmp_path / "toolwise.toml").write_text('preset = "strict"\n', encoding="utf-8")
    assert runner.invoke(app, ["check", good]).exit_code == EXIT_OK
    only_warning = runner.invoke(app, ["check", bad, "--select", "TW302"])
    assert only_warning.exit_code == EXIT_FINDINGS  # strict fails on warnings
    (tmp_path / "toolwise.toml").write_text('preset = "loose"\n', encoding="utf-8")
    assert runner.invoke(app, ["check", good]).exit_code == 2


# -- TW305 limits -----------------------------------------------------------------------


def test_overlap_rule_caps_the_tool_count() -> None:
    text = "Look up the current shipping status of one customer order by its order id."
    tools = [ToolDef(name=f"tool_{i:03d}", description=f"{text} Variant {i}.") for i in range(299)]
    tools += [ToolDef(name="last_a", description=text), ToolDef(name="last_b", description=text)]
    result = check_server(ServerModel(source="m", tools=tools), Config(select=["TW305"]))
    assert not any("last_b" in f.message for f in result.findings)  # tool 301 is not compared
    assert any(f.tool == "last_a" for f in result.findings)


def test_overlap_reports_each_pair_once() -> None:
    tools = [ToolDef(name="get_user"), ToolDef(name="fetch_user"), ToolDef(name="read_user")]
    result = check_server(ServerModel(source="m", tools=tools), Config(select=["TW305"]))
    pairs = sorted(f.message.split("'")[1] + "/" + f.message.split("'")[3] for f in result.findings)
    assert pairs == ["fetch_user/read_user", "get_user/fetch_user", "get_user/read_user"]


# -- descriptions built from constants in other files (found on billing-cost-management) --


def test_description_with_imported_constant(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "constants.py").write_text(
        "LIMIT = 30\nLIMIT_TEXT = f'up to {LIMIT} seconds'\n", encoding="utf-8"
    )
    (pkg / "server.py").write_text(
        textwrap.dedent(
            '''
            from mcp.server.fastmcp import FastMCP

            from .constants import LIMIT_TEXT
            from .helpers import other

            mcp = FastMCP("x")


            @mcp.tool(description="Get credits. Pagination waits " + LIMIT_TEXT + ".")
            def credits() -> str:
                """FastMCP wrapper, not what clients see."""
                return ""


            @mcp.tool(description="Get invoices. " + other())
            def invoices() -> str:
                """Wrapper."""
                return ""
            '''
        ),
        encoding="utf-8",
    )
    server = load_static(str(pkg / "server.py"), cwd=tmp_path)
    by_name = {t.name: t.description for t in server.tools}
    assert by_name["credits"] == "Get credits. Pagination waits up to ... seconds."
    assert by_name["invoices"] == "Get invoices. ..."


DEFAULTS_SERVER = '''
from typing import TYPE_CHECKING, Annotated

from mcp.server.fastmcp import FastMCP
from pydantic import Field

if TYPE_CHECKING:
    from typing import Literal

mcp = FastMCP("orders")
DEFAULT_SORT = "newest"


@mcp.tool(annotations={"readOnlyHint": True})
def list_orders(
    unit: Annotated[str, Field(description="One of 'c' or 'f'.", default="k")],
    fmt: Annotated[str, Field(description="One of 'csv' or 'tsv'.", default_factory=str)],
    side: Annotated[str, Field(description="One of 'buy' or 'sell'.", default="buy")],
    status: str = Field("pending", description="One of 'open', 'shipped' or 'closed'."),
    sort: Annotated[str, Field(description="Either 'asc' or 'desc'.")] = DEFAULT_SORT,
    kind: str = Field(..., description="One of 'a' or 'b'."),
) -> str:
    """List orders. Use when asked. Returns order ids."""
    return ""
'''


def test_fix_unsafe_checks_field_and_constant_defaults(tmp_path: Path) -> None:
    path = _server(tmp_path, DEFAULTS_SERVER)
    result = check_server(load_static(str(path)))
    fix = plan_fixes(result, unsafe=True)[0]
    reasons = sorted(reason for _, reason in fix.skipped)
    assert reasons == [
        "default value is not a string literal, so it cannot be checked",
        "default value is not a string literal, so it cannot be checked",
        "default value is not one of the listed values",
        "default value is not one of the listed values",
    ]
    assert 'status: str = Field("pending"' in fix.fixed  # "pending" is not listed
    assert "sort: Annotated[str," in fix.fixed  # DEFAULT_SORT cannot be checked
    assert 'unit: Annotated[str, Field(description="One of' in fix.fixed  # default "k"
    assert "fmt: Annotated[str," in fix.fixed  # default_factory
    assert 'kind: Literal["a", "b"] = Field(...' in fix.fixed  # `...` means required
    assert 'side: Annotated[Literal["buy", "sell"]' in fix.fixed


def test_fix_unsafe_imports_literal_imported_only_for_type_checking(tmp_path: Path) -> None:
    path = _server(tmp_path, DEFAULTS_SERVER)
    fixed = plan_fixes(check_server(load_static(str(path))), unsafe=True)[0].fixed
    # the TYPE_CHECKING import does not exist at runtime, so a real one is added
    assert fixed.splitlines()[0].startswith("from typing import Literal")


def test_fix_unsafe_uses_an_existing_literal_alias(tmp_path: Path) -> None:
    body = ENUM_SERVER.replace(
        "from typing import Annotated, Optional",
        "from typing import Annotated, Optional\nfrom typing import Literal as L",
    )
    path = _server(tmp_path, body)
    fixed = plan_fixes(check_server(load_static(str(path))), unsafe=True)[0].fixed
    assert 'Annotated[L["open", "shipped", "cancelled"]' in fixed
    assert "from typing import Literal\n" not in fixed and "Literal," not in fixed
    ast.parse(fixed)


def test_overlap_keeps_word_order() -> None:
    def tool(name: str) -> ToolDef:
        return ToolDef(name=name, description=f"Copy files ({name}).")

    server = ServerModel(
        source="x",
        tools=[
            tool("copy_local_to_remote"),
            tool("copy_remote_to_local"),
            tool("get_user"),
            tool("fetchUser"),
        ],
    )
    found = [f.message for f in check_server(server).findings if f.rule_id == "TW305"]
    assert len(found) == 1 and "'get_user' and 'fetchUser'" in found[0]


def test_error_behavior_skips_arithmetic() -> None:
    server = ServerModel(
        source="x",
        tools=[
            ToolDef(name="add", description="Add two numbers and return the result."),
            ToolDef(name="add_member", description="Add a member to the team."),
        ],
    )
    found = [f.tool for f in check_server(server).findings if f.rule_id == "TW106"]
    assert found == ["add_member"]
