"""Resources, resource templates and prompts: loaders, rules, score and output."""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import pytest
from typer.testing import CliRunner

from toolwise.cli import app
from toolwise.config import Config
from toolwise.engine import check_server
from toolwise.loaders import LoadError, load_json, load_static
from toolwise.model import ParamDef, PromptDef, ResourceDef, ServerModel, ToolDef

runner = CliRunner()

GOOD = "Get one order by id. Use when the user gives an order id. Returns the order."


def write(folder: Path, name: str, body: str) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
    return path


SERVER = """
    from typing import Annotated

    from mcp.server.fastmcp import FastMCP
    from mcp.server.fastmcp.prompts import Prompt
    from pydantic import Field

    mcp = FastMCP("notes")
    CONFIG_URI = "config://app"


    @mcp.resource(CONFIG_URI)
    def config() -> str:
        return ""


    @mcp.resource("notes://{note_id}", name="note", mime_type="text/plain")
    def note(note_id: str) -> str:
        \"\"\"One note by its note id.\"\"\"
        return ""


    @mcp.prompt()
    def review(
        code: str,
        lang: Annotated[str, Field(description="Language of the code.")] = "py",
    ) -> str:
        \"\"\"Review a piece of code.\"\"\"
        return ""


    @mcp.prompt("explain_it", description="Explain a thing simply.")
    def explain(thing: str) -> str:  # toolwise: disable=TW512
        return ""


    def summarize(text: str) -> str:
        return ""


    mcp.prompt(summarize, name="summary")


    def translate(text: str) -> str:
        \"\"\"Translate a text.\"\"\"
        return ""


    translate_prompt = Prompt.from_function(translate, name="translate_text")


    def main() -> None:
        prompts = [translate_prompt]
        for p in prompts:
            mcp.add_prompt(p)
"""


def test_static_resources_and_prompts(tmp_path: Path) -> None:
    server = load_static(str(write(tmp_path, "server.py", SERVER)))
    assert server.tools == []  # a server with only prompts and resources still loads
    by_uri = {r.uri: r for r in server.resources}
    assert set(by_uri) == {"config://app", "notes://{note_id}"}
    assert by_uri["config://app"].description is None
    template = by_uri["notes://{note_id}"]
    assert template.template and template.name == "note" and template.mime_type == "text/plain"
    assert template.template_variables == ["note_id"]
    assert [p.name for p in template.params] == ["note_id"]

    prompts = {p.name: p for p in server.prompts}
    assert set(prompts) == {"review", "explain_it", "summary", "translate_text"}
    assert [(a.name, a.description) for a in prompts["review"].arguments] == [
        ("code", None),
        ("lang", "Language of the code."),
    ]
    assert prompts["explain_it"].description == "Explain a thing simply."
    assert prompts["summary"].description is None
    assert prompts["translate_text"].description == "Translate a text."
    assert prompts["review"].location.line is not None

    found = {(f.rule_id, f.resource or f.prompt) for f in check_server(server).findings}
    assert ("TW501", "config://app") in found
    assert ("TW512", "review") in found
    assert ("TW511", "summary") in found
    assert ("TW512", "explain_it") not in found  # disabled with a comment
    assert not any(rule == "TW502" for rule, _ in found)  # "note id" is mentioned


def test_prompts_imported_from_another_module(tmp_path: Path) -> None:
    write(tmp_path, "pyproject.toml", "[project]\nname = 'x'\n")
    write(tmp_path, "app/__init__.py", "")
    write(
        tmp_path,
        "app/prompts.py",
        """
        from mcp.server.fastmcp.prompts import Prompt


        def hierarchy(asset_id: str) -> str:
            \"\"\"Analyse an asset hierarchy.

            Args:
                asset_id: The root asset.
            \"\"\"
            return ""


        hierarchy_prompt = Prompt.from_function(hierarchy, name="hierarchy", description="Map.")
        """,
    )
    server_file = write(
        tmp_path,
        "app/server.py",
        """
        from mcp.server.fastmcp import FastMCP

        from app.prompts import hierarchy_prompt

        mcp = FastMCP("x")


        @mcp.tool()
        def get_asset(asset_id: str) -> str:
            \"\"\"Get an asset.\"\"\"
            return ""


        def main():
            for prompt in [hierarchy_prompt]:
                mcp.add_prompt(prompt)
        """,
    )
    server = load_static(str(server_file), cwd=tmp_path)
    assert [p.name for p in server.prompts] == ["hierarchy"]
    prompt = server.prompts[0]
    assert prompt.location.file == Path("app/prompts.py")
    # the official SDK does not copy docstring Args into prompt arguments
    assert prompt.arguments[0].description is None
    assert prompt.arguments[0].doc_description == "The root asset."


def test_fastmcp_prompt_docstrings(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        "server.py",
        """
        from fastmcp import FastMCP

        mcp = FastMCP("x")


        @mcp.prompt
        def review(code: str) -> str:
            \"\"\"Review code.

            Args:
                code: The code to review.
            \"\"\"
            return ""


        @mcp.resource("files://{path}")
        def read(path: str) -> str:
            \"\"\"A file.

            Args:
                path: Path inside the workspace.
            \"\"\"
            return ""
        """,
    )
    server = load_static(str(path))
    assert server.prompts[0].description == "Review code."
    assert server.prompts[0].arguments[0].description == "The code to review."
    assert server.resources[0].description == "A file."
    assert not [f for f in check_server(server).findings if f.rule_id.startswith("TW5")]


def test_unknown_resource_uri(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        "server.py",
        """
        from mcp.server.fastmcp import FastMCP
        from settings import uri

        mcp = FastMCP("x")


        @mcp.resource(uri())
        def data() -> str:
            \"\"\"Data.\"\"\"
            return ""
        """,
    )
    resource = load_static(str(path)).resources[0]
    assert resource.uri == "<unknown uri: data>" and not resource.template


def test_nothing_registered_is_still_a_load_error(tmp_path: Path) -> None:
    path = write(
        tmp_path, "server.py", "from mcp.server.fastmcp import FastMCP\nmcp = FastMCP('x')\n"
    )
    with pytest.raises(LoadError):
        load_static(str(path))


def test_json_with_resources_and_prompts(tmp_path: Path) -> None:
    payload = {
        "tools": [{"name": "get_order", "description": GOOD}],
        "resources": [{"uri": "config://app", "name": "config"}],
        "resourceTemplates": [
            {"uriTemplate": "weather://{city}", "name": "weather", "description": "Forecast."}
        ],
        "prompts": [
            {
                "name": "review",
                "description": "Review code.",
                "arguments": [{"name": "code", "required": True}, "junk"],
            },
            {"name": "plain"},
        ],
    }
    path = tmp_path / "all.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    server = load_json(path)
    assert [r.uri for r in server.resources] == ["config://app", "weather://{city}"]
    assert server.resources[1].template and server.resources[1].origin == "live"
    assert server.prompts[0].arguments[0].required is True
    found = {(f.rule_id, f.location.json_pointer) for f in check_server(server).findings}
    assert ("TW501", "/resources/0") in found
    assert ("TW502", "/resourceTemplates/0") in found
    assert ("TW512", "/prompts/0/arguments/0") in found
    assert ("TW511", "/prompts/1") in found


def test_json_with_only_prompts(tmp_path: Path) -> None:
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"result": {"prompts": [{"name": "a"}]}}), encoding="utf-8")
    server = load_json(path)
    assert server.tools == [] and [p.name for p in server.prompts] == ["a"]


def test_json_with_a_bad_prompts_list(tmp_path: Path) -> None:
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"tools": [], "prompts": "nope"}), encoding="utf-8")
    with pytest.raises(LoadError, match="prompts"):
        load_json(path)


def test_score_counts_resources_and_prompts() -> None:
    tool = ToolDef(name="get_order", description=GOOD, annotations={"readOnlyHint": True})
    only_tools = check_server(ServerModel(source="m", tools=[tool]))
    assert only_tools.score.total == 100
    with_prompt = check_server(
        ServerModel(
            source="m",
            tools=[tool],
            prompts=[PromptDef(name="review")],  # TW511 warning: 90
            resources=[ResourceDef(uri="config://app", name="config", description="Config.")],
        )
    )
    assert with_prompt.score.per_prompt == {"review": 90}
    assert with_prompt.score.per_resource == {"config://app": 100}
    assert with_prompt.score.per_tool == {"get_order": 100}
    # tool average 100, minus the 5 points the two others lost on average, times their share 2/3
    assert with_prompt.score.total == round(100 - 5 * 2 / 3)
    perfect = check_server(
        ServerModel(
            source="m",
            tools=[ToolDef(name="get_order", description=GOOD)],  # TW402 info: 97
            prompts=[PromptDef(name="review", description="Review code.")],
        )
    )
    assert perfect.score.total == 97  # a perfect prompt does not raise the score
    only_prompts = check_server(ServerModel(source="m", prompts=[PromptDef(name="review")]))
    assert only_prompts.score.total == 90


def test_text_and_json_reports(tmp_path: Path) -> None:
    path = write(tmp_path, "server.py", SERVER)
    text = runner.invoke(app, ["check", str(path)])
    assert "for 0 tools, 2 resources and 4 prompts" in text.output
    data = json.loads(runner.invoke(app, ["check", str(path), "--format", "json"]).output)
    assert data["counts"] == {"tools": 0, "resources": 2, "prompts": 4}
    assert data["score"]["per_prompt"]["summary"] < 100
    assert "config://app" in data["score"]["per_resource"]
    prompt_findings = [f for f in data["findings"] if f["prompt"] == "summary"]
    assert prompt_findings and prompt_findings[0]["tool"] is None


def test_prompt_arguments_with_param_defs() -> None:
    prompt = PromptDef(name="p", description="A prompt.", arguments=[ParamDef(name="x")])
    result = check_server(ServerModel(source="m", prompts=[prompt]), Config(select=["TW5"]))
    assert [f.rule_id for f in result.findings] == ["TW512"]


def test_resources_with_unknown_uris_keep_separate_scores(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        "server.py",
        """
        from mcp.server.fastmcp import FastMCP
        from uris import make

        mcp = FastMCP("x")


        @mcp.resource(make("a"))
        def first() -> str:
            return ""


        @mcp.resource(make("b"))
        def second() -> str:
            \"\"\"Second.\"\"\"
            return ""
        """,
    )
    server = load_static(str(path))
    result = check_server(server)
    assert result.score.per_resource == {"<unknown uri: first>": 90, "<unknown uri: second>": 100}
