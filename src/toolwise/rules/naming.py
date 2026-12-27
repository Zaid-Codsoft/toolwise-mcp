"""TW3xx: naming and checks across all tools of a server."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator

from toolwise.model import Finding, ServerModel, Severity, ToolDef
from toolwise.rules import Context, server_rule, tool_rule

GENERIC_NAMES = frozenset(
    {
        "run",
        "get",
        "do",
        "execute",
        "exec",
        "query",
        "tool",
        "call",
        "invoke",
        "process",
        "handle",
        "action",
        "main",
        "search",
        "fetch",
        "data",
        "helper",
        "test",
    }
)


def name_tokens(name: str) -> list[str]:
    """Split snake_case, kebab-case, dotted and camelCase names into lowercase words."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return [t.lower() for t in re.split(r"[\s_\-.]+", spaced) if t]


@server_rule(
    id="TW301",
    name="duplicate-tool",
    category="naming",
    severity=Severity.ERROR,
    summary="Two tools share a name, so a client can only reach one of them.",
)
def duplicate_tool(server: ServerModel, ctx: Context) -> Iterator[Finding]:
    by_name: dict[str, list[ToolDef]] = defaultdict(list)
    for tool in server.tools:
        by_name[tool.name].append(tool)
    for name, tools in by_name.items():
        for dup in tools[1:]:
            yield ctx.finding(
                f"Tool name '{name}' is registered {len(tools)} times. Clients see only one; "
                "give each tool a unique name.",
                tool=dup,
            )


@tool_rule(
    id="TW302",
    name="generic-name",
    category="naming",
    severity=Severity.WARNING,
    summary="Tool name is a bare generic verb such as run, get or query.",
)
def generic_name(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    tokens = name_tokens(tool.name)
    if len(tokens) == 1 and tokens[0] in GENERIC_NAMES:
        yield ctx.finding(
            f"Tool name '{tool.name}' does not say what it acts on. Names like "
            "'search_orders' help a model choose between tools.",
            tool=tool,
        )
