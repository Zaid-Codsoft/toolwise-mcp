"""Tools registered from other modules of the same project (static, never imported)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from toolwise.config import Config
from toolwise.engine import check_server
from toolwise.fix import plan_fixes, write_fixes
from toolwise.loaders import LoadError, load_static

SDK = "from mcp.server.fastmcp import FastMCP\n"


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _names(path: Path, cwd: Path) -> list[str]:
    return sorted(t.name for t in load_static(str(path), cwd=cwd).tools)


def test_register_function_in_another_module(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/server.py": SDK
            + "from app.tools import register_tools\n\nmcp = FastMCP('x')\nregister_tools(mcp)\n",
            "app/tools.py": "def register_tools(server):\n"
            "    @server.tool()\n"
            "    def delete_item(item_id: str) -> str:\n"
            "        return item_id\n",
        },
    )
    tools = load_static(str(tmp_path / "app/server.py"), cwd=tmp_path).tools
    assert [t.name for t in tools] == ["delete_item"]
    assert tools[0].location.file == Path("app/tools.py")
    assert tools[0].location.line == 3


def test_keyword_argument_and_module_attribute_callee(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/server.py": SDK + "import app.plugins.extra as extra\n\nmcp = FastMCP('x')\n"
            "extra.setup(name='x', server=mcp)\n",
            "app/plugins/__init__.py": "",
            "app/plugins/extra.py": "def setup(name, *, server):\n"
            "    @server.tool()\n    def ping() -> str:\n        return ''\n",
        },
    )
    assert _names(tmp_path / "app/server.py", tmp_path) == ["ping"]


def test_class_registering_methods_with_relative_import(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/server.py": SDK + "from .tools.models import ModelTools\n\n"
            "mcp = FastMCP('x')\n\ndef main():\n    ModelTools(mcp, client=None)\n",
            "pkg/tools/__init__.py": "",
            "pkg/tools/models.py": "class ModelTools:\n"
            "    def __init__(self, mcp, client):\n"
            "        self.server = mcp\n"
            "        mcp.tool(self.get_model)\n"
            "        self.server.tool(self.list_models)\n\n"
            "    def get_model(self, name: str) -> str:\n        return name\n\n"
            "    def list_models(self) -> list[str]:\n        return []\n\n"
            "    def helper(self) -> None:\n        pass\n",
        },
    )
    assert _names(tmp_path / "pkg/server.py", tmp_path) == ["get_model", "list_models"]


def test_imported_function_registered_with_a_call(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/server.py": SDK + "from .ops import ping\nfrom . import more\n\n"
            "mcp = FastMCP('x')\nmcp.tool(ping)\nmcp.add_tool(more.pong, name='pong_tool')\n",
            "pkg/ops.py": "def ping() -> str:\n    return 'pong'\n",
            "pkg/more.py": "def pong() -> str:\n    return 'ping'\n",
        },
    )
    tools = load_static(str(tmp_path / "pkg/server.py"), cwd=tmp_path).tools
    assert sorted(t.name for t in tools) == ["ping", "pong_tool"]
    assert all(t.registered_by == "call" for t in tools)


def test_tool_from_function_objects(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/server.py": SDK + "from mcp.server.fastmcp.tools import Tool\n"
            "from pkg.tools import list_tool, report_prompt\n\n"
            "def mode() -> str:\n    return 'read-only'\n\n"
            "def main():\n    mcp = FastMCP('x')\n"
            "    for tool in [list_tool]:\n        mcp.add_tool(tool.fn, tool.name)\n"
            "    mcp.add_tool(Tool.from_function(fn=mode, name='server_mode'))\n",
            "pkg/tools.py": "from mcp.server.fastmcp.tools import Tool\n"
            "from mcp.server.fastmcp.prompts import Prompt\n\n"
            "def list_things() -> list[str]:\n    return []\n\n"
            "def report() -> str:\n    return ''\n\n"
            "list_tool = Tool.from_function(fn=list_things, name='list_things_tool',\n"
            "    description='List things. Use when asked. Returns names.')\n"
            "report_prompt = Prompt.from_function(report, name='report')\n",
        },
    )
    tools = {t.name: t for t in load_static(str(tmp_path / "pkg/server.py"), cwd=tmp_path).tools}
    assert sorted(tools) == ["list_things_tool", "server_mode"]
    assert tools["list_things_tool"].description == "List things. Use when asked. Returns names."


def test_mounted_servers_with_prefix(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/server.py": "from fastmcp import FastMCP\n"
            "from pkg.budgets import budget_server\nfrom pkg.costs import cost_server\n\n"
            "mcp = FastMCP('x')\nlocal = FastMCP('l')\n\n@local.tool\ndef here() -> str:\n"
            "    return ''\n\ndef setup():\n"
            "    mcp.mount(budget_server)\n    mcp.mount(cost_server, prefix='cost')\n"
            "    mcp.mount(local, 'loc')\n",
            "pkg/budgets.py": "from fastmcp import FastMCP\nbudget_server = FastMCP('b')\n\n"
            "@budget_server.tool\ndef budgets() -> list[str]:\n    return []\n",
            "pkg/costs.py": "from fastmcp import FastMCP\ncost_server = FastMCP('c')\n\n"
            "@cost_server.tool(name='explorer')\ndef cost_explorer() -> str:\n    return ''\n",
        },
    )
    assert _names(tmp_path / "pkg/server.py:mcp", tmp_path) == [
        "budgets",
        "cost_explorer",
        "loc_here",
    ]


def test_getattr_loop_over_module_all(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/server.py": "from fastmcp import FastMCP\nfrom pkg.tools import vpc, vpn\n\n"
            "mcp = FastMCP('x')\nfor module in (vpc, vpn):\n"
            "    for tool_name in module.__all__:\n        mcp.tool(getattr(module, tool_name))\n",
            "pkg/tools/__init__.py": "",
            "pkg/tools/vpc/__init__.py": "from .list_vpcs import list_vpcs\n"
            "__all__ = ['list_vpcs']\n",
            "pkg/tools/vpc/list_vpcs.py": "def list_vpcs(region: str) -> list[str]:\n"
            "    return []\n",
            "pkg/tools/vpn/__init__.py": "from .vpn import list_vpns, get_vpn\n"
            "__all__ = ['list_vpns', 'get_vpn']\n",
            "pkg/tools/vpn/vpn.py": "def list_vpns() -> list[str]:\n    return []\n\n"
            "def get_vpn(vpn_id: str) -> str:\n    return vpn_id\n",
        },
    )
    tools = load_static(str(tmp_path / "pkg/server.py"), cwd=tmp_path).tools
    assert sorted(t.name for t in tools) == ["get_vpn", "list_vpcs", "list_vpns"]
    assert {t.location.file for t in tools} == {
        Path("pkg/tools/vpc/list_vpcs.py"),
        Path("pkg/tools/vpn/vpn.py"),
    }


def test_stray_init_above_the_project_does_not_hide_imports(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "__init__.py": "",  # a stray one above the real package root
            "proj/__init__.py": "",
            "proj/awslabs/__init__.py": "",
            "proj/awslabs/srv/__init__.py": "",
            "proj/awslabs/srv/server.py": SDK
            + "from awslabs.srv.tools import register\n\nmcp = FastMCP('x')\nregister(mcp)\n",
            "proj/awslabs/srv/tools.py": "def register(app):\n"
            "    @app.tool()\n    def ping() -> str:\n        return ''\n",
        },
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert _names(tmp_path / "proj/awslabs/srv/server.py", elsewhere) == ["ping"]


def test_never_reads_outside_the_project_and_survives_cycles(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "proj/venv/lib/site-packages/thirdparty/__init__.py": "def register(server):\n"
            "    @server.tool()\n    def leaked() -> str:\n        return ''\n",
            "proj/pkg/__init__.py": "",
            "proj/pkg/server.py": SDK
            + "from thirdparty import register\nfrom pkg.a import setup_a\n\n"
            "mcp = FastMCP('x')\nregister(mcp)\nsetup_a(mcp)\n",
            "proj/pkg/a.py": "from pkg.b import setup_b\n\ndef setup_a(m):\n    setup_b(m)\n"
            "    @m.tool()\n    def tool_a() -> str:\n        return ''\n",
            "proj/pkg/b.py": "from pkg.a import setup_a\n\ndef setup_b(m):\n    setup_a(m)\n"
            "    @m.tool()\n    def tool_b() -> str:\n        return ''\n",
        },
    )
    # cwd/src points at site-packages: it must still be skipped
    proj = tmp_path / "proj"
    try:
        (proj / "src").symlink_to(proj / "venv/lib/site-packages", target_is_directory=True)
    except OSError:  # Windows without symlink rights
        pytest.skip("symlinks not available")
    assert _names(proj / "pkg/server.py", proj) == ["tool_a", "tool_b"]


def test_fix_edits_the_file_that_defines_the_tool(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/server.py": SDK + "from pkg.tools import register\n\nmcp = FastMCP('x')\n"
            "register(mcp)\n",
            "pkg/tools.py": "def register(server):\n"
            "    @server.tool()\n"
            "    def delete_item(item_id: str) -> str:\n"
            '        """Delete an item. Use when asked. Returns the id."""\n'
            "        return item_id\n",
        },
    )
    server_before = (tmp_path / "pkg/server.py").read_text(encoding="utf-8")
    old = Path.cwd()
    os.chdir(tmp_path)
    try:
        result = check_server(load_static("pkg/server.py", cwd=tmp_path), Config())
        fixes = plan_fixes(result)
        assert [f.path.name for f in fixes if f.changed] == ["tools.py"]
        write_fixes(fixes)
    finally:
        os.chdir(old)
    assert '@server.tool(annotations={"destructiveHint": True})' in (
        tmp_path / "pkg/tools.py"
    ).read_text(encoding="utf-8")
    assert (tmp_path / "pkg/server.py").read_text(encoding="utf-8") == server_before


def test_standalone_fastmcp_description_stops_at_first_section(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "s.py": "from fastmcp import FastMCP\nmcp = FastMCP('x')\n\n@mcp.tool\n"
            "def get_user(user_id: int) -> str:\n"
            '    """Get a user by id.\n\n    Use it when you have an id.\n\n'
            "    Args:\n        user_id: Numeric user id.\n\n"
            '    Returns:\n        The name.\n    """\n    return ""\n\n'
            "@mcp.tool\ndef list_users(limit: int) -> list[str]:\n"
            '    """List users.\n\n    Parameters\n    ----------\n'
            '    limit : int\n        How many.\n    """\n    return []\n',
        },
    )
    first, second = load_static(str(tmp_path / "s.py"), cwd=tmp_path).tools
    assert first.description == "Get a user by id.\n\nUse it when you have an id."
    assert first.params[0].description == "Numeric user id."
    assert second.description == "List users."


def test_unresolvable_registration_still_says_no_tools(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "s.py": SDK + "import plugins\nmcp = FastMCP('x')\n"
            "for fn in plugins.discover():\n    mcp.tool(fn)\n",
        },
    )
    with pytest.raises(LoadError, match="--import or a live mode"):
        load_static(str(tmp_path / "s.py"), cwd=tmp_path)


def test_broken_and_missing_modules_are_skipped(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/server.py": SDK
            + "from pkg.broken import register\nfrom pkg.missing import other\n"
            "from pkg.good import setup\n\nmcp = FastMCP('x')\n"
            "register(mcp)\nother(mcp)\nsetup(mcp)\n",
            "pkg/broken.py": "def register(m:\n",
            "pkg/good.py": "def setup(m):\n    @m.tool()\n"
            "    def ok() -> str:\n        return ''\n",
        },
    )
    assert _names(tmp_path / "pkg/server.py", tmp_path) == ["ok"]


def test_tool_objects_only_count_when_added_to_this_server(tmp_path: Path) -> None:
    root = _write(
        tmp_path,
        {
            "pyproject.toml": "",
            "app/__init__.py": "",
            "app/objs.py": "from mcp.server.fastmcp.tools import Tool\n"
            "def mine(x: int) -> int:\n    return x\n"
            "def theirs(x: int) -> int:\n    return x\n"
            "def unused(x: int) -> int:\n    return x\n"
            "mine_tool = Tool.from_function(mine)\n"
            "theirs_tool = Tool.from_function(theirs)\n"
            "unused_tool = Tool.from_function(unused)\n",
            "app/server.py": SDK + "from app.objs import mine_tool, theirs_tool, unused_tool\n"
            "mcp = FastMCP('a')\nother = FastMCP('b')\n"
            "mcp.add_tool(mine_tool)\nother.add_tool(theirs_tool)\n",
        },
    )
    assert _names(root / "app/server.py:mcp", root) == ["mine"]  # unused_tool is never added


def test_tool_object_lists_registered_in_a_loop(tmp_path: Path) -> None:
    root = _write(
        tmp_path,
        {
            "pyproject.toml": "",
            "app/__init__.py": "",
            "app/objs.py": "from mcp.server.fastmcp.tools import Tool\n"
            "def a(x: int) -> int:\n    return x\n"
            "def b(x: int) -> int:\n    return x\n"
            "a_tool = Tool.from_function(a)\nb_tool = Tool.from_function(b)\n",
            "app/server.py": SDK + "from mcp.server.fastmcp.tools import Tool\n"
            "from app.objs import a_tool, b_tool\n"
            "mcp = FastMCP('a')\nall_tools = [a_tool, b_tool]\n"
            "def c(x: int) -> int:\n    return x\n"
            "def setup() -> None:\n"
            "    c_tool = Tool.from_function(fn=c, name='c')\n"
            "    mcp.add_tool(c_tool.fn, c_tool.name)\n"
            "def run(readonly: bool) -> None:\n"
            "    chosen = [t for t in all_tools if readonly]\n"
            "    for tool in chosen:\n"
            "        mcp.add_tool(tool.fn, tool.name)\n",
        },
    )
    assert _names(root / "app/server.py", root) == ["a", "b", "c"]


def test_loop_over_a_list_filled_with_append(tmp_path: Path) -> None:
    # awslabs iot-sitewise: `chosen = []`, then append() in a loop, then register each one
    root = _write(
        tmp_path,
        {
            "pyproject.toml": "",
            "app/__init__.py": "",
            "app/server.py": SDK + "from mcp.server.fastmcp.tools import Tool\n"
            "def a(x: int) -> int:\n    return x\n"
            "a_tool = Tool.from_function(a)\nall_tools = [a_tool]\nmcp = FastMCP('a')\n"
            "def run() -> None:\n"
            "    chosen = []\n"
            "    for t in all_tools:\n"
            "        chosen.append(t)\n"
            "    for tool in chosen:\n"
            "        mcp.add_tool(tool.fn, tool.name)\n",
        },
    )
    assert _names(root / "app/server.py", root) == ["a"]


def test_registration_kwargs_use_the_registering_module_constants(tmp_path: Path) -> None:
    root = _write(
        tmp_path,
        {
            "pyproject.toml": "",
            "app/__init__.py": "",
            "app/tools.py": "def search(q: str) -> str:\n    return q\n",
            "app/server.py": SDK + "from app.tools import search\n"
            "DESC = 'Search the catalog by text. Use for product questions. Returns items.'\n"
            "mcp = FastMCP('a')\nmcp.tool(search, description=DESC)\n",
        },
    )
    tool = load_static(str(root / "app/server.py"), cwd=root).tools[0]
    assert tool.description and tool.description.startswith("Search the catalog")


def test_side_effect_import_of_a_module_that_decorates_the_server(tmp_path: Path) -> None:
    root = _write(
        tmp_path,
        {
            "pyproject.toml": "",
            "app/__init__.py": "",
            "app/server.py": SDK + "mcp = FastMCP('a')\nimport app.tools  # noqa\n",
            "app/tools.py": "from app.server import mcp\n\n"
            "@mcp.tool()\ndef get_order(order_id: str) -> str:\n    return order_id\n",
        },
    )
    assert _names(root / "app/server.py", root) == ["get_order"]


def test_mount_cycles_stop(tmp_path: Path) -> None:
    root = _write(
        tmp_path,
        {
            "pyproject.toml": "",
            "app/__init__.py": "",
            "app/server.py": SDK + "mcp = FastMCP('a')\nsub = FastMCP('b')\n"
            "@sub.tool()\ndef ping() -> str:\n    return ''\n"
            "mcp.mount(sub, prefix='s')\nsub.mount(mcp, prefix='m')\n",
        },
    )
    assert _names(root / "app/server.py:mcp", root) == ["s_ping"]


def test_files_outside_the_project_are_never_read(tmp_path: Path) -> None:
    outside = _write(
        tmp_path / "outside",
        {
            "evil.py": "def register(mcp):\n    @mcp.tool()\n    def leaked() -> str:\n"
            "        return ''\n"
        },
    )
    root = _write(
        tmp_path / "proj",
        {
            "pyproject.toml": "",
            "app/__init__.py": "",
            "app/server.py": SDK + "from app.link import register\nmcp = FastMCP('a')\n"
            "@mcp.tool()\ndef ping() -> str:\n    return ''\nregister(mcp)\n",
        },
    )
    os.symlink(outside / "evil.py", root / "app/link.py")
    # even when the current folder is a parent of both, only the project is read
    assert _names(root / "app/server.py", tmp_path) == ["ping"]
