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


def test_tools_registered_with_calls(tmp_path: Path) -> None:
    path = tmp_path / "s.py"
    path.write_text(
        "from fastmcp import FastMCP\nmcp = FastMCP('x')\n\n"
        "def delete_item(item_id: str) -> str:\n    return item_id\n\n"
        "def list_items() -> list[str]:\n    return []\n\n"
        "@mcp.tool\ndef ping() -> str:\n    return 'pong'\n\n"
        "mcp.tool(delete_item, name='remove_item')\nmcp.add_tool(list_items)\nmcp.tool(ping)\n"
        "helper.tool(list_items)\n",
        encoding="utf-8",
    )
    tools = load_static(str(path)).tools
    assert [(t.name, t.registered_by) for t in tools] == [
        ("ping", "decorator"),
        ("remove_item", "call"),
        ("list_items", "call"),
    ]


def test_descriptions_from_module_constants(tmp_path: Path) -> None:
    path = tmp_path / "s.py"
    path.write_text(
        "import textwrap\nfrom fastmcp import FastMCP\nmcp = FastMCP('x')\n"
        "BASE = 'Fetch a page.'\n"
        "DESC = BASE + ' Use when the user gives a URL.'\n"
        "OTHER = textwrap.dedent('''\\n    Look up a word. Returns its meaning.\\n''').strip()\n\n"
        "@mcp.tool(description=DESC)\ndef fetch_page(url: str) -> str:\n    return url\n\n"
        "@mcp.tool(description=OTHER)\ndef define_word(word: str) -> str:\n    return word\n\n"
        "@mcp.tool(description=UNKNOWN)\ndef other_tool() -> str:\n    return ''\n",
        encoding="utf-8",
    )
    first, second, third = load_static(str(path)).tools
    assert first.description == "Fetch a page. Use when the user gives a URL."
    assert second.description == "Look up a word. Returns its meaning."
    assert third.description in (None, "")


def test_standalone_fastmcp_reads_docstring_params(tmp_path: Path) -> None:
    body = (
        "mcp = FastMCP('x')\n\n@mcp.tool\ndef get_user(user_id: int, region: str) -> str:\n"
        '    """Get a user.\n\n    Args:\n        user_id: Numeric user id.\n\n'
        '    :param region: Region code, e.g. eu.\n    """\n    return ""\n'
    )
    standalone = tmp_path / "a.py"
    standalone.write_text("from fastmcp import FastMCP\n" + body, encoding="utf-8")
    sdk = tmp_path / "b.py"
    sdk.write_text("from mcp.server.fastmcp import FastMCP\n" + body, encoding="utf-8")
    a = {p.name: p.description for p in load_static(str(standalone)).tools[0].params}
    b = {p.name: p.description for p in load_static(str(sdk)).tools[0].params}
    assert a == {"user_id": "Numeric user id.", "region": "Region code, e.g. eu."}
    assert not any(b.values())


def test_type_aliases_and_annotation_constants(tmp_path: Path) -> None:
    path = tmp_path / "s.py"
    path.write_text(
        "from typing import Annotated\nfrom pydantic import Field\n"
        "from mcp.server.mcpserver import MCPServer\nfrom mcp.types import ToolAnnotations\n"
        "RepoPath = Annotated[str, Field(description='Path to the repository.')]\n"
        "READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False)\n"
        "server = MCPServer('x')\n\n"
        "@server.tool(annotations=READ_ONLY)\ndef git_status(repo_path: RepoPath) -> str:\n"
        "    return ''\n",
        encoding="utf-8",
    )
    tool = load_static(str(path)).tools[0]
    assert tool.params[0].description == "Path to the repository."
    assert tool.annotations == {"readOnlyHint": True, "destructiveHint": False}
    assert tool.annotations_by_name


def test_fstring_descriptions_and_dynamic_annotations(tmp_path: Path) -> None:
    from toolwise.engine import check_server

    path = tmp_path / "s.py"
    path.write_text(
        "from typing import Annotated\nfrom pydantic import Field\n"
        "from mcp.server.mcpserver import MCPServer\nfrom helpers import writes\n"
        "LIMIT = 5\nserver = MCPServer('x')\n\n"
        "@server.tool(description='Delete a branch. Use when asked. Returns nothing.',\n"
        "             annotations=writes(destructive=True))\n"
        "def delete_branch(name: Annotated[str, Field(description=(\n"
        "        'Branch name. ' f'At most {LIMIT} words.'))]) -> None:\n"
        "    pass\n",
        encoding="utf-8",
    )
    server = load_static(str(path))
    assert server.tools[0].params[0].description == "Branch name. At most ... words."
    rules = {f.rule_id for f in check_server(server).findings}
    assert "TW401" not in rules and "TW201" not in rules


@pytest.mark.parametrize(
    "annotation",
    ["Optional[Context]", "Context | None", "Annotated[Context, 'x']", "Union[Context, None]"],
)
def test_wrapped_context_params_are_skipped(tmp_path: Path, annotation: str) -> None:
    path = tmp_path / "s.py"
    path.write_text(
        "from typing import Annotated, Optional, Union\n"
        "from mcp.server.fastmcp import FastMCP, Context\n"
        f"mcp = FastMCP('x')\n\n@mcp.tool()\n"
        f"def ping(ctx: {annotation} = None) -> str:\n    return ''\n",
        encoding="utf-8",
    )
    assert load_static(str(path)).tools[0].params == []


def test_unreadable_sources_are_load_errors(tmp_path: Path) -> None:
    """Not UTF-8, or nested past the parser's limit: a LoadError, not a crash (the scoreboard
    and --base read files nobody here wrote)."""
    binary = tmp_path / "binary.py"
    binary.write_bytes(b"\xff\xfe x = 1\n")
    with pytest.raises(LoadError, match="Could not read"):
        load_static(str(binary))
    wide = tmp_path / "wide.py"
    wide.write_text("x = " + "+".join(["1"] * 100_000) + "\n", encoding="utf-8")
    with pytest.raises(LoadError, match=r"Could not parse|No tools found"):  # 3.10 parses it
        load_static(str(wide))
    server = tmp_path / "server.py"
    server.write_text(
        "from mcp.server.fastmcp import FastMCP\nmcp = FastMCP('x')\nimport wide, binary\n"
        "@mcp.tool()\ndef f(a: str) -> str:\n    'Echo a.'\n    return a\n",
        encoding="utf-8",
    )
    assert [t.name for t in load_static(str(server), cwd=tmp_path).tools] == ["f"]


def test_deep_source_on_a_small_stack_is_a_load_error(tmp_path: Path) -> None:
    """A long operator chain overflowed the C stack inside ast.parse on Windows (1 MB main
    thread stack) and killed the process. Parsing runs on a large-stack thread now, so the
    same file gives a LoadError even when the caller's own stack is small."""
    import threading

    wide = tmp_path / "wide.py"
    wide.write_text("x = " + "+".join(["1"] * 100_000) + "\n", encoding="utf-8")
    outcome: dict[str, object] = {}

    def run() -> None:
        try:
            load_static(str(wide))
            outcome["result"] = "loaded"
        except LoadError as exc:
            outcome["result"] = exc

    previous = threading.stack_size()
    threading.stack_size(512 * 1024)
    try:
        worker = threading.Thread(target=run)
        worker.start()
    finally:
        threading.stack_size(previous)
    worker.join()
    assert isinstance(outcome.get("result"), LoadError)
