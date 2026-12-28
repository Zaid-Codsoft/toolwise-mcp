"""Rule registry. Each rule is a function registered with ``@tool_rule`` or ``@server_rule``."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from toolwise.model import (
    Finding,
    FixKind,
    PromptDef,
    ResourceDef,
    ServerModel,
    Severity,
    SourceLocation,
    ToolDef,
)
from toolwise.score import DIMENSIONS

ToolCheck = Callable[[ToolDef, "Context"], Iterator[Finding]]
ServerCheck = Callable[[ServerModel, "Context"], Iterator[Finding]]
ResourceCheck = Callable[[ResourceDef, "Context"], Iterator[Finding]]
PromptCheck = Callable[[PromptDef, "Context"], Iterator[Finding]]


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    category: str
    severity: Severity
    summary: str
    fixable: str  # "safe", "llm", "partly safe" or "none", for docs and `toolwise rules`
    scope: str  # "tool", "server", "resource" or "prompt"
    check: Callable[..., Iterator[Finding]]
    dimension: str = "purpose"
    """Score dimension this rule counts against (see toolwise.score.DIMENSIONS)."""
    plugin: str | None = None
    """Module of a plugin rule (from a ``toolwise.rules`` entry point); None for built-in rules."""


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
        resource: ResourceDef | None = None,
        prompt: PromptDef | None = None,
    ) -> Finding:
        if location is None:
            item = tool or resource or prompt
            location = item.location if item is not None else SourceLocation()
        return Finding(
            rule_id=self.rule.id,
            rule_name=self.rule.name,
            severity=self.options.get("severity", self.rule.severity),
            message=message,
            tool=tool.name if tool is not None else None,
            location=location,
            fix=fix,
            resource=resource.uri if resource is not None else None,
            prompt=prompt.name if prompt is not None else None,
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
    dimension: str = "purpose",
) -> Callable[[Callable[..., Iterator[Finding]]], Callable[..., Iterator[Finding]]]:
    def decorator(func: Callable[..., Iterator[Finding]]) -> Callable[..., Iterator[Finding]]:
        if id in REGISTRY:
            raise ValueError(f"Duplicate rule id {id}")
        if dimension not in DIMENSIONS:  # the score would drop with no dimension to show it
            raise ValueError(f"Rule {id} has unknown dimension {dimension!r}")
        module = getattr(func, "__module__", "") or ""
        plugin = None if module == "toolwise" or module.startswith("toolwise.") else module
        REGISTRY[id] = Rule(
            id, name, category, severity, summary, fixable, scope, func, dimension, plugin
        )
        return func

    return decorator


def tool_rule(**meta: Any) -> Callable[[ToolCheck], ToolCheck]:
    return _register("tool", **meta)


def server_rule(**meta: Any) -> Callable[[ServerCheck], ServerCheck]:
    return _register("server", **meta)


def resource_rule(**meta: Any) -> Callable[[ResourceCheck], ResourceCheck]:
    """A rule that runs once per resource and resource template."""
    return _register("resource", **meta)


def prompt_rule(**meta: Any) -> Callable[[PromptCheck], PromptCheck]:
    """A rule that runs once per prompt."""
    return _register("prompt", **meta)


_plugins_loaded = False


def all_rules() -> list[Rule]:
    """Every registered rule: built-in modules plus ``toolwise.rules`` entry points."""
    global _plugins_loaded
    # Importing the modules registers their rules.
    from toolwise.rules import descriptions, hints, naming, resources, schema  # noqa: F401

    if not _plugins_loaded:
        _plugins_loaded = True
        _load_plugins()
    return sorted(REGISTRY.values(), key=lambda r: r.id)


def _load_plugins() -> None:
    """Import third-party rule packs registered under the ``toolwise.rules`` entry point group."""
    import logging
    from importlib.metadata import entry_points

    for ep in entry_points(group="toolwise.rules"):
        try:
            ep.load()
        except Exception:  # a broken plugin must not break toolwise
            logging.getLogger(__name__).exception("Could not load rule plugin %s", ep.name)
