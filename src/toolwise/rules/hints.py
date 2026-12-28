"""TW4xx: tool annotations and safety hints."""

from __future__ import annotations

import re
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
    dimension="behavior",
)
def missing_destructive_hint(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    if (
        "destructiveHint" in tool.annotations
        or tool.annotations.get("readOnlyHint") is True
        or "_dynamic" in tool.annotations  # computed at runtime, can't be judged statically
    ):
        return
    verbs = sorted(set(name_tokens(tool.name)) & DESTRUCTIVE_VERBS)
    if verbs:
        add = (
            "annotations: { destructiveHint: true }"
            if tool.language == "typescript"
            else "annotations={'destructiveHint': True}"
        )
        yield ctx.finding(
            f"Tool '{tool.name}' looks destructive ('{verbs[0]}') but has no destructiveHint. "
            f"Clients use it to ask the user before running the tool. Add {add}.",
            tool=tool,
            fix="safe",
        )


# words that mean the tool may write even when it starts with a read verb (get_or_create_user)
WRITE_WORDS = frozenset({"create", "set", "save", "update", "write", "upsert", "add", "put"})

READ_VERBS = frozenset(
    {
        "get",
        "list",
        "search",
        "read",
        "fetch",
        "find",
        "lookup",
        "describe",
        "show",
        "count",
        "check",
    }
)


@tool_rule(
    id="TW402",
    name="missing-readonly-hint",
    category="annotations",
    severity=Severity.INFO,
    summary=(
        "Tool name starts with a read verb but has no readOnlyHint annotation. Not auto-fixed: "
        "a name like get_or_create_user can still write, and a wrong readOnlyHint lets "
        "clients skip asking the user."
    ),
    fixable="none",
    dimension="behavior",
)
def missing_readonly_hint(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    if (
        "readOnlyHint" in tool.annotations
        or tool.annotations.get("destructiveHint") is True
        or "_dynamic" in tool.annotations
    ):
        return
    tokens = name_tokens(tool.name)
    writes = set(tokens) & (DESTRUCTIVE_VERBS | WRITE_WORDS)
    if tokens and tokens[0] in READ_VERBS and not writes:
        add, false = (
            ("annotations: { readOnlyHint: true }", "false")
            if tool.language == "typescript"
            else ("annotations={'readOnlyHint': True}", "False")
        )
        yield ctx.finding(
            f"Tool '{tool.name}' looks read-only but has no readOnlyHint. Clients can run "
            f"read-only tools without asking. If it really changes nothing, add {add}; "
            f"otherwise set readOnlyHint to {false}.",
            tool=tool,
            fix="none",
        )


INVISIBLE_CHARS = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
_INSTRUCTION_RE = re.compile(
    r"\b(ignore (all |any )?(previous|prior|above) (instructions|messages)|disregard (the )?"
    r"(previous|system)|you must always|always call this tool|do not tell the user|"
    r"system prompt|<important>)",
    re.IGNORECASE,
)


@tool_rule(
    id="TW403",
    name="hidden-instructions",
    category="annotations",
    severity=Severity.ERROR,
    summary="Description holds invisible characters or text that gives the model orders.",
    fixable="safe for invisible characters",
    dimension="safety",
)
def hidden_instructions(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    texts = [("description", tool.description or "")]
    texts += [(f"parameter '{p.name}'", p.description or "") for p in tool.params]
    for where, text in texts:
        if INVISIBLE_CHARS.search(text):
            yield ctx.finding(
                f"The {where} of tool '{tool.name}' contains invisible or text-direction "
                "characters. They can hide instructions from a human reviewer.",
                tool=tool,
                fix="safe",
            )
        match = _INSTRUCTION_RE.search(text)
        if match:
            yield ctx.finding(
                f"The {where} of tool '{tool.name}' contains text that gives the model orders "
                f"('{match.group(0)}'). Describe the tool; do not instruct the model.",
                tool=tool,
            )
