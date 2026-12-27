"""Output formats: human text and JSON."""

from __future__ import annotations

import json
from typing import Any

from toolwise import __version__
from toolwise.engine import CheckResult
from toolwise.model import Severity

JSON_SCHEMA_VERSION = 1


def render_text(result: CheckResult) -> str:
    lines: list[str] = []
    for f in result.findings:
        lines.append(f"{f.location.display()}  {f.rule_id} {f.severity.value:<7}  {f.message}")
    for err in result.internal_errors:
        lines.append(f"internal error: {err}")
    if lines:
        lines.append("")
    counts = ", ".join(
        f"{result.count(s)} {s.value}{'s' if result.count(s) != 1 else ''}" for s in Severity
    )
    tools = len(result.server.tools)
    lines.append(
        f"Score {result.score.total}/100 for {tools} tool{'s' if tools != 1 else ''}. {counts}."
    )
    if tools and result.score.dimensions:
        dims = ", ".join(f"{k} {v}" for k, v in result.score.dimensions.items())
        lines.append(f"Dimensions: {dims}")
    if tools == 0:
        lines.append(
            "No tools found. Is the target a FastMCP server with @<server>.tool functions?"
        )
    return "\n".join(lines)


def render_json(result: CheckResult) -> str:
    payload: dict[str, Any] = {
        "schema_version": JSON_SCHEMA_VERSION,
        "toolwise_version": __version__,
        "source": result.server.source,
        "score": {
            "total": result.score.total,
            "per_tool": result.score.per_tool,
            "dimensions": result.score.dimensions,
        },
        "summary": {s.value: result.count(s) for s in Severity},
        "findings": [f.model_dump(mode="json") for f in result.findings],
        "internal_errors": result.internal_errors,
    }
    return json.dumps(payload, indent=2)
