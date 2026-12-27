"""TW2xx: input schemas."""

from __future__ import annotations

import re
from collections.abc import Iterator

from toolwise.model import Finding, Severity, ToolDef
from toolwise.rules import Context, tool_rule


@tool_rule(
    id="TW201",
    name="missing-param-description",
    category="schema",
    severity=Severity.ERROR,
    summary="A parameter has no description in the input schema.",
    fixable="safe when the docstring documents it, otherwise llm",
    dimension="parameters",
)
def missing_param_description(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    for param in tool.params:
        if (param.description or "").strip():
            continue
        if param.doc_description:
            yield ctx.finding(
                f"Parameter '{param.name}' of tool '{tool.name}' is documented in the docstring "
                "but not in the schema, so clients never see it. Move it into "
                "Annotated[..., Field(description=...)].",
                tool=tool,
                location=param.location,
                fix="safe",
            )
        else:
            yield ctx.finding(
                f"Parameter '{param.name}' of tool '{tool.name}' has no description. "
                "An LLM cannot tell what values are valid.",
                tool=tool,
                location=param.location,
                fix="llm",
            )


_ENUM_PROSE_RE = re.compile(
    r"\b(one of|must be one of|possible values|allowed values|valid values|either .+ or)\b"
    r"|(?:['\"`][\w-]+['\"`]\s*(?:,|or)\s*){2,}",
    re.IGNORECASE,
)


@tool_rule(
    id="TW202",
    name="required-mismatch",
    category="schema",
    severity=Severity.ERROR,
    summary="The schema's required list names unknown parameters or misses required ones.",
    dimension="parameters",
)
def required_mismatch(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    schema = tool.input_schema
    if not schema:
        return  # static mode: FastMCP builds `required` from the signature, so it cannot drift
    properties = schema.get("properties") or {}
    required = schema.get("required")
    if required is None:
        missing = [n for n, p in properties.items() if isinstance(p, dict) and "default" not in p]
        if missing:
            yield ctx.finding(
                f"Input schema of tool '{tool.name}' has no 'required' list, so clients treat "
                f"every parameter as optional, including {', '.join(sorted(missing))}.",
                tool=tool,
            )
        return
    unknown = [n for n in required if n not in properties]
    if unknown:
        yield ctx.finding(
            f"'required' of tool '{tool.name}' names parameters that do not exist: "
            f"{', '.join(unknown)}.",
            tool=tool,
        )


@tool_rule(
    id="TW203",
    name="untyped-param",
    category="schema",
    severity=Severity.WARNING,
    summary="A parameter has no type, or a bare Any / object type.",
    dimension="parameters",
)
def untyped_param(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    for param in tool.params:
        if not param.has_type:
            yield ctx.finding(
                f"Parameter '{param.name}' of tool '{tool.name}' has no usable type. Give it a "
                "concrete type so the model knows what to send.",
                tool=tool,
                location=param.location,
            )


@tool_rule(
    id="TW204",
    name="enum-in-prose",
    category="schema",
    severity=Severity.WARNING,
    summary="Allowed values are listed in the description but not in the schema.",
    dimension="parameters",
)
def enum_in_prose(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    for param in tool.params:
        text = param.description or param.doc_description or ""
        if param.enum or not text or not _ENUM_PROSE_RE.search(text):
            continue
        yield ctx.finding(
            f"Parameter '{param.name}' of tool '{tool.name}' lists its allowed values in prose. "
            "Use Literal[...] (or an enum) so the schema enforces them.",
            tool=tool,
            location=param.location,
        )
