"""Rule registry. Each rule is a function registered with ``@tool_rule`` or ``@server_rule``."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from toolwise.model import Finding, FixKind, ServerModel, Severity, SourceLocation, ToolDef

ToolCheck = Callable[[ToolDef, "Context"], Iterator[Finding]]
ServerCheck = Callable[[ServerModel, "Context"], Iterator[Finding]]


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    category: str
    severity: Severity
    summary: str
    fixable: str  # "safe", "llm", "partly safe" or "none", for docs and `toolwise rules`
    scope: str  # "tool" or "server"
    check: Callable[..., Iterator[Finding]]


@dataclass(frozen=True)
class Context:
    """What a rule needs besides the tool: its own definition and the user's options."""

    rule: Rule
    options: dict[str, Any]

    def finding(
        self,
        message: str,
        *,
        tool: ToolDef | None = None,
        location: SourceLocation | None = None,
        fix: FixKind = "none",
    ) -> Finding:
        if location is None:
            location = tool.location if tool is not None else SourceLocation()
        return Finding(
            rule_id=self.rule.id,
            rule_name=self.rule.name,
            severity=self.options.get("severity", self.rule.severity),
            message=message,
            tool=tool.name if tool is not None else None,
            location=location,
            fix=fix,
        )


REGISTRY: dict[str, Rule] = {}


def _register(
    scope: str,
    *,
    id: str,
    name: str,
    category: str,
    severity: Severity,
    summary: str,
    fixable: str = "none",
) -> Callable[[Callable[..., Iterator[Finding]]], Callable[..., Iterator[Finding]]]:
    def decorator(func: Callable[..., Iterator[Finding]]) -> Callable[..., Iterator[Finding]]:
        if id in REGISTRY:
            raise ValueError(f"Duplicate rule id {id}")
        REGISTRY[id] = Rule(id, name, category, severity, summary, fixable, scope, func)
        return func

    return decorator


def tool_rule(**meta: Any) -> Callable[[ToolCheck], ToolCheck]:
    return _register("tool", **meta)


def server_rule(**meta: Any) -> Callable[[ServerCheck], ServerCheck]:
    return _register("server", **meta)


def all_rules() -> list[Rule]:
    # Importing the modules registers their rules.
    from toolwise.rules import descriptions, hints, naming, schema  # noqa: F401

    return sorted(REGISTRY.values(), key=lambda r: r.id)
