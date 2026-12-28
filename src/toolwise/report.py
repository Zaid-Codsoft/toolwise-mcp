"""Output formats: human text and JSON."""

from __future__ import annotations

import json
from typing import Any

from toolwise import __version__
from toolwise.engine import CheckResult
from toolwise.model import Finding, Severity
from toolwise.rules import Rule, all_rules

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
    items = [_plural(tools, "tool")]
    if result.server.resources:
        items.append(_plural(len(result.server.resources), "resource"))
    if result.server.prompts:
        items.append(_plural(len(result.server.prompts), "prompt"))
    what = items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]
    lines.append(f"Score {result.score.total}/100 for {what}. {counts}.")
    total_items = tools + len(result.server.resources) + len(result.server.prompts)
    if total_items and result.score.dimensions:
        dims = ", ".join(f"{k} {v}" for k, v in result.score.dimensions.items())
        lines.append(f"Dimensions: {dims}")
    if total_items == 0:
        lines.append(
            "No tools found. Is the target a FastMCP server with @<server>.tool functions?"
        )
    return "\n".join(lines)


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'s' if count != 1 else ''}"


def render_json(result: CheckResult) -> str:
    payload: dict[str, Any] = {
        "schema_version": JSON_SCHEMA_VERSION,
        "toolwise_version": __version__,
        "source": result.server.source,
        "score": {
            "total": result.score.total,
            "per_tool": result.score.per_tool,
            "dimensions": result.score.dimensions,
            "per_resource": result.score.per_resource,
            "per_prompt": result.score.per_prompt,
        },
        "counts": {
            "tools": len(result.server.tools),
            "resources": len(result.server.resources),
            "prompts": len(result.server.prompts),
        },
        "summary": {s.value: result.count(s) for s in Severity},
        "findings": [f.model_dump(mode="json") for f in result.findings],
        "internal_errors": result.internal_errors,
    }
    return json.dumps(payload, indent=2)


SARIF_LEVEL = {Severity.ERROR: "error", Severity.WARNING: "warning", Severity.INFO: "note"}
REPO_URL = "https://github.com/Zaid-Codsoft/toolwise-mcp"


def _sarif_rule(rule: Rule) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": rule.id,
        "name": rule.name,
        "shortDescription": {"text": rule.summary},
        "defaultConfiguration": {"level": SARIF_LEVEL[rule.severity]},
        "properties": {"category": rule.category, "dimension": rule.dimension},
    }
    if rule.plugin is None:  # plugin rules are documented by their plugin, not here
        entry["helpUri"] = f"{REPO_URL}/blob/main/docs/rules.md#{rule.id.lower()}"
    else:
        entry["properties"]["plugin"] = rule.plugin
    return entry


def render_sarif(result: CheckResult) -> str:
    """SARIF 2.1.0, as GitHub code scanning reads it."""
    rules = all_rules()
    index = {r.id: i for i, r in enumerate(rules)}
    driver = {
        "name": "toolwise",
        "version": __version__,
        "informationUri": REPO_URL,
        "rules": [_sarif_rule(r) for r in rules],
    }
    results = []
    for f in result.findings:
        entry: dict[str, Any] = {
            "ruleId": f.rule_id,
            "level": SARIF_LEVEL[f.severity],
            "message": {"text": f.message},
            "partialFingerprints": {"toolwise/v1": fingerprint(f)},
        }
        if f.rule_id in index:
            entry["ruleIndex"] = index[f.rule_id]
        if f.location.file is not None:
            region: dict[str, int] = {"startLine": f.location.line or 1}
            if f.location.column:
                region["startColumn"] = f.location.column
            entry["locations"] = [
                {
                    "physicalLocation": {
                        "artifactLocation": {"uri": f.location.file.as_posix()},
                        "region": region,
                    }
                }
            ]
        elif f.location.json_pointer:
            entry["locations"] = [
                {"logicalLocations": [{"fullyQualifiedName": f.location.json_pointer}]}
            ]
        results.append(entry)
    sarif = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{"tool": {"driver": driver}, "results": results}],
    }
    return json.dumps(sarif, indent=2)


def render_github(result: CheckResult) -> str:
    """GitHub Actions workflow commands: one annotation per finding, plus the score."""
    kind = {Severity.ERROR: "error", Severity.WARNING: "warning", Severity.INFO: "notice"}
    lines = []
    for f in result.findings:
        props = [f"title={f.rule_id} {f.rule_name}"]
        if f.location.file is not None:
            props.insert(0, f"file={f.location.file.as_posix()}")
            if f.location.line:
                props.insert(1, f"line={f.location.line}")
            if f.location.column:
                props.insert(2, f"col={f.location.column}")
        message = f.message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        lines.append(f"::{kind[f.severity]} {','.join(_escape_prop(p) for p in props)}::{message}")
    lines.append(f"::notice title=toolwise score::Score {result.score.total}/100")
    return "\n".join(lines)


def _escape_prop(prop: str) -> str:
    key, _, value = prop.partition("=")
    value = value.replace("%", "%25").replace(",", "%2C").replace(":", "%3A")
    return f"{key}={value}"


def fingerprint(f: Finding) -> str:
    """Stable id of a finding that survives line moves (used by baselines and SARIF)."""
    import hashlib

    raw = f"{f.rule_id}|{f.tool or ''}|{f.message}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def render_badge(score: int) -> str:
    """A small SVG badge, shields.io style."""
    color = (
        "#4c1"
        if score >= 90
        else "#97ca00"
        if score >= 75
        else "#dfb317"
        if score >= 50
        else "#e05d44"
    )
    label, value = "toolwise", f"{score}/100"
    lw, vw = 62, 14 + 7 * len(value)
    width = lw + vw
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="20" role="img" '
        f'aria-label="{label}: {value}"><title>{label}: {value}</title>'
        f'<rect width="{lw}" height="20" fill="#555"/>'
        f'<rect x="{lw}" width="{vw}" height="20" fill="{color}"/>'
        '<g fill="#fff" text-anchor="middle" font-family="Verdana,DejaVu Sans,sans-serif" '
        'font-size="11">'
        f'<text x="{lw / 2}" y="14">{label}</text>'
        f'<text x="{lw + vw / 2}" y="14">{value}</text></g></svg>\n'
    )
