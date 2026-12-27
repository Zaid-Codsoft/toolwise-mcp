"""Turns findings into a 0 to 100 score per tool and for the whole server.

v0.1 uses simple, documented weights. Calibration against Glama's TDQS comes later
(see the SRS, section 9.1).
"""

from __future__ import annotations

from dataclasses import dataclass

from toolwise.model import Finding, ServerModel, Severity

PENALTY = {Severity.ERROR: 25, Severity.WARNING: 10, Severity.INFO: 3}


@dataclass(frozen=True)
class Score:
    total: int
    per_tool: dict[str, int]


def score_server(server: ServerModel, findings: list[Finding]) -> Score:
    per_tool: dict[str, int] = {}
    for tool in server.tools:
        penalty = sum(PENALTY[f.severity] for f in findings if f.tool == tool.name)
        per_tool[tool.name] = max(0, 100 - penalty)
    if not per_tool:
        return Score(total=100, per_tool={})
    server_penalty = sum(PENALTY[f.severity] for f in findings if f.tool is None)
    mean = sum(per_tool.values()) / len(per_tool)
    return Score(total=max(0, round(mean) - server_penalty), per_tool=per_tool)
