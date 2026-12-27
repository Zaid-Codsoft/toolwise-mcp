"""TW1xx: tool descriptions."""

from __future__ import annotations

from collections.abc import Iterator

from toolwise.model import Finding, Severity, ToolDef
from toolwise.rules import Context, tool_rule

DEFAULT_MIN_LENGTH = 20
DEFAULT_MAX_LENGTH = 1024


@tool_rule(
    id="TW101",
    name="missing-description",
    category="description",
    severity=Severity.ERROR,
    summary="Tool has no description (no docstring and no description=).",
    fixable="llm",
)
def missing_description(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    if not (tool.description or "").strip():
        yield ctx.finding(
            f"Tool '{tool.name}' has no description. An LLM has only its name to decide "
            "when to call it. Add a docstring or description=.",
            tool=tool,
            fix="llm",
        )


@tool_rule(
    id="TW102",
    name="description-length",
    category="description",
    severity=Severity.WARNING,
    summary="Description is too short to explain the tool, or long enough to waste context.",
    fixable="llm",
)
def description_length(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    text = (tool.description or "").strip()
    if not text:
        return  # TW101 covers it
    minimum = int(ctx.options.get("min", DEFAULT_MIN_LENGTH))
    maximum = int(ctx.options.get("max", DEFAULT_MAX_LENGTH))
    if len(text) < minimum:
        yield ctx.finding(
            f"Description of tool '{tool.name}' is {len(text)} characters (minimum {minimum}). "
            "Say what the tool does and when to use it.",
            tool=tool,
            fix="llm",
        )
    elif len(text) > maximum:
        yield ctx.finding(
            f"Description of tool '{tool.name}' is {len(text)} characters (maximum {maximum}). "
            "Long descriptions use up the model's context on every request.",
            tool=tool,
            fix="llm",
        )
