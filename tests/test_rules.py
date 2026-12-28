from __future__ import annotations

from pathlib import Path

from toolwise.config import Config
from toolwise.engine import check_server
from toolwise.loaders.static import load_static
from toolwise.model import ParamDef, ServerModel, Severity, ToolDef
from toolwise.rules import all_rules


def ids(result_findings: list) -> list[tuple[str, str | None]]:  # type: ignore[type-arg]
    return [(f.rule_id, f.tool) for f in result_findings]


def test_bad_server_findings(fixtures: Path) -> None:
    result = check_server(load_static(str(fixtures / "bad_server.py")))
    assert sorted(ids(result.findings)) == sorted(
        [
            ("TW101", "run"),
            ("TW104", "run"),
            ("TW201", "run"),
            ("TW302", "run"),
            ("TW104", "delete_order"),
            ("TW106", "delete_order"),
            ("TW201", "delete_order"),
            ("TW401", "delete_order"),
            ("TW102", "search_orders"),
            ("TW103", "search_orders"),
            ("TW104", "search_orders"),
            ("TW104", "search_orders"),
            ("TW201", "search_orders"),
            ("TW301", "search_orders"),
            ("TW402", "search_orders"),
            ("TW402", "search_orders"),
        ]
    )


def test_good_server_is_clean(fixtures: Path) -> None:
    result = check_server(load_static(str(fixtures / "good_server.py")))
    assert result.findings == []
    assert result.score.total == 100


def test_docstring_only_param_is_safe_fixable(fixtures: Path) -> None:
    result = check_server(load_static(str(fixtures / "bad_server.py")))
    tw201 = {f.tool: f.fix for f in result.findings if f.rule_id == "TW201"}
    assert tw201["delete_order"] == "safe"
    assert tw201["run"] == "llm"


def test_select_ignore_and_severity_override(fixtures: Path) -> None:
    server = load_static(str(fixtures / "bad_server.py"))
    only_tw1 = check_server(server, Config(select=["TW1"]))
    assert {f.rule_id for f in only_tw1.findings} == {"TW101", "TW102", "TW103", "TW104", "TW106"}
    no_naming = check_server(server, Config(ignore=["TW3"]))
    assert not any(f.rule_id.startswith("TW3") for f in no_naming.findings)
    softer = check_server(server, Config.model_validate({"severity": {"TW302": "info"}}))
    assert [f.severity for f in softer.findings if f.rule_id == "TW302"] == [Severity.INFO]


def test_description_length_options() -> None:
    tool = ToolDef(name="get_weather", description="Gets the weather for a city today.")
    server = ServerModel(source="mem", tools=[tool])
    strict = Config.model_validate({"description-length": {"min": 50}, "select": ["TW102"]})
    assert [f.rule_id for f in check_server(server, strict).findings] == ["TW102"]
    assert check_server(server, Config(select=["TW102"])).findings == []


def test_destructive_hint_skipped_for_read_only() -> None:
    tool = ToolDef(
        name="send_preview",
        description="Show what an email would look like, without sending it.",
        annotations={"readOnlyHint": True},
    )
    result = check_server(ServerModel(source="mem", tools=[tool]), Config(select=["TW4"]))
    assert result.findings == []


def test_camel_case_names_are_split() -> None:
    tool = ToolDef(name="deleteUser", description="Delete a user account by its id.")
    server = ServerModel(source="mem", tools=[tool])
    rules = [f.rule_id for f in check_server(server, Config(select=["TW4"])).findings]
    assert rules == ["TW401"]


def test_params_with_descriptions_pass() -> None:
    tool = ToolDef(
        name="get_order",
        description="Get one order by id. Use when the user gives an order id. Returns the order.",
        params=[ParamDef(name="order_id", description="The order id.")],
        annotations={"readOnlyHint": True},
    )
    assert check_server(ServerModel(source="mem", tools=[tool])).findings == []


def test_crashing_rule_does_not_stop_others(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from toolwise.rules import REGISTRY, Rule

    def boom(tool, ctx):  # type: ignore[no-untyped-def]
        raise RuntimeError("bad rule")
        yield  # pragma: no cover

    all_rules()
    monkeypatch.setitem(
        REGISTRY, "TW999", Rule("TW999", "boom", "test", Severity.INFO, "", "none", "tool", boom)
    )
    result = check_server(ServerModel(source="mem", tools=[ToolDef(name="run")]))
    assert result.internal_errors and "TW999" in result.internal_errors[0]
    assert any(f.rule_id == "TW101" for f in result.findings)


def test_every_rule_has_metadata() -> None:
    rules = [r for r in all_rules() if r.plugin is None]
    assert [r.id for r in rules] == [
        "TW101",
        "TW102",
        "TW103",
        "TW104",
        "TW105",
        "TW106",
        "TW201",
        "TW202",
        "TW203",
        "TW204",
        "TW301",
        "TW302",
        "TW303",
        "TW304",
        "TW305",
        "TW401",
        "TW402",
        "TW403",
        "TW501",
        "TW502",
        "TW511",
        "TW512",
    ]
    scopes = {"tool", "server", "resource", "prompt"}
    assert all(r.summary and r.name and r.scope in scopes for r in rules)


def test_tw204_one_of_these_points_back_at_the_values() -> None:
    from toolwise.config import Config
    from toolwise.engine import check_server
    from toolwise.model import ParamDef, ServerModel, ToolDef

    def tw204(text: str) -> bool:
        tool = ToolDef(
            name="read_graph",
            description="Read the graph. Returns entities.",
            params=[ParamDef(name="types", description=text)],
        )
        result = check_server(ServerModel(source="x", tools=[tool]), Config())
        return any(f.rule_id == "TW204" for f in result.findings)

    assert not tw204("Return only entities whose type is one of these (exact match).")
    assert not tw204("Only relations that touch one of them.")
    assert tw204("Must be one of these values: open, closed")
    assert tw204("One of open, shipped or cancelled")
