from __future__ import annotations

import toolwise_plugin_example.rules  # noqa: F401  (registers EX001 and EX002)

from toolwise.config import Config
from toolwise.engine import check_server
from toolwise.model import ServerModel, ToolDef


def _ids(server: ServerModel) -> list[str]:
    result = check_server(server, Config(select=["EX"]))
    return [f.rule_id for f in result.findings]


def test_ex001_flags_placeholders() -> None:
    server = ServerModel(
        source="t",
        tools=[
            ToolDef(name="search_orders", description="Search orders. TODO: say what it returns"),
            ToolDef(name="get_order", description="Get one order by id."),
        ],
    )
    assert _ids(server) == ["EX001"]


def test_ex001_ignores_words_that_contain_todo() -> None:
    server = ServerModel(source="t", tools=[ToolDef(name="list_todos", description="List todos.")])
    assert _ids(server) == []


def test_ex002_counts_tools() -> None:
    many = [ToolDef(name=f"tool_{i}", description="A tool.") for i in range(41)]
    assert _ids(ServerModel(source="t", tools=many)) == ["EX002"]
    assert _ids(ServerModel(source="t", tools=many[:40])) == []
