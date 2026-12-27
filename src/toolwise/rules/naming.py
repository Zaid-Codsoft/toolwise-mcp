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
    dimension="purpose",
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
    dimension="purpose",
)
def generic_name(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    tokens = name_tokens(tool.name)
    if len(tokens) == 1 and tokens[0] in GENERIC_NAMES:
        yield ctx.finding(
            f"Tool name '{tool.name}' does not say what it acts on. Names like "
            "'search_orders' help a model choose between tools.",
            tool=tool,
        )


def naming_style(name: str) -> str | None:
    if re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)+", name):
        return "snake_case"
    if re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)+", name):
        return "kebab-case"
    if re.fullmatch(r"[a-z][a-z0-9]*([A-Z][a-z0-9]*)+", name):
        return "camelCase"
    if re.fullmatch(r"([A-Z][a-z0-9]*){2,}", name):
        return "PascalCase"
    return None  # one word, or unclear


@server_rule(
    id="TW303",
    name="inconsistent-naming",
    category="naming",
    severity=Severity.INFO,
    summary="Tools of one server mix naming styles (snake_case, camelCase, kebab-case).",
)
def inconsistent_naming(server: ServerModel, ctx: Context) -> Iterator[Finding]:
    styles: dict[str, list[str]] = defaultdict(list)
    for tool in server.tools:
        style = naming_style(tool.name)
        if style:
            styles[style].append(tool.name)
    if len(styles) > 1:
        summary = "; ".join(f"{s}: {', '.join(n[:3])}" for s, n in sorted(styles.items()))
        yield ctx.finding(
            f"Tool names mix naming styles ({summary}). Pick one style for the whole server.",
        )


DEFAULT_TOKEN_BUDGET = 8000


def estimate_tokens(server: ServerModel) -> int:
    """Rough token count of the definitions a client loads (about 4 characters a token)."""
    import json

    total = 0
    for tool in server.tools:
        payload: dict[str, object] = {
            "name": tool.name,
            "description": tool.description or "",
            "inputSchema": tool.input_schema
            or {
                "properties": {
                    p.name: {"description": p.description or "", "type": p.annotation or ""}
                    for p in tool.params
                }
            },
        }
        if tool.output_schema:
            payload["outputSchema"] = tool.output_schema
        total += len(json.dumps(payload))
    return total // 4


@server_rule(
    id="TW304",
    name="token-budget",
    category="naming",
    severity=Severity.WARNING,
    summary="All tool definitions together cost more tokens than the budget.",
    dimension="conciseness",
)
def token_budget(server: ServerModel, ctx: Context) -> Iterator[Finding]:
    budget = int(ctx.options.get("token-budget", DEFAULT_TOKEN_BUDGET))
    tokens = estimate_tokens(server)
    if tokens > budget:
        yield ctx.finding(
            f"Tool definitions use about {tokens} tokens (budget {budget}). Every request pays "
            "this cost; shorten descriptions or split the server.",
        )
