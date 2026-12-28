"""Runs the enabled rules over a ServerModel and scores the result."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from toolwise.config import Config
from toolwise.loaders.typescript import TS_SUFFIXES
from toolwise.model import Finding, PromptDef, ResourceDef, ServerModel, Severity, ToolDef
from toolwise.rules import Context, Rule, all_rules
from toolwise.score import Score, score_server

log = logging.getLogger(__name__)


@dataclass
class CheckResult:
    server: ServerModel
    findings: list[Finding]
    score: Score
    internal_errors: list[str] = field(default_factory=list)

    def count(self, severity: Severity) -> int:
        return sum(1 for f in self.findings if f.severity == severity)

    def failed(self, fail_on: Severity, min_score: int | None) -> bool:
        too_severe = any(f.severity.rank <= fail_on.rank for f in self.findings)
        too_low = min_score is not None and self.score.total < min_score
        return too_severe or too_low or bool(self.internal_errors)


def check_server(server: ServerModel, config: Config | None = None) -> CheckResult:
    config = config or Config()
    rules = [r for r in all_rules() if config.is_enabled(r.id)]
    findings: list[Finding] = []
    errors: list[str] = []
    for rule in rules:
        ctx = Context(rule=rule, options=config.options_for(rule.id))
        try:
            found = _run(rule, server, ctx)
            junk = next((f for f in found if not isinstance(f, Finding)), None)
            if junk is not None:  # a plugin rule that yields something else
                raise TypeError(f"yielded {type(junk).__name__}, not a Finding")
            findings.extend(found)
        except Exception as exc:  # one broken rule must not stop the others (NFR-8)
            log.exception("Rule %s crashed", rule.id)
            errors.append(f"{rule.id} ({rule.name}) crashed: {exc!r}")

    # Server-level findings point at the tool they are about; drop them if that tool
    # disables the rule. Tool-level findings are already filtered in _run.
    suppressed_at = {t.location: t.suppressed for t in server.tools}
    findings = [f for f in findings if f.rule_id not in suppressed_at.get(f.location, frozenset())]
    findings.sort(
        key=lambda f: (
            str(f.location.file or ""),
            f.location.line or 0,
            f.location.column or 0,
            f.rule_id,
            f.message,
        )
    )
    findings = [_without_source_fix(f) for f in findings]
    dims = {r.id: r.dimension for r in all_rules()}
    return CheckResult(server, findings, score_server(server, findings, dims), errors)


def _without_source_fix(finding: Finding) -> Finding:
    """``--fix`` edits Python only, so findings in TypeScript or JavaScript files offer none."""
    file = finding.location.file
    if finding.fix in {"safe", "unsafe"} and file is not None and file.suffix in TS_SUFFIXES:
        return finding.model_copy(update={"fix": "none"})
    return finding


def _run(rule: Rule, server: ServerModel, ctx: Context) -> list[Finding]:
    if rule.scope == "server":
        return list(rule.check(server, ctx))
    items: list[ToolDef] | list[ResourceDef] | list[PromptDef]
    if rule.scope == "resource":
        items = server.resources
    elif rule.scope == "prompt":
        items = server.prompts
    else:
        items = server.tools
    out: list[Finding] = []
    for item in items:
        if rule.id not in item.suppressed:
            out.extend(rule.check(item, ctx))
    return out
