"""TW4xx: tool annotations and safety hints."""

from __future__ import annotations

from collections.abc import Iterator

from toolwise.model import Finding, Severity, ToolDef
from toolwise.rules import Context, tool_rule
from toolwise.rules.naming import name_tokens

DESTRUCTIVE_VERBS = frozenset(
    {
        "delete",
        "drop",
        "remove",
        "destroy",
        "purge",
        "overwrite",
        "truncate",
        "wipe",
        "erase",
        "revoke",
        "kill",
        "terminate",
        "send",
        "pay",
        "transfer",
        "cancel",
        "reset",
        "unsubscribe",
    }
)


@tool_rule(
    id="TW401",
    name="missing-destructive-hint",
    category="annotations",
    severity=Severity.WARNING,
    summary="Tool name has a destructive verb but no destructiveHint annotation.",
    fixable="safe",
)
def missing_destructive_hint(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    if "destructiveHint" in tool.annotations or tool.annotations.get("readOnlyHint") is True:
        return
    verbs = sorted(set(name_tokens(tool.name)) & DESTRUCTIVE_VERBS)
    if verbs:
        yield ctx.finding(
            f"Tool '{tool.name}' looks destructive ('{verbs[0]}') but has no destructiveHint. "
            "Clients use it to ask the user before running the tool. "
            "Add annotations={'destructiveHint': True}.",
            tool=tool,
            fix="safe",
        )
