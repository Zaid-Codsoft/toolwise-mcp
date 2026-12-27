"""TW1xx: tool descriptions."""

from __future__ import annotations

import re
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
    dimension="purpose",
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
    dimension="conciseness",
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


_USAGE_RE = re.compile(
    r"\b(use (this|it|when|to|for|if|after|before|only)|call (this|it|when)|useful (for|when)|"
    r"when (the )?user|for when|so that|in order to|helps? (you )?)\b",
    re.IGNORECASE,
)
_RETURN_RE = re.compile(
    r"\b(returns?|returned|gives? back|outputs?|responds? with|yields?)\b", re.I
)


@tool_rule(
    id="TW103",
    name="missing-usage-guidance",
    category="description",
    severity=Severity.INFO,
    summary="Description says what the tool is, but not when to use it.",
    fixable="llm",
    dimension="usage",
)
def missing_usage_guidance(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    text = (tool.description or "").strip()
    if text and not _USAGE_RE.search(text):
        yield ctx.finding(
            f"Description of tool '{tool.name}' does not say when to use it. A line such as "
            "'Use this when the user asks for ...' helps a model choose between similar tools.",
            tool=tool,
            fix="llm",
        )


@tool_rule(
    id="TW104",
    name="missing-return-description",
    category="description",
    severity=Severity.WARNING,
    summary="Nothing tells the model what the tool returns.",
    fixable="llm",
    dimension="output",
)
def missing_return_description(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    if tool.output_schema or tool.returns_description:
        return
    if tool.return_annotation in {"None", "NoReturn"}:
        return
    if _RETURN_RE.search(tool.description or ""):
        return
    yield ctx.finding(
        f"Tool '{tool.name}' does not describe what it returns. Add a 'Returns:' section, "
        "say it in the description, or declare an output schema.",
        tool=tool,
        fix="llm",
    )
