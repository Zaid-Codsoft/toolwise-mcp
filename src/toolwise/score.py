"""Turns findings into a 0 to 100 score per tool, per dimension and for the whole server.

The dimensions follow the questions Glama's Tool Definition Quality Score asks about a
tool (is its purpose clear, are parameters documented, does it say when to use it, what
it returns, how it behaves, is it concise), plus safety. Each rule counts against one
dimension. Weights are documented here and will be calibrated against public TDQS
scores before v1.0 (SRS section 9.1).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from toolwise.model import Finding, ServerModel, Severity

PENALTY = {Severity.ERROR: 25, Severity.WARNING: 10, Severity.INFO: 3}

DIMENSIONS = ("purpose", "parameters", "usage", "output", "behavior", "conciseness", "safety")


@dataclass(frozen=True)
class Score:
    total: int
    per_tool: dict[str, int]
    dimensions: dict[str, int] = field(default_factory=dict)


def score_server(
    server: ServerModel,
    findings: list[Finding],
    rule_dimensions: dict[str, str] | None = None,
) -> Score:
    rule_dimensions = rule_dimensions or {}
    per_tool: dict[str, int] = {}
    for tool in server.tools:
        penalty = sum(PENALTY[f.severity] for f in findings if f.tool == tool.name)
        per_tool[tool.name] = max(0, 100 - penalty)

    tool_count = max(1, len(server.tools))
    dimensions: dict[str, int] = {}
    for dim in DIMENSIONS:
        penalty = sum(
            PENALTY[f.severity] for f in findings if rule_dimensions.get(f.rule_id) == dim
        )
        dimensions[dim] = max(0, round(100 - penalty / tool_count))

    if not per_tool:
        return Score(total=100, per_tool={}, dimensions=dimensions)
    server_penalty = sum(PENALTY[f.severity] for f in findings if f.tool is None)
    mean = sum(per_tool.values()) / len(per_tool)
    return Score(
        total=max(0, round(mean) - server_penalty), per_tool=per_tool, dimensions=dimensions
    )
