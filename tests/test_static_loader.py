from __future__ import annotations

from pathlib import Path

import pytest

from toolwise.loaders.static import LoadError, load_static, resolve_target, split_target


def test_reads_tools_without_running_code(fixtures: Path) -> None:
    # bad_server.py imports `mcp`, which is not installed in the test env:
    # this only works because the loader never imports the file.
    server = load_static(str(fixtures / "bad_server.py"))
    names = [t.name for t in server.tools]
    assert names == ["run", "delete_order", "search_orders", "search_orders"]


def test_description_from_kwarg_then_docstring(fixtures: Path) -> None:
    tools = {t.location.line: t for t in load_static(str(fixtures / "bad_server.py")).tools}
    by_name = [t for t in tools.values()]
    assert by_name[0].description is None
    assert by_name[1].description is not None and by_name[1].description.startswith("Delete one")
    assert by_name[2].description == "Search"


def test_params_descriptions_and_required(fixtures: Path) -> None:
    server = load_static(str(fixtures / "bad_server.py"))
    search = server.tools[2]
    status, limit = search.params
    assert status.description == "Order status: open, shipped or cancelled."
    assert status.required is True
    assert limit.description is None and limit.required is False


def test_docstring_args_are_kept_apart_from_schema(fixtures: Path) -> None:
    delete = load_static(str(fixtures / "bad_server.py")).tools[1]
    (order_id,) = delete.params
    assert order_id.description is None
    assert order_id.doc_description == 'The order\'s id, for example "ord_123".'


def test_context_param_skipped_and_annotations_read(fixtures: Path) -> None:
    refund = load_static(str(fixtures / "good_server.py")).tools[0]
    assert [p.name for p in refund.params] == ["payment_id", "amount_cents"]
    assert refund.annotations == {"destructiveHint": True, "readOnlyHint": False}


def test_bare_decorator_and_annotated_assignment(fixtures: Path) -> None:
    server = load_static(str(fixtures / "good_server.py"))
    assert [t.name for t in server.tools] == ["refund_payment", "list_invoices"]


def test_inline_suppression(fixtures: Path) -> None:
    last = load_static(str(fixtures / "bad_server.py")).tools[3]
    assert last.suppressed == frozenset({"TW201"})


def test_attr_must_be_a_server(fixtures: Path) -> None:
    with pytest.raises(LoadError, match="No FastMCP server named 'nope'"):
        load_static(f"{fixtures / 'bad_server.py'}:nope")


def test_module_path_resolution(tmp_path: Path) -> None:
    pkg = tmp_path / "src" / "myserver"
    pkg.mkdir(parents=True)
    (pkg / "main.py").write_text(
        "from fastmcp import FastMCP\napp = FastMCP('x')\n", encoding="utf-8"
    )
    path, attr = resolve_target("myserver.main:app", cwd=tmp_path)
    assert path == pkg / "main.py" and attr == "app"


def test_missing_module(tmp_path: Path) -> None:
    with pytest.raises(LoadError, match="Could not find module"):
        resolve_target("does.not.exist", cwd=tmp_path)


def test_syntax_error(tmp_path: Path) -> None:
    bad = tmp_path / "broken.py"
    bad.write_text("def (:\n", encoding="utf-8")
    with pytest.raises(LoadError, match="Could not parse"):
        load_static(str(bad))


def test_loader_edge_cases(tmp_path: Path) -> None:
    path = tmp_path / "s.py"
    path.write_text(
        "from fastmcp import FastMCP as F\nmcp = F('x')\n\n"
        "@mcp.tool('custom_name')  # toolwise: disable=TW401\n"
        "async def delete_order(order_id: str) -> str:\n"
        '    """Delete an order.\n\n    toolwise: disable=TW103, TW104\n    """\n'
        "    return ''\n\n\n"
        "class S:\n    def __init__(self) -> None:\n        self.mcp = F('y')\n\n"
        "        @self.mcp.tool()\n"
        "        def list_things() -> list[str]:\n            return []\n",
        encoding="utf-8",
    )
    server = load_static(f"{path}:mcp")
    first, second = server.tools
    assert first.name == "custom_name" and first.function_name == "delete_order"
    assert first.suppressed == frozenset({"TW401", "TW103", "TW104"})
    assert second.name == "list_things"


def test_no_tools_is_a_load_error(tmp_path: Path) -> None:
    path = tmp_path / "s.py"
    path.write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(LoadError, match="No tools found"):
        load_static(str(path))


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("server.py", ("server.py", None)),
        ("server.py:mcp", ("server.py", "mcp")),
        ("pkg.server:app", ("pkg.server", "app")),
        ("C:\\work\\server.py", ("C:\\work\\server.py", None)),
        ("D:\\a\\b\\server.py:mcp", ("D:\\a\\b\\server.py", "mcp")),
        ("C:", ("C:", None)),
    ],
)
def test_split_target_handles_windows_drives(target: str, expected: tuple[str, str | None]) -> None:
    assert split_target(target) == expected
