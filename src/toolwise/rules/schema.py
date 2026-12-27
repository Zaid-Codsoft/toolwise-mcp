"""TW2xx: input schemas."""

from __future__ import annotations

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
