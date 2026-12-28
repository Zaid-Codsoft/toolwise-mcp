"""Two example rules. Importing this module registers them with toolwise.

EX001 is a tool rule: it runs once per tool. EX002 is a server rule: it runs once and sees
every tool. Both use the EX prefix so their ids never clash with toolwise's own TW rules.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from toolwise.model import Finding, ServerModel, Severity, ToolDef
from toolwise.rules import Context, server_rule, tool_rule

_PLACEHOLDER = re.compile(r"\b(TODO|FIXME|XXX|TBD)\b")

DEFAULT_MAX_TOOLS = 40


@tool_rule(
    id="EX001",
    name="placeholder-in-description",
    category="description",
    severity=Severity.WARNING,
    summary="Tool descriptions must not contain TODO, FIXME, XXX or TBD.",
    dimension="purpose",
)
def placeholder_in_description(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    match = _PLACEHOLDER.search(tool.description or "")
    if match:
        yield ctx.finding(
            f"Description of tool '{tool.name}' contains the placeholder '{match.group(1)}'. "
            "The model reads it as part of the description.",
            tool=tool,
        )


@server_rule(
    id="EX002",
    name="too-many-tools",
    category="naming",
    severity=Severity.INFO,
    summary="A server with very many tools makes it harder for a model to choose one.",
    dimension="conciseness",
)
def too_many_tools(server: ServerModel, ctx: Context) -> Iterator[Finding]:
    limit = int(ctx.options.get("max-tools", DEFAULT_MAX_TOOLS))
    if len(server.tools) > limit:
        yield ctx.finding(
            f"The server has {len(server.tools)} tools (more than {limit}). "
            "Consider splitting it or grouping related tools."
        )
